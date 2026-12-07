"""Text-to-Speech service using an OpenAI-compatible Edge TTS API with LRU caching."""

import json
import logging
import re
from collections import OrderedDict
from typing import Optional

from app.configuration import Configuration
from app.constants import THAI_CHAR_PATTERN
from app.services._core import get_http_session

logger = logging.getLogger(__name__)

RESPONSE_FORMAT = "mp3"
PATTERN_INVALID_CHARS = r"[^\u0000-\u007F\u0E00-\u0E7F\s.,!?]"
PATTERN_MULTIPLE_SPACES = r"\s+"
CACHE_MAX_SIZE = 100


class TTSService:
    """Text-to-Speech service with in-memory LRU response caching."""

    def __init__(self, config: Configuration, cache_max_size: int = CACHE_MAX_SIZE) -> None:
        """Initialize TTS service."""
        self._config = config
        self._http = get_http_session()
        self._cache: "OrderedDict[str, bytes]" = OrderedDict()
        self._cache_max_size = max(1, cache_max_size)
        self._min_length = config.text_processing.min_text_length
        logger.info("TTS initialized (voice=%s)", config.tts.voice)

    def fetch_mp3(self, text: str) -> Optional[bytes]:
        """Convert text to MP3 bytes, serving from LRU cache when available."""
        cleaned = self._clean_text(text)
        if not self._is_valid_text(cleaned):
            return None

        if cleaned in self._cache:
            self._cache.move_to_end(cleaned)
            logger.debug("TTS cache hit: %s", cleaned[:30])
            return self._cache[cleaned]

        mp3_data = self._generate(cleaned)
        if mp3_data:
            self._cache[cleaned] = mp3_data
            if len(self._cache) > self._cache_max_size:
                self._cache.popitem(last=False)

        return mp3_data

    def _generate(self, text: str) -> Optional[bytes]:
        """Call TTS API to synthesize MP3 audio."""
        try:
            response = self._http.post(
                self._config.tts.url,
                headers=self._build_headers(),
                data=json.dumps(self._build_payload(text), ensure_ascii=False).encode("utf-8"),
                timeout=self._config.api_timeouts.default,
            )

            if response.status_code != 200:
                logger.error("TTS error: %d", response.status_code)
                return None

            return response.content or None

        except Exception as exc:
            logger.error("TTS generation failed: %s", exc)
            return None

    @staticmethod
    def _clean_text(text: str) -> str:
        """Clean and normalize text for synthesis."""
        text = re.sub(PATTERN_INVALID_CHARS, "", text)
        text = re.sub(THAI_CHAR_PATTERN, "", text)
        text = re.sub(PATTERN_MULTIPLE_SPACES, " ", text)
        return text.strip()

    def _is_valid_text(self, text: str) -> bool:
        """Check whether text meets minimum length for synthesis."""
        return bool(text and len(text) >= self._min_length)

    def _build_headers(self) -> dict:
        """Build HTTP headers."""
        return {
            "Authorization": f"Bearer {self._config.tts.key}",
            "Content-Type": "application/json",
        }

    def _build_payload(self, text: str) -> dict:
        """Build request payload."""
        return {
            "input": text,
            "voice": self._config.tts.voice,
            "response_format": RESPONSE_FORMAT,
            "speed": self._config.tts.speed,
        }
