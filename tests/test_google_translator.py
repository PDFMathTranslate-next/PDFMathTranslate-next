from __future__ import annotations

from unittest.mock import patch

import pytest
from pdf2zh_next.config.model import SettingsModel
from pdf2zh_next.config.translate_engine_model import GoogleSettings
from pdf2zh_next.translator.translator_impl.google import GOOGLE_OFFICIAL_ENDPOINT
from pdf2zh_next.translator.translator_impl.google import GOOGLE_UNOFFICIAL_ENDPOINT
from pdf2zh_next.translator.translator_impl.google import GoogleTranslator


class FakeRateLimiter:
    def wait(self, rate_limit_params: dict | None = None):
        pass


class FakeResponse:
    def __init__(self, payload=None, status_code: int = 200, text: str = ""):
        self.payload = payload
        self.status_code = status_code
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


def build_translator(
    lang_in: str = "en",
    lang_out: str = "zh",
    **google_settings_kwargs,
) -> GoogleTranslator:
    settings = SettingsModel(
        translate_engine_settings=GoogleSettings(**google_settings_kwargs),
    )
    settings.translation.lang_in = lang_in
    settings.translation.lang_out = lang_out
    return GoogleTranslator(settings, FakeRateLimiter())


def test_google_uses_gtx_endpoint_and_joins_segments():
    translator = build_translator()
    response = FakeResponse(
        payload=[
            [
                ["Привет, мир. ", "Hello world. ", None, None, 10],
                ["Это тест.", "This is a test.", None, None, 3],
            ],
            None,
            "en",
        ]
    )
    with patch.object(translator.session, "get", return_value=response) as get:
        result = translator.do_translate("Hello world. This is a test.")

    assert result == "Привет, мир. Это тест."
    assert translator.endpoint == GOOGLE_UNOFFICIAL_ENDPOINT
    url = get.call_args.args[0]
    params = get.call_args.kwargs["params"]
    assert url == GOOGLE_UNOFFICIAL_ENDPOINT
    assert params == {
        "client": "gtx",
        "tl": "zh-CN",
        "sl": "en",
        "dt": "t",
        "q": "Hello world. This is a test.",
    }


def test_google_lang_map_for_chinese_variants():
    assert build_translator(lang_out="zh").lang_out == "zh-CN"
    assert build_translator(lang_out="zh-tw").lang_out == "zh-TW"


def test_google_custom_endpoint_overrides_unofficial_endpoint():
    translator = build_translator(google_endpoint="https://proxy.example/translate")
    response = FakeResponse(payload=[[["ok", "x", None, None, 1]]])
    with patch.object(translator.session, "get", return_value=response) as get:
        assert translator.do_translate("x") == "ok"

    assert translator.endpoint == "https://proxy.example/translate"
    assert get.call_args.args[0] == "https://proxy.example/translate"


def test_google_official_api_uses_key_header_and_json_body():
    translator = build_translator(google_api_key="secret-key")
    response = FakeResponse(
        payload={"data": {"translations": [{"translatedText": "Привет, мир."}]}}
    )
    with patch.object(translator.session, "post", return_value=response) as post:
        result = translator.do_translate("Hello, world.")

    assert result == "Привет, мир."
    assert translator.use_official_api
    assert translator.endpoint == GOOGLE_OFFICIAL_ENDPOINT
    url = post.call_args.args[0]
    kwargs = post.call_args.kwargs
    assert url == GOOGLE_OFFICIAL_ENDPOINT
    assert "secret-key" not in url
    assert kwargs["headers"]["X-Goog-Api-Key"] == "secret-key"
    assert kwargs["json"] == {
        "q": "Hello, world.",
        "target": "zh-CN",
        "format": "text",
        "source": "en",
    }


def test_google_official_api_omits_source_for_auto_detect():
    translator = build_translator(lang_in="auto", google_api_key="secret-key")
    response = FakeResponse(
        payload={"data": {"translations": [{"translatedText": "Hello"}]}}
    )
    with patch.object(translator.session, "post", return_value=response) as post:
        assert translator.do_translate("Привет") == "Hello"

    assert "source" not in post.call_args.kwargs["json"]


def test_google_custom_endpoint_overrides_official_endpoint():
    translator = build_translator(
        google_api_key="secret-key",
        google_endpoint="https://translation.example/v2",
    )
    assert translator.use_official_api
    assert translator.endpoint == "https://translation.example/v2"


def test_google_400_returns_irreparable_error():
    translator = build_translator()
    response = FakeResponse(status_code=400, text="Bad Request")
    with patch.object(translator.session, "get", return_value=response):
        assert translator.do_translate("bad text") == "IRREPARABLE TRANSLATION ERROR"


def test_google_removes_control_characters():
    translator = build_translator()
    response = FakeResponse(payload=[[["ok\x00\x07", "x", None, None, 1]]])
    with patch.object(translator.session, "get", return_value=response):
        assert translator.do_translate("x") == "ok"


def test_google_settings_validate_settings():
    settings = GoogleSettings(
        google_api_key=" key ",
        google_endpoint=" https://example.com/translate ",
    )
    settings.validate_settings()
    assert settings.google_api_key == "key"
    assert settings.google_endpoint == "https://example.com/translate"

    with pytest.raises(ValueError, match="must start with http"):
        GoogleSettings(google_endpoint="example.com/translate").validate_settings()
