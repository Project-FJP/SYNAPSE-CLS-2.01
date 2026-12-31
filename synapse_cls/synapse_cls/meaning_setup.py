"""Einrichtung des lokalen Sprachmodells über die Kommandozeile (synapse-ctl und EXE)."""

from __future__ import annotations

import sys

from synapse_cls.config import SynapseConfig
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.meaning import ModelInstallError, install_model, model_dir, runtime_available
from synapse_cls.ops import RuntimePaths, run_schema_migrations


def install_meaning_model(paths: RuntimePaths) -> int:
    """Lädt das Sprachmodell und erfasst vorhandene Notizen; liefert den Exit-Code für die Kommandozeile."""
    if not runtime_available():
        print('Fehler: onnxruntime oder tokenizers fehlt. Bitte `pip install -e "./synapse_cls[meaning]"`.', file=sys.stderr)
        return 1
    target = model_dir(paths.data_dir)
    try:
        install_model(target, progress=lambda msg: print(msg, flush=True))
    except ModelInstallError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    engine = SynapseEngine(db_path=paths.db_path, config=SynapseConfig(meaning_model_dir=str(target)))
    try:
        run_schema_migrations(engine.storage, backup_dir=paths.backup_dir)
        engine.initialize(hydrate=True)
        count = engine.meaning.index_pending()
        if not engine.meaning.active:
            print("Fehler: Das Sprachmodell ließ sich nicht starten.", file=sys.stderr)
            return 1
    finally:
        engine.close()
    print(f"Suche nach Bedeutung ist bereit ({count} Notizen erfasst). Bitte SYNAPSE neu starten.")
    return 0
