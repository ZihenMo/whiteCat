"""Zero-VRAM CPU ASR using SenseVoice-Small (sherpa-onnx) plus WAV clip persistence."""

from __future__ import annotations

import asyncio
import logging
import re
import wave
from datetime import datetime
from pathlib import Path

import numpy as np

from app.config import AppConfig

logger = logging.getLogger(__name__)

# SenseVoice emits tags like <|zh|><|NEUTRAL|><|Speech|><|woitn|>
_SENSEVOICE_TAG_RE = re.compile(r"<\|[^|>]+\|>")


def clean_asr_transcript(raw_text: str) -> str:
    """Strip SenseVoice control tags and normalize whitespace."""
    return _SENSEVOICE_TAG_RE.sub("", raw_text or "").strip()


def save_pcm_to_wav(
    pcm_float32: np.ndarray,
    sample_rate: int,
    output_dir: Path,
    *,
    prefix: str = "moment",
) -> tuple[Path, float]:
    """Save 16kHz float32 mono PCM array to a WAV file and return (path, duration_sec)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
    out_path = output_dir / f"{prefix}_{ts}.wav"

    clipped = np.clip(pcm_float32, -1.0, 1.0)
    pcm_i16 = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_i16.tobytes())

    duration = round(len(pcm_i16) / float(sample_rate), 2) if sample_rate > 0 else 0.0
    return out_path.resolve(), duration


class SenseVoiceASR:
    """Fast Chinese toddler-friendly ASR running strictly on CPU via sherpa-onnx (~100ms, 0 VRAM)."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._recognizer = None
        self.is_ready = False
        self.detail = "uninitialized"
        self._try_load()

    def _try_load(self) -> None:
        try:
            import sherpa_onnx
        except ImportError:
            self.detail = "sherpa-onnx not installed"
            return

        model_dir = self.config.resolve_path(self.config.voice_models.asr_model_dir)
        if not model_dir.exists():
            self.detail = f"SenseVoice model dir missing: {model_dir}"
            return

        model_file = (
            model_dir / "model.int8.onnx"
            if (model_dir / "model.int8.onnx").exists()
            else (model_dir / "model.onnx")
        )
        tokens_file = model_dir / "tokens.txt"
        if not (model_file.exists() and tokens_file.exists()):
            self.detail = f"model.onnx/tokens.txt missing in {model_dir}"
            return

        try:
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model_file),
                tokens=str(tokens_file),
                num_threads=self.config.voice_models.num_threads,
                use_itn=True,
                language="zh",
                provider="cpu",
            )
            self.is_ready = True
            self.detail = f"SenseVoice CPU ({model_file.name})"
        except Exception as exc:
            self.detail = f"SenseVoice init failed: {exc}"
            logger.warning("Failed to init SenseVoice ASR: %s", exc)

    async def transcribe(self, pcm_float32: np.ndarray, sample_rate: int = 16000) -> str:
        if not self.is_ready or self._recognizer is None or pcm_float32.size == 0:
            return ""

        def _decode() -> str:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(sample_rate, pcm_float32.tolist())
            self._recognizer.decode_stream(stream)
            return clean_asr_transcript(stream.result.text)

        return await asyncio.to_thread(_decode)
