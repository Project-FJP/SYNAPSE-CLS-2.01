from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from synapse_cls.config import SynapseConfig
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.sleep_pipeline import SLEEP_OUTPUT_SCHEMA, SleepEpisodeInput
from synapse_cls.models import ConflictResolutionState, RecordType, SemanticTriple


def test_concurrent_encode_episode_detects_functional_conflict(tmp_path: Path) -> None:
    """Four parallel writers writing conflicting ports on the same subject must not miss conflicts."""
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        # Disable auto_supersede_functional so conflicting concurrent writes create explicit conflict links
        engine.set_memory_preset("synapse_cls", auto_supersede_functional=False)

        barrier = threading.Barrier(4)

        def _write(idx: int) -> Any:
            port = str(8100 + idx)
            barrier.wait(timeout=5.0)
            return engine.encode_episode(
                agent_id="hermes",
                episode_id=f"ep_conc_{idx}",
                text=f"EdgeRouter uses port:{port}",
                symbols=["service:edgerouter", f"port:{port}"],
                triples=[SemanticTriple(subject="EdgeRouter", predicate="uses_port", object=port)],
                tags=["conc_test"],
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_write, range(4)))

        assert all(r.accepted for r in results)
        conflicts = engine.list_conflicts(state=ConflictResolutionState.OPEN, limit=50)
        # First writer wins cleanly; the remaining 3 writers must detect conflict against existing target(s)
        assert len(conflicts) >= 3
    finally:
        engine.close()


def test_concurrent_recall_during_hydrate_has_no_torn_read(tmp_path: Path) -> None:
    """Repeated hydrate() calls must swap index entries atomically without dropping semantic hits."""
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        for i in range(10):
            engine.encode_episode(
                agent_id="hermes",
                episode_id=f"ep_hyd_{i}",
                text=f"Service-{i} depends on CacheCluster",
                symbols=[f"svc:service-{i}", "svc:cachecluster"],
                triples=[
                    SemanticTriple(
                        subject=f"Service-{i}",
                        predicate="depends_on",
                        object="CacheCluster",
                    )
                ],
            )
        engine.consolidate_and_replay(batch_size=20, cycles=1)
        assert len(engine.semantic_memory.list_nodes()) >= 2

        query_bits = engine.encoder.encode(
            text="CacheCluster", symbols=["svc:cachecluster"]
        ).active_bits
        stop_event = threading.Event()
        errors: list[BaseException] = []
        observed_zero_semantic = False

        def _reader() -> None:
            nonlocal observed_zero_semantic
            try:
                while not stop_event.is_set():
                    cands = engine.index.query(
                        query_bits,
                        top_k=10,
                        min_overlap=1,
                        record_type=RecordType.SEMANTIC,
                    )
                    if not cands:
                        observed_zero_semantic = True
                        break
                    time.sleep(0.0005)
            except BaseException as exc:
                errors.append(exc)

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        try:
            for _ in range(15):
                engine.hydrate()
                if observed_zero_semantic:
                    break
        finally:
            stop_event.set()
            t.join(timeout=5.0)

        assert not errors
        assert observed_zero_semantic is False
    finally:
        engine.close()


def test_consolidate_with_slow_llm_handles_concurrent_unlearn_safely(tmp_path: Path) -> None:
    """Concurrent unlearn during external sleep_llm call must not trigger FOREIGN KEY IntegrityError."""
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        engine.encode_episode(
            agent_id="hermes",
            episode_id="ep_slow_1",
            text="BillingAPI runs on port:8080",
            symbols=["service:billingapi", "port:8080"],
            triples=[SemanticTriple(subject="BillingAPI", predicate="uses_port", object="8080")],
            tags=["ephemeral_sleep"],
        )
        engine.encode_episode(
            agent_id="hermes",
            episode_id="ep_slow_2",
            text="LedgerAPI runs on port:8081",
            symbols=["service:ledgerapi", "port:8081"],
            triples=[SemanticTriple(subject="LedgerAPI", predicate="uses_port", object="8081")],
            tags=["keep_sleep"],
        )

        entered_llm = threading.Event()
        allow_llm_return = threading.Event()

        class _SlowSleepLLM:
            model_name = "mock-slow"
            prompt_version = "v1"

            def extract_batch(
                self,
                episodes: list[SleepEpisodeInput],
                schema: dict[str, Any] = SLEEP_OUTPUT_SCHEMA,
            ) -> dict[str, Any]:
                _ = schema
                entered_llm.set()
                allow_llm_return.wait(timeout=5.0)
                return {
                    "episodes": [
                        {
                            "episode_id": ep.episode_id,
                            "triples": [
                                {
                                    "subject": "BillingAPI" if "1" in ep.episode_id else "LedgerAPI",
                                    "predicate": "uses_port",
                                    "object": "8080" if "1" in ep.episode_id else "8081",
                                    "functional": True,
                                    "negated": False,
                                }
                            ],
                        }
                        for ep in episodes
                    ],
                    "hypotheses": [],
                }

        sleep_errors: list[BaseException] = []

        def _run_sleep() -> None:
            try:
                engine.consolidate_and_replay(
                    batch_size=10,
                    cycles=1,
                    sleep_llm=_SlowSleepLLM(),  # type: ignore[arg-type]
                )
            except BaseException as exc:
                sleep_errors.append(exc)

        t = threading.Thread(target=_run_sleep, daemon=True)
        t.start()
        assert entered_llm.wait(timeout=5.0)
        try:
            engine.unlearn_tag(agent_id="system_admin", tag="ephemeral_sleep", checkpoint_wal=False)
        finally:
            allow_llm_return.set()
            t.join(timeout=5.0)

        assert not sleep_errors
        with engine.storage.read_connection() as rconn:
            cnt = rconn.execute(
                "SELECT COUNT(*) FROM episodic_traces WHERE episode_id = 'ep_slow_1'"
            ).fetchone()[0]
            assert cnt == 0
    finally:
        engine.close()


def test_reconsolidate_exception_does_not_leave_episode_labilized(tmp_path: Path) -> None:
    """If encoding or persistence fails during reconsolidate, is_labilized must remain 0."""
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        engine.encode_episode(
            agent_id="hermes",
            episode_id="ep_lab_1",
            text="Gateway runs on port:8443",
            symbols=["service:gateway", "port:8443"],
            triples=[SemanticTriple(subject="Gateway", predicate="uses_port", object="8443")],
        )

        orig_encode = engine.encoder.encode

        def _failing_encode(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("synthetic encoder failure")

        engine.encoder.encode = _failing_encode  # type: ignore[method-assign]
        try:
            try:
                engine.reconsolidate(
                    agent_id="hermes",
                    target_episode_id="ep_lab_1",
                    new_triples=[SemanticTriple(subject="Gateway", predicate="uses_port", object="9443")],
                )
            except RuntimeError:
                pass
        finally:
            engine.encoder.encode = orig_encode  # type: ignore[method-assign]

        with engine.storage.read_connection() as rconn:
            row = rconn.execute(
                "SELECT is_labilized FROM episodic_traces WHERE episode_id = 'ep_lab_1'"
            ).fetchone()
            assert row is not None and int(row[0]) == 0
    finally:
        engine.close()


def test_concurrent_config_swaps_and_rate_limiting_are_thread_safe(tmp_path: Path) -> None:
    """Concurrent preset/quantum swaps and encode_episode calls must not race or raise."""
    engine = SynapseEngine(tmp_path / "synapse.db", config=SynapseConfig())
    engine.initialize(hydrate=True)
    try:
        errors: list[BaseException] = []

        def _swapper() -> None:
            try:
                for i in range(10):
                    engine.set_memory_preset("synapse_cls" if i % 2 == 0 else "graphiti_bitemporal")
                    engine.set_quantum_config({"use_qubo_replay": bool(i % 2)})
                    time.sleep(0.002)
            except BaseException as exc:
                errors.append(exc)

        def _writer(tid: int) -> None:
            try:
                for i in range(5):
                    engine.encode_episode(
                        agent_id="hermes",
                        episode_id=f"ep_rw_{tid}_{i}",
                        text=f"Worker {tid} event {i} on port:{7000 + tid * 10 + i}",
                        symbols=[f"worker:{tid}", f"port:{7000 + tid * 10 + i}"],
                    )
            except BaseException as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=_swapper, daemon=True),
            *(threading.Thread(target=_writer, args=(k,), daemon=True) for k in range(3)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)

        assert not errors
    finally:
        engine.close()
