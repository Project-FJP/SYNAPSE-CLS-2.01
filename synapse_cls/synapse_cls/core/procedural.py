from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from synapse_cls.config import SynapseConfig
from synapse_cls.core.sdr import pack_bits, unpack_bits
from synapse_cls.core.storage import WriteTransactionContext
from synapse_cls.models import (
    ActionOutcomeResult,
    ActionPolicySuggestion,
    ProceduralPolicySummary,
    SemanticTriple,
    canonical_json,
)


def _classify_recommendation(
    q_value: float, success_rate: float
) -> Literal["PREFERRED", "NEUTRAL", "AVOID"]:
    if q_value >= 0.25 and success_rate >= 0.50:
        return "PREFERRED"
    if q_value <= -0.20 or success_rate < 0.40:
        return "AVOID"
    return "NEUTRAL"


@dataclass(slots=True)
class ProceduralPolicyRecord:
    policy_id: str
    trigger_bits: tuple[int, ...]
    trigger_sdr_blob: bytes
    action_plan: list[dict[str, Any]]
    q_value: float
    success_rate: float
    execution_count: int
    stiffness: float
    source_episode_ids: tuple[str, ...]
    updated_at: int

    def to_summary(self) -> ProceduralPolicySummary:
        return ProceduralPolicySummary(
            policy_id=self.policy_id,
            action_plan=self.action_plan,
            q_value=self.q_value,
            success_rate=self.success_rate,
            execution_count=self.execution_count,
            stiffness=self.stiffness,
            source_episode_ids=self.source_episode_ids,
            updated_at=self.updated_at,
        )


class BasalGangliaProceduralMemory:
    """Basalganglien-Routinen (Condition-SDR -> Action-Policy) mit TD-Update, Stiffness & Policy-Merging."""

    def __init__(
        self,
        config: SynapseConfig | None = None,
        tenant_id: str = "default",
        project_id: str = "default",
    ) -> None:
        self.config = config or SynapseConfig()
        self.tenant_id = tenant_id
        self.project_id = project_id
        self._lock = threading.RLock()
        self._policies: dict[str, ProceduralPolicyRecord] = {}

    def __len__(self) -> int:
        with self._lock:
            return len(self._policies)

    def hydrate_from_db(self, conn: sqlite3.Connection) -> int:
        rows = conn.execute(
            """
            SELECT policy_id, trigger_sdr_blob, action_plan_json, q_value,
                   success_rate, execution_count, stiffness, source_episode_ids, updated_at
            FROM procedural_policies
            WHERE tenant_id = ? AND project_id = ?
            """,
            (self.tenant_id, self.project_id),
        ).fetchall()

        loaded: dict[str, ProceduralPolicyRecord] = {}
        for row in rows:
            blob = bytes(row["trigger_sdr_blob"])
            bits = tuple(int(b) for b in unpack_bits(blob, self.config.total_bits))
            loaded[str(row["policy_id"])] = ProceduralPolicyRecord(
                policy_id=str(row["policy_id"]),
                trigger_bits=bits,
                trigger_sdr_blob=blob,
                action_plan=list(json.loads(row["action_plan_json"])),
                q_value=float(row["q_value"]),
                success_rate=float(row["success_rate"]),
                execution_count=int(row["execution_count"]),
                stiffness=float(row["stiffness"]),
                source_episode_ids=tuple(str(ep) for ep in json.loads(row["source_episode_ids"])),
                updated_at=int(row["updated_at"]),
            )

        with self._lock:
            self._policies = loaded
        return len(loaded)

    def list_policies(self) -> list[ProceduralPolicyRecord]:
        with self._lock:
            return sorted(self._policies.values(), key=lambda p: (-p.q_value, p.policy_id))

    def get_policy(self, policy_id: str) -> ProceduralPolicyRecord | None:
        with self._lock:
            return self._policies.get(policy_id)

    def remove_policy(self, policy_id: str) -> bool:
        with self._lock:
            return self._policies.pop(policy_id, None) is not None

    def upsert_policy(self, policy: ProceduralPolicyRecord) -> None:
        with self._lock:
            self._policies[policy.policy_id] = policy

    @staticmethod
    def _action_signature(action_plan: Sequence[dict[str, Any]]) -> tuple[tuple[Any, ...], ...]:
        sig: list[tuple[Any, ...]] = []
        for step in action_plan:
            triples_sig = tuple(
                (
                    str(t.get("subject", "")).strip().lower(),
                    str(t.get("predicate", "")).strip().lower(),
                    str(t.get("object", "")).strip().lower(),
                )
                for t in step.get("triples", ())
            )
            action_name = str(step.get("action", "")).strip().lower()
            sig.append((action_name, triples_sig))
        return tuple(sig)

    @staticmethod
    def _trigger_overlap_ratio(bits_a: Sequence[int], bits_b: Sequence[int]) -> float:
        if not bits_a or not bits_b:
            return 0.0
        set_a = set(bits_a)
        set_b = set(bits_b)
        denom = max(len(set_a), len(set_b))
        return len(set_a & set_b) / float(denom)

    def match_policies(
        self,
        query_bits: Sequence[int],
        min_overlap: int = 4,
        top_k: int = 5,
    ) -> list[tuple[ProceduralPolicyRecord, float]]:
        if not query_bits:
            return []
        q_set = set(query_bits)
        matches: list[tuple[ProceduralPolicyRecord, float]] = []
        with self._lock:
            for pol in self._policies.values():
                ov = len(q_set & set(pol.trigger_bits))
                if ov >= min_overlap:
                    score = ov * (1.0 + max(0.0, pol.q_value))
                    matches.append((pol, score))
        matches.sort(key=lambda item: (-item[1], item[0].policy_id))
        return matches[:top_k]

    def record_outcome(
        self,
        tx: WriteTransactionContext,
        trigger_bits: Sequence[int],
        action_name: str,
        succeeded: bool,
        *,
        tool_name: str | None = None,
        parameters: dict[str, Any] | None = None,
        outcome_summary: str | None = None,
        reward: float | None = None,
        source_episode_id: str | None = None,
        now_ts: int,
    ) -> ActionOutcomeResult:
        clean_action = action_name.strip()
        if not clean_action:
            raise ValueError("action_name darf nicht leer sein.")
        unique_bits = tuple(sorted(set(int(b) for b in trigger_bits)))
        if not unique_bits:
            raise ValueError("trigger_bits darf nicht leer sein.")

        clean_tool = tool_name.strip() if tool_name and tool_name.strip() else None
        action_norm = clean_action.lower()
        tool_norm = (clean_tool or "").lower()
        eff_reward = (
            max(-1.0, min(1.0, float(reward)))
            if reward is not None
            else (1.0 if succeeded else -1.0)
        )
        alpha = float(self.config.td_learning_rate)

        with self._lock:
            staged = dict(self._policies)

        best_match: ProceduralPolicyRecord | None = None
        best_ov = 0.0
        for existing in staged.values():
            if not existing.action_plan:
                continue
            step0 = existing.action_plan[0]
            ex_action = str(step0.get("action", "")).strip().lower()
            ex_tool = str(step0.get("tool") or "").strip().lower()
            if ex_action != action_norm or ex_tool != tool_norm:
                continue
            core_a = [b for b in unique_bits if b < self.config.context_start] or list(unique_bits)
            core_b = [b for b in existing.trigger_bits if b < self.config.context_start] or list(
                existing.trigger_bits
            )
            ov = max(
                self._trigger_overlap_ratio(core_a, core_b),
                self._trigger_overlap_ratio(unique_bits, existing.trigger_bits),
            )
            if ov >= 0.45 and ov > best_ov:
                best_ov = ov
                best_match = existing

        new_episodes = (source_episode_id,) if source_episode_id else ()

        if best_match is not None:
            eff_alpha = alpha * (1.0 - 0.5 * best_match.stiffness)
            new_q = max(
                -1.0,
                min(1.0, best_match.q_value + eff_alpha * (eff_reward - best_match.q_value)),
            )
            new_exec = best_match.execution_count + 1
            step0 = dict(best_match.action_plan[0])
            prev_succ = int(
                step0.get(
                    "success_count",
                    round(best_match.success_rate * best_match.execution_count),
                )
            )
            prev_fail = int(
                step0.get("failure_count", max(0, best_match.execution_count - prev_succ))
            )
            new_succ = prev_succ + (1 if succeeded else 0)
            new_fail = prev_fail + (0 if succeeded else 1)
            new_sr = max(0.0, min(1.0, new_succ / float(new_exec)))
            new_stiff = min(0.95, best_match.stiffness + 0.10 * (1.0 - best_match.stiffness))

            merged_params = dict(step0.get("parameters") or {})
            if parameters:
                merged_params.update(parameters)
            step0.update(
                {
                    "action": clean_action,
                    "tool": clean_tool,
                    "parameters": merged_params,
                    "success_count": new_succ,
                    "failure_count": new_fail,
                    "last_outcome": "success" if succeeded else "failure",
                    "outcome_summary": (
                        outcome_summary
                        if outcome_summary is not None
                        else step0.get("outcome_summary")
                    ),
                }
            )
            updated_plan = [step0, *best_match.action_plan[1:]]
            merged_sources = tuple(
                sorted(set(best_match.source_episode_ids) | set(new_episodes))
            )
            rec = ProceduralPolicyRecord(
                policy_id=best_match.policy_id,
                trigger_bits=best_match.trigger_bits,
                trigger_sdr_blob=best_match.trigger_sdr_blob,
                action_plan=updated_plan,
                q_value=round(new_q, 6),
                success_rate=round(new_sr, 6),
                execution_count=new_exec,
                stiffness=round(new_stiff, 6),
                source_episode_ids=merged_sources,
                updated_at=now_ts,
            )
            self._persist_policy(tx, rec, new_episodes=new_episodes)
            return ActionOutcomeResult(
                policy_id=rec.policy_id,
                merged=True,
                action_name=clean_action,
                tool_name=clean_tool,
                q_value=rec.q_value,
                success_rate=rec.success_rate,
                execution_count=rec.execution_count,
                stiffness=rec.stiffness,
                recommendation=_classify_recommendation(rec.q_value, rec.success_rate),
                updated_at=now_ts,
            )

        pol_id = f"pol_{uuid.uuid4().hex[:16]}"
        init_q = round(max(-1.0, min(1.0, 0.80 * eff_reward)), 6)
        init_sr = 1.0 if succeeded else 0.0
        init_stiff = 0.10
        plan_step: dict[str, Any] = {
            "action": clean_action,
            "tool": clean_tool,
            "parameters": dict(parameters) if parameters else {},
            "success_count": 1 if succeeded else 0,
            "failure_count": 0 if succeeded else 1,
            "last_outcome": "success" if succeeded else "failure",
            "outcome_summary": outcome_summary,
            "triples": [],
        }
        rec = ProceduralPolicyRecord(
            policy_id=pol_id,
            trigger_bits=unique_bits,
            trigger_sdr_blob=pack_bits(unique_bits, self.config.total_bits),
            action_plan=[plan_step],
            q_value=init_q,
            success_rate=init_sr,
            execution_count=1,
            stiffness=init_stiff,
            source_episode_ids=tuple(sorted(set(new_episodes))),
            updated_at=now_ts,
        )
        self._persist_policy(tx, rec, new_episodes=new_episodes)
        return ActionOutcomeResult(
            policy_id=rec.policy_id,
            merged=False,
            action_name=clean_action,
            tool_name=clean_tool,
            q_value=rec.q_value,
            success_rate=rec.success_rate,
            execution_count=rec.execution_count,
            stiffness=rec.stiffness,
            recommendation=_classify_recommendation(rec.q_value, rec.success_rate),
            updated_at=now_ts,
        )

    def suggest_actions(
        self,
        query_bits: Sequence[int],
        *,
        min_overlap: int = 3,
        top_k: int = 5,
    ) -> tuple[
        list[ActionPolicySuggestion],
        list[ActionPolicySuggestion],
        list[ActionPolicySuggestion],
    ]:
        if not query_bits:
            return [], [], []
        q_set = set(int(b) for b in query_bits)
        eff_min = min(min_overlap, max(1, len(q_set) // 3))
        eff_k = max(1, int(top_k))

        with self._lock:
            policies = list(self._policies.values())

        recommended: list[ActionPolicySuggestion] = []
        avoid_warnings: list[ActionPolicySuggestion] = []
        neutral: list[ActionPolicySuggestion] = []

        for pol in policies:
            ov = len(q_set.intersection(pol.trigger_bits))
            if ov < eff_min:
                continue
            step0 = pol.action_plan[0] if pol.action_plan else {}
            action_name = str(step0.get("action") or "execute_step")
            raw_tool = step0.get("tool")
            tool_name = str(raw_tool) if raw_tool else None
            raw_params = step0.get("parameters")
            params = dict(raw_params) if isinstance(raw_params, dict) else {}
            raw_summary = step0.get("outcome_summary")
            outcome_summary = str(raw_summary) if raw_summary is not None else None
            rec_label = _classify_recommendation(pol.q_value, pol.success_rate)
            score = round(ov * (1.0 + max(0.0, pol.q_value)), 4)

            suggestion = ActionPolicySuggestion(
                policy_id=pol.policy_id,
                action_name=action_name,
                tool_name=tool_name,
                parameters=params,
                outcome_summary=outcome_summary,
                q_value=pol.q_value,
                success_rate=pol.success_rate,
                execution_count=pol.execution_count,
                overlap_bits=ov,
                score=score,
                recommendation=rec_label,
                source_episode_ids=pol.source_episode_ids,
            )
            if rec_label == "PREFERRED":
                recommended.append(suggestion)
            elif rec_label == "AVOID":
                avoid_warnings.append(suggestion)
            else:
                neutral.append(suggestion)

        recommended.sort(key=lambda s: (-s.score, -s.q_value, s.policy_id))
        avoid_warnings.sort(key=lambda s: (s.q_value, -s.overlap_bits, s.policy_id))
        neutral.sort(key=lambda s: (-s.overlap_bits, -s.q_value, s.policy_id))
        return recommended[:eff_k], avoid_warnings[:eff_k], neutral[:eff_k]

    def distill_sequences(
        self,
        tx: WriteTransactionContext,
        chains: Sequence[list[dict[str, Any]]],
        now_ts: int,
    ) -> tuple[int, int]:
        if not chains:
            return 0, 0

        created = 0
        merged = 0
        alpha = float(self.config.td_learning_rate)
        merge_thresh = float(self.config.routine_merge_overlap_threshold)

        with self._lock:
            staged_policies = dict(self._policies)

        for chain in chains:
            if len(chain) < 2:
                continue

            chain_ep_ids = [str(item["episode_id"]) for item in chain]
            last_ctx = chain[-1].get("context_extra", {})
            raw_reward = last_ctx.get("reward", 1.0)
            reward = max(0.0, min(1.0, float(raw_reward)))
            if reward < 0.5:
                continue

            trigger_bits = tuple(int(b) for b in chain[0]["active_bits"])
            if not trigger_bits:
                continue
            trigger_blob = pack_bits(trigger_bits, self.config.total_bits)

            action_plan: list[dict[str, Any]] = []
            for step in chain[1:]:
                step_triples = [
                    {
                        "subject": t.subject if isinstance(t, SemanticTriple) else t["subject"],
                        "predicate": t.predicate if isinstance(t, SemanticTriple) else t["predicate"],
                        "object": t.object if isinstance(t, SemanticTriple) else t["object"],
                    }
                    for t in step.get("triples", ())
                ]
                action_name = str(step.get("context_extra", {}).get("action", "execute_step"))
                action_plan.append({"action": action_name, "triples": step_triples})

            cand_sig = self._action_signature(action_plan)

            best_merge: ProceduralPolicyRecord | None = None
            best_ov = 0.0
            already_distilled = False

            for existing in staged_policies.values():
                if set(chain_ep_ids).issubset(set(existing.source_episode_ids)):
                    already_distilled = True
                    break
                if self._action_signature(existing.action_plan) != cand_sig:
                    continue
                core_a = [b for b in trigger_bits if b < self.config.context_start] or list(trigger_bits)
                core_b = [b for b in existing.trigger_bits if b < self.config.context_start] or list(
                    existing.trigger_bits
                )
                ov_core = self._trigger_overlap_ratio(core_a, core_b)
                ov_full = self._trigger_overlap_ratio(trigger_bits, existing.trigger_bits)
                ov = max(ov_core, ov_full)
                if ov >= merge_thresh and ov > best_ov:
                    best_ov = ov
                    best_merge = existing

            if already_distilled:
                continue

            if best_merge is not None:
                new_q = best_merge.q_value + alpha * (reward - best_merge.q_value) * (
                    1.0 - best_merge.stiffness
                )
                new_exec = best_merge.execution_count + 1
                success_val = 1.0 if reward >= 0.5 else 0.0
                new_sr = (
                    (best_merge.success_rate * best_merge.execution_count) + success_val
                ) / float(new_exec)
                new_stiff = min(0.95, best_merge.stiffness + 0.1 * (1.0 - best_merge.stiffness))
                merged_sources = tuple(sorted(set(best_merge.source_episode_ids) | set(chain_ep_ids)))

                updated_rec = ProceduralPolicyRecord(
                    policy_id=best_merge.policy_id,
                    trigger_bits=best_merge.trigger_bits,
                    trigger_sdr_blob=best_merge.trigger_sdr_blob,
                    action_plan=best_merge.action_plan,
                    q_value=round(new_q, 6),
                    success_rate=round(new_sr, 6),
                    execution_count=new_exec,
                    stiffness=round(new_stiff, 6),
                    source_episode_ids=merged_sources,
                    updated_at=now_ts,
                )
                self._persist_policy(tx, updated_rec, new_episodes=chain_ep_ids)
                staged_policies[updated_rec.policy_id] = updated_rec
                merged += 1
            else:
                pol_id = f"pol_{uuid.uuid4().hex[:16]}"
                init_stiff = 0.10
                init_q = alpha * reward * (1.0 - init_stiff)
                new_rec = ProceduralPolicyRecord(
                    policy_id=pol_id,
                    trigger_bits=trigger_bits,
                    trigger_sdr_blob=trigger_blob,
                    action_plan=action_plan,
                    q_value=round(init_q, 6),
                    success_rate=1.0 if reward >= 0.5 else 0.0,
                    execution_count=1,
                    stiffness=init_stiff,
                    source_episode_ids=tuple(sorted(set(chain_ep_ids))),
                    updated_at=now_ts,
                )
                self._persist_policy(tx, new_rec, new_episodes=chain_ep_ids)
                staged_policies[new_rec.policy_id] = new_rec
                created += 1

        return created, merged

    def _persist_policy(
        self,
        tx: WriteTransactionContext,
        rec: ProceduralPolicyRecord,
        new_episodes: Sequence[str],
    ) -> None:
        tx.conn.execute(
            """
            INSERT INTO procedural_policies (
                policy_id, tenant_id, project_id, trigger_sdr_blob, action_plan_json, q_value,
                success_rate, execution_count, stiffness, source_episode_ids, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(policy_id) DO UPDATE SET
                trigger_sdr_blob = excluded.trigger_sdr_blob,
                action_plan_json = excluded.action_plan_json,
                q_value = excluded.q_value,
                success_rate = excluded.success_rate,
                execution_count = excluded.execution_count,
                stiffness = excluded.stiffness,
                source_episode_ids = excluded.source_episode_ids,
                updated_at = excluded.updated_at
            """,
            (
                rec.policy_id,
                self.tenant_id,
                self.project_id,
                rec.trigger_sdr_blob,
                canonical_json(rec.action_plan),
                rec.q_value,
                rec.success_rate,
                rec.execution_count,
                rec.stiffness,
                canonical_json(list(rec.source_episode_ids)),
                rec.updated_at,
            ),
        )
        tx.conn.executemany(
            "INSERT OR IGNORE INTO procedural_policy_provenance (policy_id, episode_id) VALUES (?, ?)",
            [(rec.policy_id, ep_id) for ep_id in set(new_episodes)],
        )
        tx.after_commit(lambda r=rec: self.upsert_policy(r))
