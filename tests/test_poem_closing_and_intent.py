"""Regression tests for dynamic poem closing hints, LLM-led intent routing, and replay guards."""

# ruff: noqa: E402

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import app.audio.state_machine as state_machine_module
from app.ai.fast_router import (
    FastAction,
    action_priority,
    is_playback_question_or_meta,
    route_fast_path,
)
from app.ai.llm import (
    ACTION_TOOL_NAMES,
    LLM_TOOLS_SCHEMA,
    LLMResponse,
    LMStudioClient,
    ToolInvocation,
    clamp_poem_closing_hint,
)
from app.audio.player import AudioPlayer, NullAudioSink
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary
from app.media.sfx import SfxLibrary


class _StubASR:
    is_ready = True
    detail = "stub"

    def __init__(self, text: str = "") -> None:
        self.text = text

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return self.text


class _LoudTTS:
    name = "stub"
    is_ready = True
    detail = "stub"

    def __init__(self) -> None:
        self.calls: list[tuple[str, float | None, bool]] = []

    async def synthesize(
        self,
        text: str,
        *,
        speed: float | None = None,
        poetic: bool = False,
    ) -> tuple[np.ndarray, int]:
        self.calls.append((text, speed, poetic))
        return np.full(16000, 0.1, dtype=np.float32), 16000


class _PlainLLM:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def probe_models(self) -> list[str]:
        return ["qwen4-35b-a3b"]

    async def chat_with_tools(self, user_text: str, **_: Any) -> LLMResponse:
        self.calls.append(user_text)
        return LLMResponse(reply_text="好的。", model_id="test-model")


class _ClosingHintLLM(_PlainLLM):
    def __init__(
        self,
        hint: str = "这首诗读完啦，宝宝真棒。",
        *,
        delay: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        super().__init__()
        self.hint = hint
        self.delay = delay
        self.error = error
        self.hint_calls: list[tuple[str, str]] = []

    async def generate_poem_closing_hint(
        self, title: str, author: str = "", timeout: float = 4.0
    ) -> str:
        self.hint_calls.append((title, author))
        if self.delay > 0:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.hint


async def _make_sm(
    tmp_path: Path,
    llm: Any,
    *,
    seed_poems: bool = False,
    events: list[tuple[str, dict[str, Any]]] | None = None,
) -> tuple[InteractionStateMachine, Repository, AppConfig, _LoudTTS, AudioPlayer]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=seed_poems)
    repo = Repository(cfg.db_path)
    tts = _LoudTTS()
    player = AudioPlayer(cfg, sink=NullAudioSink())

    async def _on_event(event: str, data: dict[str, Any]) -> None:
        if events is not None:
            events.append((event, data))

    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=player,
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
        on_event=_on_event if events is not None else None,
    )
    return sm, repo, cfg, tts, player


async def _deng_poem(repo: Repository) -> dict[str, Any]:
    poems = await repo.list_tracks(category="poem")
    return next(p for p in poems if p["title"] == "登鹳雀楼")


# ----------------------------------------------------------------------
# AC-1 Dynamic poem closing + static-only cache
# ----------------------------------------------------------------------


def test_fixed_old_poem_closing_sentence_is_removed_from_source():
    source = Path(state_machine_module.__file__).read_text(encoding="utf-8")
    assert "想再听一遍可以说再听一遍" not in source
    assert len(state_machine_module._POEM_CLOSING_FALLBACK_TEMPLATES) >= 4
    assert all(
        "想再听一遍可以说再听一遍" not in tpl
        for tpl in state_machine_module._POEM_CLOSING_FALLBACK_TEMPLATES
    )


@pytest.mark.asyncio
async def test_llm_closing_hint_is_used_and_static_cache_reused_without_closing(tmp_path: Path):
    llm = _ClosingHintLLM(hint="这首诗读完啦，宝宝真棒。")
    sm, repo, cfg, tts, player = await _make_sm(tmp_path, llm, seed_poems=True)
    deng = await _deng_poem(repo)

    await sm.recite_track_via_tts(deng)
    assert llm.hint_calls and llm.hint_calls[0][0] == "登鹳雀楼"
    closing_calls = [c for c in tts.calls if c[0] == "这首诗读完啦，宝宝真棒。"]
    assert len(closing_calls) == 1
    assert closing_calls[0][1] == 1.0 and closing_calls[0][2] is False
    assert all("想再听一遍可以说再听一遍" not in c[0] for c in tts.calls)
    assert any("宝宝真棒" in str(entry["text"]) for entry in sm._recent_tts)

    cache_dir = cfg.cache_dir / "tts_poems_v2"
    cache_files = list(cache_dir.glob("*.wav"))
    assert len(cache_files) == 1
    assert not (cfg.cache_dir / "tts_poems").exists()

    poetic_first = [c for c in tts.calls if c[2] is True]
    assert poetic_first  # static verse synthesis happened on first recitation
    call_count_after_first = len(tts.calls)

    await sm.recite_track_via_tts(deng)
    assert [c for c in tts.calls if c[2] is True] == poetic_first  # verse cache hit
    new_calls = tts.calls[call_count_after_first:]
    assert [c[0] for c in new_calls] == ["这首诗读完啦，宝宝真棒。"]  # only closing re-synthesized
    assert len(list(cache_dir.glob("*.wav"))) == 1
    await player.interrupt()


@pytest.mark.asyncio
async def test_legacy_tts_poems_cache_is_deleted_without_touching_other_media(tmp_path: Path):
    sm, repo, cfg, tts, player = await _make_sm(tmp_path, _PlainLLM(), seed_poems=True)
    old_dir = cfg.cache_dir / "tts_poems"
    old_dir.mkdir(parents=True, exist_ok=True)
    (old_dir / "poem_1_deadbeef.wav").write_bytes(b"legacy")
    keep_file = cfg.cache_dir / "bilibili_cache" / "keep.wav"
    keep_file.parent.mkdir(parents=True, exist_ok=True)
    keep_file.write_bytes(b"keep")

    deng = await _deng_poem(repo)
    await sm.recite_track_via_tts(deng)
    assert not old_dir.exists()
    assert keep_file.exists()
    assert (cfg.cache_dir / "tts_poems_v2").is_dir()
    assert tts.calls  # closing fallback was synthesized
    await player.interrupt()


@pytest.mark.asyncio
async def test_poem_closing_falls_back_to_random_pool_on_missing_or_failing_llm(tmp_path: Path):
    templates = state_machine_module._POEM_CLOSING_FALLBACK_TEMPLATES
    for llm in (_PlainLLM(), _ClosingHintLLM(error=RuntimeError("boom"))):
        sm, repo, cfg, tts, player = await _make_sm(
            tmp_path / type(llm).__name__, llm, seed_poems=True
        )
        deng = await _deng_poem(repo)
        await sm.recite_track_via_tts(deng)
        closing_text = tts.calls[-1][0]
        expected_pool = {
            tpl.format(title="登鹳雀楼", child=cfg.companion.child_name) for tpl in templates
        }
        assert closing_text in expected_pool
        assert "想再听一遍可以说再听一遍" not in closing_text
        await player.interrupt()

    # The fallback picks different entries instead of always repeating one sentence.
    sm, _, _, _, _ = await _make_sm(tmp_path / "variety", _PlainLLM(), seed_poems=True)
    seen: list[str] = []
    original_choice = state_machine_module.random.choice
    try:
        for idx in range(4):
            state_machine_module.random.choice = lambda seq, i=idx: seq[i]  # type: ignore[assignment]
            seen.append(sm._poem_closing_fallback("咏鹅"))
    finally:
        state_machine_module.random.choice = original_choice  # type: ignore[assignment]
    assert len(set(seen)) >= 4


@pytest.mark.asyncio
async def test_slow_llm_closing_hint_times_out_to_fallback_without_blocking_poem(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(state_machine_module, "_POEM_CLOSING_WAIT_TIMEOUT_SEC", 0.05)
    llm = _ClosingHintLLM(hint="迟到的收尾", delay=3.0)
    sm, repo, cfg, tts, player = await _make_sm(tmp_path, llm, seed_poems=True)
    deng = await _deng_poem(repo)

    t0 = time.monotonic()
    await sm.recite_track_via_tts(deng)
    elapsed = time.monotonic() - t0
    assert elapsed < 1.5
    closing_text = tts.calls[-1][0]
    expected_pool = {
        tpl.format(title="登鹳雀楼", child=cfg.companion.child_name)
        for tpl in state_machine_module._POEM_CLOSING_FALLBACK_TEMPLATES
    }
    assert closing_text in expected_pool
    assert closing_text != "迟到的收尾"
    await player.interrupt()


@pytest.mark.asyncio
async def test_generate_poem_closing_hint_uses_no_tools_and_returns_empty_on_failure():
    cfg = AppConfig()
    cfg.llm.model = "test-model"
    client = LMStudioClient(cfg)
    requests: list[dict[str, Any]] = []

    class _Completions:
        def __init__(self, fail: bool = False, content: str = "这首诗读完啦，宝宝真棒！") -> None:
            self.fail = fail
            self.content = content

        async def create(self, **kwargs: Any):
            requests.append(kwargs)
            if self.fail:
                raise RuntimeError("llm offline")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))]
            )

    client._client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))  # type: ignore[assignment]
    hint = await client.generate_poem_closing_hint("咏鹅", "骆宾王")
    assert hint == "这首诗读完啦，宝宝真棒！"
    assert updates_has_no_tools(requests[0])
    assert requests[0]["messages"][0]["role"] == "system"
    assert "40" in requests[0]["messages"][0]["content"]
    assert "骆宾王" in requests[0]["messages"][1]["content"]

    empty_hint = await _hint_with_completions(client, _Completions(content="   "))
    assert empty_hint == ""

    failed_hint = await _hint_with_completions(client, _Completions(fail=True))
    assert failed_hint == ""

    long_hint = clamp_poem_closing_hint("这是一句非常非常长的收尾提示语" * 10)
    assert len(long_hint) <= 40


def updates_has_no_tools(request: dict[str, Any]) -> bool:
    return "tools" not in request and "tool_choice" not in request


async def _hint_with_completions(client: LMStudioClient, completions: Any) -> str:
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=completions))  # type: ignore[assignment]
    return await client.generate_poem_closing_hint("咏鹅", "骆宾王")


# ----------------------------------------------------------------------
# AC-2 / AC-4 Strict fast router + replay guard
# ----------------------------------------------------------------------


def test_fast_router_whitelist_and_playback_question_guard():
    tracks = [
        {
            "id": 1,
            "title": "咏鹅",
            "category": "poem",
            "lyrics_text": "鹅，鹅，鹅，曲项向天歌。",
            "is_blacklisted": False,
        }
    ]
    assert is_playback_question_or_meta("再听一遍？") is True
    assert is_playback_question_or_meta("再听一遍是什么意思") is True
    assert is_playback_question_or_meta("为什么说再听一遍") is True
    assert is_playback_question_or_meta("再听一遍") is False
    assert is_playback_question_or_meta("帮我再听一遍刚才那首") is False

    for phrase in (
        "再听一遍？",
        "再听一遍是什么意思",
        "为什么说再听一遍",
        "放一首小燕子",
        "念咏鹅",
        "开始磨耳朵",
        "本周歌单",
        "今天星期几",
        "现在几点",
        "学大象叫",
        "玩猜动物游戏",
        "开始录音",
        "录完了",
        "开启陪聊模式",
        "结束陪聊",
        "退下吧",
        "播放五月天的歌",
    ):
        assert route_fast_path(phrase, tracks) is None, phrase

    assert route_fast_path("再听一遍", tracks).params["action"] == "replay"
    assert route_fast_path("白猫，再听一遍。", tracks).params["action"] == "replay"
    assert route_fast_path("重播", tracks).params["action"] == "replay"
    assert route_fast_path("再念一遍", tracks).params["action"] == "replay"
    assert route_fast_path("暂停", tracks).params["action"] == "pause"
    assert route_fast_path("下一首", tracks).params["action"] == "next"
    assert route_fast_path("关闭循环", tracks).params["action"] == "repeat_off"
    assert route_fast_path("声音大一点", tracks).params["action"] == "volume_up"
    assert route_fast_path("放吧", tracks, has_pending_action=True).kind == "confirm_pending_action"
    assert route_fast_path("算了", tracks, has_pending_action=True).kind == "cancel_pending_action"
    assert route_fast_path("继续播放刚才的音乐", tracks).kind == "resume_suspended_media"
    utter = route_fast_path("鹅鹅鹅", tracks, speaker_kind="toddler")
    assert utter is not None and utter.kind == "toddler_utterance"
    assert action_priority(FastAction(kind="playback_control")) == 0


@pytest.mark.asyncio
async def test_llm_playback_control_replay_is_rejected_for_question_but_allowed_for_imperative(tmp_path: Path):
    sm, _, cfg, _, player = await _make_sm(tmp_path, _PlainLLM(), seed_poems=False)
    replay_calls: list[int] = []

    async def _spy_replay() -> None:
        replay_calls.append(1)

    player.replay_current = _spy_replay  # type: ignore[method-assign]

    for transcript in ("再听一遍是什么意思", "为什么说再听一遍", "再听一遍？"):
        res = await sm._execute_llm_tool(
            "playback_control",
            {"action": "replay"},
            transcript=transcript,
            raw_pcm=None,
            sample_rate=16000,
        )
        assert res["ok"] is False
        assert res["reason"] == "not_explicit_playback_command"
        assert "直接用中文口语回答" in res["hint"]
    assert replay_calls == []

    allowed = await sm._execute_llm_tool(
        "playback_control",
        {"action": "replay"},
        transcript="帮我再听一遍刚才那首",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert allowed["ok"] is True
    assert allowed["action"] == "replay"
    assert len(replay_calls) == 1


@pytest.mark.asyncio
async def test_llm_question_turn_calling_replay_is_refused_and_answered_in_text(tmp_path: Path):
    class _ReplayQuestionLLM:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def chat_with_tools(self, user_text: str, **kwargs: Any) -> LLMResponse:
            self.calls.append(user_text)
            res = await kwargs["tool_executor"]("playback_control", {"action": "replay"})
            return LLMResponse(
                reply_text="“再听一遍”就是再把刚才那首诗念一次的意思呀。",
                tool_calls=[
                    ToolInvocation(
                        name="playback_control",
                        arguments={"action": "replay"},
                        result=res,
                        round_index=1,
                    )
                ],
                model_id="test-model",
                tool_rounds=1,
            )

    sm, _, _, tts, player = await _make_sm(tmp_path, _ReplayQuestionLLM(), seed_poems=False)
    replay_calls: list[int] = []

    async def _spy_replay() -> None:
        replay_calls.append(1)

    player.replay_current = _spy_replay  # type: ignore[method-assign]

    res = await sm.handle_text_command("再听一遍是什么意思")
    assert res["route"] == "llm"
    assert replay_calls == []
    assert res["tools"][0]["result"]["ok"] is False
    assert "再听一遍" in res["reply"]
    assert tts.calls and "意思" in tts.calls[-1][0]


# ----------------------------------------------------------------------
# AC-3 LLM-led intent routing and new action tools
# ----------------------------------------------------------------------


def test_new_action_tools_are_registered_and_prompt_guards_are_present():
    schemas = {tool["function"]["name"]: tool["function"] for tool in LLM_TOOLS_SCHEMA}
    for name in ("stop_recording_mode", "stop_animal_game", "conversation_control"):
        assert name in schemas
        assert name in ACTION_TOOL_NAMES
    conv_enum = schemas["conversation_control"]["parameters"]["properties"]["action"]["enum"]
    assert conv_enum == ["enter_chat", "exit_chat", "dismiss"]

    playback_desc = schemas["playback_control"]["description"]
    assert "提问" in playback_desc
    assert "禁止调用任何 playback_control" in playback_desc
    action_desc = schemas["playback_control"]["parameters"]["properties"]["action"]["description"]
    assert "replay 仅当用户明确要求重播当前内容" in action_desc

    prompt = LMStudioClient(AppConfig())._build_system_prompt()
    for keyword in (
        "stop_recording_mode",
        "stop_animal_game",
        "conversation_control",
        "play_weekly_playlist",
        "prefer_mode='tts'",
        "禁止调用任何播放控制工具",
        "提问、引用或讨论“再听一遍”",
    ):
        assert keyword in prompt, keyword


@pytest.mark.asyncio
async def test_natural_language_actions_enter_llm_path_and_execute_tools(tmp_path: Path):
    calls: list[str] = []

    class _CaptureLLM:
        async def chat_with_tools(self, user_text: str, **_: Any) -> LLMResponse:
            calls.append(user_text)
            return LLMResponse(reply_text="好的，我明白了。", model_id="test-model")

    sm, _, _, _, _ = await _make_sm(tmp_path, _CaptureLLM(), seed_poems=False)
    phrases = [
        "放一首小燕子",
        "念咏鹅",
        "开始磨耳朵",
        "学大象叫",
        "录完了",
        "开启陪聊模式",
        "不聊了",
        "退下吧",
        "今天星期几",
        "现在几点",
        "猜猜我是谁",
    ]
    for phrase in phrases:
        res = await sm.handle_text_command(phrase)
        assert res["route"] == "llm", phrase
    assert calls == phrases


@pytest.mark.asyncio
async def test_new_llm_tools_execute_state_changes(tmp_path: Path):
    events: list[tuple[str, dict[str, Any]]] = []
    llm = _PlainLLM()
    sm, repo, cfg, _, player = await _make_sm(
        tmp_path, llm, seed_poems=False, events=events
    )

    # stop_recording_mode saves a moment and returns to IDLE.
    await sm.start_recording_mode(announce=False)
    assert sm.state == "RECORDING_CLIP"
    rec_res = await sm._execute_llm_tool(
        "stop_recording_mode",
        {},
        transcript="录完了",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert rec_res["ok"] is True and rec_res["saved"] is True
    assert rec_res["moment"]["id"]
    assert sm.state == "IDLE"

    # stop_animal_game stops an active game.
    sm.animal_game.active = True
    stop_game = await sm._execute_llm_tool(
        "stop_animal_game",
        {},
        transcript="不玩了",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert stop_game["ok"] is True
    assert stop_game["action"] == "animal_game_stop"
    assert sm.animal_game.active is False

    # conversation_control enter/exit/dismiss.
    enter = await sm._execute_llm_tool(
        "conversation_control",
        {"action": "enter_chat"},
        transcript="开启陪聊模式",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert enter["ok"] is True and enter["chat_mode"] is True
    assert enter["conversation_mode"] == "chat"
    assert sm.chat_mode_active is True and sm.follow_up_active is True

    exit_res = await sm._execute_llm_tool(
        "conversation_control",
        {"action": "exit_chat"},
        transcript="不聊了",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert exit_res["ok"] is True and exit_res["dismissed"] is True
    assert exit_res["conversation_exit"] is True
    assert sm.chat_mode_active is False

    cfg.companion.continuous_conversation_enabled = True
    dismiss = await sm._execute_llm_tool(
        "conversation_control",
        {"action": "dismiss"},
        transcript="退下吧",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert dismiss["ok"] is True and dismiss["dismissed"] is True
    assert dismiss["conversation_continue"] is False
    assert cfg.companion.continuous_conversation_enabled is False
    saved = await repo.get_all_settings()
    assert saved["continuous_conversation_enabled"] is False
    assert any(
        evt == "settings_updated"
        and data.get("settings", {}).get("continuous_conversation_enabled") is False
        for evt, data in events
    )
    await player.interrupt()


@pytest.mark.asyncio
async def test_llm_conversation_control_flags_merge_to_top_level_and_continue_policy(tmp_path: Path):
    events: list[tuple[str, dict[str, Any]]] = []

    class _ConversationLLM:
        def __init__(self) -> None:
            self.actions = iter(["enter_chat", "exit_chat"])
            self.calls: list[str] = []

        async def chat_with_tools(self, user_text: str, **kwargs: Any) -> LLMResponse:
            self.calls.append(user_text)
            action = next(self.actions)
            res = await kwargs["tool_executor"]("conversation_control", {"action": action})
            return LLMResponse(
                reply_text="" if action == "exit_chat" else "好呀，我们聊聊天。",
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

    sm, _, _, _, _ = await _make_sm(
        tmp_path, _ConversationLLM(), seed_poems=False, events=events
    )
    enter_res = await sm.handle_text_command("开启陪聊模式")
    assert enter_res["route"] == "llm"
    assert enter_res["chat_mode"] is True
    assert enter_res["conversation_mode"] == "chat"
    assert enter_res["conversation_continue"] is True
    assert sm.chat_mode_active is True

    exit_res = await sm.handle_text_command("结束陪聊")
    assert exit_res["route"] == "llm"
    assert exit_res["dismissed"] is True
    assert exit_res["conversation_exit"] is True
    assert exit_res["conversation_continue"] is False
    assert sm.chat_mode_active is False
    assert sm.follow_up_active is False


@pytest.mark.asyncio
async def test_animal_sfx_and_game_tools_work_via_llm(tmp_path: Path):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    for aid in ("dog", "cat"):
        import wave

        p = cfg.sfx_animals_dir / f"{aid}.mp3"
        samples = (np.sin(np.linspace(0, 30, 8000)) * 4000).astype(np.int16)
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(samples.tobytes())

    sm, _, _, _, player = await _make_sm(tmp_path, _PlainLLM(), seed_poems=False)
    sfx = SfxLibrary(cfg)
    animal = sfx.match_animal("小狗")
    assert animal is not None and animal["id"] == "dog"

    sfx_res = await sm._execute_llm_tool(
        "play_animal_sfx",
        {"animal": "小狗"},
        transcript="学小狗叫",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert sfx_res["ok"] is True
    assert sfx_res["animal"] == "dog"

    game_res = await sm._execute_llm_tool(
        "start_animal_game",
        {},
        transcript="猜猜我是谁",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert game_res["ok"] is True
    stop_res = await sm._execute_llm_tool(
        "stop_animal_game",
        {},
        transcript="不玩了",
        raw_pcm=None,
        sample_rate=16000,
    )
    assert stop_res["ok"] is True and stop_res["action"] == "animal_game_stop"
    await player.interrupt()
