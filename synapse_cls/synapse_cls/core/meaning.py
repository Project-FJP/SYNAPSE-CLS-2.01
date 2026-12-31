"""Suche nach Bedeutung: findet Notizen, die eine Frage mit anderen Worten beantworten.

Ein lokales Sprachmodell (EmbeddingGemma 2, Apache 2.0) übersetzt jede Notiz in einen Vektor. Gespeichert und
verglichen wird der volle Vektor, denn die Verdichtung auf SDR-Bits verliert den größten Teil des Gewinns.
Das Modell ist optional: Ohne installierte Dateien arbeitet SYNAPSE unverändert mit der Stichwortsuche.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

import numpy as np

from synapse_cls.config import SynapseConfig

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine
    from synapse_cls.core.scope import ScopeContext

logger = logging.getLogger(__name__)


class ModelFile(NamedTuple):
    path: str
    size: int
    sha256: str


MODEL_NAME = "embeddinggemma-2-q4"
_REVISION = "daa72c51243991dfcaf9f9137d2c573d8f7790c0"
MODEL_URL = f"https://huggingface.co/onnx-community/embeddinggemma-2-ONNX/resolve/{_REVISION}"
MODEL_FILES: tuple[ModelFile, ...] = (
    ModelFile(
        "onnx/model_q4.onnx",
        490_742,
        "f9eeba97acddf139b8ee2ddf04bc30dceafa88de93fadf74d7644e0d61a477a9",
    ),
    ModelFile(
        "onnx/model_q4.onnx_data",
        174_028_800,
        "c3975f2d1ab7a1878ae31a7d7a9b7804a827aff3800b60dfceafce21cac3df49",
    ),
    ModelFile(
        "tokenizer.json",
        32_170_510,
        "4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4",
    ),
)

# RATIONALE: Auf einem getrennten Kalibriersatz lagen themenfremde Fragen bei höchstens 0,63, umschriebene
# Fragen zum Thema bei mindestens 0,69. Ob eine Notiz die Frage auch beantwortet, trennt der Wert nicht:
# Unbeantwortbare Fragen zum selben Thema erreichten bis 0,86. Deshalb hebt Ähnlichkeit nie das Urteil an.
SIMILARITY_FLOOR = 0.66

_MAX_TOKENS = 512
_ABANDONED_AFTER_S = 86_400
_CATCH_UP_LIMIT = 64


class ModelInstallError(RuntimeError):
    """Das Sprachmodell konnte nicht vollständig und unverändert geladen werden."""


class MeaningModel(Protocol):
    name: str

    def embed_note(self, text: str) -> np.ndarray: ...

    def embed_query(self, text: str) -> np.ndarray: ...


def model_dir(data_dir: Path) -> Path:
    return data_dir / "models" / MODEL_NAME


def is_installed(target: Path) -> bool:
    return all(
        (target / f.path).is_file() and (target / f.path).stat().st_size == f.size for f in MODEL_FILES
    )


def runtime_available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
    except ImportError:
        return False
    return True


def is_switched_off() -> bool:
    return os.environ.get("SYNAPSE_MEANING_SEARCH", "").strip().lower() in {"off", "0", "false", "no"}


def _off_marker(target: Path) -> Path:
    return target.with_name("meaning-search.off")


def is_enabled(target: Path) -> bool:
    return not _off_marker(target).exists()


def set_enabled(target: Path, enabled: bool) -> None:
    """Gilt für alle SYNAPSE-Prozesse mit demselben Datenordner, ohne Neustart."""
    marker = _off_marker(target)
    if enabled:
        marker.unlink(missing_ok=True)
    else:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()


def runtime_config(data_dir: Path) -> SynapseConfig:
    """Standardkonfiguration; die Bedeutungssuche läuft, sobald und solange das Modell bereitliegt."""
    if is_switched_off():
        return SynapseConfig()
    return SynapseConfig(meaning_model_dir=str(model_dir(data_dir)))


def _complete(path: Path, size: int) -> bool:
    return path.is_file() and path.stat().st_size == size


def _remove_abandoned_parts(folder: Path) -> None:
    for part in folder.glob("*.part"):
        with contextlib.suppress(OSError):  # Ein anderer Prozess kann die Datei gerade benutzen
            if time.time() - part.stat().st_mtime > _ABANDONED_AFTER_S:
                part.unlink()


def install_model(
    target: Path,
    progress: Callable[[str], None] = lambda _msg: None,
    on_bytes: Callable[[int], None] = lambda _count: None,
) -> None:
    """Lädt fehlende Modelldateien in fester Version und übernimmt sie erst nach geprüfter SHA-256-Summe."""
    for file in MODEL_FILES:
        dest = target / file.path
        if _complete(dest, file.size):
            on_bytes(file.size)
            continue
        progress(f"Lade {file.path} ({file.size / 1e6:.0f} MB) ...")
        dest.parent.mkdir(parents=True, exist_ok=True)
        _remove_abandoned_parts(dest.parent)
        # Eigener Name je Download, damit zwei Prozesse nicht in dieselbe Datei schreiben.
        partial = dest.with_name(f"{dest.name}.{uuid.uuid4().hex}.part")
        digest = hashlib.sha256()
        try:
            with (
                urllib.request.urlopen(f"{MODEL_URL}/{file.path}", timeout=60) as src,
                partial.open("wb") as out,
            ):
                while chunk := src.read(1 << 20):
                    digest.update(chunk)
                    out.write(chunk)
                    on_bytes(len(chunk))
            if digest.hexdigest() != file.sha256:
                raise ModelInstallError(f"Prüfsumme von {file.path} stimmt nicht; Datei verworfen.")
            try:
                os.replace(partial, dest)
            except PermissionError:
                # Windows: Ein anderer Prozess war schneller und benutzt die fertige Datei bereits.
                if not _complete(dest, file.size):
                    raise
        except OSError as exc:
            raise ModelInstallError(f"{file.path} konnte nicht geladen werden: {exc}") from exc
        finally:
            partial.unlink(missing_ok=True)


def remove_model(target: Path) -> None:
    for file in MODEL_FILES:
        (target / file.path).unlink(missing_ok=True)


class OnnxMeaningModel:
    """EmbeddingGemma 2 über onnxruntime; lädt erst bei der ersten Nutzung (rund 500 MB Arbeitsspeicher)."""

    name = MODEL_NAME

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._lock = threading.Lock()
        self._session: Any | None = None
        self._tokenizer: Any | None = None

    def _load(self) -> tuple[Any, Any]:
        with self._lock:
            if self._session is None:
                import onnxruntime
                from tokenizers import Tokenizer

                tokenizer = Tokenizer.from_file(str(self._dir / "tokenizer.json"))
                tokenizer.no_padding()
                tokenizer.enable_truncation(_MAX_TOKENS)
                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = min(4, os.cpu_count() or 1)
                self._tokenizer = tokenizer
                self._session = onnxruntime.InferenceSession(
                    str(self._dir / "onnx" / "model_q4.onnx"), options, providers=["CPUExecutionProvider"]
                )
            return self._session, self._tokenizer

    def _embed(self, text: str) -> np.ndarray:
        session, tokenizer = self._load()
        ids = np.array([tokenizer.encode(text).ids], dtype=np.int64)
        feed: dict[str, np.ndarray] = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
        for arg in session.get_inputs():
            if arg.name.endswith("_features"):  # Bild, Video und Ton bleiben leer
                feed[arg.name] = np.zeros((0, arg.shape[1]), dtype=np.float32)
        vec = np.asarray(session.run(["sentence_embedding"], feed)[0][0], dtype=np.float32)
        return vec / float(np.linalg.norm(vec))

    def embed_note(self, text: str) -> np.ndarray:
        return self._embed(f"title: none | text: {text}")

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed(f"task: search result | query: {text}")


def _note_text(row: sqlite3.Row) -> str:
    text = str(row["raw_summary_ref"] or "").strip()
    if text:
        return text
    facts = json.loads(row["canonical_triples"] or "[]")
    return ". ".join(
        " ".join(str(t.get(k, "")).replace("_", " ") for k in ("subject", "predicate", "object")) for t in facts
    )


class MeaningIndex:
    """Hält zu jeder aktiven Notiz einen Vektor und vergleicht Fragen direkt damit.

    Trigger in der Datenbank löschen den Vektor, sobald sich eine Notiz ändert oder verschwindet. Fehlende
    Vektoren werden beim Merken und vor jeder Suche nachgetragen. Mit `directory` prüft der Index vor jeder
    Nutzung, ob das Modell bereitliegt und eingeschaltet ist; so folgen auch andere laufende Prozesse.
    """

    def __init__(
        self, engine: SynapseEngine, model: MeaningModel | None = None, *, directory: Path | None = None
    ) -> None:
        self._engine = engine
        self.directory = directory
        self.failure: str | None = None
        self.model = model
        self.refresh()

    def refresh(self) -> None:
        if self.directory is None:
            return
        if not is_installed(self.directory) or not is_enabled(self.directory):
            self.model = None
            self.failure = None
        elif self.model is None and self.failure is None:
            if runtime_available():
                self.model = OnnxMeaningModel(self.directory)
            else:
                self._switch_off("onnxruntime oder tokenizers fehlt (Extra 'meaning').")

    @property
    def active(self) -> bool:
        self.refresh()
        return self.model is not None

    def note_counts(self) -> tuple[int, int]:
        """(erfasste, alle) aktiven Notizen."""
        with self._engine.storage.read_connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(v.episode_id), COUNT(*)
                FROM episodic_traces e
                LEFT JOIN episode_vectors v ON v.episode_id = e.episode_id AND v.model = ?
                WHERE e.status = 'ACTIVE'
                """,
                (MODEL_NAME if self.model is None else self.model.name,),
            ).fetchone()
        return int(row[0]), int(row[1])

    def index_pending(self, limit: int | None = None) -> int:
        """Berechnet fehlende Vektoren und liefert, wie viele gespeichert wurden."""
        self.refresh()
        model = self.model
        if model is None:
            return 0
        with self._engine.storage.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT e.episode_id, e.raw_summary_ref, e.canonical_triples
                FROM episodic_traces e
                LEFT JOIN episode_vectors v ON v.episode_id = e.episode_id AND v.model = ?
                WHERE e.status = 'ACTIVE' AND v.episode_id IS NULL
                ORDER BY e.created_at DESC, e.episode_id
                LIMIT ?
                """,
                (model.name, -1 if limit is None else limit),
            ).fetchall()
        stored = 0
        for start in range(0, len(rows), _CATCH_UP_LIMIT):
            batch = rows[start : start + _CATCH_UP_LIMIT]
            try:
                vectors = [model.embed_note(_note_text(row)).astype(np.float32).tobytes() for row in batch]
            except Exception as exc:
                self._switch_off(exc)
                return stored
            with self._engine.storage.write_transaction() as tx:
                for row, vec in zip(batch, vectors, strict=True):
                    # Nur speichern, wenn die Notiz inzwischen weder gelöscht noch geändert wurde.
                    stored += tx.conn.execute(
                        """
                        INSERT OR REPLACE INTO episode_vectors(episode_id, model, vec)
                        SELECT episode_id, ?, ? FROM episodic_traces
                        WHERE episode_id = ? AND status = 'ACTIVE'
                          AND raw_summary_ref IS ? AND canonical_triples IS ?
                        """,
                        (model.name, vec, row["episode_id"], row["raw_summary_ref"], row["canonical_triples"]),
                    ).rowcount
        return stored

    def catch_up(self, limit: int = _CATCH_UP_LIMIT) -> None:
        """Trägt wenige fehlende Vektoren nach; eine belegte Datenbank verzögert das nur."""
        try:
            self.index_pending(limit=limit)
        except sqlite3.OperationalError as exc:
            logger.warning("Vektoren konnten noch nicht gespeichert werden: %s", exc)

    def similarities(self, query_text: str | None, scope: ScopeContext) -> dict[str, float]:
        """Ähnlichkeit (Kosinus) der Frage zu jeder aktiven Notiz des Projekts; leer ohne Modell."""
        if not self.active or not (query_text or "").strip():
            return {}
        self.catch_up()
        model = self.model
        if model is None:
            return {}
        with self._engine.storage.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT v.episode_id, v.vec
                FROM episode_vectors v JOIN episodic_traces e ON e.episode_id = v.episode_id
                WHERE v.model = ? AND e.tenant_id = ? AND e.project_id = ? AND e.status = 'ACTIVE'
                """,
                (model.name, scope.tenant_id, scope.project_id),
            ).fetchall()
        if not rows:
            return {}
        try:
            query = model.embed_query(str(query_text)).astype(np.float32)
        except Exception as exc:
            self._switch_off(exc)
            return {}
        matrix = np.frombuffer(b"".join(row["vec"] for row in rows), dtype=np.float32).reshape(len(rows), -1)
        return {str(row["episode_id"]): float(s) for row, s in zip(rows, matrix @ query, strict=True)}

    def _switch_off(self, reason: Exception | str) -> None:
        logger.warning("Bedeutungssuche abgeschaltet, Stichwortsuche läuft weiter: %s", reason)
        self.failure = str(reason)
        self.model = None
