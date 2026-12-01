from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pdf2zh_next.config.cli_env_model import CLIEnvSettingsModel
from pdf2zh_next.config.model import SettingsModel
from pdf2zh_next.config.translate_engine_model import DeepSeekSettings
from pdf2zh_next.translator.base_translator import BaseTranslator
from pdf2zh_next.translator.utils import get_term_translator
from pdf2zh_next.translator.utils import get_translator


class FakeCompletions:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="translated"))],
            usage=None,
        )


class FakeOpenAIClient:
    def __init__(self):
        self.completions = FakeCompletions()
        self.chat = SimpleNamespace(completions=self.completions)


OMITTED = object()


def build_deepseek_settings(
    model: str,
    thinking_mode: str | None | object = OMITTED,
    reasoning_effort: str | None | object = OMITTED,
    *,
    term: bool = False,
) -> SettingsModel:
    deepseek_kwargs = {
        "deepseek_model": model,
        "deepseek_api_key": "dummy-key",
    }
    if thinking_mode is not OMITTED:
        deepseek_kwargs["deepseek_thinking_mode"] = thinking_mode
    if reasoning_effort is not OMITTED:
        deepseek_kwargs["deepseek_reasoning_effort"] = reasoning_effort
    if term:
        settings = CLIEnvSettingsModel(
            deepseek=True,
            deepseek_detail={"deepseek_api_key": "dummy-key"},
            term_deepseek=True,
            term_deepseek_detail={
                f"term_{field}": value for field, value in deepseek_kwargs.items()
            },
        ).to_settings_model()
    else:
        settings = SettingsModel(
            translate_engine_settings=DeepSeekSettings(**deepseek_kwargs)
        )
    settings.validate_settings()
    return settings


def build_translator(
    settings: SettingsModel, *, term: bool = False
) -> tuple[BaseTranslator, FakeOpenAIClient]:
    fake_client = FakeOpenAIClient()
    with patch(
        "pdf2zh_next.translator.translator_impl.openai.openai.OpenAI",
        return_value=fake_client,
    ):
        translator = get_term_translator(settings) if term else get_translator(settings)
    assert translator is not None
    fake_client.completions.calls.clear()
    return translator, fake_client


@pytest.mark.parametrize("term", [False, True], ids=["main", "term"])
@pytest.mark.parametrize(
    ("model", "effort"),
    [
        ("deepseek-v4-flash", "low"),
        ("deepseek-chat", "max"),
        ("deepseek-reasoner", "high"),
        ("custom-deepseek-model", "max"),
    ],
)
def test_deepseek_enabled_is_model_name_independent(model, effort, term):
    settings = build_deepseek_settings(model, "enabled", effort, term=term)
    translator, fake_client = build_translator(settings, term=term)

    translator.do_llm_translate("hello")

    request_kwargs = fake_client.completions.calls[0]
    assert request_kwargs["model"] == model
    assert request_kwargs["extra_body"] == {"thinking": {"type": "enabled"}}
    assert request_kwargs["reasoning_effort"] == effort
    assert translator.cache.params["reasoning_effort"] == effort


@pytest.mark.parametrize("term", [False, True], ids=["main", "term"])
@pytest.mark.parametrize(
    "model",
    ["deepseek-v4-flash", "deepseek-chat", "deepseek-reasoner", "custom-model"],
)
def test_deepseek_disabled_is_model_name_independent_and_omits_effort(model, term):
    settings = build_deepseek_settings(model, "disabled", "max", term=term)
    translator, fake_client = build_translator(settings, term=term)

    translator.do_translate("hello")

    request_kwargs = fake_client.completions.calls[0]
    assert request_kwargs["model"] == model
    assert request_kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in request_kwargs


@pytest.mark.parametrize("term", [False, True], ids=["main", "term"])
@pytest.mark.parametrize("effort", [OMITTED, None], ids=["omitted", "none"])
@pytest.mark.parametrize("request_method", ["do_translate", "do_llm_translate"])
def test_deepseek_enabled_without_effort_defaults_to_low(request_method, effort, term):
    settings = build_deepseek_settings("deepseek-chat", "enabled", effort, term=term)
    translator, fake_client = build_translator(settings, term=term)
    explicit_low, _ = build_translator(
        build_deepseek_settings("deepseek-chat", "enabled", "low", term=term),
        term=term,
    )

    getattr(translator, request_method)("hello")

    request_kwargs = fake_client.completions.calls[0]
    assert request_kwargs["extra_body"] == {"thinking": {"type": "enabled"}}
    assert request_kwargs["reasoning_effort"] == "low"
    assert translator.cache.params["reasoning_effort"] == "low"
    assert (
        translator.cache.translate_engine_params
        == explicit_low.cache.translate_engine_params
    )


def test_deepseek_omitted_thinking_mode_defaults_to_explicit_disabled():
    deepseek = DeepSeekSettings(
        deepseek_model="custom-model",
        deepseek_api_key="dummy-key",
        deepseek_reasoning_effort="max",
    )
    assert deepseek.deepseek_thinking_mode == "disabled"
    settings = SettingsModel(translate_engine_settings=deepseek)
    settings.validate_settings()
    translator, fake_client = build_translator(settings)

    translator.do_translate("hello")

    request_kwargs = fake_client.completions.calls[0]
    assert request_kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in request_kwargs


@pytest.mark.parametrize("term", [False, True], ids=["main", "term"])
@pytest.mark.parametrize("mode", [None, OMITTED], ids=["none", "omitted"])
def test_deepseek_unset_mode_sends_disabled_without_effort(mode, term):
    settings = build_deepseek_settings("deepseek-chat", mode, "max", term=term)
    translator, fake_client = build_translator(settings, term=term)

    translator.do_translate("hello")

    request_kwargs = fake_client.completions.calls[0]
    assert request_kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in request_kwargs


def test_deepseek_rejects_unknown_thinking_mode():
    settings = DeepSeekSettings(
        deepseek_api_key="dummy-key",
        deepseek_thinking_mode="auto",
    )

    with pytest.raises(
        ValueError, match="DeepSeek thinking mode must be enabled or disabled"
    ):
        settings.validate_settings()


@pytest.mark.parametrize("term", [False, True], ids=["main", "term"])
@pytest.mark.parametrize(
    ("mode", "effort"), [("enabled", "medium"), ("disabled", "unknown")]
)
def test_deepseek_rejects_unknown_reasoning_effort(mode, effort, term):
    with pytest.raises(
        ValueError, match="DeepSeek reasoning effort must be low, high, or max"
    ):
        build_deepseek_settings("deepseek-chat", mode, effort, term=term)


@pytest.mark.parametrize("term", [False, True], ids=["main", "term"])
@pytest.mark.parametrize("blank_effort", ["", "   "])
def test_deepseek_blank_reasoning_effort_treated_as_unset(blank_effort, term):
    enabled_settings = build_deepseek_settings(
        "deepseek-chat", "enabled", blank_effort, term=term
    )
    enabled_translator, enabled_client = build_translator(enabled_settings, term=term)
    enabled_translator.do_translate("hello")
    enabled_kwargs = enabled_client.completions.calls[0]
    assert enabled_kwargs["extra_body"] == {"thinking": {"type": "enabled"}}
    assert enabled_kwargs["reasoning_effort"] == "low"

    disabled_settings = build_deepseek_settings(
        "deepseek-chat", "disabled", blank_effort, term=term
    )
    disabled_translator, disabled_client = build_translator(
        disabled_settings, term=term
    )
    disabled_translator.do_translate("hello")
    disabled_kwargs = disabled_client.completions.calls[0]
    assert disabled_kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in disabled_kwargs


@pytest.mark.parametrize("term", [False, True], ids=["main", "term"])
def test_deepseek_cache_inputs_follow_effective_thinking_mode(term):
    omitted_translator, _ = build_translator(
        build_deepseek_settings("deepseek-chat", term=term), term=term
    )
    none_translator, _ = build_translator(
        build_deepseek_settings("deepseek-chat", None, "low", term=term), term=term
    )
    disabled_translator, _ = build_translator(
        build_deepseek_settings("deepseek-chat", "disabled", "max", term=term), term=term
    )
    enabled_translator, _ = build_translator(
        build_deepseek_settings("deepseek-chat", "enabled", term=term), term=term
    )

    disabled_body = {"thinking": {"type": "disabled"}}
    for translator in (omitted_translator, none_translator, disabled_translator):
        assert translator.cache.params["extra_body"] == disabled_body
        assert "reasoning_effort" not in translator.cache.params
    assert enabled_translator.cache.params["extra_body"] == {
        "thinking": {"type": "enabled"}
    }
    assert (
        omitted_translator.cache.translate_engine_params
        == none_translator.cache.translate_engine_params
        == disabled_translator.cache.translate_engine_params
    )
    assert (
        enabled_translator.cache.translate_engine_params
        != disabled_translator.cache.translate_engine_params
    )


def test_deepseek_settings_excludes_old_paired_thinking_bools():
    assert "deepseek_thinking_enabled" not in DeepSeekSettings.model_fields
    assert "deepseek_thinking_disabled" not in DeepSeekSettings.model_fields
