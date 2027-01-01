#!/usr/bin/env python3
"""Unattended multi-role engineering workflow controller.

Daemon loop plus a small `ctl` CLI. Only this process writes state.db.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from config import (  # noqa: E402
    AUTONOMY_MODES,
    gate_decision,
    hook_command,
    is_plan_review_enabled,
    load_config,
    resolve_model,
    resolve_workflow_dir,
    save_config,
    ticket_autonomy_mode,
)
from contract import (  # noqa: E402
    cleanup_snapshot,
    contract_files,
    snapshot_contract,
    snapshot_path,
    verify_and_restore,
)
from db import StateDB  # noqa: E402
from git_utils import (  # noqa: E402
    GitError,
    create_detached_worktree,
    delete_branch,
    ensure_dev_worktree,
    git,
    head_sha,
    local_squash_merge,
    remove_worktree,
    status_porcelain,
)
from github_gate import GitHubError, GitHubGate  # noqa: E402
from platform_utils import (  # noqa: E402
    SingleInstanceLock,
    SleepInhibitor,
    iso_after,
    lease_expired,
    minutes_after,
    now_iso,
    parse_iso,
    pid_alive,
    run_command,
    spawn_process,
    tail_text,
    terminate_process_tree,
    utc_now,
    worker_env,
)
from prompts import developer_prompt, pd_redesign_prompt, reviewer_prompt  # noqa: E402
from schema import (  # noqa: E402
    SchemaError,
    extract_title,
    load_ticket_yaml,
    validate_dev_report,
    validate_plan_review,
    validate_redesign_report,
    validate_review_report,
    validate_ticket_dir,
)
from yamlmini import safe_dump  # noqa: E402

WORKER_ROLES = {"plan_reviewer", "developer", "reviewer", "pd_redesign"}
ACTIVE_TOUCH_STATUSES = {
    "in_progress",
    "verifying",
    "in_review",
    "awaiting_review_confirm",
    "changes_requested",
    "rebasing",
    "awaiting_merge_confirm",
    "approved",
}
INFRA_PATTERNS = re.compile(
    r"ECONNREFUSED|EHOSTUNREACH|ENOTFOUND|connection refused|connection reset|"
    r"429 Too Many Requests|rate limit|too many requests|unauthorized|authentication failed|"
    r"invalid api key|token expired|API key.*expired",
    re.IGNORECASE,
)
CLEAR_WORKER = {
    "owner_role": None,
    "worker_pid": None,
    "worker_pgid": None,
    "lease_until": None,
}


@dataclass
class WorkerHandle:
    process: Any
    started_at: float
    role: str
    expected_report: Path
    log_path: Path
    cycle: int
    generation: int


def globs_overlap(first: str, second: str) -> bool:
    def strip(pattern: str) -> str:
        return pattern.rstrip("*").rstrip("/")

    a = strip(first)
    b = strip(second)
    if a == b:
        return True
    if a and b and (a.startswith(b + "/") or b.startswith(a + "/")):
        return True
    if fnmatch.fnmatch(first, second) or fnmatch.fnmatch(second, first):
        return True
    return False


class Controller:
    def __init__(self, workflow_dir: Path, config: dict[str, Any] | None = None,
                 db: StateDB | None = None, github: GitHubGate | None = None):
        self.workflow_dir = workflow_dir
        self.config = config or load_config(workflow_dir)
        self.repo_root = Path(self.config.get("repo_root", "")).expanduser().resolve()
        self.db = db or StateDB(workflow_dir / "state.db")
        self.github = github or GitHubGate(self.config)
        self.workers: dict[str, WorkerHandle] = {}
        self.git_bin = str(self.config.get("commands", {}).get("git") or "git")
        self.opencode_bin = str(self.config.get("commands", {}).get("opencode") or "opencode")
        self.python_bin = str(self.config.get("commands", {}).get("python") or sys.executable)
        self.config_path = workflow_dir / "config.json"
        self._config_mtime = self._config_file_mtime()

    # ------------------------------------------------------------------ utils

    def _config_file_mtime(self) -> int | None:
        try:
            return self.config_path.stat().st_mtime_ns
        except OSError:
            return None

    def refresh_config_if_changed(self) -> None:
        """Pick up runtime edits from `ctl mode` or manual config edits."""
        current = self._config_file_mtime()
        if current is None or current == self._config_mtime:
            return
        new_config = load_config(self.workflow_dir)
        self.config = new_config
        self.repo_root = Path(new_config.get("repo_root", "")).expanduser().resolve()
        self.github = GitHubGate(new_config)
        self.git_bin = str(new_config.get("commands", {}).get("git") or "git")
        self.opencode_bin = str(new_config.get("commands", {}).get("opencode") or "opencode")
        self.python_bin = str(new_config.get("commands", {}).get("python") or sys.executable)
        self._config_mtime = current

    def ticket_dir(self, ticket_id: str) -> Path:
        return self.workflow_dir / "tasks" / ticket_id

    def runs_dir(self, ticket_id: str, generation: int) -> Path:
        path = self.ticket_dir(ticket_id) / "runs" / f"gen-{generation}"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def logs_dir(self) -> Path:
        path = self.workflow_dir / "logs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def dev_worktree(self, ticket_id: str, generation: int) -> Path:
        return self.workflow_dir / "worktrees" / f"{ticket_id}-g{generation}"

    def review_worktree(self, ticket_id: str, cycle: int) -> Path:
        return self.workflow_dir / "worktrees" / f"{ticket_id}-review-{cycle}"

    def event(self, ticket_id: str, actor: str, event_type: str, *,
              from_status: str | None = None, to_status: str | None = None,
              detail: Any = None) -> None:
        self.db.append_event(
            ticket_id,
            actor,
            event_type,
            from_status=from_status,
            to_status=to_status,
            detail=detail,
        )

    def _update(self, ticket: dict[str, Any], **fields: Any) -> dict[str, Any]:
        return self.db.update_ticket(ticket["id"], expected_version=ticket["version"], **fields)

    def _transition(self, ticket: dict[str, Any], to_status: str, *,
                    event_type: str | None = None, detail: Any = None,
                    actor: str = "controller", **fields: Any) -> dict[str, Any]:
        from_status = ticket["status"]
        update = {"status": to_status, **fields}
        updated = self._update(ticket, **update)
        if event_type:
            self.event(
                ticket["id"],
                actor,
                event_type,
                from_status=from_status,
                to_status=to_status,
                detail=detail,
            )
        return updated

    def _log_path(self, ticket: dict[str, Any], role: str, cycle: int | None = None) -> Path:
        cycle_value = ticket["cycle"] if cycle is None else cycle
        return self.logs_dir() / (
            f"{ticket['id']}-{role}-gen{ticket['generation']}-cycle{cycle_value}.log"
        )

    def _load_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        try:
            return load_ticket_yaml(self.ticket_dir(ticket_id) / "ticket.yaml")
        except SchemaError:
            return None

    # --------------------------------------------------------------- infra state

    def _backoff_active(self) -> bool:
        until = self.db.get_kv("infra_backoff_until")
        parsed = parse_iso(until)
        return bool(parsed and utc_now() < parsed)

    def _reset_infra_state(self) -> None:
        self.db.delete_kv("infra_failures")
        self.db.delete_kv("infra_backoff_until")
        self.db.delete_kv("global_alert")

    def _record_infra(self, ticket: dict[str, Any], role: str, reason: str) -> None:
        failures = int(self.db.get_kv("infra_failures", "0") or "0") + 1
        backoff = (30, 120, 300)[min(failures - 1, 2)]
        self.db.set_kv("infra_failures", str(failures))
        self.db.set_kv("infra_backoff_until", iso_after(backoff))
        if failures >= 5:
            self.db.set_kv("global_alert", "1")
        fresh = self.db.get_ticket(ticket["id"])
        if fresh is not None:
            self._update(fresh, **CLEAR_WORKER)
        self.event(
            ticket["id"],
            "controller",
            "infra_error",
            from_status=ticket["status"],
            to_status=ticket["status"],
            detail={"role": role, "reason": reason, "failures": failures, "backoff_seconds": backoff},
        )

    def _infra_reason(self, handle: WorkerHandle | None, log_path: Path,
                      expected_report: Path) -> str | None:
        text = tail_text(log_path)
        match = INFRA_PATTERNS.search(text)
        if match:
            return f"log pattern: {match.group(0)}"
        if handle is not None:
            returncode = handle.process.poll()
            duration = time.time() - handle.started_at
            if returncode not in (0, None) and duration < 15.0 and not expected_report.exists():
                return f"short failure rc={returncode} duration={duration:.1f}s"
        return None

    # -------------------------------------------------------------- worker pool

    def _spawn_opencode(self, ticket: dict[str, Any], role: str, prompt: str,
                        *, cwd: Path, expected_report: Path, lease_minutes: float,
                        generation: int | None = None, cycle: int | None = None) -> None:
        generation_value = ticket["generation"] if generation is None else generation
        cycle_value = ticket["cycle"] if cycle is None else cycle
        log_path = self.logs_dir() / (
            f"{ticket['id']}-{role}-gen{generation_value}-cycle{cycle_value}.log"
        )
        args = [
            self.opencode_bin,
            "run",
            "--archived",
            "--auto",
            "--standalone",
            "--format",
            "json",
            "--agent",
            role,
        ]
        model = resolve_model(self.config, role if role != "pd_redesign" else "pd")
        if model:
            args.extend(["--model", model])
        args.append(prompt)
        spawned = spawn_process(args, cwd=cwd, env=worker_env(), log_path=log_path)
        pid = spawned.process.pid
        self.workers[ticket["id"]] = WorkerHandle(
            process=spawned.process,
            started_at=time.time(),
            role=role,
            expected_report=expected_report,
            log_path=log_path,
            cycle=cycle_value,
            generation=generation_value,
        )
        self._update(
            ticket,
            owner_role=role,
            worker_pid=pid,
            worker_pgid=pid,
            lease_until=minutes_after(lease_minutes),
        )
        self.event(
            ticket["id"],
            "controller",
            "worker_started",
            from_status=ticket["status"],
            to_status=ticket["status"],
            detail={
                "role": role,
                "pid": pid,
                "generation": generation_value,
                "cycle": cycle_value,
                "log": str(log_path),
                "expected_report": str(expected_report),
            },
        )

    def _hook_args(self, hook_name: str, extra: list[str]) -> list[str]:
        hook = hook_command(self.config, hook_name)
        if not hook.exists():
            raise FileNotFoundError(f"hook not found: {hook}")
        suffix = hook.suffix.lower()
        if suffix == ".py":
            return [self.python_bin, str(hook), *extra]
        if suffix == ".sh":
            py_sibling = hook.with_suffix(".py")
            if py_sibling.exists():
                return [self.python_bin, str(py_sibling), *extra]
            if os.name == "nt":
                return ["bash", str(hook), *extra]
            return ["bash", str(hook), *extra]
        return [str(hook), *extra]

    def _spawn_hook(self, ticket: dict[str, Any], role: str, args: list[str], *,
                    cwd: Path, expected_report: Path, lease_minutes: float,
                    log_path: Path) -> None:
        spawned = spawn_process(args, cwd=cwd, env=worker_env(), log_path=log_path)
        pid = spawned.process.pid
        self.workers[ticket["id"]] = WorkerHandle(
            process=spawned.process,
            started_at=time.time(),
            role=role,
            expected_report=expected_report,
            log_path=log_path,
            cycle=ticket["cycle"],
            generation=ticket["generation"],
        )
        self._update(
            ticket,
            owner_role=role,
            worker_pid=pid,
            worker_pgid=pid,
            lease_until=minutes_after(lease_minutes),
        )
        self.event(
            ticket["id"],
            "controller",
            "worker_started",
            from_status=ticket["status"],
            to_status=ticket["status"],
            detail={
                "role": role,
                "pid": pid,
                "generation": ticket["generation"],
                "cycle": ticket["cycle"],
                "log": str(log_path),
                "expected_report": str(expected_report),
            },
        )

    def _reconcile_workers(self) -> None:
        for ticket in self.db.list_tickets():
            if ticket["owner_role"] not in WORKER_ROLES:
                continue
            handle = self.workers.get(ticket["id"])
            pid = ticket.get("worker_pid")
            if handle is not None:
                returncode = handle.process.poll()
                alive = returncode is None
            else:
                returncode = None
                alive = pid_alive(pid)
            if alive:
                if lease_expired(ticket.get("lease_until")):
                    self._on_worker_timeout(ticket, handle)
                continue
            self._finalize_worker(ticket, handle, returncode)

    def _on_worker_timeout(self, ticket: dict[str, Any], handle: WorkerHandle | None) -> None:
        role = ticket["owner_role"]
        log_path = handle.log_path if handle else self._log_path(ticket, role or "worker")
        terminate_process_tree(ticket.get("worker_pid"), ticket.get("worker_pgid"))
        if handle is not None:
            try:
                handle.process.wait(timeout=1)
            except Exception:
                pass
        self.workers.pop(ticket["id"], None)
        fresh = self.db.get_ticket(ticket["id"])
        if fresh is None:
            return
        self._restore_contract_if_needed(fresh, role or "")
        cycle = fresh["cycle"]
        generation = fresh["generation"]
        if role == "developer":
            attempts = fresh["dev_attempts"] + 1
            max_attempts = int(self.config["limits"]["max_dev_attempts_per_round"])
            if attempts <= max_attempts:
                next_status = "rebasing" if fresh["status"] == "rebasing" else "in_progress"
                self._update(
                    fresh,
                    **CLEAR_WORKER,
                    status=next_status,
                    dev_attempts=attempts,
                    pause_reason=f"worker_timeout:{log_path}",
                )
            else:
                self._update(
                    fresh,
                    **CLEAR_WORKER,
                    status="blocked",
                    dev_attempts=attempts,
                    pause_reason=f"worker_timeout_exhausted:{log_path}",
                )
        elif role == "reviewer":
            remove_worktree(self.git_bin, self.repo_root, self.review_worktree(fresh["id"], cycle))
            self._reviewer_invalid(fresh, "reviewer lease expired", delete_report=False)
        else:
            failures = fresh["worker_failures"] + 1
            if failures > 2:
                self._update(
                    fresh,
                    **CLEAR_WORKER,
                    status="blocked",
                    worker_failures=failures,
                    pause_reason=f"worker_timeout_exhausted:{log_path}",
                )
            else:
                self._update(
                    fresh,
                    **CLEAR_WORKER,
                    worker_failures=failures,
                    pause_reason=f"worker_timeout:{log_path}",
                )
        cleanup_snapshot(self.workflow_dir, fresh["id"], generation, cycle)
        self.event(
            fresh["id"],
            "controller",
            "worker_timeout",
            from_status=fresh["status"],
            to_status=self.db.get_ticket(fresh["id"])["status"],  # type: ignore[index]
            detail={"role": role, "log": str(log_path)},
        )

    def _restore_contract_if_needed(self, ticket: dict[str, Any], role: str) -> bool:
        if role not in ("developer", "reviewer"):
            return True
        ticket_data = self._load_ticket(ticket["id"])
        if ticket_data is None:
            return False
        snap = snapshot_path(
            self.workflow_dir, ticket["id"], ticket["generation"], ticket["cycle"]
        )
        files = contract_files(self.ticket_dir(ticket["id"]), self.repo_root, ticket_data)
        expected = ticket.get("spec_hash")
        if expected and snap.exists():
            if verify_and_restore(files, snap, expected):
                return True
            self.event(
                ticket["id"],
                "controller",
                "contract_tampered",
                detail={"role": role, "rollback": True},
            )
            return False
        return True

    def _finalize_worker(self, ticket: dict[str, Any], handle: WorkerHandle | None,
                         returncode: int | None) -> None:
        role = ticket["owner_role"]
        self.workers.pop(ticket["id"], None)
        fresh = self.db.get_ticket(ticket["id"])
        if fresh is None or fresh["owner_role"] != role:
            return
        if role in ("developer", "reviewer"):
            intact = self._restore_contract_if_needed(fresh, role or "")
            if not intact:
                cleanup_snapshot(
                    self.workflow_dir, fresh["id"], fresh["generation"], fresh["cycle"]
                )
                if role == "developer":
                    attempts = fresh["dev_attempts"] + 1
                    max_attempts = int(self.config["limits"]["max_dev_attempts_per_round"])
                    if attempts <= max_attempts:
                        self._update(
                            fresh,
                            **CLEAR_WORKER,
                            status="in_progress",
                            dev_attempts=attempts,
                            pause_reason="contract_tampered",
                        )
                    else:
                        self._update(
                            fresh,
                            **CLEAR_WORKER,
                            status="blocked",
                            dev_attempts=attempts,
                            pause_reason="contract_tampered",
                        )
                else:
                    self._reviewer_invalid(fresh, "contract tampered", delete_report=False)
                return
        if role == "developer":
            self._finalize_developer(fresh, handle, returncode)
        elif role == "reviewer":
            self._finalize_reviewer(fresh, handle, returncode)
        elif role == "plan_reviewer":
            self._finalize_plan_reviewer(fresh, handle, returncode)
        elif role == "pd_redesign":
            self._finalize_pd(fresh, handle, returncode)

    # ------------------------------------------------------ role finalization

    def _finalize_developer(self, ticket: dict[str, Any], handle: WorkerHandle | None,
                            returncode: int | None) -> None:
        cycle = ticket["cycle"]
        generation = ticket["generation"]
        report = self.runs_dir(ticket["id"], generation) / f"dev-{cycle}.md"
        log_path = handle.log_path if handle else self._log_path(ticket, "developer", cycle)
        if not report.exists():
            infra = self._infra_reason(handle, log_path, report)
            if infra:
                self._record_infra(ticket, "developer", infra)
                cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)
                return
            attempts = ticket["dev_attempts"] + 1
            max_attempts = int(self.config["limits"]["max_dev_attempts_per_round"])
            if attempts <= max_attempts:
                next_status = "rebasing" if ticket["status"] == "rebasing" else "in_progress"
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status=next_status,
                    dev_attempts=attempts,
                    pause_reason=f"invalid_dev_report:{cycle}",
                )
            else:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status="blocked",
                    dev_attempts=attempts,
                    pause_reason=f"invalid_dev_report_exhausted:{cycle}",
                )
            self.event(
                ticket["id"],
                "controller",
                "invalid_dev_report",
                detail={"cycle": cycle, "returncode": returncode, "log": str(log_path)},
            )
            cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)
            return
        try:
            data = validate_dev_report(
                report, ticket_id=ticket["id"], generation=generation, cycle=cycle
            )
        except SchemaError as exc:
            infra = self._infra_reason(handle, log_path, report)
            if infra:
                self._record_infra(ticket, "developer", infra)
                cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)
                return
            attempts = ticket["dev_attempts"] + 1
            max_attempts = int(self.config["limits"]["max_dev_attempts_per_round"])
            next_status = "rebasing" if ticket["status"] == "rebasing" else "in_progress"
            if attempts <= max_attempts:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status=next_status,
                    dev_attempts=attempts,
                    pause_reason=f"invalid_dev_report:{cycle}",
                )
            else:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status="blocked",
                    dev_attempts=attempts,
                    pause_reason=f"invalid_dev_report_exhausted:{cycle}",
                )
            self.event(
                ticket["id"],
                "controller",
                "invalid_dev_report",
                detail={"cycle": cycle, "errors": exc.errors, "log": str(log_path)},
            )
            cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)
            return
        self._reset_infra_state()
        if data.get("outcome") == "blocked":
            blocked_type = data.get("blocked_type") or "other"
            self._update(
                ticket,
                **CLEAR_WORKER,
                status="blocked",
                pause_reason=f"dev_blocked:{blocked_type}:{cycle}",
            )
            self.event(
                ticket["id"],
                "developer",
                "dev_blocked",
                from_status=ticket["status"],
                to_status="blocked",
                detail={"blocked_type": blocked_type, "report": str(report)},
            )
            cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)
            return
        self._update(
            ticket,
            **{**CLEAR_WORKER, "owner_role": "verifying"},
            status="verifying",
            pause_reason=None,
            worker_failures=0,
        )
        self.event(
            ticket["id"],
            "developer",
            "developer_reported",
            from_status=ticket["status"],
            to_status="verifying",
            detail={"cycle": cycle, "report": str(report)},
        )

    def _reviewer_invalid(self, ticket: dict[str, Any], reason: str, *,
                          delete_report: bool = True) -> None:
        cycle = ticket["cycle"]
        generation = ticket["generation"]
        report = self.runs_dir(ticket["id"], generation) / f"review-{cycle}.md"
        if delete_report and report.exists():
            try:
                report.unlink()
            except OSError:
                pass
        failures = ticket["worker_failures"] + 1
        if failures > 2:
            self._update(
                ticket,
                **CLEAR_WORKER,
                status="blocked",
                worker_failures=failures,
                pause_reason=f"reviewer_failed:{reason}",
            )
        else:
            self._update(
                ticket,
                **CLEAR_WORKER,
                worker_failures=failures,
                pause_reason=f"reviewer_invalid:{reason}",
            )
        self.event(
            ticket["id"],
            "controller",
            "reviewer_invalid",
            from_status=ticket["status"],
            to_status=self.db.get_ticket(ticket["id"])["status"],  # type: ignore[index]
            detail={"reason": reason, "cycle": cycle},
        )
        cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)

    def _finalize_reviewer(self, ticket: dict[str, Any], handle: WorkerHandle | None,
                           returncode: int | None) -> None:
        cycle = ticket["cycle"]
        generation = ticket["generation"]
        review_wt = self.review_worktree(ticket["id"], cycle)
        expected_head = ticket.get("head_sha")
        if review_wt.exists():
            try:
                actual_head = head_sha(self.git_bin, review_wt)
                wt_status = status_porcelain(self.git_bin, review_wt)
            except GitError as exc:
                remove_worktree(self.git_bin, self.repo_root, review_wt)
                self._reviewer_invalid(ticket, f"review worktree unreadable: {exc}")
                return
            if expected_head and actual_head != expected_head:
                remove_worktree(self.git_bin, self.repo_root, review_wt)
                self._reviewer_invalid(ticket, "review worktree HEAD changed")
                return
            if wt_status.strip():
                remove_worktree(self.git_bin, self.repo_root, review_wt)
                self._reviewer_invalid(ticket, "review worktree was modified")
                return
        report = self.runs_dir(ticket["id"], generation) / f"review-{cycle}.md"
        log_path = handle.log_path if handle else self._log_path(ticket, "reviewer", cycle)
        remove_worktree(self.git_bin, self.repo_root, review_wt)
        if not report.exists():
            infra = self._infra_reason(handle, log_path, report)
            if infra:
                self._record_infra(ticket, "reviewer", infra)
                cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)
                return
            self._reviewer_invalid(ticket, "review report missing", delete_report=False)
            return
        try:
            data = validate_review_report(
                report, ticket_id=ticket["id"], generation=generation, cycle=cycle
            )
        except SchemaError as exc:
            infra = self._infra_reason(handle, log_path, report)
            if infra:
                self._record_infra(ticket, "reviewer", infra)
                cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)
                return
            self._reviewer_invalid(ticket, f"invalid review report: {exc}", delete_report=True)
            return
        self._reset_infra_state()
        verdict = data["verdict"]
        try:
            if self.github.enabled and ticket.get("head_sha"):
                state = "success" if verdict == "approve" else "failure"
                self.github.set_status(
                    ticket["head_sha"],
                    self.github.reviewer_context,
                    state,
                    f"Round {ticket['review_round'] + 1}: {verdict}",
                )
                if ticket.get("pr_number"):
                    self.github.comment_pr(int(ticket["pr_number"]), report)
        except GitHubError as exc:
            self._record_infra(ticket, "reviewer", f"github: {exc}")
            cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)
            return
        cleanup_snapshot(self.workflow_dir, ticket["id"], generation, cycle)
        if verdict == "approve":
            ticket_data = self._load_ticket(ticket["id"]) or {}
            mode = ticket_autonomy_mode(self.config, ticket.get("autonomy_mode"))
            decision = gate_decision(
                self.config,
                "before_merge",
                mode,
                high_risk=bool(ticket_data.get("high_risk")),
                verification=str(ticket_data.get("verification", "auto")),
            )
            fields: dict[str, Any] = {
                **CLEAR_WORKER,
                "last_verdict": "approve",
                "worker_failures": 0,
                "pause_reason": None,
            }
            if decision == "confirm":
                fields.update(status="awaiting_merge_confirm", pause_reason="awaiting_merge_confirm")
            else:
                fields.update(status="approved")
            updated = self._update(ticket, **fields)
            self.event(
                ticket["id"],
                "reviewer",
                "reviewer_approved",
                from_status=ticket["status"],
                to_status=updated["status"],
                detail={"cycle": cycle, "design_concern": data.get("design_concern"), "gate": decision},
            )
            return
        new_round = ticket["review_round"] + 1
        max_rounds = int(self.config["limits"]["max_review_rounds"])
        if new_round >= max_rounds:
            next_status = "needs_redesign"
            pause_reason = f"review_failed_{new_round}_rounds"
        else:
            next_status = "changes_requested"
            pause_reason = None
        updated = self._update(
            ticket,
            **CLEAR_WORKER,
            status=next_status,
            review_round=new_round,
            dev_attempts=0,
            worker_failures=0,
            last_verdict="changes_requested",
            pause_reason=pause_reason,
        )
        self.event(
            ticket["id"],
            "reviewer",
            "reviewer_rejected",
            from_status=ticket["status"],
            to_status=updated["status"],
            detail={
                "cycle": cycle,
                "round": new_round,
                "design_concern": data.get("design_concern"),
                "report": str(report),
            },
        )

    def _apply_plan_review_result(self, ticket: dict[str, Any], data: dict[str, Any]) -> None:
        level = str(data["level"])
        ticket_data, errors = validate_ticket_dir(
            self.ticket_dir(ticket["id"]), self.repo_root
        )
        if errors:
            updated = self._update(
                ticket,
                **CLEAR_WORKER,
                status="blocked",
                pause_reason=f"plan_review_invalid_ticket:{'; '.join(errors)}",
            )
            self.event(
                ticket["id"],
                "controller",
                "plan_review_invalid_ticket",
                from_status=ticket["status"],
                to_status=updated["status"],
                detail={"errors": errors},
            )
            return
        mode = ticket_autonomy_mode(self.config, ticket.get("autonomy_mode"))
        decision = gate_decision(self.config, "after_plan_review", mode, plan_level=level)
        fields: dict[str, Any] = {
            **CLEAR_WORKER,
            "plan_review_level": level,
            "worker_failures": 0,
            "pause_reason": None,
        }
        if decision == "confirm":
            fields.update(status="awaiting_plan_confirm", pause_reason=f"awaiting_plan_confirm:{level}")
        else:
            fields.update(status="ready")
        updated = self._update(ticket, **fields)
        self._reset_infra_state()
        self.event(
            ticket["id"],
            "plan_reviewer",
            "plan_reviewed",
            from_status=ticket["status"],
            to_status=updated["status"],
            detail={"level": level, "gate": decision},
        )

    def _finalize_plan_reviewer(self, ticket: dict[str, Any], handle: WorkerHandle | None,
                                returncode: int | None) -> None:
        generation = ticket["generation"]
        report = self.ticket_dir(ticket["id"]) / "plan" / f"review-{generation + 1}.md"
        log_path = handle.log_path if handle else self._log_path(ticket, "plan_reviewer", ticket["cycle"])
        if not report.exists():
            infra = self._infra_reason(handle, log_path, report)
            if infra:
                self._record_infra(ticket, "plan_reviewer", infra)
                return
            failures = ticket["worker_failures"] + 1
            if failures > 2:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status="blocked",
                    worker_failures=failures,
                    pause_reason=f"plan_reviewer_failed:missing:{log_path}",
                )
            else:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    worker_failures=failures,
                    pause_reason=f"plan_reviewer_invalid:missing:{log_path}",
                )
            self.event(
                ticket["id"],
                "controller",
                "invalid_plan_review",
                detail={"reason": "missing", "returncode": returncode},
            )
            return
        try:
            data = validate_plan_review(report, ticket_id=ticket["id"])
        except SchemaError as exc:
            infra = self._infra_reason(handle, log_path, report)
            if infra:
                self._record_infra(ticket, "plan_reviewer", infra)
                return
            failures = ticket["worker_failures"] + 1
            if failures > 2:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status="blocked",
                    worker_failures=failures,
                    pause_reason=f"plan_reviewer_failed:invalid:{log_path}",
                )
            else:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    worker_failures=failures,
                    pause_reason=f"plan_reviewer_invalid:invalid:{log_path}",
                )
            self.event(
                ticket["id"],
                "controller",
                "invalid_plan_review",
                detail={"errors": exc.errors, "returncode": returncode},
            )
            return
        self._apply_plan_review_result(ticket, data)

    def _finalize_pd(self, ticket: dict[str, Any], handle: WorkerHandle | None,
                     returncode: int | None) -> None:
        next_generation = ticket["generation"] + 1
        report = self.ticket_dir(ticket["id"]) / "pd" / f"redesign-{next_generation}.md"
        log_path = handle.log_path if handle else self._log_path(ticket, "pd_redesign", ticket["cycle"])
        if not report.exists():
            infra = self._infra_reason(handle, log_path, report)
            if infra:
                self._record_infra(ticket, "pd_redesign", infra)
                return
            failures = ticket["worker_failures"] + 1
            if failures > 2:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status="blocked",
                    worker_failures=failures,
                    pause_reason=f"pd_redesign_failed:missing:{log_path}",
                )
            else:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    worker_failures=failures,
                    pause_reason=f"pd_redesign_invalid:missing:{log_path}",
                )
            self.event(
                ticket["id"],
                "controller",
                "invalid_redesign",
                detail={"reason": "missing", "returncode": returncode},
            )
            return
        try:
            data = validate_redesign_report(report, ticket_id=ticket["id"])
        except SchemaError as exc:
            failures = ticket["worker_failures"] + 1
            if failures > 2:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status="blocked",
                    worker_failures=failures,
                    pause_reason="pd_redesign_failed:invalid",
                )
            else:
                self._update(
                    ticket,
                    **CLEAR_WORKER,
                    worker_failures=failures,
                    pause_reason="pd_redesign_invalid:invalid",
                )
            self.event(
                ticket["id"],
                "controller",
                "invalid_redesign",
                detail={"errors": exc.errors},
            )
            return
        ticket_data, errors = validate_ticket_dir(self.ticket_dir(ticket["id"]), self.repo_root)
        if errors:
            updated = self._update(
                ticket,
                **CLEAR_WORKER,
                status="blocked",
                pause_reason=f"pd_invalid_ticket:{'; '.join(errors)}",
            )
            self.event(
                ticket["id"],
                "controller",
                "pd_invalid_ticket",
                from_status=ticket["status"],
                to_status=updated["status"],
                detail={"errors": errors},
            )
            return
        self._reset_infra_state()
        action = data["action"]
        strategy = data["branch_strategy"]
        fresh = self._update(
            ticket,
            **CLEAR_WORKER,
            worker_failures=0,
            redesign_strategy=strategy,
        )
        if action == "cancel":
            updated = self._update(
                fresh,
                status="cancelled",
                pause_reason="pd_cancel",
            )
            self.event(
                ticket["id"],
                "pd",
                "redesign_cancel",
                from_status=ticket["status"],
                to_status=updated["status"],
            )
            return
        if action == "human_escalation":
            updated = self._update(
                fresh,
                status="human_escalation",
                pause_reason="pd_requested_human_escalation",
            )
            self.event(
                ticket["id"],
                "pd",
                "redesign_human_escalation",
                from_status=ticket["status"],
                to_status=updated["status"],
            )
            return
        if action == "split_tickets":
            updated = self._update(
                fresh,
                status="cancelled",
                pause_reason=f"pd_split_tickets:redesign-{next_generation}",
            )
            self.event(
                ticket["id"],
                "pd",
                "redesign_split_tickets",
                from_status=ticket["status"],
                to_status=updated["status"],
                detail={"report": str(report)},
            )
            return
        mode = ticket_autonomy_mode(self.config, ticket.get("autonomy_mode"))
        decision = gate_decision(self.config, "after_redesign", mode)
        if decision == "confirm":
            updated = self._update(
                fresh,
                status="awaiting_redesign_confirm",
                pause_reason="awaiting_redesign_confirm",
                redesign_strategy=strategy,
            )
            self.event(
                ticket["id"],
                "pd",
                "redesign_ready_for_confirm",
                from_status=ticket["status"],
                to_status=updated["status"],
                detail={"report": str(report), "branch_strategy": strategy},
            )
        else:
            self._advance_generation(fresh, strategy, actor="pd")

    # -------------------------------------------------------------- transitions

    def _advance_generation(self, ticket: dict[str, Any], strategy: str, *, actor: str) -> None:
        generation = ticket["generation"]
        next_generation = generation + 1
        old_worktree = Path(ticket["worktree_path"]) if ticket.get("worktree_path") else None
        old_branch = ticket.get("branch_name")
        old_pr = ticket.get("pr_number")
        if old_worktree is not None:
            remove_worktree(self.git_bin, self.repo_root, old_worktree)
        if old_branch and strategy == "reset_from_base":
            delete_branch(self.git_bin, self.repo_root, old_branch)
        if old_pr and self.github.enabled:
            try:
                self.github.close_pr(int(old_pr))
            except GitHubError:
                pass
        updated = self._update(
            ticket,
            generation=next_generation,
            status="ready",
            review_round=0,
            dev_attempts=0,
            merge_retries=0,
            cycle=0,
            spec_hash=None,
            last_verdict=None,
            plan_review_level=None,
            worktree_path=None,
            branch_name=None,
            pr_number=None,
            pr_url=None,
            head_sha=None,
            merge_commit=None,
            pause_reason=None,
            redesign_strategy=strategy,
            worker_failures=0,
            **CLEAR_WORKER,
        )
        self.event(
            ticket["id"],
            actor,
            "generation_advanced",
            from_status=ticket["status"],
            to_status=updated["status"],
            detail={"from_generation": generation, "to_generation": next_generation, "strategy": strategy},
        )

    def approve_ticket(self, ticket_id: str, *, actor: str = "human") -> bool:
        ticket = self.db.get_ticket(ticket_id)
        if ticket is None:
            raise SystemExit(f"ticket not found: {ticket_id}")
        status = ticket["status"]
        if status == "awaiting_plan_confirm":
            updated = self._transition(
                ticket,
                "ready",
                event_type="human_approved",
                actor=actor,
                pause_reason=None,
                **CLEAR_WORKER,
            )
        elif status == "awaiting_review_confirm":
            updated = self._transition(
                ticket,
                "in_review",
                event_type="human_approved",
                actor=actor,
                pause_reason=None,
                **CLEAR_WORKER,
            )
        elif status == "awaiting_merge_confirm":
            updated = self._transition(
                ticket,
                "approved",
                event_type="human_approved",
                actor=actor,
                pause_reason=None,
                **CLEAR_WORKER,
            )
        elif status == "awaiting_redesign_confirm":
            strategy = ticket.get("redesign_strategy") or "reset_from_base"
            self._advance_generation(ticket, strategy, actor=actor)
            updated = self.db.get_ticket(ticket_id)
        else:
            raise SystemExit(f"ticket {ticket_id} is not awaiting approval (status={status})")
        assert updated is not None
        return True

    def pause_ticket(self, ticket_id: str) -> None:
        ticket = self.db.get_ticket(ticket_id)
        if ticket is None:
            raise SystemExit(f"ticket not found: {ticket_id}")
        reason = ticket.get("pause_reason") or ""
        if not reason.startswith("paused:"):
            reason = "paused:" + reason
        self._update(ticket, paused=1, pause_reason=reason)
        self.event(
            ticket_id,
            "human",
            "paused",
            from_status=ticket["status"],
            to_status=ticket["status"],
        )

    def resume_ticket(self, ticket_id: str) -> None:
        ticket = self.db.get_ticket(ticket_id)
        if ticket is None:
            raise SystemExit(f"ticket not found: {ticket_id}")
        reason = ticket.get("pause_reason") or ""
        if reason.startswith("paused:"):
            reason = reason[len("paused:") :]
        self._update(ticket, paused=0, pause_reason=reason or None)
        self.event(
            ticket_id,
            "human",
            "resumed",
            from_status=ticket["status"],
            to_status=ticket["status"],
        )

    def cancel_ticket(self, ticket_id: str) -> None:
        ticket = self.db.get_ticket(ticket_id)
        if ticket is None:
            raise SystemExit(f"ticket not found: {ticket_id}")
        if ticket.get("worker_pid"):
            terminate_process_tree(ticket.get("worker_pid"), ticket.get("worker_pgid"))
        self.workers.pop(ticket_id, None)
        cleanup_snapshot(
            self.workflow_dir, ticket_id, ticket["generation"], ticket["cycle"]
        )
        updated = self._transition(
            ticket,
            "cancelled",
            event_type="cancelled",
            actor="human",
            pause_reason="cancelled_by_human",
            **CLEAR_WORKER,
        )
        if ticket.get("worktree_path"):
            remove_worktree(self.git_bin, self.repo_root, Path(ticket["worktree_path"]))
        if updated.get("pr_number") and self.github.enabled:
            try:
                self.github.close_pr(int(updated["pr_number"]))
            except GitHubError:
                pass

    def reset_infra(self, *, actor: str = "human") -> None:
        self._reset_infra_state()
        self.event("__controller__", actor, "infra_reset")

    # ----------------------------------------------------------- dispatch helpers

    def _active_dev_count(self, ticket_id: str) -> int:
        count = 0
        for other in self.db.list_tickets():
            if other["id"] == ticket_id:
                continue
            if other["status"] in ("in_progress", "verifying", "rebasing"):
                count += 1
        return count

    def _active_review_count(self, ticket_id: str) -> int:
        count = 0
        for other in self.db.list_tickets():
            if other["id"] == ticket_id:
                continue
            if other["owner_role"] == "reviewer" and other["status"] == "in_review":
                count += 1
        return count

    def _dependencies_ready(self, ticket: dict[str, Any], ticket_data: dict[str, Any]) -> bool:
        for dep in ticket_data.get("depends_on") or []:
            row = self.db.get_ticket(str(dep))
            if row is None or row["status"] != "merged":
                return False
        return True

    def _touches_clear(self, ticket: dict[str, Any], ticket_data: dict[str, Any]) -> bool:
        own = [str(item) for item in (ticket_data.get("touches") or [])]
        for other in self.db.list_tickets():
            if other["id"] == ticket["id"] or other["status"] not in ACTIVE_TOUCH_STATUSES:
                continue
            other_data = self._load_ticket(other["id"])
            if not other_data:
                continue
            other_touches = [str(item) for item in (other_data.get("touches") or [])]
            for a in own:
                for b in other_touches:
                    if globs_overlap(a, b):
                        return False
        return True

    def _run_bootstrap(self, ticket_id: str, worktree: Path, ticket: dict[str, Any]) -> bool:
        try:
            args = self._hook_args(
                "worktree_bootstrap",
                [ticket_id, str(worktree), "--workflow-dir", str(self.workflow_dir)],
            )
        except FileNotFoundError:
            return True
        result = run_command(
            args,
            cwd=self.workflow_dir,
            env=worker_env(),
            timeout=600.0,
        )
        if result.returncode != 0:
            self.event(
                ticket_id,
                "controller",
                "bootstrap_failed",
                detail={"returncode": result.returncode, "stdout": result.stdout[-2000:], "stderr": result.stderr[-2000:]},
            )
            return False
        return True

    def _snapshot_before_worker(self, ticket: dict[str, Any], ticket_data: dict[str, Any],
                                generation: int, cycle: int) -> str:
        files = contract_files(self.ticket_dir(ticket["id"]), self.repo_root, ticket_data)
        snap = snapshot_path(self.workflow_dir, ticket["id"], generation, cycle)
        return snapshot_contract(files, snap)

    def _dispatch_developer(self, ticket: dict[str, Any], *, create_new: bool,
                            rebase: bool = False, target_status: str = "in_progress",
                            latest_review: Path | None = None,
                            prev_verify_log: Path | None = None) -> bool:
        ticket_id = ticket["id"]
        ticket_data = self._load_ticket(ticket_id)
        if ticket_data is None:
            fresh = self.db.get_ticket(ticket_id)
            if fresh is not None:
                self._update(
                    fresh,
                    **CLEAR_WORKER,
                    status="blocked",
                    pause_reason="invalid_ticket_yaml",
                )
            return False
        generation = ticket["generation"]
        worktree = self.dev_worktree(ticket_id, generation)
        branch = ticket.get("branch_name") or f"fix/{ticket_id}-g{generation}"
        base_branch = str(ticket_data.get("base_branch") or "main")
        try:
            if not worktree.exists() or not (worktree / ".git").exists():
                if create_new and ticket.get("worktree_path") and Path(ticket["worktree_path"]) != worktree:
                    remove_worktree(self.git_bin, self.repo_root, Path(ticket["worktree_path"]))
                strategy = ticket.get("redesign_strategy") or "reset_from_base"
                source_branch = None
                reset_from_base = True
                if generation > 0 and strategy == "keep_branch":
                    source_branch = f"fix/{ticket_id}-g{generation - 1}"
                    reset_from_base = False
                ensure_dev_worktree(
                    self.git_bin,
                    self.repo_root,
                    worktree,
                    branch,
                    base_branch,
                    reset_from_base=reset_from_base,
                    source_branch=source_branch,
                )
                if not self._run_bootstrap(ticket_id, worktree, ticket):
                    fresh = self.db.get_ticket(ticket_id)
                    if fresh is not None:
                        self._update(
                            fresh,
                            **CLEAR_WORKER,
                            status="blocked",
                            pause_reason="bootstrap_failed",
                        )
                    return False
        except GitError as exc:
            fresh = self.db.get_ticket(ticket_id)
            if fresh is not None:
                self._update(
                    fresh,
                    **CLEAR_WORKER,
                    status="blocked",
                    pause_reason=f"worktree_error:{exc}",
                )
            self.event(ticket_id, "controller", "worktree_error", detail={"error": str(exc)})
            return False

        new_cycle = ticket["cycle"] + 1
        expected = self.runs_dir(ticket_id, generation) / f"dev-{new_cycle}.md"
        expected.parent.mkdir(parents=True, exist_ok=True)
        spec_hash = self._snapshot_before_worker(ticket, ticket_data, generation, new_cycle)
        prompt = developer_prompt(
            ticket_id=ticket_id,
            generation=generation,
            cycle=new_cycle,
            round_number=ticket["review_round"] + 1,
            workflow_dir=self.workflow_dir,
            ticket_dir=self.ticket_dir(ticket_id),
            repo_root=self.repo_root,
            worktree=worktree,
            branch=branch,
            base_branch=base_branch,
            expected_output=expected,
            latest_review=latest_review,
            prev_verify_log=prev_verify_log,
            rebase=rebase,
        )
        updated = self._update(
            ticket,
            status=target_status,
            cycle=new_cycle,
            worktree_path=str(worktree),
            branch_name=branch,
            spec_hash=spec_hash,
            pause_reason=None,
        )
        try:
            self._spawn_opencode(
                updated,
                "developer",
                prompt,
                cwd=worktree,
                expected_report=expected,
                lease_minutes=float(self.config["limits"]["dev_lease_minutes"]),
                generation=generation,
                cycle=new_cycle,
            )
        except OSError as exc:
            fresh = self.db.get_ticket(ticket_id)
            if fresh is not None:
                self._record_infra(fresh, "developer", f"spawn failed: {exc}")
            cleanup_snapshot(self.workflow_dir, ticket_id, generation, new_cycle)
            return False
        self.event(
            ticket_id,
            "controller",
            "dispatch_developer",
            from_status=ticket["status"],
            to_status=target_status,
            detail={"generation": generation, "cycle": new_cycle, "rebase": rebase, "worktree": str(worktree)},
        )
        return True

    def _dispatch_reviewer(self, ticket: dict[str, Any]) -> bool:
        ticket_id = ticket["id"]
        ticket_data = self._load_ticket(ticket_id)
        if ticket_data is None:
            return False
        cycle = ticket["cycle"]
        generation = ticket["generation"]
        review_wt = self.review_worktree(ticket_id, cycle)
        ref = ticket.get("head_sha") or ticket.get("branch_name") or "HEAD"
        try:
            create_detached_worktree(self.git_bin, self.repo_root, review_wt, str(ref))
        except GitError as exc:
            self._record_infra(ticket, "reviewer", f"create review worktree failed: {exc}")
            return False
        expected = self.runs_dir(ticket_id, generation) / f"review-{cycle}.md"
        verify_log = self.runs_dir(ticket_id, generation) / f"verify-{cycle}.log"
        dev_report = self.runs_dir(ticket_id, generation) / f"dev-{cycle}.md"
        spec_hash = self._snapshot_before_worker(ticket, ticket_data, generation, cycle)
        prompt = reviewer_prompt(
            ticket_id=ticket_id,
            generation=generation,
            cycle=cycle,
            round_number=ticket["review_round"] + 1,
            workflow_dir=self.workflow_dir,
            ticket_dir=self.ticket_dir(ticket_id),
            repo_root=self.repo_root,
            review_worktree=review_wt,
            branch=str(ticket.get("branch_name") or ""),
            base_branch=str(ticket_data.get("base_branch") or "main"),
            head_sha=str(ticket.get("head_sha") or ""),
            verify_log=verify_log,
            expected_output=expected,
            latest_dev_report=dev_report,
        )
        updated = self._update(ticket, spec_hash=spec_hash, pause_reason=None)
        try:
            self._spawn_opencode(
                updated,
                "reviewer",
                prompt,
                cwd=review_wt,
                expected_report=expected,
                lease_minutes=float(self.config["limits"]["review_lease_minutes"]),
                generation=generation,
                cycle=cycle,
            )
        except OSError as exc:
            remove_worktree(self.git_bin, self.repo_root, review_wt)
            fresh = self.db.get_ticket(ticket_id)
            if fresh is not None:
                self._record_infra(fresh, "reviewer", f"spawn failed: {exc}")
            return False
        self.event(
            ticket_id,
            "controller",
            "dispatch_reviewer",
            from_status=ticket["status"],
            to_status=ticket["status"],
            detail={"generation": generation, "cycle": cycle, "worktree": str(review_wt)},
        )
        return True

    def _dispatch_plan_reviewer(self, ticket: dict[str, Any]) -> bool:
        ticket_id = ticket["id"]
        generation = ticket["generation"]
        expected = self.ticket_dir(ticket_id) / "plan" / f"review-{generation + 1}.md"
        expected.parent.mkdir(parents=True, exist_ok=True)
        review_cfg = self.config.get("plan_reviewer") or {}
        driver = str(review_cfg.get("driver") or "cli")
        if driver == "external":
            return False
        log_path = self._log_path(ticket, "plan_reviewer", ticket["cycle"])
        try:
            args = self._hook_args(
                "run_plan_reviewer",
                [ticket_id, "--workflow-dir", str(self.workflow_dir), "--generation", str(generation)],
            )
        except FileNotFoundError as exc:
            self._record_infra(ticket, "plan_reviewer", str(exc))
            return False
        try:
            self._spawn_hook(
                ticket,
                "plan_reviewer",
                args,
                cwd=self.workflow_dir,
                expected_report=expected,
                lease_minutes=float(self.config["limits"]["plan_review_lease_minutes"]),
                log_path=log_path,
            )
        except OSError as exc:
            self._record_infra(ticket, "plan_reviewer", f"spawn failed: {exc}")
            return False
        self.event(
            ticket_id,
            "controller",
            "dispatch_plan_reviewer",
            from_status=ticket["status"],
            to_status=ticket["status"],
            detail={"generation": generation, "expected_report": str(expected)},
        )
        return True

    def _dispatch_pd_redesign(self, ticket: dict[str, Any]) -> bool:
        ticket_id = ticket["id"]
        generation = ticket["generation"]
        next_generation = generation + 1
        expected = self.ticket_dir(ticket_id) / "pd" / f"redesign-{next_generation}.md"
        expected.parent.mkdir(parents=True, exist_ok=True)
        runs = self.runs_dir(ticket_id, generation)
        review_reports = sorted(runs.glob("review-*.md"))
        dev_reports = sorted(runs.glob("dev-*.md"))
        verify_logs = sorted(runs.glob("verify-*.log"))
        prompt = pd_redesign_prompt(
            ticket_id=ticket_id,
            generation=generation,
            next_generation=next_generation,
            workflow_dir=self.workflow_dir,
            ticket_dir=self.ticket_dir(ticket_id),
            repo_root=self.repo_root,
            expected_output=expected,
            review_reports=review_reports,
            dev_reports=dev_reports,
            verify_logs=verify_logs,
        )
        try:
            self._spawn_opencode(
                ticket,
                "pd_redesign",
                prompt,
                cwd=self.repo_root,
                expected_report=expected,
                lease_minutes=float(self.config["limits"]["pd_lease_minutes"]),
                generation=generation,
                cycle=ticket["cycle"],
            )
        except OSError as exc:
            self._record_infra(ticket, "pd_redesign", f"spawn failed: {exc}")
            return False
        self.event(
            ticket_id,
            "controller",
            "dispatch_pd_redesign",
            from_status=ticket["status"],
            to_status=ticket["status"],
            detail={"generation": generation, "next_generation": next_generation, "expected_report": str(expected)},
        )
        return True

    # --------------------------------------------------------------- processing

    def _sync_ticket_dirs(self) -> None:
        tasks_root = self.workflow_dir / "tasks"
        tasks_root.mkdir(parents=True, exist_ok=True)
        for task_dir in sorted(tasks_root.iterdir()):
            if not task_dir.is_dir():
                continue
            yaml_path = task_dir / "ticket.yaml"
            if not yaml_path.exists():
                continue
            ticket_id = task_dir.name
            if self.db.get_ticket(ticket_id) is None:
                title = extract_title(task_dir / "ticket.md", ticket_id)
                self.db.create_ticket(ticket_id, title=title, ticket_dir=str(task_dir))
                self.event(ticket_id, "controller", "ticket_discovered", to_status="draft")

    def _process_draft(self, ticket: dict[str, Any]) -> None:
        ticket_data, errors = validate_ticket_dir(self.ticket_dir(ticket["id"]), self.repo_root)
        if errors:
            reason = "invalid_ticket:" + "; ".join(errors)
            if ticket.get("pause_reason") != reason:
                self._update(ticket, pause_reason=reason)
                self.event(
                    ticket["id"],
                    "controller",
                    "invalid_ticket",
                    from_status="draft",
                    to_status="draft",
                    detail={"errors": errors},
                )
            return
        if is_plan_review_enabled(ticket_data):
            updated = self._update(ticket, status="plan_review", pause_reason=None)
            self.event(
                ticket["id"],
                "controller",
                "plan_review_enabled",
                from_status="draft",
                to_status=updated["status"],
            )
        else:
            updated = self._update(ticket, status="ready", pause_reason=None)
            self.event(
                ticket["id"],
                "controller",
                "ticket_ready",
                from_status="draft",
                to_status=updated["status"],
            )

    def _process_plan_review(self, ticket: dict[str, Any]) -> None:
        generation = ticket["generation"]
        report = self.ticket_dir(ticket["id"]) / "plan" / f"review-{generation + 1}.md"
        if ticket["owner_role"] == "plan_reviewer":
            return
        if report.exists():
            try:
                data = validate_plan_review(report, ticket_id=ticket["id"])
            except SchemaError as exc:
                driver = str((self.config.get("plan_reviewer") or {}).get("driver") or "cli")
                if driver == "external":
                    reason = "invalid_plan_review_external:" + "; ".join(exc.errors)
                    if ticket.get("pause_reason") != reason:
                        self._update(ticket, pause_reason=reason)
                        self.event(
                            ticket["id"],
                            "controller",
                            "invalid_plan_review",
                            detail={"errors": exc.errors},
                        )
                    return
                failures = ticket["worker_failures"] + 1
                if failures > 2:
                    self._update(
                        ticket,
                        **CLEAR_WORKER,
                        status="blocked",
                        worker_failures=failures,
                        pause_reason="plan_review_failed_invalid",
                    )
                else:
                    self._update(
                        ticket,
                        **CLEAR_WORKER,
                        worker_failures=failures,
                        pause_reason="plan_reviewer_invalid:external",
                    )
                self.event(
                    ticket["id"],
                    "controller",
                    "invalid_plan_review",
                    detail={"errors": exc.errors},
                )
                return
            self._apply_plan_review_result(ticket, data)
            return
        if ticket["owner_role"] == "plan_reviewer":
            return
        driver = str((self.config.get("plan_reviewer") or {}).get("driver") or "cli")
        if driver == "external":
            return
        self._dispatch_plan_reviewer(ticket)

    def _process_ready(self, ticket: dict[str, Any]) -> None:
        ticket_data = self._load_ticket(ticket["id"])
        if ticket_data is None:
            return
        if not self._dependencies_ready(ticket, ticket_data):
            return
        if not self._touches_clear(ticket, ticket_data):
            return
        max_dev = int(self.config["limits"]["max_concurrent_dev"])
        if self._active_dev_count(ticket["id"]) >= max_dev:
            return
        self._dispatch_developer(ticket, create_new=True, target_status="in_progress")

    def _process_in_progress(self, ticket: dict[str, Any]) -> None:
        if ticket["owner_role"] is not None:
            return
        prev_verify: Path | None = None
        reason = ticket.get("pause_reason") or ""
        if reason.startswith("verify_failed:"):
            prev_verify = Path(reason.split(":", 1)[1])
        if reason.startswith("invalid_dev_report:"):
            cycle_text = reason.rsplit(":", 1)[-1]
            if cycle_text.isdigit():
                prev_verify = self.runs_dir(ticket["id"], ticket["generation"]) / f"verify-{cycle_text}.log"
        if reason.startswith("verify_failed:") or reason.startswith("invalid_dev_report:"):
            self._dispatch_developer(
                ticket,
                create_new=False,
                target_status="in_progress",
                prev_verify_log=prev_verify,
            )
        else:
            self._dispatch_developer(ticket, create_new=False, target_status="in_progress")

    def _process_changes_requested(self, ticket: dict[str, Any]) -> None:
        if ticket["owner_role"] is not None:
            return
        cycle = ticket["cycle"]
        generation = ticket["generation"]
        review_path = self.runs_dir(ticket["id"], generation) / f"review-{cycle}.md"
        if ticket["dev_attempts"] != 0:
            ticket = self._update(ticket, dev_attempts=0)
        self._dispatch_developer(
            ticket,
            create_new=False,
            target_status="in_progress",
            latest_review=review_path if review_path.exists() else None,
        )

    def _process_rebasing(self, ticket: dict[str, Any]) -> None:
        if ticket["owner_role"] is not None:
            return
        ticket_data = self._load_ticket(ticket["id"]) or {}
        base_branch = str(ticket_data.get("base_branch") or "main")
        try:
            git(self.git_bin, self.repo_root, ["fetch", "origin", base_branch], env=dict(os.environ), timeout=180.0)
        except GitError as exc:
            self._record_infra(ticket, "rebasing", f"git fetch failed: {exc}")
            return
        self._dispatch_developer(
            ticket,
            create_new=False,
            rebase=True,
            target_status="rebasing",
        )

    def _run_verification(self, ticket: dict[str, Any]) -> None:
        ticket_id = ticket["id"]
        ticket_data = self._load_ticket(ticket_id)
        if ticket_data is None:
            self._update(ticket, status="blocked", pause_reason="invalid_ticket_yaml")
            return
        generation = ticket["generation"]
        cycle = ticket["cycle"]
        snapshot = snapshot_path(self.workflow_dir, ticket_id, generation, cycle)
        files = contract_files(self.ticket_dir(ticket_id), self.repo_root, ticket_data)
        spec_hash = ticket.get("spec_hash")
        if spec_hash and snapshot.exists():
            if not verify_and_restore(files, snapshot, spec_hash):
                cleanup_snapshot(self.workflow_dir, ticket_id, generation, cycle)
                attempts = ticket["dev_attempts"] + 1
                max_attempts = int(self.config["limits"]["max_dev_attempts_per_round"])
                if attempts <= max_attempts:
                    self._update(
                        ticket,
                        **CLEAR_WORKER,
                        status="in_progress",
                        dev_attempts=attempts,
                        pause_reason="contract_tampered",
                    )
                else:
                    self._update(
                        ticket,
                        **CLEAR_WORKER,
                        status="blocked",
                        dev_attempts=attempts,
                        pause_reason="contract_tampered",
                    )
                self.event(ticket_id, "controller", "contract_tampered", detail={"role": "verifying"})
                return
        worktree = Path(ticket.get("worktree_path") or self.dev_worktree(ticket_id, generation))
        log_path = self.runs_dir(ticket_id, generation) / f"verify-{cycle}.log"
        hook = hook_command(self.config, "verify_ticket")
        if not hook.exists():
            result_args = [
                self.python_bin,
                str(SCRIPT_DIR / "verify_ticket.py"),
                ticket_id,
                str(worktree),
                "--workflow-dir",
                str(self.workflow_dir),
            ]
        else:
            result_args = self._hook_args(
                "verify_ticket",
                [ticket_id, str(worktree), "--workflow-dir", str(self.workflow_dir)],
            )
        timeout_minutes = float(self.config["limits"]["verify_timeout_minutes"])
        result = run_command(
            result_args,
            cwd=self.workflow_dir,
            env=worker_env(),
            timeout=timeout_minutes * 60.0 + 60.0,
        )
        log_text = f"$ {' '.join(result_args)}\n--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}\n"
        if result.timed_out:
            log_text += "\n[timed out]\n"
        log_path.write_text(log_text, encoding="utf-8")
        if result.timed_out or result.returncode != 0:
            cleanup_snapshot(self.workflow_dir, ticket_id, generation, cycle)
            attempts = ticket["dev_attempts"] + 1
            max_attempts = int(self.config["limits"]["max_dev_attempts_per_round"])
            if attempts <= max_attempts:
                updated = self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status="in_progress",
                    dev_attempts=attempts,
                    pause_reason=f"verify_failed:{log_path}",
                )
                event_type = "verify_failed"
                to_status = updated["status"]
            else:
                updated = self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status="blocked",
                    dev_attempts=attempts,
                    pause_reason=f"verify_failed_exhausted:{log_path}",
                )
                event_type = "verify_blocked"
                to_status = updated["status"]
            self.event(
                ticket_id,
                "controller",
                event_type,
                from_status=ticket["status"],
                to_status=to_status,
                detail={"cycle": cycle, "returncode": result.returncode, "log": str(log_path)},
            )
            return
        branch = str(ticket.get("branch_name") or f"fix/{ticket_id}-g{generation}")
        head = ""
        pr_number = ticket.get("pr_number")
        pr_url = ticket.get("pr_url")
        try:
            head = head_sha(self.git_bin, worktree)
            if self.github.enabled:
                push_env = dict(os.environ)
                push_env.setdefault("GIT_TERMINAL_PROMPT", "0")
                try:
                    git(self.git_bin, worktree, ["push", "-u", "origin", branch], env=push_env, timeout=300.0)
                except GitError:
                    # A conflict-rebase cycle rewrites the ticket branch history; the controller owns this branch.
                    git(
                        self.git_bin,
                        worktree,
                        ["push", "--force-with-lease", "-u", "origin", branch],
                        env=push_env,
                        timeout=300.0,
                    )
                pr_title = f"[{ticket_id}] {ticket.get('title') or ticket_id}"
                pr_body = self.ticket_dir(ticket_id) / "ticket.md"
                pr_number, pr_url = self.github.ensure_pr(
                    worktree=worktree,
                    branch=branch,
                    base_branch=str(ticket_data.get("base_branch") or "main"),
                    title=pr_title,
                    body_file=pr_body,
                )
                self.github.set_status(
                    head,
                    self.github.verify_context,
                    "success",
                    f"verify-ticket.sh passed (gen {generation} cycle {cycle})",
                )
        except (GitError, GitHubError, OSError) as exc:
            self._record_infra(ticket, "verifying", f"github/git: {exc}")
            return
        cleanup_snapshot(self.workflow_dir, ticket_id, generation, cycle)
        mode = ticket_autonomy_mode(self.config, ticket.get("autonomy_mode"))
        decision = gate_decision(self.config, "before_review", mode)
        fields: dict[str, Any] = {
            **CLEAR_WORKER,
            "head_sha": head,
            "pr_number": pr_number or None,
            "pr_url": pr_url or None,
            "pause_reason": None,
        }
        if decision == "confirm":
            fields.update(status="awaiting_review_confirm", pause_reason="awaiting_review_confirm")
        else:
            fields.update(status="in_review")
        updated = self._update(ticket, **fields)
        self.event(
            ticket_id,
            "controller",
            "verify_passed",
            from_status=ticket["status"],
            to_status=updated["status"],
            detail={"head_sha": head, "gate": decision, "log": str(log_path), "pr": pr_url or None},
        )

    def _process_in_review(self, ticket: dict[str, Any]) -> None:
        if ticket["owner_role"] is not None:
            return
        max_review = int(self.config["limits"]["max_concurrent_review"])
        if self._active_review_count(ticket["id"]) >= max_review:
            return
        self._dispatch_reviewer(ticket)

    def _maybe_approve_via_label(self, ticket: dict[str, Any]) -> None:
        if not self.github.enabled or not ticket.get("pr_number"):
            return
        try:
            if self.github.has_approval_label(int(ticket["pr_number"])):
                self.github.remove_label(int(ticket["pr_number"]))
                self.approve_ticket(ticket["id"], actor="github_label")
        except GitHubError as exc:
            reason = f"github_label_check_failed:{exc}"
            if ticket.get("pause_reason") != reason:
                self._update(ticket, pause_reason=reason)

    def _process_needs_redesign(self, ticket: dict[str, Any]) -> None:
        if ticket["owner_role"] is not None:
            return
        next_generation = ticket["generation"] + 1
        max_generations = int(self.config["limits"]["max_generations"])
        if next_generation >= max_generations:
            updated = self._update(
                ticket,
                status="human_escalation",
                pause_reason=f"max_generations_reached:{max_generations}",
            )
            self.event(
                ticket["id"],
                "controller",
                "max_generations_reached",
                from_status=ticket["status"],
                to_status=updated["status"],
                detail={"max_generations": max_generations},
            )
            return
        self._dispatch_pd_redesign(ticket)

    def _process_approved(self, ticket: dict[str, Any]) -> None:
        ticket_id = ticket["id"]
        generation = ticket["generation"]
        ticket_data = self._load_ticket(ticket_id) or {}
        base_branch = str(ticket_data.get("base_branch") or "main")
        branch = str(ticket.get("branch_name") or f"fix/{ticket_id}-g{generation}")
        try:
            if self.github.enabled:
                pr_number = ticket.get("pr_number")
                if not pr_number:
                    self._record_infra(ticket, "verifying", "approved ticket has no PR number")
                    return
                mergeable = self.github.mergeable(int(pr_number))
                if mergeable == "UNKNOWN":
                    return
                if mergeable != "MERGEABLE":
                    retries = ticket["merge_retries"] + 1
                    max_retries = int(self.config["limits"]["max_merge_retries"])
                    if retries > max_retries:
                        updated = self._update(
                            ticket,
                            **CLEAR_WORKER,
                            status="blocked",
                            merge_retries=retries,
                            pause_reason="merge_conflict_exhausted",
                        )
                        self.event(
                            ticket_id,
                            "controller",
                            "merge_conflict_exhausted",
                            from_status=ticket["status"],
                            to_status=updated["status"],
                            detail={"retries": retries},
                        )
                    else:
                        updated = self._update(
                            ticket,
                            **CLEAR_WORKER,
                            status="rebasing",
                            merge_retries=retries,
                            pause_reason=f"merge_conflict:attempt{retries}",
                        )
                        self.event(
                            ticket_id,
                            "controller",
                            "merge_conflict",
                            from_status=ticket["status"],
                            to_status=updated["status"],
                            detail={"retries": retries, "mergeable": mergeable},
                        )
                    return
                merge_commit = self.github.merge_pr(int(pr_number))
            else:
                merge_commit = local_squash_merge(
                    self.git_bin,
                    self.repo_root,
                    base_branch,
                    branch,
                    f"[{ticket_id}] {ticket.get('title') or ticket_id}",
                    env=dict(os.environ),
                )
        except (GitHubError, GitError, OSError) as exc:
            if not self.github.enabled and isinstance(exc, GitError):
                updated = self._update(
                    ticket,
                    **CLEAR_WORKER,
                    status="blocked",
                    pause_reason=f"local_merge_failed:{exc}",
                )
                self.event(
                    ticket_id,
                    "controller",
                    "merge_failed",
                    from_status=ticket["status"],
                    to_status=updated["status"],
                    detail={"error": str(exc)},
                )
                return
            self._record_infra(ticket, "merge", str(exc))
            return
        updated = self._update(
            ticket,
            **CLEAR_WORKER,
            status="merged",
            merge_commit=merge_commit or None,
            pause_reason=None,
        )
        self.event(
            ticket_id,
            "controller",
            "merged",
            from_status=ticket["status"],
            to_status=updated["status"],
            detail={"merge_commit": merge_commit, "branch": branch},
        )
        self._mark_openspec_archive_ready(ticket_id, ticket_data)

    def _mark_openspec_archive_ready(self, ticket_id: str, ticket_data: dict[str, Any]) -> None:
        change = ticket_data.get("openspec_change")
        spec_mode = ticket_data.get("spec_mode")
        if not isinstance(change, str) or not change or spec_mode not in ("openspec_full", "openspec_slice"):
            return
        related_ids: list[str] = []
        tasks_root = self.workflow_dir / "tasks"
        if tasks_root.exists():
            for task_dir in sorted(tasks_root.iterdir()):
                if not task_dir.is_dir():
                    continue
                data = self._load_ticket(task_dir.name)
                if not data:
                    continue
                if (
                    data.get("openspec_change") == change
                    and data.get("spec_mode") in ("openspec_full", "openspec_slice")
                ):
                    related_ids.append(task_dir.name)
        if ticket_id not in related_ids:
            related_ids.append(ticket_id)
        if not all((self.db.get_ticket(tid) or {}).get("status") == "merged" for tid in related_ids):
            return
        marker_dir = self.workflow_dir / "archive-ready"
        marker_dir.mkdir(parents=True, exist_ok=True)
        marker = marker_dir / f"{change}.json"
        if marker.exists():
            return
        marker.write_text(
            json.dumps(
                {
                    "openspec_change": change,
                    "tickets": sorted(related_ids),
                    "ready_at": now_iso(),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        self.event(
            ticket_id,
            "controller",
            "openspec_ready_to_archive",
            detail={"openspec_change": change, "tickets": sorted(related_ids), "marker": str(marker)},
        )

    def _process_ticket(self, ticket: dict[str, Any]) -> None:
        if ticket.get("paused"):
            return
        status = ticket["status"]
        if status == "draft":
            self._process_draft(ticket)
        elif status == "plan_review":
            self._process_plan_review(ticket)
        elif status == "awaiting_plan_confirm":
            self._maybe_approve_via_label(ticket)
        elif status == "ready":
            self._process_ready(ticket)
        elif status == "in_progress":
            self._process_in_progress(ticket)
        elif status == "verifying":
            self._run_verification(ticket)
        elif status == "in_review":
            self._process_in_review(ticket)
        elif status == "awaiting_review_confirm":
            self._maybe_approve_via_label(ticket)
        elif status == "changes_requested":
            self._process_changes_requested(ticket)
        elif status == "rebasing":
            self._process_rebasing(ticket)
        elif status == "awaiting_merge_confirm":
            self._maybe_approve_via_label(ticket)
        elif status == "approved":
            self._process_approved(ticket)
        elif status == "needs_redesign":
            self._process_needs_redesign(ticket)
        elif status == "awaiting_redesign_confirm":
            self._maybe_approve_via_label(ticket)

    def tick(self) -> None:
        self.refresh_config_if_changed()
        self._reconcile_workers()
        self._sync_ticket_dirs()
        if not self._backoff_active() and self.db.get_kv("global_alert") != "1":
            for ticket in self.db.list_tickets():
                fresh = self.db.get_ticket(ticket["id"])
                if fresh is not None:
                    try:
                        self._process_ticket(fresh)
                    except Exception as exc:  # keep the daemon alive on per-ticket errors
                        self.event(
                            ticket["id"],
                            "controller",
                            "controller_error",
                            detail={"error": repr(exc)},
                        )
        self.db.export_index(self.workflow_dir)

    def close(self) -> None:
        self.db.close()


# ------------------------------------------------------------------------ CLI


def _ctl_status(workflow_dir: Path, ticket_id: str | None, as_json: bool) -> int:
    db = StateDB(workflow_dir / "state.db")
    try:
        if ticket_id:
            ticket = db.get_ticket(ticket_id)
            if ticket is None:
                print(f"ticket not found: {ticket_id}", file=sys.stderr)
                return 1
            events = db.list_events(ticket_id)
            if as_json:
                print(json.dumps({"ticket": ticket, "events": events}, ensure_ascii=False, indent=2))
            else:
                print(json.dumps(ticket, ensure_ascii=False, indent=2))
                if events:
                    print("\nRecent events:")
                    for event in events[-20:]:
                        print(
                            f"- {event['ts']} {event['actor']} {event['event_type']} "
                            f"{event['from_status'] or '-'} -> {event['to_status'] or '-'} "
                            f"{event['detail_json'] or ''}"
                        )
            return 0
        tickets = db.list_tickets()
        if as_json:
            print(json.dumps(tickets, ensure_ascii=False, indent=2))
            return 0
        if not tickets:
            print("(no tickets)")
            return 0
        print(f"{'ID':<24} {'STATUS':<26} {'GEN':>3} {'RND':>3} {'CYC':>3} {'PAUSED':<6} OWNER")
        for ticket in tickets:
            print(
                f"{ticket['id']:<24} {ticket['status']:<26} {ticket['generation']:>3} "
                f"{ticket['review_round']:>3} {ticket['cycle']:>3} "
                f"{('yes' if ticket['paused'] else 'no'):<6} {ticket['owner_role'] or '-'}"
            )
            if ticket.get("pause_reason"):
                print(f"  pause_reason: {ticket['pause_reason']}")
        return 0
    finally:
        db.close()


def _create_ticket_skeleton(workflow_dir: Path, config: dict[str, Any], args: argparse.Namespace) -> Path:
    ticket_id = args.id
    if not re.match(r"^T-[A-Za-z0-9][A-Za-z0-9._-]*$", ticket_id):
        raise SystemExit(f"invalid ticket id: {ticket_id}")
    tasks_root = workflow_dir / "tasks"
    ticket_dir = tasks_root / ticket_id
    if ticket_dir.exists():
        raise SystemExit(f"ticket already exists: {ticket_dir}")
    ticket_dir.mkdir(parents=True)
    touches = args.touches or ["*"]
    test_commands = args.test_command or []
    ticket = {
        "id": ticket_id,
        "revision": 1,
        "type": args.type,
        "priority": args.priority,
        "base_branch": args.base_branch,
        "autonomy_override": None,
        "enable_plan_review": "auto",
        "high_risk": bool(args.high_risk),
        "spec_mode": args.spec_mode,
        "openspec_change": args.openspec_change,
        "openspec_tasks": args.openspec_tasks or [],
        "source_doc": None,
        "depends_on": args.depends_on or [],
        "touches": touches,
        "verification": args.verification,
        "test_commands": test_commands,
    }
    (ticket_dir / "ticket.yaml").write_text(safe_dump(ticket), encoding="utf-8")
    md = [
        f"# [{ticket_id}] {args.title}",
        "",
        "## 1. 背景与问题现象",
        "",
        "TODO: describe the problem or refactoring goal.",
        "",
        "## 2. 目标与非目标",
        "- **目标**：",
        "- **非目标（严禁顺手修改）**：",
        "",
        "## 3. 技术方案与涉及范围",
        "- 允许修改路径：见 `ticket.yaml` -> `touches`",
        "- 禁止触碰模块：",
        "",
        "## 4. 验收标准（Acceptance Criteria，必须逐条可验证）",
        "- [ ] **AC-1**：TODO",
        "",
        "## 5. 风险与备注",
        "",
    ]
    (ticket_dir / "ticket.md").write_text("\n".join(md), encoding="utf-8")
    return ticket_dir


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow-dir", help="workflow board directory (defaults to $WORKFLOW_DIR or script parent)")
    sub = parser.add_subparsers(dest="command", required=True)

    daemon = sub.add_parser("daemon", help="run the controller loop")
    daemon.add_argument("--poll-seconds", type=float, default=None)
    daemon.add_argument("--max-ticks", type=int, default=None)
    daemon.add_argument("--no-sleep-inhibitor", action="store_true")

    ctl = sub.add_parser("ctl", help="control the workflow")
    ctl_sub = ctl.add_subparsers(dest="ctl_command", required=True)

    status = ctl_sub.add_parser("status")
    status.add_argument("ticket_id", nargs="?")
    status.add_argument("--json", action="store_true")

    approve = ctl_sub.add_parser("approve")
    approve.add_argument("ticket_id")

    pause = ctl_sub.add_parser("pause")
    pause.add_argument("ticket_id")

    resume = ctl_sub.add_parser("resume")
    resume.add_argument("ticket_id")

    cancel = ctl_sub.add_parser("cancel")
    cancel.add_argument("ticket_id")

    mode = ctl_sub.add_parser("mode")
    mode.add_argument("mode", choices=list(AUTONOMY_MODES))
    mode.add_argument("--ticket")

    init_ticket = ctl_sub.add_parser("init-ticket")
    init_ticket.add_argument("id")
    init_ticket.add_argument("--title", required=True)
    init_ticket.add_argument("--type", choices=["bug", "refactor", "feature"], default="bug")
    init_ticket.add_argument("--priority", choices=["P0", "P1", "P2", "P3"], default="P1")
    init_ticket.add_argument("--base-branch", default="main")
    init_ticket.add_argument("--touches", action="append")
    init_ticket.add_argument("--test-command", action="append")
    init_ticket.add_argument("--spec-mode", choices=["standalone", "openspec_full", "openspec_slice"], default="standalone")
    init_ticket.add_argument("--openspec-change")
    init_ticket.add_argument("--openspec-tasks", action="append")
    init_ticket.add_argument("--depends-on", action="append")
    init_ticket.add_argument("--verification", choices=["auto", "manual"], default="auto")
    init_ticket.add_argument("--high-risk", action="store_true")

    ctl_sub.add_parser("reset-infra")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "daemon":
        workflow_dir = resolve_workflow_dir(args.workflow_dir)
        config = load_config(workflow_dir)
        lock = SingleInstanceLock(workflow_dir / "controller.lock")
        if not lock.acquire():
            print("another controller daemon is already running for this workflow dir", file=sys.stderr)
            return 1
        poll_seconds = args.poll_seconds
        if poll_seconds is None:
            poll_seconds = float(config.get("limits", {}).get("poll_seconds", 20))
        controller = Controller(workflow_dir, config)
        inhibitor = None if args.no_sleep_inhibitor else SleepInhibitor()
        try:
            if inhibitor is not None:
                inhibitor.__enter__()
            ticks = 0
            while True:
                controller.tick()
                ticks += 1
                if args.max_ticks is not None and ticks >= args.max_ticks:
                    break
                time.sleep(max(0.02, poll_seconds))
        except KeyboardInterrupt:
            pass
        finally:
            if inhibitor is not None:
                inhibitor.__exit__(None, None, None)
            controller.close()
            lock.release()
        return 0

    if args.command == "ctl":
        workflow_dir = resolve_workflow_dir(args.workflow_dir)
        config = load_config(workflow_dir)
        ctl_command = args.ctl_command
        if ctl_command == "status":
            return _ctl_status(workflow_dir, args.ticket_id, args.json)
        if ctl_command == "init-ticket":
            created = _create_ticket_skeleton(workflow_dir, config, args)
            print(f"created ticket skeleton: {created}")
            return 0
        if ctl_command == "mode":
            if args.ticket:
                db = StateDB(workflow_dir / "state.db")
                try:
                    ticket = db.get_ticket(args.ticket)
                    if ticket is None:
                        print(f"ticket not found: {args.ticket}", file=sys.stderr)
                        return 1
                    db.update_ticket(args.ticket, autonomy_mode=args.mode)
                    db.append_event(
                        args.ticket,
                        "human",
                        "mode_changed",
                        from_status=ticket["status"],
                        to_status=ticket["status"],
                        detail={"autonomy_mode": args.mode},
                    )
                finally:
                    db.close()
                print(f"ticket {args.ticket} autonomy mode -> {args.mode}")
            else:
                config["autonomy_mode"] = args.mode
                save_config(workflow_dir, config)
                print(f"global autonomy mode -> {args.mode}")
            return 0
        controller = Controller(workflow_dir, config)
        try:
            if ctl_command == "approve":
                controller.approve_ticket(args.ticket_id)
                row = controller.db.get_ticket(args.ticket_id)
                print(f"{args.ticket_id}: {row['status'] if row else 'unknown'}")
            elif ctl_command == "pause":
                controller.pause_ticket(args.ticket_id)
                print(f"{args.ticket_id}: paused")
            elif ctl_command == "resume":
                controller.resume_ticket(args.ticket_id)
                print(f"{args.ticket_id}: resumed")
            elif ctl_command == "cancel":
                controller.cancel_ticket(args.ticket_id)
                print(f"{args.ticket_id}: cancelled")
            elif ctl_command == "reset-infra":
                controller.reset_infra()
                print("infrastructure backoff/alert state reset")
        finally:
            controller.close()
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
