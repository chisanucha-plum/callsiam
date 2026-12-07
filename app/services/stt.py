"""Speech-to-Text service using Deepgram API."""

import logging
import re

from app.configuration import Configuration
from app.constants import AUDIO_CHANNELS, THAI_CHAR_PATTERN
from app.services._core import get_http_session

logger = logging.getLogger(__name__)

AUDIO_ENCODING = "linear16"


class STTService:
    """Speech-to-Text using Deepgram API."""

    def __init__(self, config: Configuration) -> None:
        """Initialize STT service."""
        self._config = config
        self._http = get_http_session()
        logger.info(
            "STT initialized (model=%s, language=%s)",
            config.stt_model,
            config.stt_language,
        )

    def transcribe(self, pcm_bytes: bytes) -> str:
        """Transcribe PCM audio (linear16) to text, returning empty string on error."""
        if not pcm_bytes:
            logger.warning("Empty audio data")
            return ""

        try:
            response = self._http.post(
                self._config.external_apis.deepgram_url,
                params=self._build_params(),
                headers=self._build_headers(),
                data=pcm_bytes,
                timeout=self._config.api_timeouts.short,
            )

            if response.status_code != 200:
                logger.error("STT error: %d - %s", response.status_code, response.text)
                return ""

            transcript = self._extract_text(response.json())
            return self._clean_thai_text(transcript)

        except Exception as exc:
            logger.error("STT failed: %s", exc)
            return ""

    def _build_params(self) -> dict:
        """Build Deepgram query parameters."""
        config = self._config
        return {
            "model": config.stt_model,
            "language": config.stt_language,
            "encoding": AUDIO_ENCODING,
            "sample_rate": config.audio.sample_rate,
            "channels": AUDIO_CHANNELS,
            "punctuate": "true" if config.stt_punctuate else "false",
        }

    def _build_headers(self) -> dict:
        """Build HTTP headers."""
        return {
            "Authorization": f"Token {self._config.deepgram_api_key}",
            "Content-Type": f"audio/l16; rate={self._config.audio.sample_rate}",
        }

    @staticmethod
    def _extract_text(response_data: dict) -> str:
        """Extract transcript from Deepgram response."""
        try:
            return response_data["results"]["channels"][0]["alternatives"][0]["transcript"].strip()
        except (KeyError, IndexError, TypeError) as exc:
            logger.error("Extract error: %s", exc)
            return ""

    @staticmethod
    def _clean_thai_text(text: str) -> str:
        """Remove spaces between Thai characters."""
        return re.sub(THAI_CHAR_PATTERN, "", text)
