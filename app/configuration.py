"""Configuration management for the voice bot application."""

import json
import logging
import os
from dataclasses import dataclass, field, fields
from functools import lru_cache
from typing import Any, Type, TypeVar

from dotenv import load_dotenv

from app.constants import AUDIO_CHANNELS

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_SITE = "development"
CONFIG_FILE_TEMPLATE = "config.{site}.json"

T = TypeVar("T")


def _is_missing_secret(value: str) -> bool:
    """Return True if a secret is blank or an unedited example placeholder."""
    stripped = value.strip()
    return not stripped or stripped.lower().startswith(("your_", "your-"))


def _resolve_secret(file_val: Any, env_var: str) -> str:
    """Resolve a secret, preferring a real environment variable over config file."""
    env_val = os.getenv(env_var, "").strip()
    if not _is_missing_secret(env_val):
        return env_val

    file_str = str(file_val or "").strip()
    if not _is_missing_secret(file_str):
        return file_str

    return env_val or file_str


def _build_section(cls: Type[T], raw: Any) -> T:
    """Construct a config dataclass from a dict using its field defaults."""
    data = raw if isinstance(raw, dict) else {}
    kwargs = {}
    for f in fields(cls):
        if f.name in data and data[f.name] is not None:
            kwargs[f.name] = f.type(data[f.name]) if callable(f.type) else data[f.name]
    return cls(**kwargs)


@dataclass
class AudioConfig:
    """Audio input/output configuration."""

    sample_rate: int = 16000
    frame_ms: int = 20
    min_audio_bytes: int = 6000
    output_sample_rate: int = 24000
    output_blocksize: int = 1024

    def frame_samples(self) -> int:
        """Calculate samples per frame."""
        return int(self.sample_rate * self.frame_ms / 1000)

    def frame_bytes(self) -> int:
        """Calculate bytes per frame (16-bit PCM)."""
        return self.frame_samples() * 2 * AUDIO_CHANNELS


@dataclass
class VADConfig:
    """Voice Activity Detection configuration."""

    padding_frames: int = 4
    max_silence_frames: int = 10
    rms_threshold: int = 180
    max_speech_frames: int = 750


@dataclass
class APITimeouts:
    """API timeout configuration."""

    default: int = 30
    long: int = 60
    short: int = 20


@dataclass
class TextProcessing:
    """Text processing configuration."""

    min_text_length: int = 2
    sentence_pattern: str = r"(ไหมครับ|ไหมคะ|นะครับ|นะคะ|ครับ|ค่ะ|จ้า|[.!?])"
    max_buffer_length: int = 100


@dataclass
class Business:
    """Business logic configuration."""

    payment_due_day: int = 25


@dataclass
class ExternalAPIs:
    """External API configuration."""

    deepgram_url: str = "https://api.deepgram.com/v1/listen"
    ffmpeg_timeout: int = 10


@dataclass
class TTS:
    """Text-to-Speech configuration."""

    url: str = "http://localhost:5050/v1/audio/speech"
    key: str = ""
    voice: str = "th-TH-PremwadeeNeural"
    speed: float = 1.18


@dataclass
class LLM:
    """Large Language Model configuration."""

    model: str = "openai/gpt-4o-mini"
    temperature: float = 0.5
    max_tokens: int = 80


@dataclass
class Configuration:
    """Main application configuration."""

    deepgram_api_key: str = ""
    openrouter_api_key: str = ""
    stt_model: str = "nova-2"
    stt_language: str = "th"
    stt_punctuate: bool = True
    audio: AudioConfig = field(default_factory=AudioConfig)
    vad: VADConfig = field(default_factory=VADConfig)
    tts: TTS = field(default_factory=TTS)
    llm: LLM = field(default_factory=LLM)
    api_timeouts: APITimeouts = field(default_factory=APITimeouts)
    text_processing: TextProcessing = field(default_factory=TextProcessing)
    business: Business = field(default_factory=Business)
    external_apis: ExternalAPIs = field(default_factory=ExternalAPIs)

    @staticmethod
    def from_dict(obj: Any) -> "Configuration":
        """Create Configuration from dictionary without mutating the input."""
        data = obj if isinstance(obj, dict) else {}
        tts_raw = data.get("tts") if isinstance(data.get("tts"), dict) else {}

        return Configuration(
            deepgram_api_key=_resolve_secret(data.get("deepgram_api_key"), "DEEPGRAM_API_KEY"),
            openrouter_api_key=_resolve_secret(data.get("openrouter_api_key"), "OPENROUTER_API_KEY"),
            stt_model=str(data.get("stt_model", "nova-2")),
            stt_language=str(data.get("stt_language", "th")),
            stt_punctuate=bool(data.get("stt_punctuate", True)),
            audio=_build_section(AudioConfig, data.get("audio")),
            vad=_build_section(VADConfig, data.get("vad")),
            tts=_build_section(
                TTS,
                {**tts_raw, "key": _resolve_secret(tts_raw.get("key"), "EDGE_TTS_KEY")},
            ),
            llm=_build_section(LLM, data.get("llm")),
            api_timeouts=_build_section(APITimeouts, data.get("api_timeouts")),
            text_processing=_build_section(TextProcessing, data.get("text_processing")),
            business=_build_section(Business, data.get("business")),
            external_apis=_build_section(ExternalAPIs, data.get("external_apis")),
        )

    @staticmethod
    @lru_cache
    def get_config() -> "Configuration":
        """Load configuration from file or environment."""
        load_dotenv(".env")
        site = os.environ.get("SITE", DEFAULT_CONFIG_SITE)
        config_path = CONFIG_FILE_TEMPLATE.format(site=site)

        if os.path.exists(config_path):
            logger.info("Loading configuration from: %s", config_path)
            with open(config_path, encoding="utf-8") as file:
                return Configuration.from_dict(json.load(file))

        logger.warning("Config file '%s' not found; using defaults and environment variables", config_path)
        return Configuration.from_dict({})


def load_config() -> Configuration:
    """Load and validate configuration.

    Raises:
        RuntimeError: If required API keys are missing or still placeholders.
    """
    config = Configuration.get_config()

    required_keys = (
        ("DEEPGRAM_API_KEY", config.deepgram_api_key),
        ("OPENROUTER_API_KEY", config.openrouter_api_key),
        ("EDGE_TTS_KEY", config.tts.key),
    )
    for name, value in required_keys:
        if _is_missing_secret(value):
            raise RuntimeError(f"Missing or placeholder {name}. Set a real key in .env or config file.")

    logger.info("Configuration validated successfully")
    return config
