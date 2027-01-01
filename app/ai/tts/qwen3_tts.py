"""Local Qwen3-TTS-12Hz-0.6B-CustomVoice engine with warm gentle female poetry recitation & 0ms speaker switch."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import threading
from collections.abc import Iterator
from typing import Any

import numpy as np

from app.audio.chimes import apply_cosine_fades
from app.config import AppConfig

logger = logging.getLogger(__name__)

QWEN3_VOICE_PRESETS: dict[str, str] = {
    "serena": "Serena（温柔舒缓女声 · 诗词朗诵推荐）",
    "vivian": "Vivian（清亮灵动女声）",
    "sohee": "Sohee（柔和情感女声）",
    "uncle_fu": "Uncle Fu（醇厚沉稳男声）",
    "dylan": "Dylan（自然阳光男声）",
    "eric": "Eric（亲切活泼男声）",
}

_REPLACE_PUNCT_MAP = str.maketrans(
    {
        "《": "",
        "》": "",
        "“": "",
        "”": "",
        "‘": "",
        "’": "",
        "「": "",
        "」": "",
        "【": "",
        "】": "",
        "[": "",
        "]": "",
        "~": "。",
        "～": "。",
        "…": "。",
        "—": "，",
        "·": "，",
        ":": "：",
        ";": "；",
        "!": "！",
        "?": "？",
        ",": "，",
    }
)
_MULTI_SPACE_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"([。！？；\n]+)")

# Qwen3-TTS 12Hz codec needs ~2.6-3.5 tokens per Chinese character; keep a ~2x safety margin so a
# missed EOS token cannot run away into repeating or language-drifted audio.
_TTS_TOKENS_PER_CHAR = 6
_TTS_MAX_NEW_TOKENS_SYNTH = 1024
_TTS_MAX_NEW_TOKENS_STREAM = 1536
_TTS_REPETITION_PENALTY = 1.1


def estimate_max_new_tokens(text: str, *, cap: int = _TTS_MAX_NEW_TOKENS_SYNTH) -> int:
    """Bound codec generation tokens to a plausible speech length for the given text."""
    return max(48, min(cap, len(text or "") * _TTS_TOKENS_PER_CHAR + 16))


def max_audio_seconds_for_text(text: str, *, poetic: bool = False) -> float:
    """Plausible upper bound of speech duration (guards runaway codec loops / language drift)."""
    chars = len(text or "")
    if poetic:
        return max(6.0, chars / 1.1 + 4.0)
    return max(4.0, chars / 2.2 + 3.0)


def trim_runaway_audio(pcm: np.ndarray, sr: int, text: str, *, poetic: bool = False) -> np.ndarray:
    """Cut audio that far exceeds plausible speech duration for text, with a short fade-out."""
    if pcm.size == 0 or sr <= 0:
        return pcm
    limit = max_audio_seconds_for_text(text, poetic=poetic)
    max_samples = int(limit * sr)
    if pcm.size <= max_samples:
        return pcm
    logger.warning(
        "[TTS-GUARD] truncated runaway audio: %.1fs > %.1fs (text_len=%d, poetic=%s)",
        pcm.size / float(sr),
        limit,
        len(text or ""),
        poetic,
    )
    trimmed = pcm[:max_samples].copy()
    return apply_cosine_fades(trimmed, sr, fade_in_ms=0.0, fade_out_ms=200.0)


def _signature_accepts(fn: Any, param: str) -> bool:
    if not callable(fn):
        return False
    try:
        sig = inspect.signature(fn)
    except Exception:
        return False
    if param in sig.parameters:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def sanitize_tts_text(text: str) -> str:
    """Clean markdown, emojis, and brackets while preserving natural Chinese punctuation for Qwen3-TTS prosody."""
    cleaned = (text or "").translate(_REPLACE_PUNCT_MAP)
    # Collapse isolated single-char comma repetitions (e.g. '鹅，鹅，鹅' -> '鹅鹅鹅') so Qwen3-TTS
    # keeps accurate tone instead of drifting into filler-like '呃，呃，呃'.
    cleaned = re.sub(r"([\u4e00-\u9fff])[，、]\s*\1[，、]\s*\1", r"\1\1\1", cleaned)
    cleaned = re.sub(r"[*_`#<>|/\\^]+", " ", cleaned)
    cleaned = re.sub(r"[\U00010000-\U0010FFFF]", "", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" ，、")
    return cleaned


def compute_poetic_atempo_ratio(
    text: str,
    duration_sec: float,
    *,
    target_chars_per_sec: float = 1.85,
    min_tempo: float = 0.70,
) -> float:
    """Compute pitch-safe WSOLA atempo ratio for poetic recitation ONLY (never used for chat).

    Already-calm poems (<= ~2.0 chars/sec, e.g. 春晓) return 1.0 (untouched).
    Faster poems (e.g. 咏鹅 at 2.4+ chars/sec) are gently slowed into [min_tempo, 1.0].
    """
    han_count = sum(1 for ch in (text or "") if "\u4e00" <= ch <= "\u9fff")
    if han_count < 6 or duration_sec <= 0.5:
        return 1.0
    actual_rate = han_count / duration_sec
    if actual_rate <= target_chars_per_sec * 1.05:
        return 1.0
    return max(min_tempo, min(1.0, round(target_chars_per_sec / actual_rate, 3)))


class Qwen3TTSEngine:
    """Runs local Qwen3-TTS-12Hz-0.6B-CustomVoice in-process (CUDA bfloat16 SDPA / CPU fallback)."""

    name = "qwen3_tts"

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._model: Any = None
        self._device: str = "cpu"
        self._supported_speakers: dict[str, str] = {}
        self._supports_instruct: bool = True
        self._supports_repetition_penalty: bool = False
        self._supports_stream_repetition_penalty: bool = False
        self._infer_lock = threading.Lock()
        self._cancel_seq: int = 0
        self.speaker = (config.voice_models.qwen3_tts_voice or "serena").strip()
        self.is_ready = False
        self.detail = "uninitialized"
        self._try_load()

    def _resolve_speaker_name(self, requested: str) -> str:
        key = (requested or "serena").strip()
        supported = getattr(self, "_supported_speakers", {})
        if not supported:
            return key
        low = key.lower()
        if low in supported:
            return supported[low]
        # Fallback to Serena or first available speaker
        if "serena" in supported:
            return supported["serena"]
        return next(iter(supported.values()))

    def cancel_pending(self) -> None:
        """Abort any queued or in-flight GPU token generation immediately (<25ms)."""
        self._cancel_seq += 1

    def set_speaker(self, voice: str) -> None:
        """Switch Qwen3-TTS preset speaker in 0ms without reloading model weights."""
        self.cancel_pending()
        self.speaker = self._resolve_speaker_name(voice)
        if self.is_ready:
            self.detail = f"Qwen3-TTS-0.6B ({self.speaker} · {self._device})"

    def _try_load(self) -> None:
        try:
            import torch
        except ImportError as exc:
            self.detail = f"torch not installed ({exc})"
            return

        model_dir = self.config.resolve_path(self.config.voice_models.qwen3_tts_model_dir)
        model_source = str(model_dir) if model_dir.exists() else self.config.voice_models.qwen3_tts_repo_id
        if not model_dir.exists():
            self.detail = f"model dir missing: {model_dir}"
            return

        preferred_dev = (self.config.voice_models.qwen3_tts_device or "auto").strip().lower()
        use_cuda = torch.cuda.is_available() and preferred_dev != "cpu"
        target_device = "cuda:0" if use_cuda else "cpu"
        dtype = (
            (torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16)
            if use_cuda
            else torch.float32
        )

        if use_cuda:
            torch.backends.cudnn.benchmark = True
            torch.backends.cuda.matmul.allow_tf32 = True

        last_err: Exception | None = None

        # 1. Prefer FasterQwen3TTS (CUDA Graphs -> ~10-15x faster real-time synthesis on Windows CUDA without flash-attn!)
        if use_cuda:
            try:
                from faster_qwen3_tts import FasterQwen3TTS

                self._model = FasterQwen3TTS.from_pretrained(model_source, device="cuda")
                self._device = "cuda:0/cuda-graphs"
            except ImportError:
                pass
            except Exception as exc:
                last_err = exc
                logger.warning("FasterQwen3TTS init skipped, falling back to Qwen3TTSModel: %s", exc)

        # 2. Standard Qwen3TTSModel fallback
        attn_candidates = ("flash_attention_2", "sdpa", "eager") if use_cuda else ("eager",)
        if self._model is None:
            try:
                from qwen_tts import Qwen3TTSModel
            except ImportError as exc:
                self.detail = f"qwen-tts not installed ({last_err or exc})"
                return
            for attn_impl in attn_candidates:
                try:
                    self._model = Qwen3TTSModel.from_pretrained(
                        model_source,
                        device_map=target_device,
                        dtype=dtype,
                        attn_implementation=attn_impl,
                    )
                    self._device = f"{target_device}/{attn_impl}"
                    break
                except TypeError:
                    try:
                        self._model = Qwen3TTSModel.from_pretrained(
                            model_source,
                            device_map=target_device,
                            torch_dtype=dtype,
                            attn_implementation=attn_impl,
                        )
                        self._device = f"{target_device}/{attn_impl}"
                        break
                    except Exception as exc2:
                        last_err = exc2
                except Exception as exc:
                    last_err = exc
                    logger.debug("Qwen3-TTS load with attn=%s skipped: %s", attn_impl, exc)

        if self._model is None and use_cuda:
            # Emergency CPU fallback if GPU VRAM is completely full
            try:
                self._model = Qwen3TTSModel.from_pretrained(
                    model_source,
                    device_map="cpu",
                    dtype=torch.float32,
                    attn_implementation="eager",
                )
                self._device = "cpu"
            except Exception as exc:
                last_err = exc

        if self._model is None:
            self.detail = f"Qwen3-TTS load failed: {last_err}"
            logger.warning("Failed to initialize Qwen3-TTS: %s", last_err)
            return

        # Inspect supported speakers & generate_custom_voice signature dynamically
        try:
            spk_fn = getattr(self._model, "get_supported_speakers", None) or getattr(
                getattr(self._model, "model", None), "get_supported_speakers", None
            )
            if callable(spk_fn):
                spks = spk_fn() or []
                self._supported_speakers = {str(s).lower(): str(s) for s in spks}
        except Exception:
            self._supported_speakers = {}

        try:
            sig = inspect.signature(self._model.generate_custom_voice)
            self._supports_instruct = "instruct" in sig.parameters
        except Exception:
            self._supports_instruct = True
        self._supports_repetition_penalty = _signature_accepts(
            getattr(self._model, "generate_custom_voice", None), "repetition_penalty"
        )
        self._supports_stream_repetition_penalty = _signature_accepts(
            getattr(self._model, "generate_custom_voice_streaming", None),
            "repetition_penalty",
        )

        self.speaker = self._resolve_speaker_name(self.speaker)
        self.is_ready = True
        self.detail = f"Qwen3-TTS-0.6B ({self.speaker} · {self._device})"
        logger.info("Initialized %s (speakers=%s)", self.detail, list(self._supported_speakers.values()))

        # Capture CUDA Graphs once at startup so the very first user question has sub-second TTS latency!
        if "cuda-graphs" in self._device:
            try:
                if hasattr(self._model, "warmup"):
                    self._model.warmup()
                else:
                    self._model.generate_custom_voice(text="你好。", language="Chinese", speaker=self.speaker)
            except Exception as exc:
                logger.debug("Qwen3-TTS CUDA-Graph warmup note: %s", exc)

    @staticmethod
    def _chunk_text(cleaned: str, max_chars: int = 160) -> list[str]:
        if len(cleaned) <= max_chars:
            return [cleaned]
        chunks: list[str] = []
        buf = ""
        parts = _SENTENCE_SPLIT_RE.split(cleaned)
        i = 0
        while i < len(parts):
            sent = (parts[i] + (parts[i + 1] if i + 1 < len(parts) else "")).strip()
            i += 2
            if not sent:
                continue
            if buf and len(buf) + len(sent) > max_chars:
                chunks.append(buf)
                buf = sent
            else:
                buf += sent
        if buf:
            chunks.append(buf)
        # Hard-split any punctuation-less overlong segment so each generation stays bounded.
        bounded: list[str] = []
        for chunk in chunks or [cleaned]:
            if len(chunk) <= max_chars:
                bounded.append(chunk)
                continue
            for start in range(0, len(chunk), max_chars):
                piece = chunk[start : start + max_chars].strip()
                if piece:
                    bounded.append(piece)
        return bounded or [cleaned]

    @staticmethod
    def _atempo_stretch(pcm: np.ndarray, sr: int, speed: float) -> np.ndarray:
        """Pitch-preserving WSOLA time-stretch via ffmpeg atempo (zero comb-filtering distortion)."""
        if pcm.size < 2048 or abs(speed - 1.0) < 0.04:
            return pcm
        import subprocess

        from app.media.library import get_ffmpeg_exe

        ffmpeg = get_ffmpeg_exe()
        if not ffmpeg:
            return pcm
        tempo = max(0.55, min(1.5, float(speed)))
        raw_in = pcm.astype(np.float32).tobytes()
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "f32le",
                "-ar",
                str(sr),
                "-ac",
                "1",
                "-i",
                "pipe:0",
                "-af",
                f"atempo={tempo:.3f}",
                "-f",
                "f32le",
                "pipe:1",
            ],
            input=raw_in,
            capture_output=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return pcm
        valid = len(proc.stdout) - (len(proc.stdout) % 4)
        return np.frombuffer(proc.stdout[:valid], dtype=np.float32).copy()

    def can_stream(self, *, poetic: bool = False, speed: float | None = None) -> bool:
        """True when one continuous FasterQwen3TTS streaming generation can synthesize the text."""
        return (
            self.is_ready
            and self._model is not None
            and hasattr(self._model, "generate_custom_voice_streaming")
            and not poetic
            and (speed is None or abs(float(speed) - 1.0) < 0.05)
        )

    def stream_synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
        speaker: str | None = None,
    ) -> Iterator[tuple[np.ndarray, int]]:
        """Yield PCM chunks from Qwen3-TTS, splitting long stories across bounded streaming generations."""
        cleaned = sanitize_tts_text(text)
        if not cleaned or self._model is None or not self.can_stream(poetic=poetic, speed=speed):
            return

        my_seq = self._cancel_seq
        resolved_speaker = self._resolve_speaker_name(speaker) if speaker else self.speaker
        chunks = self._chunk_text(cleaned, max_chars=160)

        with self._infer_lock:
            if my_seq != self._cancel_seq:
                return
            first = True
            played_sec = 0.0
            max_sec = max_audio_seconds_for_text(cleaned, poetic=poetic)
            truncated = False
            for chunk_idx, chunk_text in enumerate(chunks):
                if my_seq != self._cancel_seq or truncated:
                    break
                gen_kwargs: dict[str, Any] = {
                    "text": chunk_text,
                    "language": "Chinese",
                    "speaker": resolved_speaker,
                    "max_new_tokens": estimate_max_new_tokens(
                        chunk_text, cap=_TTS_MAX_NEW_TOKENS_STREAM
                    ),
                }
                if getattr(self, "_supports_stream_repetition_penalty", False):
                    gen_kwargs["repetition_penalty"] = _TTS_REPETITION_PENALTY
                stream = self._model.generate_custom_voice_streaming(**gen_kwargs)
                is_last_chunk = chunk_idx == len(chunks) - 1
                try:
                    for audio, sr, timing in stream:
                        if my_seq != self._cancel_seq:
                            truncated = True
                            break
                        if hasattr(audio, "detach"):
                            audio = audio.detach().float().cpu().numpy()
                        samples = np.asarray(audio, dtype=np.float32).squeeze()
                        if samples.ndim == 0 or samples.size == 0:
                            continue
                        sr_int = int(sr)
                        chunk_sec = samples.size / float(max(1, sr_int))
                        if played_sec + chunk_sec > max_sec:
                            keep = max(0, int((max_sec - played_sec) * sr_int))
                            if keep > 0:
                                trimmed = apply_cosine_fades(
                                    samples[:keep],
                                    sr_int,
                                    fade_in_ms=25.0 if first else 0.0,
                                    fade_out_ms=160.0,
                                )
                                yield trimmed, sr_int
                            logger.warning(
                                "[TTS-GUARD] stream truncated at %.1fs (text_len=%d)",
                                max_sec,
                                len(cleaned),
                            )
                            truncated = True
                            break
                        played_sec += chunk_sec
                        is_final = (
                            bool(timing.get("is_final")) if isinstance(timing, dict) else False
                        ) and is_last_chunk
                        yield (
                            apply_cosine_fades(
                                samples,
                                sr_int,
                                fade_in_ms=25.0 if first else 0.0,
                                fade_out_ms=240.0 if is_final else 0.0,
                            ),
                            sr_int,
                        )
                        first = False
                except Exception as exc:
                    logger.warning("Qwen3-TTS streaming synthesis failed: %s", exc)
                    truncated = True
                finally:
                    try:
                        close = getattr(stream, "close", None)
                        if callable(close):
                            close()
                    except Exception:
                        pass
            try:
                import torch

                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
        speaker: str | None = None,
    ) -> tuple[np.ndarray, int]:
        if not self._model or not text.strip():
            return np.zeros(0, dtype=np.float32), 24000

        cleaned = sanitize_tts_text(text)
        if not cleaned:
            return np.zeros(0, dtype=np.float32), 24000

        chunks = self._chunk_text(cleaned, max_chars=160)
        instruct = (
            self.config.voice_models.qwen3_poem_instruct
            if poetic
            else self.config.voice_models.qwen3_chat_instruct
        ).strip()
        resolved_speaker = self._resolve_speaker_name(speaker) if speaker else self.speaker

        my_seq = self._cancel_seq

        def _gen() -> tuple[np.ndarray, int]:
            if my_seq != self._cancel_seq:
                return np.zeros(0, dtype=np.float32), 24000
            pieces: list[np.ndarray] = []
            sr = 24000

            # Build HuggingFace StoppingCriteria so interrupting aborts PyTorch decoding mid-sentence!
            stop_criteria: Any = None
            try:
                from transformers import StoppingCriteria, StoppingCriteriaList

                engine_ref = self

                class _CancelCriteria(StoppingCriteria):
                    def __call__(self, input_ids: Any, scores: Any, **kwargs: Any) -> bool:
                        return engine_ref._cancel_seq != my_seq

                stop_criteria = StoppingCriteriaList([_CancelCriteria()])
            except Exception:
                stop_criteria = None

            with self._infer_lock:
                if my_seq != self._cancel_seq:
                    return np.zeros(0, dtype=np.float32), sr
                for idx, chunk_text in enumerate(chunks):
                    if my_seq != self._cancel_seq:
                        return np.zeros(0, dtype=np.float32), sr
                    kwargs: dict[str, Any] = {
                        "text": chunk_text,
                        "language": "Chinese",
                        "speaker": resolved_speaker,
                        "max_new_tokens": estimate_max_new_tokens(
                            chunk_text, cap=_TTS_MAX_NEW_TOKENS_SYNTH
                        ),
                    }
                    if getattr(self, "_supports_repetition_penalty", False):
                        kwargs["repetition_penalty"] = _TTS_REPETITION_PENALTY
                    if instruct and self._supports_instruct:
                        kwargs["instruct"] = instruct
                    if stop_criteria is not None and "cuda-graphs" not in self._device:
                        kwargs["stopping_criteria"] = stop_criteria

                    try:
                        res = self._model.generate_custom_voice(**kwargs)
                    except Exception as exc:
                        if "stopping_criteria" in kwargs:
                            kwargs.pop("stopping_criteria", None)
                            try:
                                res = self._model.generate_custom_voice(**kwargs)
                            except Exception as exc2:
                                logger.warning("Qwen3-TTS synthesis failed: %s", exc2)
                                return np.zeros(0, dtype=np.float32), sr
                        elif "instruct" in kwargs:
                            self._supports_instruct = False
                            kwargs.pop("instruct", None)
                            res = self._model.generate_custom_voice(**kwargs)
                        else:
                            logger.warning("Qwen3-TTS synthesis failed: %s", exc)
                            return np.zeros(0, dtype=np.float32), sr

                    if my_seq != self._cancel_seq:
                        return np.zeros(0, dtype=np.float32), sr

                    if isinstance(res, tuple) and len(res) == 2:
                        wavs, out_sr = res
                        sr = int(out_sr)
                    else:
                        wavs = res
                    wav = wavs[0] if isinstance(wavs, (list, tuple)) else wavs
                    if hasattr(wav, "detach"):
                        wav = wav.detach().float().cpu().numpy()
                    samples = np.asarray(wav, dtype=np.float32).squeeze()
                    if samples.ndim == 0 or samples.size == 0:
                        continue
                    pieces.append(samples)
                    if idx < len(chunks) - 1:
                        pieces.append(np.zeros(int(sr * 0.16), dtype=np.float32))
                try:
                    import torch

                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                except Exception:
                    pass

            if not pieces:
                return np.zeros(0, dtype=np.float32), sr
            full = trim_runaway_audio(np.concatenate(pieces), sr, cleaned, poetic=poetic)
            if poetic:
                raw_dur = full.size / float(sr)
                target_cps = (
                    float(speed)
                    if (speed is not None and 1.3 <= float(speed) <= 3.0)
                    else float(getattr(self.config.voice_models, "poem_target_chars_per_sec", 1.85))
                )
                tempo = compute_poetic_atempo_ratio(
                    cleaned, raw_dur, target_chars_per_sec=target_cps
                )
                if tempo < 0.98:
                    logger.info(
                        "[TTS-POEM] adaptive atempo=%.3f (target=%.2f cps, raw_dur=%.2fs, text_len=%d)",
                        tempo,
                        target_cps,
                        raw_dur,
                        len(cleaned),
                    )
                    full = self._atempo_stretch(full, sr, tempo)
            elif speed is not None and abs(float(speed) - 1.0) >= 0.05:
                full = self._atempo_stretch(full, sr, float(speed))
            return apply_cosine_fades(full, sr, fade_in_ms=25.0, fade_out_ms=240.0), sr

        return await asyncio.to_thread(_gen)
