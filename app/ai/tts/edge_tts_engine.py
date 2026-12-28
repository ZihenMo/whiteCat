"""Natural human-like Chinese neural TTS via Microsoft Edge-TTS (0 VRAM) with automatic offline failover."""

from __future__ import annotations

import asyncio
import logging
import subprocess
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
        try:
            import edge_tts  # noqa: F401

            self.is_ready = True
            self.detail = f"{self.voice} (0显存 · 自动离线回退)"
        except ImportError:
            self.detail = "edge-tts package not installed"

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

        if not self.is_ready:
            return await self._use_fallback(text, speed=speed, poetic=poetic)

        if poetic:
            # Genuinely slow, soothing nursery recitation (-35% speed) with parallel line synthesis & 550ms breaths!
            import re

            sentences = [s.strip(" ，、") for s in re.split(r"[。！？；\n]+", cleaned) if s.strip(" ，、")]
            if not sentences:
                return np.zeros(0, dtype=np.float32), 24000
            try:
                mp3_list = await asyncio.wait_for(
                    asyncio.gather(*(self._fetch_mp3(s + "。", "-35%") for s in sentences)),
                    timeout=9.0,
                )
                pieces: list[np.ndarray] = []
                sr = 24000
                for idx, mp3_bytes in enumerate(mp3_list):
                    if not mp3_bytes:
                        continue
                    seg_pcm, sr = await asyncio.to_thread(self._decode_mp3_to_float32, mp3_bytes)
                    seg_pcm = apply_cosine_fades(seg_pcm, sr, fade_in_ms=25.0, fade_out_ms=140.0)
                    pieces.append(seg_pcm)
                    if idx < len(mp3_list) - 1:
                        # Longer soothing breath after title/author (first 1-2 segments) and between couplets
                        pause_sec = 0.65 if idx <= 1 else 0.52
                        pieces.append(np.zeros(int(sr * pause_sec), dtype=np.float32))
                if not pieces:
                    raise RuntimeError("Empty poetic audio returned by Edge-TTS")
                full = np.concatenate(pieces)
                return apply_cosine_fades(full, sr, fade_in_ms=30.0, fade_out_ms=260.0), sr
            except Exception as exc:
                logger.warning("Edge-TTS poetic synthesis failed (%s); falling back to local offline TTS", exc)
                return await self._use_fallback(text, speed=speed, poetic=poetic)

        if speed is not None:
            pct = int(round((float(speed) - 1.0) * 100))
            pct = max(-45, min(40, pct))
            rate_str = f"{pct:+d}%"
        else:
            rate_str = "-6%"

        try:
            mp3_bytes = await asyncio.wait_for(self._fetch_mp3(cleaned, rate_str), timeout=6.0)
            if not mp3_bytes:
                raise RuntimeError("Empty audio returned by Edge-TTS")
            pcm, sr = await asyncio.to_thread(self._decode_mp3_to_float32, mp3_bytes)
            return apply_cosine_fades(pcm, sr, fade_in_ms=25.0, fade_out_ms=200.0), sr
        except Exception as exc:
            logger.warning("Edge-TTS failed (%s); falling back to local offline TTS", exc)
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
