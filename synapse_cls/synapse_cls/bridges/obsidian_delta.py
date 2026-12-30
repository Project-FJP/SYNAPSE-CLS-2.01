from __future__ import annotations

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
from synapse_cls.core.errors import DuplicateEpisodeError, SecretDetectedError
from synapse_cls.core.extensions import build_agent_briefing, export_knowledge_markdown
from synapse_cls.core.scope import ScopeContext, resolve_scope
from synapse_cls.ops import (
    OBSIDIAN_MEMORY_DIRNAME,
    _atomic_write_text,
    _safe_filename,
    validate_vault_path,
)

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine
    from synapse_cls.core.partition_manager import ScopePartition

BRIDGE_NAME = "obsidian_delta"


def _coerce_yaml_scalar(raw_val: str) -> Any:
    val = raw_val.strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        return val[1:-1]
    lower = val.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [str(_coerce_yaml_scalar(part)) for part in inner.split(",") if part.strip()]
    return val


def parse_obsidian_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    """Parst optionales führendes YAML-Frontmatter aus einer Markdown-Notiz ohne Fremd-Parser."""
    normalized = raw.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return ({}, normalized)

    lines = normalized.split("\n")
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return ({}, normalized)

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    meta: dict[str, Any] = {}
    active_list_key: str | None = None

    for line in fm_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and active_list_key is not None:
            item_val = str(_coerce_yaml_scalar(stripped[2:]))
            cur_list = meta.setdefault(active_list_key, [])
            if isinstance(cur_list, list):
                cur_list.append(item_val)
            continue

        if ":" in line:
            key_raw, val_raw = line.split(":", 1)
            key = key_raw.strip()
            val_clean = val_raw.strip()
            if not val_clean:
                meta[key] = []
                active_list_key = key
            else:
                meta[key] = _coerce_yaml_scalar(val_clean)
                active_list_key = None

    return (meta, body)


def _render_partition_concept_note(partition: ScopePartition, node: Any) -> str:
    edges = partition.semantic_memory.get_edges_for_node(node.node_id)
    links: list[str] = []
    seen_targets: set[str] = set()
    for edge in edges:
        other_id = (
            edge.target_node_id
            if edge.source_node_id == node.node_id
            else edge.source_node_id
        )
        if other_id in seen_targets:
            continue
        seen_targets.add(other_id)
        other_node = partition.semantic_memory.get_node(other_id)
        if other_node is not None:
            links.append(f"- `{edge.relation_type}` -> [[{other_node.label}]] (w={edge.weight:.2f})")

    triple_lines = [
        f"- `{t.subject}` — *{t.predicate}* → `{t.object}`"
        for t in node.canonical_triples
    ]
    lines = [
        "---",
        f"synapse_node_id: {node.node_id}",
        f"trust_bucket: {node.trust_bucket.value}",
        f"support_count: {node.support_count}",
        "---",
        "",
        f"# {node.label}",
        "",
        "## Fakten",
        *(triple_lines or ["- (keine kanonischen Fakten)"]),
        "",
        "## Verknüpfte Konzepte",
        *(links or ["- (keine Kanten)"]),
        "",
    ]
    return "\n".join(lines)


def _has_active_episode(engine: SynapseEngine, episode_id: str, scope: ScopeContext) -> bool:
    with engine.storage.read_connection(consistent_snapshot=False) as rconn:
        row = rconn.execute(
            """
            SELECT 1
            FROM episodic_traces
            WHERE episode_id = ?
              AND tenant_id = ?
              AND project_id = ?
              AND status = 'ACTIVE'
              AND soft_deleted_at_iso IS NULL
            """,
            (episode_id, scope.tenant_id, scope.project_id),
        ).fetchone()
    return row is not None


def _discover_inbound_notes(resolved_root: Path, memory_dir: Path) -> list[Path]:
    inbox_dir = (memory_dir / "inbox").resolve()
    concepts_dir = (memory_dir / "concepts").resolve()
    briefing_path = (memory_dir / "00_Live_Briefing.md").resolve()
    overview_path = (memory_dir / "01_Knowledge_Overview.md").resolve()

    discovered: dict[Path, Path] = {}

    if inbox_dir.is_dir():
        for cand in sorted(inbox_dir.rglob("*.md")):
            if not cand.is_file():
                continue
            resolved_cand = cand.resolve()
            if not resolved_cand.is_relative_to(inbox_dir):
                continue
            if any(part.startswith(".") for part in cand.relative_to(inbox_dir).parts):
                continue
            discovered[resolved_cand] = cand

    for cand in sorted(resolved_root.rglob("*.md")):
        if not cand.is_file():
            continue
        rel_parts = cand.relative_to(resolved_root).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        resolved_cand = cand.resolve()
        if not resolved_cand.is_relative_to(resolved_root):
            continue
        if resolved_cand in discovered:
            continue
        if (
            resolved_cand in (briefing_path, overview_path)
            or resolved_cand.is_relative_to(concepts_dir)
            or resolved_cand.is_relative_to(inbox_dir)
        ):
            continue
        try:
            meta, _ = parse_obsidian_frontmatter(cand.read_text(encoding="utf-8"))
        except OSError:
            continue
        if meta.get("synapse_sync") is True:
            discovered[resolved_cand] = cand

    return [discovered[k] for k in sorted(discovered.keys(), key=lambda p: p.as_posix())]


def sync_obsidian_delta(
    engine: SynapseEngine,
    vault_root: Path | str,
    *,
    allowed_roots: Sequence[Path | str] | None = None,
    bidirectional: bool = False,
    direction: BridgeDirection = "both",
    agent_id: str = "system_admin",
    scope: ScopeContext | None = None,
    redact_pii: bool | None = None,
) -> dict[str, Any]:
    """2-Wege-Delta-Sync für Obsidian-Vaults (abwärtskompatibel mit sync_obsidian_vault)."""
    if direction not in {"pull", "push", "both"}:
        raise ValueError(f"Ungültige Sync-Richtung: {direction!r}")

    engine.ensure_ready()
    eff_scope = resolve_scope(scope, agent_id=agent_id)
    partition = engine.get_partition(eff_scope)

    if allowed_roots is not None:
        resolved_root = validate_vault_path(vault_root, allowed_roots)
    else:
        raw_root = str(vault_root)
        if not raw_root or not raw_root.strip() or "\x00" in raw_root:
            raise ValueError("VAULT_PATH_DENIED: Ungültiger oder leerer Vault-Pfad.")
        resolved_root = Path(raw_root).expanduser().resolve(strict=False)

    memory_dir = (resolved_root / OBSIDIAN_MEMORY_DIRNAME).resolve()
    if not memory_dir.is_relative_to(resolved_root):
        raise ValueError("VAULT_PATH_DENIED: Ungültiges Vault-Zielverzeichnis.")

    concepts_dir = (memory_dir / "concepts").resolve()
    if not concepts_dir.is_relative_to(memory_dir):
        raise ValueError("VAULT_PATH_DENIED: Ungültiges Konzept-Zielverzeichnis.")

    state_key = make_bridge_state_key(
        BRIDGE_NAME,
        resolved_root,
        tenant_id=eff_scope.tenant_id,
        project_id=eff_scope.project_id,
    )
    prev_state = load_bridge_state(engine, state_key)
    prev_outbound = dict(prev_state.get("outbound_hashes", {}))
    prev_inbound_hashes = dict(prev_state.get("inbound_hashes", {}))
    prev_inbound_eps = dict(prev_state.get("inbound_episodes", {}))

    next_outbound: dict[str, str] = {} if direction in ("push", "both") else dict(prev_outbound)
    next_inbound_hashes: dict[str, str] = (
        {} if (bidirectional and direction in ("pull", "both")) else dict(prev_inbound_hashes)
    )
    next_inbound_eps: dict[str, str] = (
        {} if (bidirectional and direction in ("pull", "both")) else dict(prev_inbound_eps)
    )

    imported_notes = 0
    imported_unchanged = 0
    blocked_secrets = 0
    conflicts_detected = 0

    if bidirectional and direction in ("pull", "both"):
        engine.require_writer_agent(agent_id, "SYNC_OBSIDIAN_VAULT")
        engine.governance.enforce_scope_write(eff_scope)

        for note_path in _discover_inbound_notes(resolved_root, memory_dir):
            rel_posix = note_path.relative_to(resolved_root).as_posix()
            raw = note_path.read_text(encoding="utf-8")
            note_sha = sha256_text(raw)
            if prev_inbound_hashes.get(rel_posix) == note_sha:
                imported_unchanged += 1
                next_inbound_hashes[rel_posix] = note_sha
                if rel_posix in prev_inbound_eps:
                    next_inbound_eps[rel_posix] = prev_inbound_eps[rel_posix]
                continue

            meta, body = parse_obsidian_frontmatter(raw)
            cleaned_body = body.strip()
            if not cleaned_body:
                next_inbound_hashes[rel_posix] = note_sha
                if rel_posix in prev_inbound_eps:
                    next_inbound_eps[rel_posix] = prev_inbound_eps[rel_posix]
                continue

            raw_tags = meta.get("tags")
            fm_tags: list[str] = []
            if isinstance(raw_tags, list):
                fm_tags = [str(t).strip() for t in raw_tags if str(t).strip()]
            elif isinstance(raw_tags, str) and raw_tags.strip():
                fm_tags = [raw_tags.strip()]

            fm_valid_from = str(meta["valid_from"]).strip() if meta.get("valid_from") else None
            fm_valid_to = str(meta["valid_to"]).strip() if meta.get("valid_to") else None

            prev_ep_id = prev_inbound_eps.get(rel_posix)
            if prev_ep_id and not _has_active_episode(engine, prev_ep_id, eff_scope):
                prev_ep_id = None

            path_digest = sha256_text(rel_posix)[:10]
            ep_id = f"ep_obs_in_{path_digest}_{note_sha[:8]}"
            note_tags = [
                "bridge:obsidian",
                f"obsidian_note:{_safe_filename(note_path.stem)}",
                *fm_tags,
            ]
            note_symbols = [
                "bridge:obsidian",
                f"obsidian:{rel_posix}",
                f"note:{note_path.stem}",
            ]

            try:
                try:
                    res = engine.encode_episode(
                        agent_id=agent_id,
                        text=cleaned_body,
                        symbols=note_symbols,
                        tags=note_tags,
                        episode_id=ep_id,
                        prev_episode_id=prev_ep_id,
                        auto_extract=True,
                        scope=eff_scope,
                        valid_from_iso=fm_valid_from,
                        valid_to_iso=fm_valid_to,
                        redact_pii=redact_pii,
                    )
                except DuplicateEpisodeError:
                    res = engine.encode_episode(
                        agent_id=agent_id,
                        text=cleaned_body,
                        symbols=note_symbols,
                        tags=note_tags,
                        episode_id=f"{ep_id}_{int(engine.now_ts())}",
                        prev_episode_id=prev_ep_id,
                        auto_extract=True,
                        scope=eff_scope,
                        valid_from_iso=fm_valid_from,
                        valid_to_iso=fm_valid_to,
                        redact_pii=redact_pii,
                    )
            except SecretDetectedError:
                blocked_secrets += 1
                continue

            conflicts_detected += len(res.conflict_ids)
            if res.accepted:
                imported_notes += 1
                next_inbound_hashes[rel_posix] = note_sha
                next_inbound_eps[rel_posix] = res.episode_id or ep_id

    notes_written = 0
    notes_unchanged = 0
    concepts_written = 0
    concepts_unchanged = 0
    stale_removed = 0

    if direction in ("push", "both"):
        concepts_dir.mkdir(parents=True, exist_ok=True)

        def _write_if_changed(target: Path, rel_key: str, content: str) -> bool:
            normalized = content.replace("\r\n", "\n")
            new_sha = sha256_text(normalized)
            next_outbound[rel_key] = new_sha
            if (
                prev_outbound.get(rel_key) == new_sha
                and target.is_file()
                and sha256_text(target.read_text(encoding="utf-8")) == new_sha
            ):
                return False
            _atomic_write_text(target, normalized)
            return True

        briefing_md = build_agent_briefing(engine, max_chars=4000).rstrip() + "\n"
        overview_md = export_knowledge_markdown(engine).rstrip() + "\n"

        if _write_if_changed(memory_dir / "00_Live_Briefing.md", "00_Live_Briefing.md", briefing_md):
            notes_written += 1
        else:
            notes_unchanged += 1

        if _write_if_changed(memory_dir / "01_Knowledge_Overview.md", "01_Knowledge_Overview.md", overview_md):
            notes_written += 1
        else:
            notes_unchanged += 1

        active_files: set[Path] = set()
        nodes = partition.semantic_memory.list_nodes()
        for node in nodes:
            id_suffix = _safe_filename(node.node_id[-6:], fallback="node")
            filename = f"{_safe_filename(node.label)}__{id_suffix}.md"
            concept_path = (concepts_dir / filename).resolve()
            if not concept_path.is_relative_to(concepts_dir):
                raise ValueError(f"Ungültiger Konzept-Dateipfad: {filename}")
            note_content = _render_partition_concept_note(partition, node)
            if _write_if_changed(concept_path, f"concepts/{filename}", note_content):
                notes_written += 1
                concepts_written += 1
            else:
                notes_unchanged += 1
                concepts_unchanged += 1
            active_files.add(concept_path)

        for existing in concepts_dir.glob("*.md"):
            if existing.resolve() not in active_files:
                existing.unlink(missing_ok=True)
                stale_removed += 1

    manifest_payload = {
        "outbound_hashes": next_outbound,
        "inbound_hashes": next_inbound_hashes,
    }
    manifest_sha = sha256_text(repr(sorted(manifest_payload["outbound_hashes"].items())))

    last_sync_summary = {
        "direction": direction,
        "bidirectional": bool(bidirectional),
        "notes_written": notes_written,
        "notes_unchanged": notes_unchanged,
        "concepts_written": concepts_written,
        "concepts_unchanged": concepts_unchanged,
        "stale_concepts_removed": stale_removed,
        "imported_notes": imported_notes,
        "imported_unchanged": imported_unchanged,
        "blocked_secrets": blocked_secrets,
        "conflicts_detected": conflicts_detected,
    }
    state_payload = {
        "bridge_name": BRIDGE_NAME,
        "target_path": str(resolved_root),
        "tenant_id": eff_scope.tenant_id,
        "project_id": eff_scope.project_id,
        "outbound_hashes": next_outbound,
        "inbound_hashes": next_inbound_hashes,
        "inbound_episodes": next_inbound_eps,
        "last_sync_summary": last_sync_summary,
    }
    cursor_ts = save_bridge_state(
        engine,
        state_key,
        state_payload,
        agent_id=agent_id,
        audit_target_id=str(resolved_root),
        audit_details={
            "bridge": BRIDGE_NAME,
            "tenant_id": eff_scope.tenant_id,
            "project_id": eff_scope.project_id,
            **last_sync_summary,
        },
    )

    return {
        "memory_dir": str(memory_dir),
        "notes_written": notes_written,
        "concepts_written": concepts_written,
        "stale_concepts_removed": stale_removed,
        "notes_unchanged": notes_unchanged,
        "concepts_unchanged": concepts_unchanged,
        "imported_notes": imported_notes,
        "imported_unchanged": imported_unchanged,
        "blocked_secrets": blocked_secrets,
        "conflicts_detected": conflicts_detected,
        "bidirectional": bool(bidirectional),
        "manifest_sha256": manifest_sha,
        "cursor_updated_at": cursor_ts,
    }


class ObsidianDeltaBridge:
    """2-Wege-Delta-Adapter für lokale Obsidian-Vaults (`00_Synapse_Memory/`)."""

    name: str = BRIDGE_NAME

    def __init__(self, engine: SynapseEngine, *, allowed_roots: Sequence[Path | str] | None = None) -> None:
        self.engine = engine
        self.allowed_roots = tuple(allowed_roots) if allowed_roots is not None else None

    def sync(
        self,
        vault_root: Path | str,
        *,
        agent_id: str = "system_admin",
        direction: BridgeDirection = "both",
        bidirectional: bool = True,
        scope: ScopeContext | None = None,
        redact_pii: bool | None = None,
    ) -> BridgeSyncResult:
        eff_scope = resolve_scope(scope, agent_id=agent_id)
        summary = sync_obsidian_delta(
            self.engine,
            vault_root,
            allowed_roots=self.allowed_roots,
            bidirectional=bidirectional,
            direction=direction,
            agent_id=agent_id,
            scope=eff_scope,
            redact_pii=redact_pii,
        )
        return BridgeSyncResult(
            bridge_name=BRIDGE_NAME,
            target_path=str(Path(vault_root).expanduser().resolve(strict=False)),
            direction=direction,
            tenant_id=eff_scope.tenant_id,
            project_id=eff_scope.project_id,
            imported_count=int(summary["imported_notes"]),
            exported_count=int(summary["notes_written"]),
            skipped_unchanged=int(summary["notes_unchanged"]) + int(summary["imported_unchanged"]),
            removed_count=int(summary["stale_concepts_removed"]),
            conflicts_detected=int(summary["conflicts_detected"]),
            blocked_secrets=int(summary["blocked_secrets"]),
            content_sha256=str(summary["manifest_sha256"]),
            cursor_updated_at=int(summary["cursor_updated_at"]),
            details=summary,
        )
