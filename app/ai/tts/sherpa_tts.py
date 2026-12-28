"""Zero-VRAM CPU neural Chinese TTS via sherpa-onnx with natural clause pacing & smooth fade-out."""

from __future__ import annotations

import asyncio
import logging
import re

import numpy as np

from app.audio.chimes import apply_cosine_fades
from app.config import AppConfig

logger = logging.getLogger(__name__)

# Replace punctuation that Matcha's lexicon skips (causing OOV warnings & cramped words)
_REPLACE_PUNCT_MAP = str.maketrans(
    {
        "《": " ",
        "》": " ",
        "“": " ",
        "”": " ",
        "‘": " ",
        "’": " ",
        "「": " ",
        "」": " ",
        "（": "，",
        "）": "，",
        "(": "，",
        ")": "，",
        "【": " ",
        "】": " ",
        "[": " ",
        "]": " ",
        "~": "。",
        "～": "。",
        "…": "。",
        "—": "，",
        "·": " ",
        "：": "，",
        ":": "，",
        ";": "；",
        "!": "！",
        "?": "？",
        ",": "，",
    }
)
_SENTENCE_SPLIT_RE = re.compile(r"([。！？；\n]+)")
_CLAUSE_SPLIT_RE = re.compile(r"([，、]+)")
_MULTI_SPACE_RE = re.compile(r"\s+")


def sanitize_tts_text(text: str) -> str:
    """Clean markdown, emojis, and OOV Chinese symbols so Matcha/VITS reads smoothly."""
    cleaned = (text or "").translate(_REPLACE_PUNCT_MAP)
    # Strip markdown formatting & stray ASCII symbols
    cleaned = re.sub(r"[*_`#<>|/\\^]+", " ", cleaned)
    # Strip emoji / pictographs outside standard CJK/Latin/punctuation
    cleaned = re.sub(r"[\U00010000-\U0010FFFF]", "", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" ，、")
    return cleaned


def split_speech_segments(text: str, *, poetic: bool = False) -> list[tuple[str, float]]:
    """Split text into (segment, trailing_pause_sec) pairs for natural breathing rhythm."""
    cleaned = sanitize_tts_text(text)
    if not cleaned:
        return []

    segments: list[tuple[str, float]] = []
    # First split on major sentence terminators
    parts = _SENTENCE_SPLIT_RE.split(cleaned)
    idx = 0
    while idx < len(parts):
        chunk = parts[idx].strip(" ，、")
        sep = parts[idx + 1] if idx + 1 < len(parts) else ""
        idx += 2
        if not chunk:
            continue

        if poetic:
            # Split poems on commas so verses breathe naturally, while merging ultra-short
            # snippets (<4 chars like "画" / "王维" / "鹅") so Kokoro never hallucinates syllables.
            subparts = _CLAUSE_SPLIT_RE.split(chunk)
            raw_clauses: list[tuple[str, bool]] = []
            sub_idx = 0
            while sub_idx < len(subparts):
                clause = subparts[sub_idx].strip(" ，、")
                c_sep = subparts[sub_idx + 1] if sub_idx + 1 < len(subparts) else ""
                sub_idx += 2
                if not clause:
                    continue
                raw_clauses.append((clause, bool(c_sep)))

            # Keep short intro headers like "古诗，画，作者王维" intact in one breath so Kokoro never glitches
            if len(chunk) <= 14 and ("作者" in chunk or chunk.startswith("古诗")):
                segments.append((chunk, 0.70))
                continue

            merged: list[tuple[str, bool]] = []
            buf = ""
            for clause, has_comma in raw_clauses:
                buf = f"{buf}，{clause}" if buf else clause
                if len(buf) >= 4:
                    merged.append((buf, has_comma))
                    buf = ""
            if buf:
                if merged:
                    prev_text, _ = merged[-1]
                    merged[-1] = (f"{prev_text}，{buf}", False)
                else:
                    merged.append((buf, False))

            for m_idx, (clause, has_comma) in enumerate(merged):
                is_last_in_sentence = m_idx == len(merged) - 1
                pause = 0.68 if is_last_in_sentence else (0.45 if has_comma else 0.32)
                segments.append((clause, pause))
        else:
            pause = 0.36 if sep else 0.22
            segments.append((chunk, pause))

    return segments


class SherpaTTSEngine:
    """Runs Chinese neural TTS strictly on CPU + RAM so 0 VRAM is taken from Qwen4-35B-A3b."""

    name = "sherpa_cpu"

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._tts = None
        self._is_kokoro = False
        self._sid = int(config.voice_models.sherpa_tts_sid)
        self.is_ready = False
        self.detail = "uninitialized"
        self._try_load()

    def set_speaker(self, sid: int) -> None:
        """Switch Kokoro speaker ID instantly (0ms, no ONNX model reload)."""
        self._sid = max(0, min(102, int(sid)))
        if self._is_kokoro:
            self.detail = f"kokoro v1.1 CPU (sid={self._sid})"

    def _try_load(self) -> None:
        try:
            import sherpa_onnx
        except ImportError:
            self.detail = "sherpa-onnx package not installed"
            return

        model_dir = self.config.resolve_path(self.config.voice_models.sherpa_tts_model_dir)
        fallback_dir = self.config.resolve_path(self.config.voice_models.sherpa_tts_fallback_dir)
        if not model_dir.exists() and fallback_dir.exists():
            model_dir = fallback_dir
        vocoder_path = self.config.resolve_path(self.config.voice_models.sherpa_tts_vocoder)
        if not model_dir.exists():
            self.detail = f"model dir missing: {model_dir}"
            return

        # 1. Kokoro multi-lang support (warm 0-VRAM offline Chinese multi-speaker neural voice)
        kokoro_onnx = model_dir / "model.onnx"
        kokoro_voices = model_dir / "voices.bin"
        tokens = model_dir / "tokens.txt"
        lexicon = model_dir / "lexicon.txt"
        dict_dir = model_dir / "dict"

        try:
            if kokoro_onnx.exists() and kokoro_voices.exists() and tokens.exists():
                lexicons = ",".join(str(p) for p in sorted(model_dir.glob("lexicon*.txt")))
                kokoro_cfg = sherpa_onnx.OfflineTtsKokoroModelConfig(
                    model=str(kokoro_onnx),
                    voices=str(kokoro_voices),
                    tokens=str(tokens),
                    data_dir=str(model_dir / "espeak-ng-data")
                    if (model_dir / "espeak-ng-data").exists()
                    else "",
                    dict_dir=str(dict_dir) if dict_dir.exists() else "",
                    lexicon=lexicons,
                )
                model_cfg = sherpa_onnx.OfflineTtsModelConfig(
                    kokoro=kokoro_cfg,
                    num_threads=self.config.voice_models.num_threads,
                    provider="cpu",
                )
                self._tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model_cfg))
                self._is_kokoro = True
                self._sid = int(self.config.voice_models.sherpa_tts_sid)
                self.is_ready = True
                self.detail = f"kokoro v1.1 CPU (sid={self._sid})"
                return

            # 2. Matcha Chinese neural TTS (fallback if Kokoro not downloaded yet)
            matcha_dir = model_dir
            matcha_acoustic = next(matcha_dir.glob("model-steps-*.onnx"), None) or next(
                matcha_dir.glob("*matcha*.onnx"), None
            )
            if not matcha_acoustic and fallback_dir.exists():
                matcha_dir = fallback_dir
                matcha_acoustic = next(matcha_dir.glob("model-steps-*.onnx"), None)
                lexicon = matcha_dir / "lexicon.txt"
                tokens = matcha_dir / "tokens.txt"
                dict_dir = matcha_dir / "dict"
            if matcha_acoustic and vocoder_path.exists() and tokens.exists():
                matcha_cfg = sherpa_onnx.OfflineTtsMatchaModelConfig(
                    acoustic_model=str(matcha_acoustic),
                    vocoder=str(vocoder_path),
                    lexicon=str(lexicon) if lexicon.exists() else "",
                    tokens=str(tokens),
                    dict_dir=str(dict_dir) if dict_dir.exists() else "",
                )
                model_cfg = sherpa_onnx.OfflineTtsModelConfig(
                    matcha=matcha_cfg,
                    num_threads=self.config.voice_models.num_threads,
                    provider="cpu",
                )
                self._tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model_cfg))
                self._sid = 0
                self.is_ready = True
                self.detail = f"matcha CPU ({matcha_acoustic.name})"
                return

            # 3. Generic VITS fallback
            vits_onnx = next(model_dir.glob("*.onnx"), None)
            if vits_onnx and tokens.exists():
                vits_cfg = sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(vits_onnx),
                    lexicon=str(lexicon) if lexicon.exists() else "",
                    tokens=str(tokens),
                    dict_dir=str(dict_dir) if dict_dir.exists() else "",
                )
                model_cfg = sherpa_onnx.OfflineTtsModelConfig(
                    vits=vits_cfg,
                    num_threads=self.config.voice_models.num_threads,
                    provider="cpu",
                )
                self._tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model_cfg))
                self.is_ready = True
                self.detail = f"vits CPU ({vits_onnx.name})"
                return

            self.detail = f"no compatible kokoro/matcha/vits onnx files found in {model_dir}"
        except Exception as exc:
            self.detail = f"load failed: {exc}"
            logger.warning("Failed to initialize sherpa-onnx TTS: %s", exc)

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]:
        if not self._tts or not text.strip():
            return np.zeros(0, dtype=np.float32), 22050

        base_speed = float(self.config.voice_models.sherpa_tts_speed)
        if speed is not None:
            spd = float(speed)
        elif poetic:
            # Genuinely slow, unhurried nursery poem recitation (~28% slower than normal)
            spd = round(max(0.55, base_speed * self.config.voice_models.poem_speed_ratio), 3)
        else:
            spd = base_speed

        segments = split_speech_segments(text, poetic=poetic)
        if not segments:
            return np.zeros(0, dtype=np.float32), 22050

        def _gen() -> tuple[np.ndarray, int]:
            sid = getattr(self, "_sid", 0)
            if self._is_kokoro:
                # Kokoro handles Chinese punctuation & poetic cadence natively in a single pass.
                # NEVER chop poems into 5-char fragments with forced dead silence (breaks prosody/tones).
                cleaned = sanitize_tts_text(text)
                if not cleaned:
                    return np.zeros(0, dtype=np.float32), 24000
                # Only chunk very long passages (>140 chars) at sentence boundaries
                chunks: list[str] = []
                if len(cleaned) <= 140:
                    chunks = [cleaned]
                else:
                    buf = ""
                    parts = _SENTENCE_SPLIT_RE.split(cleaned)
                    i = 0
                    while i < len(parts):
                        sent = (parts[i] + (parts[i + 1] if i + 1 < len(parts) else "")).strip()
                        i += 2
                        if not sent:
                            continue
                        if buf and len(buf) + len(sent) > 140:
                            chunks.append(buf)
                            buf = sent
                        else:
                            buf += sent
                    if buf:
                        chunks.append(buf)

                pieces: list[np.ndarray] = []
                sr = 24000
                for idx, chunk_text in enumerate(chunks):
                    audio = self._tts.generate(chunk_text, sid=sid, speed=spd)
                    samples = np.asarray(audio.samples, dtype=np.float32)
                    sr = int(audio.sample_rate)
                    if samples.size == 0:
                        continue
                    pieces.append(samples)
                    if idx < len(chunks) - 1:
                        pieces.append(np.zeros(int(sr * 0.15), dtype=np.float32))
                if not pieces:
                    return np.zeros(0, dtype=np.float32), sr
                full = np.concatenate(pieces)
                return apply_cosine_fades(full, sr, fade_in_ms=20.0, fade_out_ms=220.0), sr

            # Legacy Matcha / VITS path
            pieces = []
            sr = 22050
            for idx, (seg_text, pause_sec) in enumerate(segments):
                spoken_seg = seg_text if seg_text.endswith(("。", "！", "？")) else f"{seg_text}。"
                audio = self._tts.generate(spoken_seg, sid=sid, speed=spd)
                samples = np.asarray(audio.samples, dtype=np.float32)
                sr = int(audio.sample_rate)
                if samples.size == 0:
                    continue
                is_last = idx == len(segments) - 1
                samples = apply_cosine_fades(
                    samples,
                    sr,
                    fade_in_ms=25.0,
                    fade_out_ms=220.0 if is_last else 50.0,
                )
                pieces.append(samples)
                if not is_last and pause_sec > 0:
                    pieces.append(np.zeros(int(sr * pause_sec), dtype=np.float32))

            if not pieces:
                return np.zeros(0, dtype=np.float32), sr
            full = np.concatenate(pieces)
            return apply_cosine_fades(full, sr, fade_in_ms=35.0, fade_out_ms=240.0), sr

        return await asyncio.to_thread(_gen)
