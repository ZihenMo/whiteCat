"""Verify agent brain upgrade: dynamic clock, speaker-isolated history, tool loop, info tools, and trace logs."""

# ruff: noqa: E402

from __future__ import annotations

import base64
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import httpx
import numpy as np
import pytest

from app.ai.agent_tools import fetch_weather, parse_bing_results, parse_ddg_results, web_search
from app.ai.fast_router import route_fast_path
from app.ai.llm import LLM_TOOLS_SCHEMA, LLMResponse, LMStudioClient, ToolInvocation
from app.ai.time_context import (
    format_date_reference,
    format_date_reply,
    format_lunar_for_prompt,
    format_time_reply,
    weekday_zh,
)
from app.audio.player import AudioPlayer, NullAudioSink
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary


def _tc(call_id: str, name: str, args: dict) -> SimpleNamespace:
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)),
    )


def _resp(
    content: str = "",
    tool_calls: list | None = None,
    *,
    reasoning_content: str = "",
    finish_reason: str = "stop",
) -> SimpleNamespace:
    message = SimpleNamespace(
        content=content,
        tool_calls=tool_calls or [],
        reasoning_content=reasoning_content,
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)]
    )


class _FakeCompletions:
    def __init__(self, responses: list) -> None:
        self._responses = list(responses)
        self.requests: list[dict] = []

    async def create(self, **kwargs):
        self.requests.append(kwargs)
        if not self._responses:
            raise AssertionError("unexpected extra LLM request")
        return self._responses.pop(0)


class _FakeOpenAI:
    def __init__(self, responses: list) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions(responses))


def _make_client(*responses, **cfg_updates):
    cfg = AppConfig()
    cfg.llm.model = "test-model"
    cfg.llm.disable_thinking = True
    for key, value in cfg_updates.items():
        setattr(cfg.llm, key, value)
    client = LMStudioClient(cfg)
    fake = _FakeOpenAI(responses)
    client._client = fake  # type: ignore[assignment]
    return client, fake.chat.completions


class _StubTTS:
    name = "stub"
    is_ready = True
    detail = "stub"

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        self.spoken.append(text)
        return np.zeros(1600, dtype=np.float32), 16000


class _StubASR:
    is_ready = True
    detail = "stub"

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return ""


@pytest.mark.asyncio
async def test_agent_prompt_injects_local_clock_and_feeds_tool_results(monkeypatch):
    monkeypatch.setattr(
        "app.ai.llm.format_now_for_prompt",
        lambda now=None: "2026年12月28日 星期一 23:05（UTC+08:00）",
    )
    executed: list[tuple[str, dict]] = []

    async def executor(name: str, args: dict) -> dict:
        executed.append((name, args))
        return {"ok": True, "summary": "上海今天晴，最高12°C"}

    client, fake = _make_client(
        _resp(tool_calls=[_tc("call_1", "get_weather", {"city": "上海", "days": 2})]),
        _resp(content="上海今天晴，最高12度，适合出门。"),
    )
    resp = await client.chat_with_tools(
        "今天天气怎么样",
        speaker_hint="声学说话人识别：成年人",
        speaker_kind="adult",
        tool_executor=executor,
    )

    assert resp.reply_text == "上海今天晴，最高12度，适合出门。"
    assert resp.used_fallback is False
    assert resp.tool_rounds == 1
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "get_weather"
    assert resp.tool_calls[0].result == {"ok": True, "summary": "上海今天晴，最高12°C"}
    assert executed == [("get_weather", {"city": "上海", "days": 2})]

    assert len(fake.requests) == 2
    first_messages = fake.requests[0]["messages"]
    system_text = "\n".join(m["content"] for m in first_messages if m["role"] == "system")
    assert "2026年12月28日 星期一 23:05" in system_text
    assert "当前本地时间" in system_text
    assert "日期参照" in system_text
    assert "农历" in system_text
    assert "不要凭记忆猜测" in system_text
    assert "get_weather" in system_text
    assert fake.requests[0]["tools"]

    second_messages = fake.requests[1]["messages"]
    assistant_tool = next(
        m for m in second_messages if m["role"] == "assistant" and m.get("tool_calls")
    )
    assert assistant_tool["tool_calls"][0]["function"]["name"] == "get_weather"
    tool_msg = next(m for m in second_messages if m["role"] == "tool")
    assert tool_msg["tool_call_id"] == "call_1"
    assert "上海今天晴" in tool_msg["content"]


@pytest.mark.asyncio
async def test_action_tool_runs_once_without_extra_llm_round():
    executed: list[str] = []

    async def executor(name: str, args: dict) -> dict:
        executed.append(name)
        return {"ok": True, "title": "小燕子"}

    client, fake = _make_client(
        _resp(content="", tool_calls=[_tc("call_a", "play_track", {"query": "小燕子"})])
    )
    resp = await client.chat_with_tools("放小燕子", tool_executor=executor, speaker_kind="adult")

    assert executed == ["play_track"]
    assert len(fake.requests) == 1
    assert resp.reply_text == ""
    assert resp.tool_calls[0].name == "play_track"
    assert resp.tool_rounds == 1


@pytest.mark.asyncio
async def test_tool_exception_is_fed_back_and_round_cap_forces_text_answer():
    executed: list[str] = []

    async def flaky(name: str, args: dict) -> dict:
        executed.append(name)
        raise RuntimeError("network down")

    client, fake = _make_client(
        _resp(tool_calls=[_tc("c1", "web_search", {"query": "今天新闻"})]),
        _resp(content="抱歉，刚才没查到最新消息。"),
    )
    resp = await client.chat_with_tools("今天有什么新闻", tool_executor=flaky)
    assert executed == ["web_search"]
    assert resp.reply_text == "抱歉，刚才没查到最新消息。"
    assert resp.tool_calls[0].result == {"ok": False, "error": "network down"}
    assert "network down" in fake.requests[1]["messages"][-1]["content"]

    calls: list[str] = []

    async def executor(name: str, args: dict) -> dict:
        calls.append(name)
        return {"ok": True, "summary": "still searching"}

    client2, fake2 = _make_client(
        _resp(tool_calls=[_tc("c1", "web_search", {"query": "a"})]),
        _resp(tool_calls=[_tc("c2", "web_search", {"query": "b"})]),
        _resp(content="我目前只查到这些信息。"),
        tool_max_rounds=2,
    )
    resp2 = await client2.chat_with_tools("查一下", tool_executor=executor)
    assert calls == ["web_search", "web_search"]
    assert len(fake2.requests) == 3
    assert "tools" not in fake2.requests[2]
    assert resp2.reply_text == "我目前只查到这些信息。"
    assert resp2.tool_rounds == 2
    assert any(
        m["role"] == "system" and "上限" in m["content"]
        for m in fake2.requests[2]["messages"]
    )

    async def ok_exec(name: str, args: dict) -> dict:
        return {"ok": True, "summary": "晴"}

    client3, _ = _make_client(
        _resp(tool_calls=[_tc("c1", "get_weather", {"city": "上海"})]),
        _resp(content=""),
        tool_max_rounds=1,
    )
    resp3 = await client3.chat_with_tools("今天天气", tool_executor=ok_exec)
    assert resp3.used_fallback is True
    assert "暂时没查到" in resp3.reply_text


def test_llm_prompt_and_play_track_schema_require_explicit_artist_song_execution():
    cfg = AppConfig()
    client = LMStudioClient(cfg)
    prompt = client._build_system_prompt()
    assert "青花" in prompt and "青花瓷" in prompt
    assert "不要用相似歌曲/歌手替换" in prompt
    assert "不要过早或反复反问确认" in prompt
    assert "讲故事" in prompt and "300到600字" in prompt
    assert "play_track(category='story')" in prompt
    assert "绝不能改播儿歌或歌曲" in prompt

    play_schema = next(
        tool["function"] for tool in LLM_TOOLS_SCHEMA if tool["function"]["name"] == "play_track"
    )
    desc = play_schema["description"]
    assert "青花" in desc and "青花瓷" in desc
    assert "直接调用" in desc
    assert "不要过早或反复反问确认" in desc
    assert "category 必填且是硬约束" in desc
    props = play_schema["parameters"]["properties"]
    assert "force_online" not in props
    assert "try_another_version" not in props
    assert play_schema["parameters"]["required"] == ["query", "category"]
    assert "manage_track(switch_version)" in desc


@pytest.mark.asyncio
async def test_story_request_keeps_long_reply_and_uses_non_thinking_budget():
    cfg = AppConfig()
    client = LMStudioClient(cfg)
    story = "从前有一只小兔子，它住在大森林里。" * 30
    assert len(story) > 320
    fake = _FakeOpenAI([_resp(content=story)])
    client._client = fake  # type: ignore[assignment]

    resp = await client.chat_with_tools("讲一点长一点的故事。", speaker_kind="adult")

    assert resp.reply_text
    assert len(resp.reply_text) > 320
    assert resp.reply_text.endswith("。")
    assert fake.chat.completions.requests[0]["max_tokens"] >= 768


@pytest.mark.asyncio
async def test_dialogue_history_isolated_by_speaker_and_injected_in_order(tmp_path, monkeypatch):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    await repo.log_dialogue(
        source="ptt:adult",
        transcript="今天星期几",
        route="fast:datetime",
        reply_text="今天是2026年12月28日，星期一。",
    )
    await repo.log_dialogue(
        source="ptt:adult",
        transcript="讲个笑话",
        route="llm",
        reply_text="从前有一只小猫。",
    )
    await repo.log_dialogue(
        source="ptt:toddler",
        transcript="鹅鹅鹅",
        route="llm",
        reply_text="宝宝真棒！",
    )
    await repo.log_dialogue(
        source="ptt:adult",
        transcript="慢请求",
        route="llm",
        reply_text="刚才本地模型响应有点慢",
        used_fallback=True,
    )
    await repo.log_dialogue(
        source="ptt:adult",
        transcript="暂停",
        route="fast:playback_control",
        reply_text="pause",
    )

    adult_hist = await repo.list_dialogue_history(speaker_kind="adult", limit_turns=5)
    assert [h["transcript"] for h in adult_hist] == ["今天星期几", "讲个笑话"]
    toddler_hist = await repo.list_dialogue_history(speaker_kind="toddler", limit_turns=5)
    assert [h["transcript"] for h in toddler_hist] == ["鹅鹅鹅"]
    limited = await repo.list_dialogue_history(speaker_kind="adult", limit_turns=1)
    assert [h["transcript"] for h in limited] == ["讲个笑话"]

    monkeypatch.setattr(
        "app.ai.llm.format_now_for_prompt",
        lambda now=None: "2026年12月29日 星期二 08:00（UTC+08:00）",
    )
    client, fake = _make_client(_resp(content="明天是2026年12月30日，星期三。"))
    resp = await client.chat_with_tools("那明天呢？", speaker_kind="adult", history=adult_hist)

    messages = fake.requests[0]["messages"]
    pairs = [(m["role"], m["content"]) for m in messages]
    assert ("user", "今天星期几") in pairs
    assert ("assistant", "今天是2026年12月28日，星期一。") in pairs
    assert ("user", "讲个笑话") in pairs
    assert all("鹅鹅鹅" not in (m["content"] or "") for m in messages)
    assert messages[-1] == {"role": "user", "content": "那明天呢？"}
    assert resp.history_turns == 2


def test_fast_router_answers_date_and_time_without_llm():
    fixed = datetime(2026, 12, 28, 23, 5)
    assert weekday_zh(fixed) == "星期一"
    assert format_date_reply(fixed) == "今天是2026年12月28日，星期一。"
    assert format_time_reply(fixed) == "现在是晚上11点5分。"
    ref = format_date_reference(fixed)
    assert "昨天：2026年12月27日 星期日" in ref
    assert "今天：2026年12月28日 星期一" in ref
    assert "明天：2026年12月29日 星期二" in ref
    assert "后天：2026年12月30日 星期三" in ref
    assert format_lunar_for_prompt(datetime(2026, 12, 29)) == "农历：丙午年（马年）冬月廿一"

    act = route_fast_path("白猫，今天星期几？", [], now=fixed)
    assert act is not None and act.kind == "datetime"
    assert act.params["reply"] == "今天是2026年12月28日，星期一。"

    act2 = route_fast_path("现在几点了呀", [], now=fixed)
    assert act2 is not None and act2.kind == "datetime"
    assert "晚上11点5分" in act2.params["reply"]

    act3 = route_fast_path("明天几号", [], now=fixed)
    assert act3 is not None and "2026年12月29日" in act3.params["reply"]
    assert "星期二" in act3.params["reply"]

    act4 = route_fast_path("今天是什么日期", [], now=fixed)
    assert act4 is not None and "2026年12月28日" in act4.params["reply"]
    act5 = route_fast_path("今年是哪一年", [], now=fixed)
    assert act5 is not None and act5.params["reply"] == "今年是2026年。"
    act6 = route_fast_path("今天农历几号", [], now=fixed)
    assert act6 is not None and "冬月二十" in act6.params["reply"]
    act7 = route_fast_path("今年是什么生肖", [], now=fixed)
    assert act7 is not None and "马" in act7.params["reply"]

    assert route_fast_path("今天天气怎么样", [], now=fixed) is None
    assert route_fast_path("今天吃什么", [], now=fixed) is None
    assert route_fast_path("现在时间不够", [], now=fixed) is None


@pytest.mark.asyncio
async def test_state_machine_datetime_fast_path_zero_llm_calls_and_logs_route(tmp_path):
    class _SpyLLM:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def chat_with_tools(self, user_text: str, **kwargs) -> LLMResponse:
            self.calls.append(user_text)
            raise AssertionError("LLM should not be called for date fast path")

    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    spy = _SpyLLM()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=_StubTTS(),  # type: ignore[arg-type]
        llm=spy,  # type: ignore[arg-type]
    )

    res = await sm.handle_text_command("今天星期几")
    assert res["route"] == "fast"
    assert res["action"] == "datetime"
    assert "星期" in res["reply"]
    assert spy.calls == []

    logs = await repo.list_dialogues(limit=5)
    assert logs[0]["route"] == "fast:datetime"
    assert logs[0]["reply_text"] == res["reply"]
    assert logs[0]["speaker_kind"] == "unknown"


@pytest.mark.asyncio
async def test_state_machine_wires_tool_executor_and_persists_tool_trace(tmp_path):
    class _ToolLLM:
        def __init__(self) -> None:
            self.speaker_kind = ""
            self.history: list = []

        async def chat_with_tools(
            self,
            user_text: str,
            *,
            speaker_hint: str = "",
            speaker_kind: str = "",
            history: list | None = None,
            tool_executor=None,
        ) -> LLMResponse:
            self.speaker_kind = speaker_kind
            self.history = list(history or [])
            result = await tool_executor("get_local_status", {})  # type: ignore[misc]
            return LLMResponse(
                reply_text="本周歌单已经准备好了。",
                tool_calls=[
                    ToolInvocation(
                        name="get_local_status",
                        arguments={},
                        result=result,
                        round_index=1,
                        elapsed_ms=5,
                    )
                ],
                model_id="fake-agent",
                tool_rounds=1,
                history_turns=len(self.history),
            )

    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=True)
    repo = Repository(cfg.db_path)
    llm = _ToolLLM()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=_StubTTS(),  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
    )

    res = await sm.handle_text_command("现在家里都有哪些歌可以听")
    assert res["route"] == "llm"
    assert res["speaker"] == "adult"
    assert llm.speaker_kind == "adult"
    tool_result = res["tools"][0]["result"]
    assert tool_result["ok"] is True
    assert tool_result["weekly_playlist"]["count"] == len(tool_result["weekly_playlist"]["titles"])
    assert "playback" in tool_result and "today" in tool_result

    logs = await repo.list_dialogues(limit=5)
    assert logs[0]["model_id"] == "fake-agent"
    assert logs[0]["tool_calls"][0]["name"] == "get_local_status"
    assert logs[0]["tool_calls"][0]["result"]["ok"] is True
    assert logs[0]["meta"]["tool_rounds"] == 1


@pytest.mark.asyncio
async def test_weather_tool_uses_geocoding_and_returns_chinese_summary():
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "geocoding-api.open-meteo.com" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "上海",
                            "admin1": "上海市",
                            "latitude": 31.23,
                            "longitude": 121.47,
                        }
                    ]
                },
            )
        if "api.open-meteo.com/v1/forecast" in url:
            return httpx.Response(
                200,
                json={
                    "current": {
                        "temperature_2m": 8.5,
                        "apparent_temperature": 6.0,
                        "relative_humidity_2m": 60,
                        "weather_code": 0,
                        "wind_speed_10m": 10,
                    },
                    "daily": {
                        "time": ["2026-12-29", "2026-12-30"],
                        "weather_code": [0, 61],
                        "temperature_2m_max": [12, 10],
                        "temperature_2m_min": [3, 5],
                        "precipitation_probability_max": [10, 70],
                    },
                },
            )
        raise AssertionError(f"unexpected request: {url}")

    data = await fetch_weather(
        "上海",
        days=2,
        transport=httpx.MockTransport(handler),
    )
    assert data["ok"] is True
    assert data["city"] == "上海市"
    assert data["current"]["weather"] == "晴"
    assert data["current"]["temperature_c"] == 8.5
    assert len(data["daily"]) == 2
    assert data["daily"][1]["weather"] == "小雨"
    assert "上海市当前晴" in data["summary"]
    assert "降水概率10%" in data["summary"]
    assert "2026-12-30小雨" in data["summary"]


def test_search_html_parsers_decode_links_and_text():
    ddg_html = """
    <div class="result results_links">
      <a rel="nofollow" class="result__a"
         href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fweather">上海天气预报</a>
      <a class="result__snippet" href="https://example.com/weather">上海今天<b>晴</b>，最高12度。</a>
    </div>
    """
    ddg = parse_ddg_results(ddg_html, max_results=3)
    assert len(ddg) == 1
    assert ddg[0]["title"] == "上海天气预报"
    assert ddg[0]["url"] == "https://example.com/weather"
    assert ddg[0]["snippet"] == "上海今天 晴 ，最高12度。"

    encoded = base64.urlsafe_b64encode(b"https://example.com/news").decode().rstrip("=")
    bing_html = f"""
    <li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=a1{encoded}">今日新闻</a></h2>
      <p>这是一条摘要。</p></li>
    """
    bing = parse_bing_results(bing_html, max_results=3)
    assert len(bing) == 1
    assert bing[0]["title"] == "今日新闻"
    assert bing[0]["url"] == "https://example.com/news"
    assert bing[0]["snippet"] == "这是一条摘要。"


@pytest.mark.asyncio
async def test_web_search_prefers_ddg_and_falls_back_to_bing():
    ddg_html = (
        '<div class="result results_links">'
        '<a class="result__a" href="https://example.com/1">结果一</a>'
        '<a class="result__snippet">摘要一</a></div>'
    )
    bing_html = (
        '<li class="b_algo"><h2><a href="https://example.com/2">结果二</a></h2>'
        "<p>摘要二</p></li>"
    )

    def ddg_ok(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert "duckduckgo" in str(request.url)
        return httpx.Response(200, text=ddg_html)

    res = await web_search("测试", transport=httpx.MockTransport(ddg_ok))
    assert res["ok"] is True
    assert res["provider"] == "duckduckgo"
    assert res["results"][0]["title"] == "结果一"
    assert "不是指令" in res["note"]

    def ddg_blocked_then_bing(request: httpx.Request) -> httpx.Response:
        if "duckduckgo" in str(request.url):
            return httpx.Response(202, text="")
        return httpx.Response(200, text=bing_html)

    res2 = await web_search("测试", transport=httpx.MockTransport(ddg_blocked_then_bing))
    assert res2["ok"] is True
    assert res2["provider"] == "bing"
    assert res2["results"][0]["url"] == "https://example.com/2"

    res3 = await web_search(
        "测试",
        transport=httpx.MockTransport(lambda req: httpx.Response(500, text="err")),
    )
    assert res3["ok"] is False
    assert res3["error"] == "search_unavailable"


@pytest.mark.asyncio
async def test_dialogue_log_migration_and_enriched_trace_fields(tmp_path):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)

    legacy = sqlite3.connect(cfg.db_path)
    legacy.execute(
        """
        CREATE TABLE dialogue_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL DEFAULT 'ptt',
            transcript TEXT NOT NULL DEFAULT '',
            route TEXT NOT NULL DEFAULT '',
            reply_text TEXT NOT NULL DEFAULT '',
            tool_calls_json TEXT NOT NULL DEFAULT '[]',
            latency_ms INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        )
        """
    )
    legacy.execute(
        "INSERT INTO dialogue_logs (source, transcript, route, reply_text, latency_ms) "
        "VALUES ('ptt:adult', '旧记录', 'llm', '旧回答', 100)"
    )
    legacy.commit()
    legacy.close()

    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    old = (await repo.list_dialogues(limit=1))[0]
    assert old["speaker_kind"] == "adult"
    assert old["meta"] == {}
    assert old["used_fallback"] is False

    await repo.log_dialogue(
        source="ptt:adult",
        speaker_kind="adult",
        transcript="上海天气",
        route="llm",
        reply_text="上海今天晴。",
        tool_calls=[
            {
                "name": "get_weather",
                "arguments": {"city": "上海"},
                "result": {"ok": True},
                "round": 1,
                "elapsed_ms": 250,
            }
        ],
        latency_ms=1234,
        model_id="qwen-test",
        used_fallback=False,
        error="",
        meta={"history_turns": 1, "tool_rounds": 1},
    )
    rows = await repo.list_dialogues(limit=5, speaker_kind="adult", route="llm", search="天气")
    assert len(rows) == 1
    row = rows[0]
    assert row["model_id"] == "qwen-test"
    assert row["tool_calls"][0]["result"] == {"ok": True}
    assert row["meta"]["tool_rounds"] == 1
    assert row["used_fallback"] is False


@pytest.mark.asyncio
async def test_deep_thinking_passes_budget_ignores_reasoning_and_retries_on_exhaustion_or_leak():
    """Deep thinking caps reasoning tokens, strips reasoning channels, and auto-retries so answers never stall."""
    from app.ai.llm import strip_thinking_tags

    assert strip_thinking_tags("内部推理过程</think>直接回答。") == "直接回答。"
    assert strip_thinking_tags("<thinking>步骤一</thinking>答案在这里。") == "答案在这里。"

    # 1. Normal deep-thinking response: sends thinking_budget + headroom max_tokens, ignores reasoning_content
    client1, fake1 = _make_client(
        _resp(
            content="天空是蓝色的，因为蓝光散射最强。",
            reasoning_content="The user asks why the sky is blue. Let me explain Rayleigh scattering simply.",
        ),
        disable_thinking=False,
        thinking_budget_tokens=96,
        max_tokens=320,
    )
    res1 = await client1.chat_with_tools("为什么天空是蓝色的", speaker_kind="adult")
    assert res1.reply_text == "天空是蓝色的，因为蓝光散射最强。"
    assert "Rayleigh" not in res1.reply_text
    assert fake1.requests[0]["extra_body"] == {
        "chat_template_kwargs": {"enable_thinking": True},
        "thinking_budget": 96,
    }
    assert fake1.requests[0]["max_tokens"] == 416

    # 2. Thinking hits length limit with empty content -> automatic direct retry with enable_thinking=False
    client2, fake2 = _make_client(
        _resp(content="", reasoning_content="很长的推演还没结束...", finish_reason="length"),
        _resp(content="一到一百里共有二十五个质数。"),
        disable_thinking=False,
        thinking_budget_tokens=64,
    )
    res2 = await client2.chat_with_tools("1到100有多少质数", speaker_kind="adult")
    assert res2.reply_text == "一到一百里共有二十五个质数。"
    assert res2.used_fallback is False
    assert len(fake2.requests) == 2
    assert fake2.requests[1]["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}

    # 3. Reasoning leaks directly into content -> rejected & retried cleanly, never spoken
    client3, fake3 = _make_client(
        _resp(content="The user is asking for a bedtime story. Let me plan the plot carefully."),
        _resp(content="从前有一只爱数星星的小熊，数着数着就睡着啦。"),
        disable_thinking=False,
        thinking_budget_tokens=64,
    )
    res3 = await client3.chat_with_tools("讲个睡前故事", speaker_kind="adult")
    assert res3.reply_text == "从前有一只爱数星星的小熊，数着数着就睡着啦。"
    assert "The user" not in res3.reply_text
    assert len(fake3.requests) == 2

    # 4. Both attempts fail to emit usable content -> friendly fallback instead of awkward silence
    client4, _ = _make_client(
        _resp(content="<think>还在想..."),
        _resp(content="用户想问什么呢，让我分析一下。"),
        disable_thinking=False,
        thinking_budget_tokens=64,
    )
    res4 = await client4.chat_with_tools("随便问个问题", speaker_kind="adult")
    assert res4.used_fallback is True
    assert "暂时没想好" in res4.reply_text


@pytest.mark.asyncio
async def test_failed_action_tool_speaks_fallback_resets_idle_and_logs_history(tmp_path):
    """When play_background_music fails (e.g. Bilibili 412), state must not stick in THINKING and reply is logged."""

    class _FailToolLLM:
        async def chat_with_tools(self, user_text: str, *, tool_executor=None, **kwargs) -> LLMResponse:
            return LLMResponse(
                reply_text="",
                tool_calls=[
                    ToolInvocation(
                        name="play_background_music",
                        arguments={"query": "温馨钢琴曲"},
                        result={"ok": False, "reason": "not_found", "query": "温馨钢琴曲"},
                        round_index=1,
                        elapsed_ms=10,
                    )
                ],
                model_id="fake-agent",
                tool_rounds=1,
            )

    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    tts = _StubTTS()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=_FailToolLLM(),  # type: ignore[arg-type]
    )

    res = await sm.handle_text_command("播放一些温馨的钢琴曲")
    assert sm.state == "IDLE"
    assert "温馨钢琴曲" in res["reply"]
    assert len(tts.spoken) == 1
    assert "温馨钢琴曲" in tts.spoken[0]

    logs = await repo.list_dialogues(limit=5)
    assert logs[0]["reply_text"] == res["reply"]


def test_reminder_tools_schema_and_prompt_rules():
    cfg = AppConfig()
    client = LMStudioClient(cfg)
    prompt = client._build_system_prompt()
    for keyword in (
        "提醒我",
        "记得",
        "别忘了",
        "到点叫我",
        "相对日期",
        "只追问缺少的关键信息",
        "地点",
        "回读确认",
        "那我14号提醒你吗",
        "create_reminder",
        "manage_reminder",
        "snooze",
        "complete",
        "cancel",
    ):
        assert keyword in prompt, keyword

    schemas = {tool["function"]["name"]: tool["function"] for tool in LLM_TOOLS_SCHEMA}
    assert "create_reminder" in schemas
    assert "manage_reminder" in schemas

    create = schemas["create_reminder"]
    assert create["parameters"]["required"] == ["title", "due_date"]
    create_props = create["parameters"]["properties"]
    for field in ("title", "due_date", "due_time", "location", "notes", "importance"):
        assert field in create_props
    assert create_props["importance"]["enum"] == ["low", "normal", "high"]
    assert "不要因缺地点阻塞" in create["description"] or "不要因为缺地点阻塞" in create["description"]
    assert "那我14号提醒你吗" in create["description"]
    assert "manage_reminder" in create["description"]

    manage = schemas["manage_reminder"]
    assert manage["parameters"]["required"] == ["action"]
    assert manage["parameters"]["properties"]["action"]["enum"] == [
        "confirm",
        "update",
        "cancel",
        "complete",
        "snooze",
        "list",
    ]
    manage_props = manage["parameters"]["properties"]
    for field in ("reminder_id", "title", "due_date", "due_time", "location", "notes", "importance", "snooze_until"):
        assert field in manage_props


def test_prompt_contains_drop_contract_and_toddler_clarification_rules():
    cfg = AppConfig()
    prompt = LMStudioClient(cfg)._build_system_prompt()
    assert "[DROP]" in prompt
    assert "不要猜测用户意图" in prompt
    assert "1到2句" in prompt
    assert "最多只问一次" in prompt
    assert "你在说什么呀" in prompt


class _ScriptedReplyLLM:
    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls: list[str] = []

    async def probe_models(self) -> list[str]:
        return ["qwen4-35b-a3b"]

    async def chat_with_tools(self, user_text: str, **_: Any) -> LLMResponse:
        self.calls.append(user_text)
        reply = self.replies.pop(0) if self.replies else "好的。"
        return LLMResponse(reply_text=reply, model_id="test-model")


async def _make_gate_sm(tmp_path: Path, llm: Any):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    tts = _StubTTS()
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
    return sm, repo, tts


@pytest.mark.asyncio
async def test_rule_gate_drops_wake_only_repeat_filler_and_logs_reasons(tmp_path: Path):
    """AC-4: wake-only/repeated/meaningless inputs never call LLM or TTS and log drop reasons."""
    llm = _ScriptedReplyLLM(["好的。"])
    sm, repo, tts = await _make_gate_sm(tmp_path, llm)

    wake = await sm.handle_text_command("白猫白猫白猫")
    assert wake["dropped"] is True
    assert wake["reason"] == "wake_only"
    assert wake["status"] == "ignored_wake_only"
    assert llm.calls == []
    assert tts.spoken == []

    filler = await sm.handle_text_command("嗯嗯嗯")
    assert filler["dropped"] is True
    assert filler["reason"] == "meaningless"
    assert llm.calls == []
    assert tts.spoken == []

    single = await sm.handle_text_command("呃")
    assert single["dropped"] is True
    assert single["reason"] == "meaningless"
    assert llm.calls == []

    first = await sm.handle_text_command("今天天气怎么样")
    assert first["route"] == "llm"
    assert len(llm.calls) == 1
    assert tts.spoken == ["好的。"]

    repeated = await sm.handle_text_command("今天天气怎么样")
    assert repeated["dropped"] is True
    assert repeated["reason"] == "noise_repeat"
    assert repeated["status"] == "ignored_repeat"
    assert len(llm.calls) == 1  # second identical utterance never reaches the LLM
    assert tts.spoken == ["好的。"]

    dropped = await repo.list_dialogues(limit=20, status="dropped")
    reasons = [row["reason"] for row in dropped]
    assert "wake_only" in reasons
    assert "meaningless" in reasons
    assert "noise_repeat" in reasons
    assert all(row["status"] == "dropped" for row in dropped)
    assert all(row.get("reason") for row in dropped)


@pytest.mark.asyncio
async def test_single_meaningful_character_reaches_llm_instead_of_being_dropped(tmp_path: Path):
    """Single meaningful answers (好/要) reach the LLM; single ono/filler noise stays dropped."""
    llm = _ScriptedReplyLLM(["好呀。", "要。"])
    sm, repo, tts = await _make_gate_sm(tmp_path, llm)

    first = await sm.handle_text_command("好")
    assert first.get("dropped") is not True
    assert first["route"] == "llm"
    assert len(llm.calls) == 1

    second = await sm.handle_text_command("要")
    assert second.get("dropped") is not True
    assert second["route"] == "llm"
    assert len(llm.calls) == 2
    assert tts.spoken == ["好呀。", "要。"]

    for noise_text in ("啊", "喵"):
        noise = await sm.handle_text_command(noise_text)
        assert noise["dropped"] is True, noise_text
        assert noise["reason"] == "meaningless", noise_text

    ok_logs = await repo.list_dialogues(limit=20, status="ok")
    ok_texts = [row["transcript"] for row in ok_logs]
    assert "好" in ok_texts and "要" in ok_texts
    dropped = await repo.list_dialogues(limit=20, status="dropped")
    assert any(row["reason"] == "meaningless" for row in dropped)


def test_drop_marker_tolerates_quotes_and_surrounding_whitespace():
    from app.ai.llm import is_drop_marker

    for variant in ("[DROP]", " [DROP] ", "[DROP]。", '"[DROP]"', "“[DROP]”", "「[DROP]」"):
        assert is_drop_marker(variant) is True, variant
    assert is_drop_marker("好的，懂了") is False


@pytest.mark.asyncio
async def test_llm_drop_marker_skips_tts_and_returns_to_listening(tmp_path: Path):
    """AC-5: a model [DROP] reply is never synthesized/spoken and resumes listening state."""
    llm = _ScriptedReplyLLM(["[DROP]"])
    sm, repo, tts = await _make_gate_sm(tmp_path, llm)
    sm.follow_up_active = True

    res = await sm.handle_text_command("断路器")
    assert res["dropped"] is True
    assert res["reason"] == "llm_drop"
    assert res["reply"] == ""
    assert res["conversation_continue"] is True
    assert tts.spoken == []
    assert sm.state == "LISTENING"
    assert len(llm.calls) == 1

    logs = await repo.list_dialogues(limit=5, status="dropped")
    assert len(logs) == 1
    assert logs[0]["reason"] == "llm_drop"
    assert logs[0]["route"] == "llm"
    assert logs[0]["reply_text"] == ""


@pytest.mark.asyncio
async def test_toddler_reply_trimmed_and_second_clarification_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """AC-5: toddler replies are capped to 1-2 sentences and repeated clarifications are dropped."""
    from app.ai.speaker_age import SpeakerProfile

    monkeypatch.setattr(
        "app.audio.state_machine.classify_speaker",
        lambda *_a, **_k: SpeakerProfile(kind="toddler", reason="test_toddler"),
    )
    llm = _ScriptedReplyLLM(
        [
            "第一句。第二句！第三句？",
            "你在说什么呀？",
            "你在说什么呀？",
        ]
    )
    sm, repo, tts = await _make_gate_sm(tmp_path, llm)

    trimmed = await sm.handle_text_command("什么")
    assert trimmed["route"] == "llm"
    assert tts.spoken[-1] == "第一句。第二句！"
    assert "第三句" not in tts.spoken[-1]

    clarify = await sm.handle_text_command("颠颠倒倒")
    assert clarify.get("dropped") is not True
    assert tts.spoken[-1] == "你在说什么呀？"

    second = await sm.handle_text_command("翻来覆去")
    assert second["dropped"] is True
    assert second["reason"] == "llm_drop"
    assert tts.spoken.count("你在说什么呀？") == 1
    logs = await repo.list_dialogues(limit=10, status="dropped")
    assert any(row["reason"] == "llm_drop" for row in logs)


def test_opencode_bridge_prompt_and_tool_schema_boundaries():
    cfg = AppConfig()
    prompt = LMStudioClient(cfg)._build_system_prompt()
    for keyword in (
        "delegate_to_opencode_task",
        "opencode",
        "明确点名",
        "普通问答",
        "待确认动作",
        "明确确认",
        "未确认前不得声称已提交或已修好",
        "已提交",
        "已修好",
        "重启白猫",
        "绝不能自动重启",
    ):
        assert keyword in prompt, keyword

    schemas = {tool["function"]["name"]: tool["function"] for tool in LLM_TOOLS_SCHEMA}
    assert "delegate_to_opencode_task" in schemas
    schema = schemas["delegate_to_opencode_task"]
    assert schema["parameters"]["required"] == ["repo", "task"]
    props = schema["parameters"]["properties"]
    for field in ("repo", "task", "diagnosis_only", "no_commit", "passphrase"):
        assert field in props
    assert "普通问答" in schema["description"]
    assert "明确点名" in schema["description"]
    assert "确认" in schema["description"]
    assert "未得到用户确认前" in schema["description"]
