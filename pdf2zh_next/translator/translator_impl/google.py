import logging
import unicodedata

import requests
from pdf2zh_next.config.model import SettingsModel
from pdf2zh_next.translator.base_rate_limiter import BaseRateLimiter
from pdf2zh_next.translator.base_translator import BaseTranslator
from tenacity import before_sleep_log
from tenacity import retry
from tenacity import retry_if_exception_type
from tenacity import stop_after_attempt
from tenacity import wait_exponential

logger = logging.getLogger(__name__)

GOOGLE_UNOFFICIAL_ENDPOINT = "https://translate.googleapis.com/translate_a/single"
GOOGLE_OFFICIAL_ENDPOINT = "https://translation.googleapis.com/language/translate/v2"


def remove_control_characters(s):
    return "".join(ch for ch in s if unicodedata.category(ch)[0] != "C")


class GoogleTranslator(BaseTranslator):
    # Two modes:
    # - official: Google Cloud Translation API v2, used when google_api_key is set.
    # - unofficial (default): free undocumented web endpoint, no API key required,
    #   no SLA, may be rate-limited or changed by Google at any time.
    name = "google"
    lang_map = {"zh": "zh-CN", "zh-tw": "zh-TW"}

    def __init__(
        self,
        settings: SettingsModel,
        rate_limiter: BaseRateLimiter,
    ):
        super().__init__(settings, rate_limiter)
        google_settings = settings.translate_engine_settings
        self.api_key = getattr(google_settings, "google_api_key", None)
        custom_endpoint = getattr(google_settings, "google_endpoint", None)
        if self.api_key:
            self.use_official_api = True
            self.endpoint = custom_endpoint or GOOGLE_OFFICIAL_ENDPOINT
        else:
            self.use_official_api = False
            self.endpoint = custom_endpoint or GOOGLE_UNOFFICIAL_ENDPOINT
        self.session = requests.Session()
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"  # noqa: E501
        }

    @retry(
        retry=retry_if_exception_type(Exception),
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, min=1, max=15),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def do_translate(self, text, rate_limit_params: dict = None):
        text = text[:5000]  # google translate max length
        if self.use_official_api:
            return self._translate_official(text)
        return self._translate_unofficial(text)

    def _translate_unofficial(self, text: str) -> str:
        response = self.session.get(
            self.endpoint,
            params={
                "client": "gtx",
                "tl": self.lang_out,
                "sl": self.lang_in,
                "dt": "t",
                "q": text,
            },
            headers=self.headers,
            timeout=30,
        )
        if response.status_code == 400:
            return "IRREPARABLE TRANSLATION ERROR"
        response.raise_for_status()
        try:
            segments = response.json()[0]
            result = "".join(
                segment[0] for segment in segments if segment and segment[0]
            )
        except (IndexError, TypeError, ValueError) as e:
            raise ValueError(
                f"Unexpected Google Translate response: {response.text[:200]}"
            ) from e
        return remove_control_characters(result)

    def _translate_official(self, text: str) -> str:
        payload = {
            "q": text,
            "target": self.lang_out,
            "format": "text",
        }
        if self.lang_in and self.lang_in.lower() != "auto":
            payload["source"] = self.lang_in
        response = self.session.post(
            self.endpoint,
            json=payload,
            headers={**self.headers, "X-Goog-Api-Key": self.api_key},
            timeout=30,
        )
        response.raise_for_status()
        try:
            translations = response.json()["data"]["translations"]
            result = "".join(item["translatedText"] for item in translations)
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(
                f"Unexpected Google Translate API response: {response.text[:200]}"
            ) from e
        return remove_control_characters(result)
