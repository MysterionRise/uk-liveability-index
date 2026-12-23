"""How the assistant's models are built: a keyless start (#239) and each model's own
settings on the profile call (#234)."""

import logging

from lix_api.agent import models


def _start(monkeypatch, caplog, model: str) -> logging.LogRecord:
    monkeypatch.setenv("LIX_MODEL", model)
    for key in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "LIX_FALLBACK_MODELS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(models, "MODEL_PROBLEM", None)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        models.build_model()
    (record,) = [r for r in caplog.records if "can't be used" in r.message]
    return record


def test_a_missing_key_is_information_and_a_wrong_model_is_an_error(monkeypatch, caplog):
    # Every keyless start used to log an ERROR, on the path the README recommends first
    assert (
        _start(monkeypatch, caplog, "openrouter:anthropic/claude-haiku-5.5").levelno == logging.INFO
    )
    assert _start(monkeypatch, caplog, "anthropic:claude-haiku-5-5").levelno == logging.INFO
    assert _start(monkeypatch, caplog, "no-such-provider:model").levelno == logging.ERROR
    monkeypatch.setattr(models, "MODEL_PROBLEM", None)


def test_every_model_keeps_its_own_settings_on_the_profile_call(monkeypatch):
    # Settings given to a run override each model's own, so the profile run sets only the
    # generic caps: the fallback used to take the primary's provider settings (#234)
    monkeypatch.setenv("LIX_MODEL", "openrouter:anthropic/claude-haiku-5.5")
    monkeypatch.setenv("LIX_FALLBACK_MODELS", "openrouter:qwen/qwen3.8-27b")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(models, "MODEL_PROBLEM", None)
    primary, fallback = models.build_model().models
    assert primary.settings["openrouter_provider"]["order"] == ["anthropic"]
    assert "openrouter_provider" not in fallback.settings  # Anthropic's endpoint is the primary's
    assert "openrouter_reasoning" in fallback.settings
    assert set(models.generic_settings(max_tokens=3000)) == {"max_tokens", "timeout"}
    assert set(models.generic_settings()) < set(models.model_settings())


def test_a_fallback_without_a_key_does_not_stop_the_model_that_has_one(monkeypatch, caplog):
    """Docker's default fallback is on OpenRouter. With LIX_MODEL on Anthropic and only
    Anthropic's key, the assistant was off, saying that the Anthropic model needs
    OPENROUTER_API_KEY (#470)."""
    monkeypatch.setenv("LIX_MODEL", "anthropic:claude-haiku-5-5")
    monkeypatch.setenv("LIX_FALLBACK_MODELS", "openrouter:qwen/qwen3.8-27b")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(models, "MODEL_PROBLEM", None)
    with caplog.at_level("INFO"):
        model = models.build_model()
    assert model.model_name == "claude-haiku-5-5"
    assert models.MODEL_PROBLEM is None
    [line] = [r.getMessage() for r in caplog.records if "fallback" in r.getMessage()]
    assert "openrouter:qwen/qwen3.8-27b" in line and "OPENROUTER_API_KEY" in line


def test_the_fallbacks_that_have_a_key_stay(monkeypatch):
    monkeypatch.setenv("LIX_MODEL", "anthropic:claude-haiku-5-5")
    monkeypatch.setenv(
        "LIX_FALLBACK_MODELS", "openrouter:qwen/qwen3.8-27b, anthropic:claude-opus-5-5"
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(models, "MODEL_PROBLEM", None)
    names = [m.model_name for m in models.build_model().models]
    assert names == ["claude-haiku-5-5", "claude-opus-5-5"]


def test_a_fallback_does_not_stand_in_for_a_model_without_a_key(monkeypatch):
    """The model asked for is the one that must work: its fault is still shown."""
    monkeypatch.setenv("LIX_MODEL", "anthropic:claude-haiku-5-5")
    monkeypatch.setenv("LIX_FALLBACK_MODELS", "openrouter:qwen/qwen3.8-27b")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setattr(models, "MODEL_PROBLEM", None)
    models.build_model()
    assert "ANTHROPIC_API_KEY" in models.MODEL_PROBLEM


def test_an_empty_key_is_a_missing_one(monkeypatch):
    """Docker Compose passes a key that is not set as "". OpenAI's client answers that with
    an error of its own, and the API did not start."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("LIX_MODEL", "anthropic:claude-haiku-5-5")
    monkeypatch.setenv("LIX_FALLBACK_MODELS", "openrouter:qwen/qwen3.8-27b,openai:gpt-5")
    monkeypatch.setattr(models, "MODEL_PROBLEM", None)
    assert models.build_model().model_name == "claude-haiku-5-5"
    assert models.MODEL_PROBLEM is None

    monkeypatch.setenv("LIX_MODEL", "openai:gpt-5")
    models.build_model()
    assert models.MODEL_PROBLEM.startswith("openai:gpt-5")
