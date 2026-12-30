"""TTS abstract base and factory defaulting to local Qwen3-TTS-0.6B."""

from __future__ import annotations

import logging
from typing import Protocol

import numpy as np

from app.config import AppConfig

logger = logging.getLogger(__name__)


class TTSEngine(Protocol):
    name: str
    is_ready: bool
    detail: str

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]: ...


def normalize_tts_engine_name(raw: str | None) -> str:
    """Normalize legacy TTS engine identifiers ('sherpa'/'kokoro'/'edge') to 'qwen3'."""
    val = (raw or "qwen3").strip().lower()
    if val in ("qwen3_api", "qwen3-api", "remote_qwen3", "tts_api"):
        return "qwen3_api"
    if val in ("qwen3", "qwen3_tts", "edge", "edge_tts", "sherpa", "kokoro", "matcha", ""):
        return "qwen3"
    if val in ("cosyvoice", "system"):
        return val
    return "qwen3"


def create_tts_engine(config: AppConfig) -> TTSEngine:
    """Instantiate configured TTS engine (in-process Qwen3, local/LAN Qwen3 API, CosyVoice, or OS fallback)."""
    choice = normalize_tts_engine_name(config.voice_models.tts_engine)

    if choice == "qwen3_api":
        from app.ai.tts.qwen3_api import Qwen3APITTSEngine

        return Qwen3APITTSEngine(config)

    if choice == "cosyvoice":
        from app.ai.tts.cosyvoice import CosyVoiceTTSEngine

        return CosyVoiceTTSEngine(config)

    if choice == "qwen3":
        from app.ai.tts.qwen3_tts import Qwen3TTSEngine

        engine = Qwen3TTSEngine(config)
        if engine.is_ready:
            return engine
        logger.warning(
            "Qwen3-TTS-0.6B not ready (%s); falling back to system TTS until model is installed.",
            engine.detail,
        )

    from app.ai.tts.system_tts import SystemTTSEngine

    return SystemTTSEngine(config)
