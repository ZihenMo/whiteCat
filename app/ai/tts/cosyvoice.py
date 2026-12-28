"""Optional CosyVoice2 local HTTP client for parent voice cloning."""

from __future__ import annotations

import io
import logging
import wave

import httpx
import numpy as np

from app.config import AppConfig

logger = logging.getLogger(__name__)


class CosyVoiceTTSEngine:
    """Connects to a local CosyVoice2 inference server (zero-shot parent voice cloning)."""

    name = "cosyvoice"

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.base_url = config.voice_models.cosyvoice_base_url.rstrip("/")
        self.ref_audio = config.resolve_path(config.voice_models.cosyvoice_ref_audio)
        self.ref_text = config.voice_models.cosyvoice_ref_text
        self.is_ready = True
        self.detail = f"HTTP {self.base_url}"

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]:
        if not text.strip():
            return np.zeros(0, dtype=np.float32), 22050

        endpoint = f"{self.base_url}/inference_zero_shot"
        data = {
            "tts_text": text.strip(),
            "prompt_text": self.ref_text or "宝宝真棒，我们一起来听儿歌吧。",
        }
        files = None
        if self.ref_audio.exists():
            files = {"prompt_wav": (self.ref_audio.name, self.ref_audio.read_bytes(), "audio/wav")}
        else:
            endpoint = f"{self.base_url}/inference_sft"
            data = {"tts_text": text.strip(), "spk_id": "中文女"}

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(endpoint, data=data, files=files)
            resp.raise_for_status()
            raw = resp.content

        # Support both WAV response and raw 22050Hz int16 PCM stream
        if raw[:4] == b"RIFF":
            with wave.open(io.BytesIO(raw), "rb") as wf:
                sr = wf.getframerate()
                pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
                return pcm, sr
        pcm = np.frombuffer(raw[: len(raw) - (len(raw) % 2)], dtype=np.int16).astype(np.float32) / 32768.0
        return pcm, 22050
