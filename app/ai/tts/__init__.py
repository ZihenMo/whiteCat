"""Pluggable TTS engine adapters (CPU sherpa-onnx default, optional CosyVoice2, system fallback)."""

from app.ai.tts.base import TTSEngine, create_tts_engine

__all__ = ["TTSEngine", "create_tts_engine"]
