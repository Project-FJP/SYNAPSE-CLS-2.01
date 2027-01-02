from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from synapse_cls.bridges.protocol import BridgeDirection, BridgeSyncResult
from synapse_cls.bridges.state import (
    load_bridge_state,
    make_bridge_state_key,
    save_bridge_state,
    sha256_text,
)
from synapse_cls.core.errors import SecretDetectedError
from synapse_cls.core.scope import ScopeACL, ScopeContext, resolve_scope
from synapse_cls.core.services.corrections import CONFLICT_IS_CURRENT, current_triples, superseded_ids
from synapse_cls.memory_rules import strip_rules
from synapse_cls.ops import _atomic_write_text, validate_vault_path

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine

BRIDGE_NAME = "coding_agent_md"
MANAGED_START = "<!-- SYNAPSE-CLS:START -->"
MANAGED_END = "<!-- SYNAPSE-CLS:END -->"
KNOWN_AGENT_MD_FILENAMES = frozenset({"CLAUDE.md", "MEMORY.md", "AGENTS.md"})

_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(.*)$")
_CHECKBOX_RE = re.compile(r"^\[[ xX]\]\s+")
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_HR_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
_WHITESPACE_RE = re.compile(r"\s+")


def validate_agent_markdown_path(
    target: Path | str,
    allowed_roots: Sequence[Path | str] | None = None,
) -> Path:
    """Validiert den Zielpfad einer Coding-Agent-Markdown-Datei inkl. optionaler Workspace-Allowlist."""
    raw = str(target)
    if not raw or not raw.strip() or "\x00" in raw:
        raise ValueError("BRIDGE_PATH_DENIED: Ungültiger oder leerer Dateipfad.")

    resolved = Path(raw).expanduser().resolve(strict=False)
    if resolved.suffix.lower() != ".md":
        raise ValueError("BRIDGE_PATH_DENIED: Zieldatei muss eine .md-Datei sein.")

    if allowed_roots is not None:
        roots = tuple(allowed_roots)
        if not roots:
            raise ValueError(
                "BRIDGE_PATH_DENIED: Keine erlaubten Bridge-Verzeichnisse konfiguriert "
                "(SYNAPSE_WORKSPACE_DIR oder SYNAPSE_ALLOWED_BRIDGE_DIRS setzen)."
            )
        try:
            return validate_vault_path(resolved, roots)
        except ValueError as exc:
            msg = str(exc)
            if msg.startswith("VAULT_PATH_DENIED:"):
                raise ValueError("BRIDGE_PATH_DENIED:" + msg.removeprefix("VAULT_PATH_DENIED:")) from exc
            raise ValueError(f"BRIDGE_PATH_DENIED: {msg}") from exc

    return resolved


def split_managed_markdown(content: str) -> tuple[str, str | None, str]:
    """Trennt User-Markdown von dem zwischen SYNAPSE-CLS-Markern verwalteten Block."""
    if not content:
        return ("", None, "")

    start_count = content.count(MANAGED_START)
    end_count = content.count(MANAGED_END)
    if start_count == 0 and end_count == 0:
        return (content, None, "")
    if start_count != 1 or end_count != 1:
        raise ValueError(
            "BRIDGE_MALFORMED_MARKERS: Ungültige oder doppelte SYNAPSE-CLS Marker in Markdown-Datei."
        )

    start_idx = content.index(MANAGED_START)
    end_idx = content.index(MANAGED_END)
    if end_idx < start_idx:
        raise ValueError(
            "BRIDGE_MALFORMED_MARKERS: End-Marker steht vor Start-Marker in Markdown-Datei."
        )

    before = content[:start_idx]
    inner = content[start_idx + len(MANAGED_START) : end_idx]
    after = content[end_idx + len(MANAGED_END) :]
    return (before, inner, after)


def extract_markdown_facts(markdown_text: str) -> list[tuple[str, str, str]]:
    """Extrahiert normalisierte Bullet-Fakten außerhalb von Code-Fences mit stabilen Hashes."""
    facts: list[tuple[str, str, str]] = []
    seen_hashes: set[str] = set()
    current_heading = ""
    in_fence = False

    # Die Speicherregeln sind eine Anweisung von SYNAPSE selbst, kein Fakt des Menschen.
    for raw_line in strip_rules(markdown_text).splitlines():
        if _FENCE_RE.match(raw_line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        stripped = raw_line.strip()
        if not stripped or _HR_RE.match(stripped):
            continue

        heading_match = _HEADING_RE.match(raw_line)
        if heading_match:
            current_heading = _WHITESPACE_RE.sub(" ", heading_match.group(1)).strip()
            continue

        bullet_match = _BULLET_RE.match(raw_line)
        if not bullet_match:
            continue

        item_text = bullet_match.group(1).strip()
        item_text = _CHECKBOX_RE.sub("", item_text)
        cleaned = _WHITESPACE_RE.sub(" ", item_text).strip()
        if len(cleaned) < 6 or _HR_RE.match(cleaned):
            continue

        line_hash = sha256_text(f"{current_heading}::{cleaned}")[:24]
        if line_hash in seen_hashes:
            continue
        seen_hashes.add(line_hash)
        fact_text = f"[{current_heading}] {cleaned}" if current_heading else cleaned
        facts.append((line_hash, current_heading, fact_text))

    return facts


def _readable_episode_ids(
    engine: SynapseEngine,
    episode_ids: Sequence[str],
    scope: ScopeContext,
    acl: ScopeACL | None,
) -> set[str]:
    if not episode_ids:
        return set()
    if acl is None:
        return set(episode_ids)
    placeholders = ",".join("?" for _ in episode_ids)
    with engine.storage.read_connection(consistent_snapshot=False) as rconn:
        rows = rconn.execute(
            f"""
            SELECT episode_id, user_id
            FROM episodic_traces
            WHERE tenant_id = ?
              AND project_id = ?
              AND episode_id IN ({placeholders})
            """,
            [scope.tenant_id, scope.project_id, *episode_ids],
        ).fetchall()
    return {
        str(r["episode_id"])
        for r in rows
        if acl.allows_user(str(r["user_id"]), scope.user_id)
    }


def render_managed_memory_block(
    engine: SynapseEngine,
    *,
    scope: ScopeContext,
    acl: ScopeACL | None,
    max_chars: int = 3200,
) -> tuple[str, dict[str, int]]:
    """Rendert den kuratierten Managed-Block für CLAUDE.md/MEMORY.md/AGENTS.md im Zeichenbudget."""
    budget = max(64, int(max_chars))
    partition = engine.get_partition(scope)
    now_iso = engine.now_iso()

    fact_lines: list[str] = []
    seen_triples: set[tuple[str, str, str]] = set()
    open_conflicts = 0

    with engine.storage.read_connection(consistent_snapshot=True) as rconn:
        tt_rows = rconn.execute(
            """
            SELECT subject, predicate, object, user_id, trust_tier
            FROM temporal_triples
            WHERE tenant_id = ?
              AND project_id = ?
              AND status = 'active'
              AND soft_deleted_at_iso IS NULL
              AND superseded_at_iso IS NULL
              AND (expires_at_iso IS NULL OR expires_at_iso > ?)
              AND (valid_to_iso IS NULL OR valid_to_iso > ?)
            ORDER BY trust_tier DESC, valid_from_iso DESC
            LIMIT 30
            """,
            (scope.tenant_id, scope.project_id, now_iso, now_iso),
        ).fetchall()

        for row in tt_rows:
            if acl is not None and not acl.allows_user(str(row["user_id"]), scope.user_id):
                continue
            subj = _WHITESPACE_RE.sub(" ", str(row["subject"])).strip()
            pred = _WHITESPACE_RE.sub(" ", str(row["predicate"])).strip()
            obj = _WHITESPACE_RE.sub(" ", str(row["object"])).strip()
            key = (subj.casefold(), pred.casefold(), obj.casefold())
            if key in seen_triples:
                continue
            seen_triples.add(key)
            fact_lines.append(f"- `{subj}` {pred} `{obj}` (trust={float(row['trust_tier']):.2f})")

        conflict_row = rconn.execute(
            f"""
            SELECT COUNT(*)
            FROM conflict_links c
            JOIN episodic_traces e ON e.episode_id = c.new_episode_id
            WHERE c.resolution_state = 'OPEN' AND {CONFLICT_IS_CURRENT}
              AND e.tenant_id = ?
              AND e.project_id = ?
            """,
            (scope.tenant_id, scope.project_id),
        ).fetchone()
        open_conflicts = int(conflict_row[0]) if conflict_row else 0
        outdated = superseded_ids(rconn, scope)

    nodes = sorted(
        partition.semantic_memory.list_nodes(),
        key=lambda n: (-n.trust_bucket.rank, -n.support_count, n.label.casefold()),
    )
    all_node_eps = sorted({ep_id for n in nodes for ep_id in n.support_episode_ids})
    allowed_eps = _readable_episode_ids(engine, all_node_eps, scope, acl)

    for node in nodes:
        if len(fact_lines) >= 24:
            break
        if (
            acl is not None
            and node.support_episode_ids
            and not any(ep in allowed_eps for ep in node.support_episode_ids)
        ):
            continue
        for tr in current_triples(node, outdated):
            subj = _WHITESPACE_RE.sub(" ", tr.subject).strip()
            pred = _WHITESPACE_RE.sub(" ", tr.predicate).strip()
            obj = _WHITESPACE_RE.sub(" ", tr.object).strip()
            key = (subj.casefold(), pred.casefold(), obj.casefold())
            if key in seen_triples:
                continue
            seen_triples.add(key)
            fact_lines.append(f"- `{subj}` {pred} `{obj}` (trust={tr.confidence:.2f})")
            if len(fact_lines) >= 24:
                break

    policies = sorted(
        partition.procedural_memory.list_policies(),
        key=lambda p: (-p.q_value, -p.success_rate, p.policy_id),
    )
    policy_lines: list[str] = []
    for pol in policies:
        if acl is not None and pol.source_episode_ids:
            pol_allowed = _readable_episode_ids(engine, pol.source_episode_ids, scope, acl)
            if not any(ep in pol_allowed for ep in pol.source_episode_ids):
                continue
        rec_label: str | None = None
        if pol.q_value >= 0.25 and pol.success_rate >= 0.50:
            rec_label = "PREFERRED"
        elif pol.q_value <= -0.25 or (pol.execution_count >= 2 and pol.success_rate <= 0.25):
            rec_label = "AVOID"
        if rec_label is None:
            continue

        step0 = pol.action_plan[0] if pol.action_plan and isinstance(pol.action_plan[0], dict) else {}
        action_name = _WHITESPACE_RE.sub(" ", str(step0.get("action") or pol.policy_id)).strip()
        summary = _WHITESPACE_RE.sub(" ", str(step0.get("outcome_summary") or "")).strip()
        entry = (
            f"- [{rec_label}] `{action_name}` "
            f"(Q={pol.q_value:+.2f}, Erfolg={pol.success_rate:.0%}, n={pol.execution_count})"
        )
        if summary:
            entry += f": {summary}"
        policy_lines.append(entry)
        if len(policy_lines) >= 8:
            break

    candidate_lines: list[tuple[str, str]] = [
        ("header", f"## SYNAPSE-CLS Memory ({scope.tenant_id}/{scope.project_id})"),
        (
            "stats",
            f"_Scope: `{scope.tenant_id}/{scope.project_id}` | "
            f"Fakten: {len(fact_lines)} | Routinen: {len(policy_lines)} | "
            f"Offene Konflikte: {open_conflicts}_",
        ),
    ]
    if fact_lines:
        candidate_lines.append(("section", ""))
        candidate_lines.append(("section", "### Verified Facts"))
        for fl in fact_lines:
            candidate_lines.append(("fact", fl))
    if policy_lines:
        candidate_lines.append(("section", ""))
        candidate_lines.append(("section", "### Procedural Guidance"))
        for pl in policy_lines:
            candidate_lines.append(("policy", pl))

    def _assemble(items: list[tuple[str, str]]) -> str:
        text_lines = [text for _kind, text in items]
        while text_lines and not text_lines[-1].strip():
            text_lines.pop()
        if not text_lines:
            return f"{MANAGED_START}\n{MANAGED_END}"
        return f"{MANAGED_START}\n" + "\n".join(text_lines) + f"\n{MANAGED_END}"

    kept = list(candidate_lines)
    rendered = _assemble(kept)
    while len(rendered) > budget and kept:
        kept.pop()
        rendered = _assemble(kept)

    if len(rendered) > budget:
        rendered = _assemble([])
        if len(rendered) > budget:
            rendered = f"{MANAGED_START}\n{MANAGED_END}"

    facts_exported = sum(1 for kind, _ in kept if kind == "fact")
    policies_exported = sum(1 for kind, _ in kept if kind == "policy")
    return rendered, {
        "facts_exported": facts_exported,
        "policies_exported": policies_exported,
        "open_conflicts": open_conflicts,
    }


def _slugify_symbol(heading: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", heading.strip().lower()).strip("_")
    return slug[:40] if slug else "general"


def sync_coding_agent_markdown(
    engine: SynapseEngine,
    file_path: Path | str,
    *,
    agent_id: str = "system_admin",
    direction: BridgeDirection = "both",
    max_chars: int = 3200,
    scope: ScopeContext | None = None,
    allowed_roots: Sequence[Path | str] | None = None,
    redact_pii: bool | None = None,
    tags: Sequence[str] | None = None,
) -> BridgeSyncResult:
    """Bidirektionaler Delta-Sync für CLAUDE.md, MEMORY.md und AGENTS.md."""
    if direction not in {"pull", "push", "both"}:
        raise ValueError(f"Ungültige Sync-Richtung: {direction!r}")

    engine.ensure_ready()
    eff_scope = resolve_scope(scope, agent_id=agent_id)
    resolved = validate_agent_markdown_path(file_path, allowed_roots=allowed_roots)

    engine.require_writer_agent(agent_id, "BRIDGE_SYNC")
    if direction in ("pull", "both"):
        engine.governance.enforce_scope_write(eff_scope)
    read_acl: ScopeACL | None = None
    if direction in ("push", "both"):
        read_acl = engine.governance.enforce_scope_read(eff_scope)

    file_existed = resolved.is_file()
    existing_text = resolved.read_text(encoding="utf-8") if file_existed else ""
    before_block, managed_inner, after_block = split_managed_markdown(existing_text)

    state_key = make_bridge_state_key(
        BRIDGE_NAME,
        resolved,
        tenant_id=eff_scope.tenant_id,
        project_id=eff_scope.project_id,
    )
    prev_state = load_bridge_state(engine, state_key)
    prev_imported = dict(prev_state.get("imported_hashes", {}))
    next_imported: dict[str, str] = {} if direction in ("pull", "both") else dict(prev_imported)

    imported_count = 0
    exported_count = 0
    skipped_unchanged = 0
    conflicts_detected = 0
    blocked_secrets = 0
    blocked_entries: list[dict[str, Any]] = []
    file_written = False
    render_stats = {"facts_exported": 0, "policies_exported": 0, "open_conflicts": 0}

    path_digest = sha256_text(str(resolved))[:16]
    extra_tags = [t.strip() for t in (tags or ()) if t and t.strip()]

    if direction in ("pull", "both"):
        parsed_facts: list[tuple[str, str, str]] = []
        seen_hashes: set[str] = set()
        for segment in (before_block, after_block):
            if not segment.strip():
                continue
            for item in extract_markdown_facts(segment):
                if item[0] not in seen_hashes:
                    seen_hashes.add(item[0])
                    parsed_facts.append(item)

        for line_hash, heading, fact_text in parsed_facts:
            existing_ep_id = prev_imported.get(line_hash)
            if existing_ep_id is not None:
                skipped_unchanged += 1
                next_imported[line_hash] = existing_ep_id
                continue

            ep_id = f"ep_bridge_md_{path_digest[:8]}_{line_hash[:12]}"
            ep_tags = [
                "bridge:agent_md",
                f"source:{resolved.name.lower()}",
                *extra_tags,
            ]
            ep_symbols = ["bridge:agent_md", f"file:{resolved.name.lower()}"]
            if heading:
                ep_symbols.append(f"section:{_slugify_symbol(heading)}")

            try:
                res = engine.encode_episode(
                    agent_id=agent_id,
                    text=fact_text,
                    symbols=ep_symbols,
                    tags=ep_tags,
                    episode_id=ep_id,
                    auto_extract=True,
                    scope=eff_scope,
                    redact_pii=redact_pii,
                )
            except SecretDetectedError as exc:
                blocked_secrets += 1
                blocked_entries.append(
                    {
                        "heading": heading,
                        "rule_ids": list(exc.rule_ids),
                    }
                )
                continue

            conflicts_detected += len(res.conflict_ids)
            if res.accepted:
                imported_count += 1
                next_imported[line_hash] = res.episode_id or ep_id

    final_text = existing_text
    if direction in ("push", "both"):
        rendered_block, render_stats = render_managed_memory_block(
            engine,
            scope=eff_scope,
            acl=read_acl,
            max_chars=max_chars,
        )
        if managed_inner is not None:
            assembled = f"{before_block}{rendered_block}{after_block}"
        elif before_block.strip():
            assembled = f"{before_block.rstrip()}\n\n{rendered_block}\n"
        else:
            assembled = f"{rendered_block}\n"

        final_text = assembled
        if file_existed and sha256_text(assembled) == sha256_text(existing_text):
            skipped_unchanged += 1
            exported_count = 0
        else:
            _atomic_write_text(resolved, assembled)
            file_written = True
            exported_count = max(
                1,
                render_stats["facts_exported"] + render_stats["policies_exported"],
            )

    content_sha = sha256_text(final_text)
    sync_summary = {
        "direction": direction,
        "imported_count": imported_count,
        "exported_count": exported_count,
        "skipped_unchanged": skipped_unchanged,
        "conflicts_detected": conflicts_detected,
        "blocked_secrets": blocked_secrets,
        "file_written": file_written,
        "known_agent_md": resolved.name in KNOWN_AGENT_MD_FILENAMES,
    }
    state_payload = {
        "bridge_name": BRIDGE_NAME,
        "target_path": str(resolved),
        "tenant_id": eff_scope.tenant_id,
        "project_id": eff_scope.project_id,
        "imported_hashes": next_imported,
        "last_file_sha256": content_sha,
        "last_sync_summary": sync_summary,
    }
    cursor_ts = save_bridge_state(
        engine,
        state_key,
        state_payload,
        agent_id=agent_id,
        audit_target_id=str(resolved),
        audit_details={
            "bridge": BRIDGE_NAME,
            "tenant_id": eff_scope.tenant_id,
            "project_id": eff_scope.project_id,
            **sync_summary,
        },
    )

    return BridgeSyncResult(
        bridge_name=BRIDGE_NAME,
        target_path=str(resolved),
        direction=direction,
        tenant_id=eff_scope.tenant_id,
        project_id=eff_scope.project_id,
        imported_count=imported_count,
        exported_count=exported_count,
        skipped_unchanged=skipped_unchanged,
        removed_count=0,
        conflicts_detected=conflicts_detected,
        blocked_secrets=blocked_secrets,
        content_sha256=content_sha,
        cursor_updated_at=cursor_ts,
        details={
            "file_written": file_written,
            "known_agent_md": resolved.name in KNOWN_AGENT_MD_FILENAMES,
            "facts_exported": render_stats["facts_exported"],
            "policies_exported": render_stats["policies_exported"],
            "open_conflicts": render_stats["open_conflicts"],
            "blocked_entries": blocked_entries,
        },
    )


class CodingAgentMarkdownBridge:
    """Adapter für lokale Coding-Agent-Memories (CLAUDE.md, MEMORY.md, AGENTS.md)."""

    name: str = BRIDGE_NAME

    def __init__(self, engine: SynapseEngine, *, allowed_roots: Sequence[Path | str] | None = None) -> None:
        self.engine = engine
        self.allowed_roots = tuple(allowed_roots) if allowed_roots is not None else None

    def sync(
        self,
        file_path: Path | str,
        *,
        agent_id: str = "system_admin",
        direction: BridgeDirection = "both",
        max_chars: int = 3200,
        scope: ScopeContext | None = None,
        redact_pii: bool | None = None,
        tags: Sequence[str] | None = None,
    ) -> BridgeSyncResult:
        return sync_coding_agent_markdown(
            self.engine,
            file_path,
            agent_id=agent_id,
            direction=direction,
            max_chars=max_chars,
            scope=scope,
            allowed_roots=self.allowed_roots,
            redact_pii=redact_pii,
            tags=tags,
        )
