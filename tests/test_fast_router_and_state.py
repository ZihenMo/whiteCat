"""Verify fast-path OpenCode KV-cache protection, echo lock, volume cap, and LLM thinking strip."""

# ruff: noqa: E402

from __future__ import annotations

import sys
import threading
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import numpy as np
import pytest

from app.ai.fast_router import route_fast_path
from app.ai.llm import (
    LLMResponse,
    ToolInvocation,
    clean_spoken_reply,
    strip_thinking_tags,
    trim_to_toddler_sentences,
)
from app.ai.speaker_age import classify_speaker
from app.ai.tts.base import normalize_tts_engine_name
from app.ai.tts.qwen3_tts import (
    Qwen3TTSEngine,
    compute_poetic_atempo_ratio,
    estimate_max_new_tokens,
    max_audio_seconds_for_text,
    sanitize_tts_text,
    trim_runaway_audio,
)
from app.audio.player import AudioPlayer, NullAudioSink
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary


class _SpyLLM:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def probe_models(self) -> list[str]:
        return ["qwen4-35b-a3b"]

    async def chat_with_tools(
        self,
        user_text: str,
        *,
        context_hint: str = "",
        speaker_hint: str = "",
        speaker_kind: str = "",
        history: list[dict] | None = None,
        tool_executor: object = None,
    ) -> LLMResponse:
        self.calls.append(user_text)
        return LLMResponse(reply_text="我在呢，请问有什么可以帮您？")


class _StubTTS:
    name = "stub"
    is_ready = True
    detail = "stub"

    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.calls: list[tuple[str, float | None, bool]] = []

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]:
        self.spoken.append(text)
        self.calls.append((text, speed, poetic))
        return np.zeros(1600, dtype=np.float32), 16000


class _StubASR:
    is_ready = True
    detail = "stub"

    def __init__(self, fixed_text: str = "") -> None:
        self.fixed_text = fixed_text

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return self.fixed_text


def test_strip_thinking_tags_and_toddler_sentence_limit():
    """Prevents Qwen4-35B-A3b <think> blocks or long lectures from reaching TTS."""
    raw = "<think>我应该先分析一下儿童心理学...</think>小鸭子嘎嘎叫！宝宝想听儿歌吗？第三句多余的解释。"
    assert strip_thinking_tags(raw) == "小鸭子嘎嘎叫！宝宝想听儿歌吗？第三句多余的解释。"
    trimmed = trim_to_toddler_sentences(raw, max_sentences=2)
    assert "<think>" not in trimmed
    assert "第三句" not in trimmed
    assert trimmed.endswith("吗？")

    unclosed = "<think>推理还没结束就被截断了"
    assert strip_thinking_tags(unclosed) == ""


def test_ear_safe_max_volume_cap_cannot_be_exceeded(tmp_path: Path):
    """Prevents loud volume commands from exceeding toddler hearing safety cap."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.audio.max_volume_cap = 0.65
    cfg.audio.default_volume = 0.50

    player = AudioPlayer(cfg, sink=NullAudioSink())
    assert player.set_volume(0.99) == pytest.approx(0.65)
    assert player.adjust_volume(0.50) == pytest.approx(0.65)
    assert player.set_volume(0.0) == pytest.approx(0.05)

    # Lowering cap must immediately clamp current volume downward when above new cap
    assert player.set_volume(0.60) == pytest.approx(0.60)
    player.set_max_volume_cap(0.40)
    assert player.volume == pytest.approx(0.40)


def test_fast_router_handles_high_frequency_commands_locally():
    """Only strict hard playback controls stay local; semantic requests defer to the LLM."""
    tracks = [
        {"id": 1, "title": "咏鹅", "category": "poem", "lyrics_text": "鹅，鹅，鹅，曲项向天歌。", "is_blacklisted": False},
        {"id": 2, "title": "小燕子", "category": "song", "lyrics_text": "", "is_blacklisted": False},
    ]

    assert route_fast_path("白猫暂停", tracks).params["action"] == "pause"
    for phrase in ("再听一遍", "再念一遍", "白猫，重播。", "再来一遍", "再听一次", "再放一遍"):
        action = route_fast_path(phrase, tracks)
        assert action is not None and action.params["action"] == "replay", phrase
    assert route_fast_path("声音小一点", tracks).params["action"] == "volume_down"
    assert route_fast_path("单曲循环", tracks).params["action"] == "repeat_one"

    # Questions/discussion mentioning "再听一遍" must never trigger replay on the fast path.
    for phrase in ("再听一遍？", "再听一遍是什么意思", "为什么说再听一遍", "刚才说的再听一遍是什么"):
        assert route_fast_path(phrase, tracks) is None, phrase

    # Semantic fast routes were retired: weekly playlist / recording / play / recite go to LLM.
    for phrase in (
        "开始磨耳朵",
        "下面背一下小燕子",
        "放一首小燕子",
        "白猫念咏鹅",
        "播放五月天的歌",
        "今天星期几",
        "现在几点",
        "学大象叫",
        "玩猜动物游戏",
        "开启陪聊模式",
        "退下吧",
    ):
        assert route_fast_path(phrase, tracks) is None, phrase
        assert route_fast_path(phrase, tracks, speaker_kind="adult") is None, phrase
    assert route_fast_path("录完了", tracks, is_recording=True) is None

    # Unmatched online searches MUST fall through to LLM for smart ASR typo correction
    assert route_fast_path("放一首两只老虎", tracks) is None
    assert route_fast_path("播放亲气歌", tracks) is None

    utter = route_fast_path("鹅鹅鹅", tracks, speaker_kind="toddler")
    assert utter.kind == "toddler_utterance"
    assert utter.params["track"]["title"] == "咏鹅"


def test_adult_corrective_song_request_never_triggers_toddler_utterance_or_bad_cache():
    """Prevents regression where adult saying '亲戚歌就是爸爸的爸爸叫什么那首' triggered toddler praise."""
    tracks = [
        {"id": 1, "title": "亲气歌", "category": "song", "lyrics_text": "", "is_blacklisted": False},
        {"id": 2, "title": "咏鹅", "category": "poem", "lyrics_text": "鹅，鹅，鹅，曲项向天歌。", "is_blacklisted": False},
    ]
    assert route_fast_path("亲戚歌就是爸爸的爸爸叫什么那首", tracks, speaker_kind="adult") is None
    assert route_fast_path("播放亲气歌台词是爸爸的爸爸叫什么那首", tracks, speaker_kind="adult") is None
    # Even if an adult says a short poem phrase, adult speaker must not trigger toddler auto-praise
    assert route_fast_path("鹅鹅鹅", tracks, speaker_kind="adult") is None


def test_acoustic_speaker_pitch_distinguishes_adult_and_toddler():
    """Prevents regression in F0 acoustic pitch separation between adult (male/female) and ~2yo toddler."""
    sr = 16000
    t = np.linspace(0, 0.8, int(sr * 0.8), endpoint=False, dtype=np.float32)

    def _voice_wave(f0_hz: float) -> np.ndarray:
        return (0.25 * np.sin(2 * np.pi * f0_hz * t) + 0.12 * np.sin(4 * np.pi * f0_hz * t)).astype(np.float32)

    male = classify_speaker(_voice_wave(135.0), sr, "放小燕子")
    assert male.kind == "adult"
    assert male.median_f0_hz is not None and 125.0 <= male.median_f0_hz <= 145.0

    female = classify_speaker(_voice_wave(215.0), sr, "小狗")
    assert female.kind == "adult"

    toddler = classify_speaker(_voice_wave(385.0), sr, "鹅鹅鹅")
    assert toddler.kind == "toddler"
    assert toddler.median_f0_hz is not None and toddler.median_f0_hz >= 350.0

    # Complex adult sentence stays adult even at high pitch
    adult_sentence = classify_speaker(_voice_wave(360.0), sr, "亲戚歌就是爸爸的爸爸叫什么那首")
    assert adult_sentence.kind == "adult"


@pytest.mark.asyncio
async def test_state_machine_fast_path_skips_llm_and_sets_echo_cooldown(tmp_path: Path):
    """Verifies fast-path utterance saves WAV clip, speaks with echo cooldown, and makes 0 LLM calls."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.audio.echo_cooldown_ms = 500
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=True)

    repo = Repository(cfg.db_path)
    lib = MediaLibrary(cfg, repo)
    fetcher = BilibiliFetcher(cfg, repo)
    player = AudioPlayer(cfg, sink=NullAudioSink())
    spy_llm = _SpyLLM()
    stub_tts = _StubTTS()
    stub_asr = _StubASR(fixed_text="鹅鹅鹅")

    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=lib,
        fetcher=fetcher,
        player=player,
        asr=stub_asr,  # type: ignore[arg-type]
        tts=stub_tts,  # type: ignore[arg-type]
        llm=spy_llm,  # type: ignore[arg-type]
    )

    pcm = np.full(8000, 0.05, dtype=np.float32)
    result = await sm.handle_audio_utterance(pcm, sample_rate=16000, source="web_ptt")
    assert result["route"] == "fast"
    assert result["action"] == "toddler_utterance"
    assert spy_llm.calls == []  # OpenCode LM Studio untouched!
    assert sm.is_listening_suppressed is True  # Inside 500ms post-speech echo cooldown
    assert Path(result["moment"]["audio_clip_path"]).exists()

    # Dialogue log must be persisted for traceability
    dialogues = await repo.list_dialogues(limit=5)
    assert len(dialogues) == 1
    assert dialogues[0]["transcript"] == "鹅鹅鹅"

    await player.interrupt()


def test_clean_spoken_reply_preserves_full_adult_answer_without_markdown():
    """Prevents adult parenting/knowledge answers from being truncated to 2 short toddler sentences."""
    raw = (
        "<think>思考过程</think>两岁宝宝发脾气是很正常的自我意识发展阶段。\n"
        "- 第一步：大人先保持冷静，蹲下来接纳情绪。\n"
        "- 第二步：给出两个简单选择帮助转移注意力。\n"
        "- 第三步：等情绪平复后再简短说明规则。"
    )
    cleaned = clean_spoken_reply(raw)
    assert "<think>" not in cleaned
    assert "- " not in cleaned
    assert "第一步" in cleaned and "第三步" in cleaned


def test_qwen3_tts_sanitization_and_legacy_engine_migration():
    """Ensures clean punctuation for Qwen3-TTS prosody and automatic migration of removed Kokoro/Edge settings."""
    cleaned = sanitize_tts_text("《咏鹅》~“白毛浮绿水，红掌拨清波！”")
    assert "《" not in cleaned and "“" not in cleaned
    assert "白毛浮绿水，红掌拨清波！" in cleaned

    assert normalize_tts_engine_name("sherpa") == "qwen3"
    assert normalize_tts_engine_name("kokoro") == "qwen3"
    assert normalize_tts_engine_name("edge") == "qwen3"
    assert normalize_tts_engine_name("qwen3") == "qwen3"
    assert normalize_tts_engine_name("cosyvoice") == "cosyvoice"

    # Verify Qwen3TTSEngine speaker case-insensitive resolution & chunking
    chunks = Qwen3TTSEngine._chunk_text("白日依山尽，黄河入海流。欲穷千里目，更上一层楼。", max_chars=18)
    assert len(chunks) == 2
    assert "".join(chunks) == "白日依山尽，黄河入海流。欲穷千里目，更上一层楼。"

    # Adaptive poetic pace: calm poem (~1.86 chars/s) untouched; fast poem (~2.43 chars/s) slowed cleanly
    assert compute_poetic_atempo_ratio("春晓，孟浩然。春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。", 13.46, target_chars_per_sec=1.85) == 1.0
    fast_ratio = compute_poetic_atempo_ratio("咏鹅，骆宾王。鹅鹅鹅，曲项向天歌。白毛浮绿水，红掌拨清波。", 9.47, target_chars_per_sec=1.85)
    assert 0.70 <= fast_ratio <= 0.80
    assert compute_poetic_atempo_ratio("咏鹅，骆宾王。鹅鹅鹅，曲项向天歌。白毛浮绿水，红掌拨清波。", 9.47, target_chars_per_sec=1.7) == 0.7
    assert compute_poetic_atempo_ratio("咏鹅，骆宾王。鹅鹅鹅，曲项向天歌。白毛浮绿水，红掌拨清波。", 4.0) == 0.70


@pytest.mark.asyncio
async def test_player_defaults_to_no_loop_and_enforces_single_channel_interrupt(tmp_path: Path):
    """Prevents default auto-looping and guarantees interrupting playback never overlaps streams."""
    import asyncio

    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    sink = NullAudioSink(simulate_realtime=True)
    player = AudioPlayer(cfg, sink=sink)
    assert player.snapshot.repeat_mode == "off"

    long_pcm = np.zeros(16000 * 2, dtype=np.float32)
    t1 = asyncio.create_task(player.play_tts_pcm(long_pcm, 16000))
    await asyncio.sleep(0.06)
    await player.interrupt()
    await t1

    t2 = asyncio.create_task(player.play_tts_pcm(np.zeros(4000, dtype=np.float32), 16000))
    await t2
    assert sink.max_concurrent_streams == 1


@pytest.mark.asyncio
async def test_filler_noise_ignored_and_poem_recitation_caches_seamlessly(tmp_path: Path):
    """Prevents single-char echo fillers ('嗯') from triggering LLM and verifies poem cache hits."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=True)

    repo = Repository(cfg.db_path)
    lib = MediaLibrary(cfg, repo)
    fetcher = BilibiliFetcher(cfg, repo)
    player = AudioPlayer(cfg, sink=NullAudioSink())
    spy_llm = _SpyLLM()

    class _LoudStubTTS(_StubTTS):
        async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
            self.spoken.append(text)
            self.calls.append((text, speed, poetic))
            # Non-zero signal so disk cache saves the stitched WAV
            return np.full(16000, 0.1, dtype=np.float32), 16000

    stub_tts = _LoudStubTTS()
    stub_asr = _StubASR(fixed_text="嗯。")
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=lib,
        fetcher=fetcher,
        player=player,
        asr=stub_asr,  # type: ignore[arg-type]
        tts=stub_tts,  # type: ignore[arg-type]
        llm=spy_llm,  # type: ignore[arg-type]
    )

    res = await sm.handle_audio_utterance(np.full(8000, 0.05, dtype=np.float32), sample_rate=16000)
    assert res["status"] == "ignored_filler"
    assert spy_llm.calls == []

    # First recitation synthesizes the static poem + a dynamic closing hint and caches static WAV.
    poems = await repo.list_tracks(category="poem")
    deng = next(p for p in poems if p["title"] == "登鹳雀楼")
    await sm.recite_track_via_tts(deng)
    first_call_count = len(stub_tts.calls)
    assert first_call_count >= 2
    assert stub_tts.calls[0][2] is True  # poetic=True

    # Second recitation: static poem is a 0ms cache hit, but the dynamic closing hint is re-synthesized.
    await sm.recite_track_via_tts(deng)
    assert len(stub_tts.calls) == first_call_count + 1
    assert stub_tts.calls[-1][2] is False  # closing hint uses natural speed, not poetic
    assert (cfg.cache_dir / "tts_poems_v2").is_dir()
    assert sum(1 for c in stub_tts.calls[first_call_count:] if c[2] is True) == 0


@pytest.mark.asyncio
async def test_state_machine_ignores_silence_and_unvoiced_single_char_hallucination(tmp_path: Path):
    """Silent PTT or silent-noise ASR hallucination like '我。' must never reach the LLM."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)

    class _CountingASR(_StubASR):
        def __init__(self, fixed_text: str) -> None:
            super().__init__(fixed_text=fixed_text)
            self.calls = 0

        async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
            self.calls += 1
            return self.fixed_text

    repo = Repository(cfg.db_path)
    spy_llm = _SpyLLM()
    stub_asr = _CountingASR(fixed_text="我。")
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=stub_asr,  # type: ignore[arg-type]
        tts=_StubTTS(),  # type: ignore[arg-type]
        llm=spy_llm,  # type: ignore[arg-type]
    )

    silent = await sm.handle_audio_utterance(np.zeros(8000, dtype=np.float32), sample_rate=16000, source="web_ptt")
    assert silent["status"] == "ignored_silence"
    assert stub_asr.calls == 0
    assert spy_llm.calls == []

    # Non-silent noise that still reaches ASR can hallucinate a single unvoiced char; reject it.
    hiss = await sm.handle_audio_utterance(np.full(8000, 0.03, dtype=np.float32), sample_rate=16000, source="web_ptt")
    assert hiss["status"] == "ignored_filler"
    assert stub_asr.calls == 1
    assert spy_llm.calls == []
    assert sm.state == "IDLE"


def test_qwen3_stream_synthesize_uses_single_generation_for_full_reply():
    """Ensures multi-sentence replies keep one prosody/loudness context instead of per-sentence synthesis."""
    cfg = AppConfig()
    engine = Qwen3TTSEngine.__new__(Qwen3TTSEngine)
    engine.config = cfg
    engine.is_ready = True
    engine._cancel_seq = 0
    engine._infer_lock = threading.Lock()
    engine.speaker = "Serena"
    engine._supports_instruct = True
    calls: list[dict] = []

    class _FakeStreamModel:
        def generate_custom_voice_streaming(self, **kwargs):
            calls.append(kwargs)
            yield np.ones(120, dtype=np.float32), 24000, {"is_final": False}
            yield np.ones(120, dtype=np.float32), 24000, {"is_final": True}

    engine._model = _FakeStreamModel()
    long_text = "第一句话在这里。第二句话继续说明！第三句话做个总结？" * 3
    assert engine.can_stream() is True
    assert engine.can_stream(poetic=True) is False
    assert engine.can_stream(speed=0.9) is False

    chunks = list(engine.stream_synthesize(long_text))
    assert len(calls) == 1
    assert calls[0]["text"] == sanitize_tts_text(long_text)
    assert len(chunks) == 2
    assert chunks[0][1] == 24000
    assert chunks[0][0][0] == 0.0  # fade-in on first chunk only
    assert chunks[1][0][-1] == 0.0  # fade-out on final chunk only


def test_qwen3_stream_synthesis_bounds_tokens_penalty_and_truncates_runaway_audio():
    """Missing-EOS runaway/language drift guard: tight token budget + repetition penalty + duration cap."""
    cfg = AppConfig()
    engine = Qwen3TTSEngine.__new__(Qwen3TTSEngine)
    engine.config = cfg
    engine.is_ready = True
    engine._cancel_seq = 0
    engine._infer_lock = threading.Lock()
    engine.speaker = "Serena"
    engine._supports_instruct = True
    engine._supports_stream_repetition_penalty = True
    calls: list[dict] = []

    class _RunawayModel:
        def generate_custom_voice_streaming(self, **kwargs):
            calls.append(kwargs)
            chunk = np.full(24000, 0.1, dtype=np.float32)
            for _ in range(200):
                yield chunk, 24000, {"is_final": False}

    engine._model = _RunawayModel()
    raw_text = "一起来把这首好听的歌听完吧。"
    cleaned = sanitize_tts_text(raw_text)
    chunks = list(engine.stream_synthesize(raw_text))

    assert len(calls) == 1
    assert calls[0]["max_new_tokens"] == estimate_max_new_tokens(cleaned, cap=1536)
    assert calls[0]["max_new_tokens"] <= len(cleaned) * 6 + 16
    assert calls[0]["repetition_penalty"] == 1.1
    total_sec = sum(pcm.size for pcm, _ in chunks) / 24000.0
    assert total_sec <= max_audio_seconds_for_text(cleaned) + 1e-6
    assert total_sec < 20.0

    trimmed = trim_runaway_audio(np.ones(24000 * 60, dtype=np.float32) * 0.1, 24000, raw_text)
    assert trimmed.size <= int(max_audio_seconds_for_text(cleaned) * 24000)


@pytest.mark.asyncio
async def test_speak_uses_single_synthesis_for_consistent_prosody(tmp_path: Path):
    """Ensures fallback TTS engines synthesize the whole reply once instead of pre-splitting sentences."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)

    repo = Repository(cfg.db_path)
    stub_tts = _StubTTS()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=stub_tts,  # type: ignore[arg-type]
        llm=_SpyLLM(),  # type: ignore[arg-type]
    )
    long_reply = (
        "两岁宝宝发脾气是很正常的自我意识发展阶段。"
        "大人先保持冷静蹲下来接纳情绪，给出两个简单选择转移注意力。"
        "等情绪平复后再简短说明规则，宝宝很快就会配合啦。"
    )
    await sm.speak(long_reply)
    assert len(stub_tts.calls) == 1
    assert stub_tts.calls[0][0] == long_reply

    # Belt-and-suspenders guard: speak() never passes <think> blocks to TTS
    await sm.speak("<think>内部思考内容</think>你好呀！")
    assert stub_tts.calls[-1][0] == "你好呀！"


@pytest.mark.asyncio
async def test_speak_streams_one_generation_to_single_output_stream(tmp_path: Path):
    """Ensures streaming TTS keeps full text in one generation and first-audio streaming path is used."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)

    repo = Repository(cfg.db_path)
    sink = NullAudioSink()
    streamed: list[str] = []

    class _StreamingTTS:
        name = "stream"
        is_ready = True
        detail = "stream"

        def can_stream(self, *, poetic: bool = False, speed: float | None = None) -> bool:
            return not poetic

        def stream_synthesize(self, text: str, *, speed=None, poetic=False):
            streamed.append(text)
            yield np.ones(2400, dtype=np.float32) * 0.1, 24000
            yield np.ones(2400, dtype=np.float32) * 0.1, 24000

        async def synthesize(self, text: str, *, speed=None, poetic=False):
            raise AssertionError("streaming path should be used")

    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=sink),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=_StreamingTTS(),  # type: ignore[arg-type]
        llm=_SpyLLM(),  # type: ignore[arg-type]
    )
    long_reply = "第一句话。第二句话！第三句话？"
    duration = await sm.speak(long_reply)
    assert duration > 0.0
    assert streamed == [long_reply]
    assert sink.max_concurrent_streams == 1
    assert sink.total_chunks_written >= 2


@pytest.mark.asyncio
async def test_stream_timeout_surfaces_error_without_long_full_synthesis_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A hung remote TTS stream must fail fast with a clear timeout message, not fall back for another minute."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)
    events: list[tuple[str, dict]] = []

    async def on_event(evt: str, data: dict) -> None:
        events.append((evt, data))

    class _TimeoutStreamTTS:
        name = "qwen3_api"
        is_ready = False
        detail = "timeout"
        last_stream_error = ""

        def can_stream(self, *, poetic: bool = False, speed: float | None = None) -> bool:
            return True

        def stream_synthesize(self, text: str, *, speed=None, poetic=False):
            self.last_stream_error = "ReadTimeout: "
            return iter(())

        async def synthesize(self, text: str, *, speed=None, poetic=False):
            raise AssertionError("timeout stream must not retry full synthesis")

    class _NotReadySystemTTS:
        def __init__(self, config) -> None:
            self.is_ready = False

    monkeypatch.setattr("app.ai.tts.system_tts.SystemTTSEngine", _NotReadySystemTTS)
    repo = Repository(cfg.db_path)
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink(), on_event=on_event),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=_TimeoutStreamTTS(),  # type: ignore[arg-type]
        llm=_SpyLLM(),  # type: ignore[arg-type]
        on_event=on_event,
    )

    dur = await sm.speak("测试超时")
    assert dur == 0.0
    err_events = [data for evt, data in events if evt == "system_error"]
    assert len(err_events) == 1
    assert err_events[0]["code"] == "tts_unreachable"
    assert "超时" in err_events[0]["message"]


@pytest.mark.asyncio
async def test_speak_and_playback_errors_emit_system_error_instead_of_failing_silently(tmp_path: Path):
    """Per project rule: TTS/audio failures must emit visible system_error and reset IDLE."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)

    events: list[tuple[str, dict]] = []

    async def on_event(evt: str, data: dict) -> None:
        events.append((evt, data))

    class _DownRemoteTTS:
        name = "qwen3_api"
        is_ready = False
        detail = "unreachable"

        async def synthesize(self, text: str, *, speed=None, poetic=False):
            raise ConnectionError("All connection attempts failed (192.168.1.10:50080)")

    repo = Repository(cfg.db_path)
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink(), on_event=on_event),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=_DownRemoteTTS(),  # type: ignore[arg-type]
        llm=_SpyLLM(),  # type: ignore[arg-type]
        on_event=on_event,
    )

    dur = await sm.speak("测试一下")
    assert dur == 0.0
    assert sm.state == "IDLE"
    err_events = [data for evt, data in events if evt == "system_error"]
    assert len(err_events) == 1
    assert err_events[0]["code"] == "tts_unreachable"
    assert "语音合成服务未连接" in err_events[0]["message"]


def test_chat_mode_enter_and_exit_phrases_defer_to_llm_tools():
    """Chat enter/exit/dismiss are LLM conversation_control tools; the fast router returns None."""
    enter_phrases = [
        "开启陪聊模式",
        "白猫，开启陪聊模式。",
        "进入陪聊",
        "白猫进入陪聊",
        "打开聊天模式",
        "聊会儿天",
        "聊一会",
        "陪我聊聊天",
        "陪我说说话",
        "我问你一些问题",
        "白猫，问你几个问题",
        "陪我玩会儿",
    ]
    for phrase in enter_phrases:
        assert route_fast_path(phrase, []) is None, phrase

    for phrase in [
        "不聊了",
        "结束陪聊",
        "结束聊天",
        "结束聊天模式",
        "退出陪聊模式",
        "停止陪聊模式",
        "别聊了",
        "睡觉吧",
        "白猫，不聊了。",
        "退下吧",
        "退一下",
        "休息吧",
    ]:
        assert route_fast_path(phrase, []) is None, phrase

    # Ordinary questions containing 聊天 must still fall through to the LLM.
    assert route_fast_path("聊天机器人是什么", []) is None
    assert route_fast_path("聊天机器人怎么工作", []) is None
    assert route_fast_path("别结束陪聊", []) is None

    # Legacy conversation FastAction kinds stay P0 immediate controls for compatibility.
    from app.ai.fast_router import FastAction, action_priority

    assert action_priority(FastAction(kind="conversation_enter_chat")) == 0
    assert action_priority(FastAction(kind="conversation_exit_chat")) == 0
    assert action_priority(FastAction(kind="conversation_dismiss")) == 0


def test_chat_chimes_are_dedicated_and_distinct_from_listen_close():
    from app.audio.chimes import generate_cue

    chat_enter, sr1 = generate_cue("chat_enter")
    chat_exit, sr2 = generate_cue("chat_exit")
    listen, _ = generate_cue("listen")
    close, _ = generate_cue("close")
    assert sr1 == sr2 > 0
    assert chat_enter.size > listen.size  # three-note arpeggio vs two-note prompt
    assert chat_exit.size > close.size
    assert not np.array_equal(chat_enter[: min(chat_enter.size, listen.size)], listen[: min(chat_enter.size, listen.size)])
    assert not np.array_equal(chat_exit[: min(chat_exit.size, close.size)], close[: min(chat_exit.size, close.size)])


class _ConversationToolLLM:
    """Scripted LLM that routes chat enter/exit through the conversation_control tool."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.script = [
            ("enter_chat", "好呀，我们聊聊吧。"),
            ("enter_chat", ""),
            ("exit_chat", ""),
        ]

    async def chat_with_tools(self, user_text: str, **kwargs) -> LLMResponse:
        self.calls.append(user_text)
        action, reply = self.script[len(self.calls) - 1]
        tool_executor = kwargs["tool_executor"]
        res = await tool_executor("conversation_control", {"action": action})
        return LLMResponse(
            reply_text=reply,
            tool_calls=[
                ToolInvocation(
                    name="conversation_control",
                    arguments={"action": action},
                    result=res,
                    round_index=1,
                )
            ],
            model_id="test-model",
            tool_rounds=1,
        )


@pytest.mark.asyncio
async def test_chat_enter_confirmation_and_exit_via_llm_conversation_control(tmp_path: Path):
    """AC-3: chat enter/exit run via the conversation_control tool and merge lifecycle flags."""
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)

    repo = Repository(cfg.db_path)
    tts = _StubTTS()
    llm = _ConversationToolLLM()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
    )

    first = await sm.handle_text_command("开启陪聊模式")
    assert first["route"] == "llm"
    assert first["chat_mode"] is True
    assert first["conversation_mode"] == "chat"
    assert first["conversation_continue"] is True
    assert sm.chat_mode_active is True
    assert tts.spoken == ["好呀，我们聊聊吧。"]
    assert llm.calls == ["开启陪聊模式"]

    # Re-entering in the same chat session keeps state without an extra tool-side confirmation.
    second = await sm.handle_text_command("陪我聊聊天")
    assert second["route"] == "llm"
    assert second["chat_mode"] is True
    assert second["conversation_mode"] == "chat"
    assert second["conversation_continue"] is True
    assert tts.spoken == ["好呀，我们聊聊吧。"]

    exit_res = await sm.handle_text_command("不聊了")
    assert exit_res["route"] == "llm"
    assert exit_res["dismissed"] is True
    assert exit_res["conversation_exit"] is True
    assert exit_res["conversation_continue"] is False
    assert sm.chat_mode_active is False
    assert llm.calls == ["开启陪聊模式", "陪我聊聊天", "不聊了"]
