"""Natural human-like Chinese neural TTS via Microsoft Edge-TTS (0 VRAM) with automatic offline failover."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import time
from typing import Any

import numpy as np

from app.ai.tts.sherpa_tts import sanitize_tts_text
from app.audio.chimes import apply_cosine_fades
from app.config import AppConfig
from app.media.library import get_ffmpeg_exe

logger = logging.getLogger(__name__)

EDGE_VOICE_PRESETS: dict[str, str] = {
    "zh-CN-XiaoxiaoNeural": "晓晓（温暖自然女声 · 推荐）",
    "zh-CN-XiaoyiNeural": "晓伊（甜美亲切女声）",
    "zh-CN-YunxiNeural": "云希（温和阳光男声）",
    "zh-CN-XiaohanNeural": "晓涵（温柔舒缓女声）",
    "zh-CN-YunyangNeural": "云扬（沉稳清晰男声）",
}


class EdgeTTSEngine:
    """High-naturalness Chinese neural TTS (0 VRAM) with automatic fallback to local offline Sherpa TTS."""

    name = "edge_tts"

    def __init__(self, config: AppConfig, fallback: Any = None) -> None:
        self.config = config
        self.fallback = fallback
        self.voice = config.voice_models.edge_tts_voice or "zh-CN-XiaoxiaoNeural"
        self.proxy = config.voice_models.edge_tts_proxy or ""
        self.is_ready = False
        self.detail = "uninitialized"
        self.last_used_fallback = False
        self._cooldown_until = 0.0
        try:
            import edge_tts  # noqa: F401

            self.is_ready = True
            self.detail = f"{self.voice} (0显存 · 自动离线回退)"
        except ImportError:
            self.detail = "edge-tts package not installed"

    def set_voice(self, voice: str, proxy: str | None = None) -> None:
        """Update Edge-TTS voice/proxy in-place and reset failure cooldown."""
        self.voice = voice or "zh-CN-XiaoxiaoNeural"
        if proxy is not None:
            self.proxy = proxy
        self._cooldown_until = 0.0
        self.last_used_fallback = False
        if self.is_ready:
            self.detail = f"{self.voice} (0显存 · 自动离线回退)"

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]:
        cleaned = sanitize_tts_text(text)
        if not cleaned:
            return np.zeros(0, dtype=np.float32), 24000

        if not self.is_ready or time.monotonic() < self._cooldown_until:
            self.last_used_fallback = True
            return await self._use_fallback(text, speed=speed, poetic=poetic)

        # Single WebSocket call with fast timeout + 60s circuit breaker so blocked proxies never stall 10s+
        if poetic:
            rate_str = "-22%"
            spoken = cleaned
            timeout_sec = 5.5
        elif speed is not None:
            pct = int(round((float(speed) - 1.0) * 100))
            pct = max(-45, min(40, pct))
            rate_str = f"{pct:+d}%"
            spoken = cleaned
            timeout_sec = 3.5
        else:
            rate_str = "-6%"
            spoken = cleaned
            timeout_sec = 3.5

        try:
            mp3_bytes = await asyncio.wait_for(self._fetch_mp3(spoken, rate_str), timeout=timeout_sec)
            if not mp3_bytes:
                raise RuntimeError("Empty audio returned by Edge-TTS")
            pcm, sr = await asyncio.to_thread(self._decode_mp3_to_float32, mp3_bytes)
            self.last_used_fallback = False
            self._cooldown_until = 0.0
            return apply_cosine_fades(pcm, sr, fade_in_ms=25.0, fade_out_ms=240.0), sr
        except Exception as exc:
            self.last_used_fallback = True
            self._cooldown_until = time.monotonic() + 60.0
            logger.warning(
                "Edge-TTS failed (%s: %s); falling back to local offline TTS for 60s",
                type(exc).__name__,
                exc,
            )
            return await self._use_fallback(text, speed=speed, poetic=poetic)

    async def _fetch_mp3(self, text: str, rate_str: str) -> bytes:
        import edge_tts

        kwargs: dict[str, Any] = {
            "text": text,
            "voice": self.voice,
            "rate": rate_str,
        }
        if self.proxy:
            kwargs["proxy"] = self.proxy
        comm = edge_tts.Communicate(**kwargs)
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                buf.extend(chunk["data"])
        return bytes(buf)

    @staticmethod
    def _decode_mp3_to_float32(mp3_bytes: bytes) -> tuple[np.ndarray, int]:
        ffmpeg = get_ffmpeg_exe()
        if not ffmpeg:
            raise RuntimeError("ffmpeg required to decode Edge-TTS MP3 audio")
        sr = 24000
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-f",
                "f32le",
                "-acodec",
                "pcm_f32le",
                "-ac",
                "1",
                "-ar",
                str(sr),
                "pipe:1",
            ],
            input=mp3_bytes,
            capture_output=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            raise RuntimeError(f"ffmpeg decode failed: {proc.stderr.decode(errors='ignore')[-200:]}")
        valid = len(proc.stdout) - (len(proc.stdout) % 4)
        pcm = np.frombuffer(proc.stdout[:valid], dtype=np.float32).copy()
        return pcm, sr

    async def _use_fallback(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]:
        if self.fallback is not None:
            return await self.fallback.synthesize(text, speed=speed, poetic=poetic)
        return np.zeros(0, dtype=np.float32), 24000
