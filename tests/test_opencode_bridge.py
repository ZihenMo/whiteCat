"""Guarded opencode voice bridge tests: config, admin gate, confirmation, async runner, audit DB."""

# ruff: noqa: E402

from __future__ import annotations

import asyncio
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import numpy as np
import pytest
import yaml

from app.ai.agent_tools import build_opencode_task_prompt, run_opencode_task
from app.ai.llm import LLMResponse, ToolInvocation
from app.ai.speaker_age import SpeakerProfile
from app.audio.player import AudioPlayer, NullAudioSink
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig, load_config
from app.db.database import init_database
from app.db.models import Repository
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary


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


class _ToolLLM:
    """Fake LLM that always invokes the configured opencode tool once."""

    def __init__(self, tool_name: str, args: dict[str, Any], reply: str = "") -> None:
        self.tool_name = tool_name
        self.args = dict(args)
        self.reply = reply
        self.calls: list[str] = []

    async def chat_with_tools(self, user_text: str, *, tool_executor=None, **kwargs) -> LLMResponse:
        self.calls.append(user_text)
        result = None
        if tool_executor is not None:
            result = await tool_executor(self.tool_name, dict(self.args))
        return LLMResponse(
            reply_text=self.reply,
            tool_calls=[
                ToolInvocation(
                    name=self.tool_name,
                    arguments=dict(self.args),
                    result=result,
                    round_index=1,
                    elapsed_ms=1,
                )
            ],
            model_id="fake-opencode-llm",
            tool_rounds=1,
        )


class _ScriptedReplyLLM:
    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)

    async def chat_with_tools(self, user_text: str, **kwargs) -> LLMResponse:
        reply = self.replies.pop(0) if self.replies else "好的。"
        return LLMResponse(reply_text=reply, model_id="fake-reply-llm")


def _adult() -> SpeakerProfile:
    return SpeakerProfile(
        kind="adult",
        role="adult_female",
        speaker_id=1,
        name="妈妈",
        confidence=0.91,
        source="voiceprint",
    )


def _child() -> SpeakerProfile:
    return SpeakerProfile(
        kind="toddler",
        role="child",
        speaker_id=2,
        name="宝宝",
        confidence=0.93,
        source="voiceprint",
    )


def _unknown() -> SpeakerProfile:
    return SpeakerProfile(kind="unknown", reason="no_audio", source="f0")


async def _make_sm(
    tmp_path: Path,
    *,
    bridge: dict[str, Any] | None = None,
    llm: Any | None = None,
) -> tuple[InteractionStateMachine, Repository, _StubTTS, list[tuple[str, dict[str, Any]]]]:
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir(parents=True, exist_ok=True)
    bridge_cfg = cfg.companion.opencode_bridge
    bridge_cfg.repos = {"aibot": str(repo_dir)}
    for key, value in (bridge or {}).items():
        setattr(bridge_cfg, key, value)
    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    tts = _StubTTS()
    events: list[tuple[str, dict[str, Any]]] = []

    async def on_event(event: str, data: dict[str, Any]) -> None:
        events.append((event, dict(data)))

    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=llm or _ScriptedReplyLLM(["好的。"]),  # type: ignore[arg-type]
        on_event=on_event,
    )
    return sm, repo, tts, events


# ----------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------


def test_opencode_bridge_config_defaults_and_yaml_compatibility(tmp_path: Path):
    cfg = AppConfig()
    bridge = cfg.companion.opencode_bridge
    assert bridge.enabled is False
    assert bridge.repos == {}
    assert bridge.command == "opencode"
    assert bridge.max_concurrent == 1
    assert "child" not in bridge.admin_roles
    assert "adult" in bridge.admin_roles
    assert bridge.timeout_sec > 0

    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        yaml.safe_dump(
            {
                "companion": {
                    "opencode_bridge": {
                        "enabled": True,
                        "repos": {"aibot": "/tmp/aibot"},
                        "command": "/usr/local/bin/opencode",
                        "admin_speaker_ids": [1],
                        "passphrase": "open-sesame",
                        "timeout_sec": 120,
                        "confirm_timeout_sec": 45,
                    }
                }
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    loaded = load_config(config_file)
    loaded_bridge = loaded.companion.opencode_bridge
    assert loaded_bridge.enabled is True
    assert loaded_bridge.repos == {"aibot": "/tmp/aibot"}
    assert loaded_bridge.command == "/usr/local/bin/opencode"
    assert loaded_bridge.admin_speaker_ids == [1]
    assert loaded_bridge.passphrase == "open-sesame"
    assert loaded_bridge.timeout_sec == 120.0
    assert loaded_bridge.confirm_timeout_sec == 45.0
    assert loaded_bridge.max_concurrent == 1


# ----------------------------------------------------------------------
# AC-1 disabled bridge
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_disabled_bridge_rejects_tool_without_spawning_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    runner_calls: list[Any] = []

    async def spy_runner(**kwargs: Any) -> dict[str, Any]:
        runner_calls.append(kwargs)
        raise AssertionError("opencode runner must not be called while bridge is disabled")

    async def fail_exec(*args: Any, **kwargs: Any):
        runner_calls.append(("subprocess", args))
        raise AssertionError("subprocess must not spawn while bridge is disabled")

    monkeypatch.setattr("app.ai.agent_tools.asyncio.create_subprocess_exec", fail_exec)
    tool_args = {"repo": "aibot", "task": "修复登录失败问题"}
    llm = _ToolLLM("delegate_to_opencode_task", tool_args)
    sm, repo, tts, events = await _make_sm(tmp_path, bridge={"enabled": False}, llm=llm)
    sm.opencode_runner = spy_runner

    res = await sm.handle_text_command("让 opencode 修一下登录失败的问题")
    assert res["route"] == "llm"
    tool_result = res["tools"][0]["result"]
    assert tool_result["ok"] is False
    assert tool_result["error"] == "opencode_bridge_disabled"
    assert "没有开启" in tool_result["speak_text"]
    assert "没有开启" in tts.spoken[-1]
    assert runner_calls == []
    assert await repo.list_opencode_tasks() == []
    assert sm.memory.get_pending_action() is None
    assert not any(event == "opencode_task_pending" for event, _ in events)


# ----------------------------------------------------------------------
# AC-2 admin gate
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_gate_blocks_child_and_unknown_and_allows_admin_or_passphrase(tmp_path: Path):
    runner_calls: list[Any] = []

    async def spy_runner(**kwargs: Any) -> dict[str, Any]:
        runner_calls.append(kwargs)
        return {"ok": True, "status": "succeeded", "summary": "done"}

    sm, repo, _tts, _events = await _make_sm(
        tmp_path,
        bridge={"enabled": True, "passphrase": "芝麻开门"},
        llm=_ScriptedReplyLLM(["好的。"]),
    )
    sm.opencode_runner = spy_runner

    async def call(args: dict[str, Any], speaker: SpeakerProfile, transcript: str = "报个bug"):
        return await sm._execute_llm_tool(
            "delegate_to_opencode_task",
            args,
            transcript=transcript,
            raw_pcm=None,
            sample_rate=16000,
            speaker=speaker,
        )

    base_args = {"repo": "aibot", "task": "修一下播放器"}
    child_result = await call(base_args, _child())
    assert child_result["ok"] is False
    assert child_result["error"] == "not_admin"
    assert child_result["reason"] == "child_speaker"
    assert "管理员" in child_result["speak_text"]
    assert await repo.list_opencode_tasks() == []
    assert sm.memory.get_pending_action() is None

    unknown_result = await call(base_args, _unknown())
    assert unknown_result["ok"] is False
    assert unknown_result["error"] == "not_admin"
    assert await repo.list_opencode_tasks() == []

    admin_result = await call(base_args, _adult())
    assert admin_result["ok"] is True
    assert admin_result["needs_confirmation"] is True
    assert "我理解你要修的是" in admin_result["speak_text"]
    assert "对吗" in admin_result["speak_text"]
    rows = await repo.list_opencode_tasks()
    assert len(rows) == 1
    assert rows[0]["status"] == "pending_confirmation"
    assert rows[0]["requester_speaker_id"] == 1
    assert rows[0]["requester_role"] == "adult_female"
    assert rows[0]["requester_name"] == "妈妈"
    assert rows[0]["transcript"] == "报个bug"
    assert rows[0]["task"] == "修一下播放器"
    pending = sm.memory.get_pending_action()
    assert pending is not None and pending["kind"] == "opencode_task"
    assert runner_calls == []

    # Passphrase is an alternative admin path, even for a registered child profile.
    via_pass = await call({**base_args, "passphrase": "芝麻开门"}, _child())
    assert via_pass["ok"] is True
    assert via_pass["needs_confirmation"] is True
    rows = await repo.list_opencode_tasks()
    assert rows[0]["status"] == "pending_confirmation"
    assert any(row["status"] == "cancelled" for row in rows[1:])
    assert runner_calls == []

    wrong_pass = await call({**base_args, "passphrase": "不对口令"}, _child())
    assert wrong_pass["ok"] is False
    assert wrong_pass["error"] == "not_admin"

    # Explicit admin_speaker_ids whitelist overrides generic adult roles.
    sm.config.companion.opencode_bridge.admin_speaker_ids = [1]
    outsider = SpeakerProfile(
        kind="adult",
        role="adult_male",
        speaker_id=9,
        name="叔叔",
        confidence=0.9,
        source="voiceprint",
    )
    denied = await call(base_args, outsider)
    assert denied["ok"] is False
    assert denied["reason"] == "not_admin_speaker"
    allowed = await call(base_args, _adult())
    assert allowed["ok"] is True
    assert runner_calls == []


# ----------------------------------------------------------------------
# AC-3 read-back confirmation / cancel / timeout
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_confirmation_runs_only_after_confirm_and_cancel_or_timeout_never_runs(tmp_path: Path):
    runner_calls: list[dict[str, Any]] = []

    async def fake_runner(**kwargs: Any) -> dict[str, Any]:
        runner_calls.append(kwargs)
        return {
            "ok": True,
            "status": "succeeded",
            "summary": "修改了 1 个文件：app/player.py，测试通过",
            "changed_files": ["app/player.py"],
            "tests_passed": True,
            "log_path": str(tmp_path / "logs" / "task.log"),
            "error": "",
        }

    llm = _ToolLLM(
        "delegate_to_opencode_task",
        {"repo": "aibot", "task": "修复播放器卡顿"},
    )
    sm, repo, tts, events = await _make_sm(tmp_path, bridge={"enabled": True}, llm=llm)
    sm.opencode_runner = fake_runner

    first = await sm.handle_text_command("让 opencode 修一下播放器卡顿的问题")
    assert first["route"] == "llm"
    assert "我理解你要修的是" in first["reply"]
    assert "修复播放器卡顿" in first["reply"]
    assert "对吗" in first["reply"]
    assert any("我理解你要修的是" in text for text in tts.spoken)
    assert runner_calls == []
    assert sm.memory.get_pending_action()["kind"] == "opencode_task"
    rows = await repo.list_opencode_tasks()
    assert len(rows) == 1
    assert rows[0]["status"] == "pending_confirmation"
    assert rows[0]["confirmation_text"] == first["reply"]

    confirmed = await sm.handle_text_command("对")
    assert confirmed["route"] == "fast"
    assert confirmed["action"] == "confirm_pending_action"
    assert confirmed["ok"] is True
    assert sm.memory.get_pending_action() is None
    await sm.wait_for_opencode_tasks()

    assert len(runner_calls) == 1
    assert runner_calls[0]["task"] == "修复播放器卡顿"
    assert runner_calls[0]["repo_key"] == "aibot"
    task = await repo.get_opencode_task(rows[0]["id"])
    assert task is not None
    assert task["status"] == "succeeded"
    assert task["result_summary"] == "修改了 1 个文件：app/player.py，测试通过"
    assert task["confirmed_at"] != ""
    assert task["finished_at"] != ""
    assert task["changed_files"] == ["app/player.py"]
    assert task["tests_passed"] is True
    assert task["log_path"].endswith("task.log")
    assert "opencode 任务完成了" in tts.spoken[-1]
    assert "重启白猫" in tts.spoken[-1]
    assert sm.state == "IDLE"
    assert any(event == "opencode_task_finished" for event, _ in events)

    # Second request + explicit cancel: never executes and marks DB cancelled.
    second = await sm.handle_text_command("帮我让 opencode 修一下声音卡顿的问题")
    assert second["route"] == "llm"
    pending2 = sm.memory.get_pending_action()
    assert pending2 is not None and pending2["kind"] == "opencode_task"
    cancel = await sm.handle_text_command("算了")
    assert cancel["route"] == "fast"
    assert cancel["action"] == "cancel_pending_action"
    assert cancel["cancelled"] is True
    assert sm.memory.get_pending_action() is None
    assert len(runner_calls) == 1
    rows = await repo.list_opencode_tasks()
    assert rows[0]["status"] == "cancelled"
    assert rows[0]["result_summary"] == "用户取消"

    # Timeout without confirmation: pending action expires and never executes.
    sm.llm = _ToolLLM(
        "delegate_to_opencode_task",
        {"repo": "aibot", "task": "修复音量漂移"},
    )
    third = await sm.handle_text_command("再让 opencode 修一下音量漂移的问题")
    assert third["route"] == "llm"
    pending3 = sm.memory.get_pending_action()
    assert pending3 is not None and pending3["kind"] == "opencode_task"
    sm.memory.set_pending_action(
        {**pending3, "created_monotonic": time.monotonic() - 1000.0}
    )
    sm.llm = _ScriptedReplyLLM(["好的。"])
    late_confirm = await sm.handle_text_command("对")
    assert late_confirm.get("action") != "confirm_pending_action"
    assert sm.memory.get_pending_action() is None
    assert len(runner_calls) == 1
    timed_out_row = await repo.get_opencode_task(pending3["task_id"])
    assert timed_out_row is not None
    assert timed_out_row["status"] == "cancelled"
    assert "超时" in timed_out_row["result_summary"]


# ----------------------------------------------------------------------
# AC-4 async success / failure / timeout, concurrency=1 and repo whitelist
# ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case_status", "runner_result", "expected_spoken"),
    [
        (
            "succeeded",
            {
                "ok": True,
                "status": "succeeded",
                "summary": "修改了 2 个文件：app/a.py、app/b.py，测试通过",
                "changed_files": ["app/a.py", "app/b.py"],
                "tests_passed": True,
                "error": "",
            },
            "opencode 任务完成了",
        ),
        (
            "failed",
            {
                "ok": False,
                "status": "failed",
                "summary": "opencode 执行失败：测试未通过",
                "changed_files": ["app/a.py"],
                "tests_passed": False,
                "error": "opencode_failed",
            },
            "opencode 任务失败",
        ),
        (
            "timeout",
            {
                "ok": False,
                "status": "timeout",
                "summary": "执行超时（超过 5 秒），已终止 opencode 子进程。",
                "changed_files": [],
                "tests_passed": None,
                "error": "timeout",
            },
            "opencode 任务超时",
        ),
    ],
)
async def test_async_results_update_status_notify_and_reset_interactive_state(
    tmp_path: Path,
    case_status: str,
    runner_result: dict[str, Any],
    expected_spoken: str,
):
    async def fake_runner(**kwargs: Any) -> dict[str, Any]:
        return {**runner_result, "log_path": str(tmp_path / "logs" / f"{case_status}.log")}

    llm = _ToolLLM(
        "delegate_to_opencode_task",
        {"repo": "aibot", "task": "修复播放器问题"},
    )
    sm, repo, tts, events = await _make_sm(tmp_path, bridge={"enabled": True}, llm=llm)
    sm.opencode_runner = fake_runner

    await sm.handle_text_command("让 opencode 修一下播放器的问题")
    confirm = await sm.handle_text_command("好的")
    assert confirm.get("action") == "confirm_pending_action"
    await sm.wait_for_opencode_tasks()

    rows = await repo.list_opencode_tasks()
    assert len(rows) == 1
    task = rows[0]
    assert task["status"] == case_status
    assert task["result_summary"] == runner_result["summary"]
    assert task["changed_files"] == runner_result["changed_files"]
    assert task["tests_passed"] == runner_result["tests_passed"]
    assert task["log_path"].endswith(f"{case_status}.log")
    assert expected_spoken in tts.spoken[-1]
    assert sm.state == "IDLE"
    assert sm.memory.get_pending_action() is None
    assert sm._opencode_active_task_id is None
    finished = [data for event, data in events if event == "opencode_task_finished"]
    assert len(finished) == 1
    assert finished[0]["status"] == case_status
    assert finished[0]["summary"] == runner_result["summary"]
    assert any(event == "opencode_task_started" for event, _ in events)
    notifications = sm.memory.peek_notifications()
    assert any(n.get("type") == "opencode_task" for n in notifications)


@pytest.mark.asyncio
async def test_concurrency_limit_rejects_second_task_and_repo_whitelist_blocks(tmp_path: Path):
    runner_calls: list[dict[str, Any]] = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocking_runner(**kwargs: Any) -> dict[str, Any]:
        runner_calls.append(kwargs)
        started.set()
        await release.wait()
        return {
            "ok": True,
            "status": "succeeded",
            "summary": "修改了 1 个文件：app/a.py，测试通过",
            "changed_files": ["app/a.py"],
            "tests_passed": True,
            "log_path": str(tmp_path / "logs" / "blocking.log"),
        }

    llm = _ToolLLM(
        "delegate_to_opencode_task",
        {"repo": "aibot", "task": "修复并发问题"},
    )
    sm, repo, _tts, _events = await _make_sm(tmp_path, bridge={"enabled": True}, llm=llm)
    sm.opencode_runner = blocking_runner

    await sm.handle_text_command("让 opencode 修一下并发问题")
    await sm.handle_text_command("对")
    await asyncio.wait_for(started.wait(), timeout=2.0)
    assert sm._opencode_active_task_id is not None

    async def call(args: dict[str, Any]):
        return await sm._execute_llm_tool(
            "delegate_to_opencode_task",
            args,
            transcript="再修一个",
            raw_pcm=None,
            sample_rate=16000,
            speaker=_adult(),
        )

    busy = await call({"repo": "aibot", "task": "第二个任务"})
    assert busy["ok"] is False
    assert busy["error"] == "opencode_busy"
    assert "正在执行" in busy["speak_text"]

    not_allowed = await call({"repo": "outside", "task": "越权任务"})
    assert not_allowed["ok"] is False
    assert not_allowed["error"] == "repo_not_allowed"
    assert "允许列表" in not_allowed["speak_text"]

    rows = await repo.list_opencode_tasks()
    assert len(rows) == 1
    assert rows[0]["status"] == "running"
    assert len(runner_calls) == 1

    release.set()
    await sm.wait_for_opencode_tasks()
    rows = await repo.list_opencode_tasks()
    assert rows[0]["status"] == "succeeded"
    assert sm.state == "IDLE"

    # After completion, a new request is accepted again.
    sm.llm = _ToolLLM("delegate_to_opencode_task", {"repo": "aibot", "task": "新的任务"})
    after = await sm.handle_text_command("让 opencode 修一下新的任务问题")
    assert after["route"] == "llm"
    rows = await repo.list_opencode_tasks()
    assert len(rows) == 2
    assert rows[0]["status"] == "pending_confirmation"


# ----------------------------------------------------------------------
# AC-5 audit DB + explicit restart only
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_opencode_tasks_table_migrates_legacy_db_and_crud_queries(tmp_path: Path):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    legacy = sqlite3.connect(cfg.db_path)
    legacy.execute("CREATE TABLE legacy_marker (id INTEGER PRIMARY KEY, note TEXT)")
    legacy.execute("INSERT INTO legacy_marker (note) VALUES ('keep-me')")
    legacy.commit()
    legacy.close()

    await init_database(cfg.db_path, seed_poems=False)
    repo = Repository(cfg.db_path)
    task_id = await repo.create_opencode_task(
        requester_speaker_id=1,
        requester_role="adult_female",
        requester_name="妈妈",
        requester_kind="adult",
        transcript="让 opencode 修个 bug",
        task="修复登录失败",
        confirmation_text="我理解你要修的是：修复登录失败，对吗？",
        repo_key="aibot",
        repo_path="/tmp/aibot",
        diagnosis_only=True,
        no_commit=True,
    )
    rows = await repo.list_opencode_tasks()
    assert len(rows) == 1
    item = rows[0]
    assert item["id"] == task_id
    assert item["status"] == "pending_confirmation"
    assert item["requester_speaker_id"] == 1
    assert item["requester_role"] == "adult_female"
    assert item["requester_name"] == "妈妈"
    assert item["transcript"] == "让 opencode 修个 bug"
    assert item["task"] == "修复登录失败"
    assert item["confirmation_text"].startswith("我理解你要修的是")
    assert item["repo_key"] == "aibot"
    assert item["repo_path"] == "/tmp/aibot"
    assert item["diagnosis_only"] is True
    assert item["no_commit"] is True
    assert item["changed_files"] == []
    assert item["tests_passed"] is None
    assert item["log_path"] == ""
    assert await repo.get_active_opencode_task() is None

    updated = await repo.update_opencode_task(
        task_id, status="running", confirmed_at="2027-01-02 10:00:00"
    )
    assert updated is not None and updated["status"] == "running"
    active = await repo.get_active_opencode_task()
    assert active is not None and active["id"] == task_id

    finished = await repo.update_opencode_task(
        task_id,
        status="succeeded",
        result_summary="修改了 1 个文件：app/a.py，测试通过",
        changed_files=["app/a.py"],
        tests_passed=True,
        log_path=str(tmp_path / "task.log"),
        finished_at="2027-01-02 10:01:00",
    )
    assert finished is not None
    assert finished["status"] == "succeeded"
    assert finished["result_summary"] == "修改了 1 个文件：app/a.py，测试通过"
    assert finished["changed_files"] == ["app/a.py"]
    assert finished["tests_passed"] is True
    assert finished["log_path"].endswith("task.log")
    assert await repo.get_active_opencode_task() is None
    assert await repo.list_opencode_tasks(status="failed") == []


@pytest.mark.asyncio
async def test_restart_is_never_automatic_and_only_on_explicit_command(tmp_path: Path):
    async def fake_runner(**kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "status": "succeeded",
            "summary": "修改了 1 个文件：app/a.py，测试通过",
            "changed_files": ["app/a.py"],
            "tests_passed": True,
            "log_path": str(tmp_path / "logs" / "restart.log"),
        }

    llm = _ToolLLM(
        "delegate_to_opencode_task",
        {"repo": "aibot", "task": "修复重启问题"},
    )
    sm, repo, tts, events = await _make_sm(tmp_path, bridge={"enabled": True}, llm=llm)
    sm.opencode_runner = fake_runner
    restart_calls: list[str] = []
    sm.restart_callback = lambda: restart_calls.append("called")

    await sm.handle_text_command("让 opencode 修一下重启问题")
    await sm.handle_text_command("对")
    await sm.wait_for_opencode_tasks()
    assert restart_calls == []
    assert any(event == "opencode_task_finished" for event, _ in events)
    assert not any(event == "restart_requested" for event, _ in events)
    rows = await repo.list_opencode_tasks()
    assert rows[0]["status"] == "succeeded"

    # Vague "restart" without the explicit "白猫" object must not trigger the restart flow.
    sm.llm = _ScriptedReplyLLM(["好的。"])
    implicit = await sm.handle_text_command("重启一下")
    assert implicit.get("action") != "restart_baimao"
    assert restart_calls == []

    explicit = await sm.handle_text_command("重启白猫")
    assert explicit["route"] == "fast"
    assert explicit["action"] == "restart_baimao"
    assert explicit["ok"] is True
    assert restart_calls == ["called"]
    assert "重启" in tts.spoken[-1]
    assert any(event == "restart_requested" for event, _ in events)


# ----------------------------------------------------------------------
# run_opencode_task subprocess isolation / timeout / redaction
# ----------------------------------------------------------------------


class _FakeProc:
    def __init__(self, *, returncode: int = 0, output: bytes = b"", hang: bool = False) -> None:
        self.returncode = returncode
        self._output = output if isinstance(output, bytes) else str(output).encode("utf-8")
        self.hang = hang
        self.killed = False
        self.pid = 0

    async def communicate(self):
        if self.hang and not self.killed:
            await asyncio.sleep(5)
        return self._output, b""

    async def wait(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


def _make_fake_spawn(
    records: list[dict[str, Any]],
    *,
    opencode_result: _FakeProc | None = None,
    status_output: bytes = b"",
    opencode_raises: Exception | None = None,
    worktree_rc: int = 0,
):
    async def spawn(program: str, *args: str, cwd: str | None = None, env: Any = None):
        records.append({"program": program, "args": args, "cwd": cwd})
        if program == "git" and "worktree" in args:
            return _FakeProc(
                returncode=worktree_rc,
                output=b"" if worktree_rc == 0 else b"fatal: not a git repository",
            )
        if program == "git" and "status" in args:
            return _FakeProc(returncode=0, output=status_output)
        if program == "opencode":
            if opencode_raises is not None:
                raise opencode_raises
            assert opencode_result is not None
            return opencode_result
        raise AssertionError(f"unexpected spawn: {program} {args}")

    return spawn


@pytest.mark.asyncio
async def test_run_opencode_task_isolated_worktree_collects_changes_and_redacts_log(tmp_path: Path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    log_path = tmp_path / "logs" / "task.log"
    records: list[dict[str, Any]] = []
    opencode_proc = _FakeProc(
        returncode=0,
        output="修复完成\n3 passed in 0.12s\napi_key=sk-supersecret123\n".encode("utf-8"),
    )
    spawn = _make_fake_spawn(
        records,
        opencode_result=opencode_proc,
        status_output=b" M app/a.py\n?? tests/test_a.py\n",
    )

    result = await run_opencode_task(
        repo_path=str(repo_dir),
        task="修复登录问题",
        repo_key="aibot",
        diagnosis_only=False,
        no_commit=True,
        command="opencode",
        timeout_sec=12.0,
        log_path=str(log_path),
        worktree_root=str(tmp_path / "worktrees"),
        spawn_fn=spawn,
    )

    assert result["ok"] is True
    assert result["status"] == "succeeded"
    assert result["error"] == ""
    assert result["returncode"] == 0
    assert result["changed_files"] == ["app/a.py", "tests/test_a.py"]
    assert result["tests_passed"] is True
    assert "修改了 2 个文件" in result["summary"]
    assert "测试通过" in result["summary"]

    worktree_calls = [r for r in records if r["program"] == "git" and "worktree" in r["args"]]
    assert len(worktree_calls) == 1
    assert "-b" in worktree_calls[0]["args"]
    opencode_calls = [r for r in records if r["program"] == "opencode"]
    assert len(opencode_calls) == 1
    assert opencode_calls[0]["cwd"] is not None
    assert str(tmp_path / "worktrees") in opencode_calls[0]["cwd"]
    prompt_arg = opencode_calls[0]["args"][-1]
    assert "修复登录问题" in prompt_arg
    assert "不要执行 git push" in prompt_arg
    assert "不要执行 git commit" in prompt_arg

    log_text = log_path.read_text(encoding="utf-8")
    assert "修复登录问题" in log_text
    assert "sk-supersecret123" not in log_text
    assert "sk-***" in log_text or "api_key=***" in log_text

    diagnosis_prompt = build_opencode_task_prompt("只查原因", diagnosis_only=True)
    assert "只诊断" in diagnosis_prompt
    assert "不要执行 git push" in diagnosis_prompt


@pytest.mark.asyncio
async def test_run_opencode_task_timeout_kills_process_and_reports_chinese_error(tmp_path: Path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    records: list[dict[str, Any]] = []
    hanging = _FakeProc(returncode=0, output=b"partial output", hang=True)
    spawn = _make_fake_spawn(records, opencode_result=hanging)

    started = time.monotonic()
    result = await run_opencode_task(
        repo_path=str(repo_dir),
        task="超时任务",
        timeout_sec=0.05,
        log_path=str(tmp_path / "timeout.log"),
        worktree_root=str(tmp_path / "worktrees"),
        spawn_fn=spawn,
    )
    elapsed = time.monotonic() - started

    assert result["ok"] is False
    assert result["status"] == "timeout"
    assert result["error"] == "timeout"
    assert hanging.killed is True
    assert "超时" in result["summary"]
    assert elapsed < 3.0


@pytest.mark.asyncio
async def test_run_opencode_task_failure_unavailable_and_worktree_guard(tmp_path: Path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()

    records: list[dict[str, Any]] = []
    failing = _FakeProc(returncode=1, output=b"boom: assertion error\n")
    spawn = _make_fake_spawn(records, opencode_result=failing)
    failed = await run_opencode_task(
        repo_path=str(repo_dir),
        task="会失败的任务",
        timeout_sec=5.0,
        log_path=None,
        spawn_fn=spawn,
    )
    assert failed["ok"] is False
    assert failed["status"] == "failed"
    assert failed["error"] == "opencode_failed"
    assert failed["returncode"] == 1
    assert "失败" in failed["summary"]
    assert "boom" in failed["summary"]

    records2: list[dict[str, Any]] = []
    spawn2 = _make_fake_spawn(records2, opencode_raises=FileNotFoundError("opencode"))
    unavailable = await run_opencode_task(
        repo_path=str(repo_dir),
        task="找不到 opencode",
        timeout_sec=5.0,
        log_path=None,
        spawn_fn=spawn2,
    )
    assert unavailable["status"] == "failed"
    assert unavailable["error"] == "opencode_unavailable"
    assert "opencode 不可用" in unavailable["summary"]

    records3: list[dict[str, Any]] = []
    spawn3 = _make_fake_spawn(records3, worktree_rc=128)
    bad_worktree = await run_opencode_task(
        repo_path=str(repo_dir),
        task="worktree 失败",
        timeout_sec=5.0,
        log_path=None,
        spawn_fn=spawn3,
    )
    assert bad_worktree["ok"] is False
    assert bad_worktree["error"] == "worktree_failed"
    assert not any(r["program"] == "opencode" for r in records3)

    missing = await run_opencode_task(
        repo_path=str(tmp_path / "not-a-repo"),
        task="路径不存在",
        timeout_sec=5.0,
        log_path=None,
        spawn_fn=spawn3,
    )
    assert missing["ok"] is False
    assert missing["error"] == "repo_not_found"
