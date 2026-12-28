"""TTS abstract base and factory with zero-VRAM CPU default."""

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


def create_tts_engine(config: AppConfig) -> TTSEngine:
    """Instantiate configured TTS engine with clean fallback chain (Edge -> Local Sherpa -> System)."""
    choice = (config.voice_models.tts_engine or "edge").strip().lower()

    if choice == "cosyvoice":
        from app.ai.tts.cosyvoice import CosyVoiceTTSEngine

        return CosyVoiceTTSEngine(config)

    if choice in ("edge", "edge_tts"):
        from app.ai.tts.edge_tts_engine import EdgeTTSEngine
        from app.ai.tts.sherpa_tts import SherpaTTSEngine
        from app.ai.tts.system_tts import SystemTTSEngine

        local_fallback: TTSEngine = SherpaTTSEngine(config)
        if not local_fallback.is_ready:
            local_fallback = SystemTTSEngine(config)
        engine = EdgeTTSEngine(config, fallback=local_fallback)
        if engine.is_ready:
            return engine
        logger.warning("edge-tts not available (%s); falling back to %s", engine.detail, local_fallback.name)
        return local_fallback

    if choice in ("sherpa", "kokoro", "matcha"):
        from app.ai.tts.sherpa_tts import SherpaTTSEngine

        engine = SherpaTTSEngine(config)
        if engine.is_ready:
            return engine
        logger.warning(
            "sherpa-onnx CPU TTS models not found (%s); falling back to system TTS until models are downloaded.",
            engine.detail,
        )

    from app.ai.tts.system_tts import SystemTTSEngine

    return SystemTTSEngine(config)
