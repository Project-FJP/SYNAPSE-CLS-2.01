from __future__ import annotations

import importlib
import sys
import warnings

import pytest

from synapse_cls.config import SynapseConfig
from synapse_cls.core.sleep_pipeline import OllamaSleepClient, create_sleep_llm_from_env
from synapse_cls.core.temporal_models import MemoryPresetConfig


def test_experimental_quantum_import_clean_and_core_shim_deprecated() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        exp_mod = importlib.import_module("synapse_cls.experimental.quantum_math")
        importlib.reload(exp_mod)
    assert not any(issubclass(w.category, DeprecationWarning) for w in caught)
    assert hasattr(exp_mod, "OnlineSDRMarginGuard")

    sys.modules.pop("synapse_cls.core.quantum_math", None)
    with warnings.catch_warnings(record=True) as dep_caught:
        warnings.simplefilter("always")
        shim_mod = importlib.import_module("synapse_cls.core.quantum_math")
    assert any(issubclass(w.category, DeprecationWarning) for w in dep_caught)
    assert shim_mod.OnlineSDRMarginGuard is exp_mod.OnlineSDRMarginGuard
    assert shim_mod.UnitaryPhasorSpace is exp_mod.UnitaryPhasorSpace


def test_sleep_llm_opt_in_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SYNAPSE_SLEEP_LLM_PROVIDER", "ollama")
    default_cfg = SynapseConfig()
    assert default_cfg.preset.enable_sleep_llm is False
    assert create_sleep_llm_from_env(default_cfg) is None

    opt_in_cfg = SynapseConfig(preset=MemoryPresetConfig(name="synapse_cls", enable_sleep_llm=True))
    monkeypatch.delenv("SYNAPSE_SLEEP_LLM_PROVIDER", raising=False)
    assert create_sleep_llm_from_env(opt_in_cfg) is None

    monkeypatch.setenv("SYNAPSE_SLEEP_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("SYNAPSE_OLLAMA_MODEL", "llama3.1:8b")
    client = create_sleep_llm_from_env(opt_in_cfg)
    assert isinstance(client, OllamaSleepClient)
    assert client.model_name == "llama3.1:8b"
