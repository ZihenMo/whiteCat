#!/usr/bin/env python3
"""Deterministic pre-review verification for one ticket worktree."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from config import load_config, resolve_workflow_dir  # noqa: E402
from git_utils import (  # noqa: E402
    current_branch,
    diff_names,
    git_result,
    resolve_base_ref,
    status_porcelain,
)
from platform_utils import run_command, worker_env  # noqa: E402
from schema import SchemaError, load_ticket_yaml  # noqa: E402


def fail(message: str) -> int:
    print(f"VERIFY_FAIL: {message}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticket_id")
    parser.add_argument("worktree_path")
    parser.add_argument("--workflow-dir")
    args = parser.parse_args(argv)

    workflow_dir = resolve_workflow_dir(args.workflow_dir)
    config = load_config(workflow_dir)
    ticket_id = args.ticket_id
    worktree = Path(args.worktree_path).expanduser().resolve()
    ticket_dir = workflow_dir / "tasks" / ticket_id
    if not worktree.exists():
        return fail(f"worktree not found: {worktree}")
    try:
        ticket = load_ticket_yaml(ticket_dir / "ticket.yaml")
    except SchemaError as exc:
        return fail(str(exc))

    git_bin = str(config.get("commands", {}).get("git") or "git")
    try:
        status = status_porcelain(git_bin, worktree)
    except Exception as exc:
        return fail(f"git status failed: {exc}")
    if status.strip():
        return fail("worktree is not clean before verification:\n" + status)

    base_branch = str(ticket.get("base_branch") or "main")
    try:
        base_ref = resolve_base_ref(git_bin, worktree, base_branch)
    except Exception:
        base_ref = base_branch
    result = git_result(git_bin, worktree, ["rev-list", "--count", f"{base_ref}..HEAD"])
    if result.returncode != 0:
        return fail(f"cannot compare HEAD with {base_ref}: {result.stderr.strip()}")
    try:
        ahead = int(result.stdout.strip() or "0")
    except ValueError:
        ahead = 0
    if ahead < 1:
        return fail(f"branch has no commit ahead of {base_ref}")

    branch = current_branch(git_bin, worktree)
    if not branch or branch == base_branch:
        return fail(f"worktree is not on a ticket branch (current: {branch or 'detached'})")

    locked_paths: list[str] = []
    change = ticket.get("openspec_change")
    spec_mode = ticket.get("spec_mode")
    if isinstance(change, str) and change and spec_mode in ("openspec_full", "openspec_slice"):
        prefix = f"openspec/changes/{change}"
        locked_paths.append(f"{prefix}/proposal.md")
    if locked_paths:
        try:
            changed = diff_names(git_bin, worktree, base_ref)
        except Exception as exc:
            return fail(f"git diff failed: {exc}")
        for path in changed:
            if path in locked_paths or (
                isinstance(change, str)
                and change
                and path.startswith(f"openspec/changes/{change}/specs/")
            ):
                return fail(f"locked contract file was modified in commit: {path}")

    commands = ticket.get("test_commands") or []
    if not commands and ticket.get("verification") == "manual":
        print("VERIFY_PASS: manual verification, no automated commands")
        return 0
    timeout_minutes = float(config.get("limits", {}).get("verify_timeout_minutes", 20))
    deadline = time.monotonic() + timeout_minutes * 60.0
    env = worker_env()
    for index, command in enumerate(commands, start=1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return fail("verification timeout exceeded")
        print(f"=== test {index}/{len(commands)}: {command}")
        result = run_command(
            [str(command)],
            cwd=worktree,
            env=env,
            timeout=remaining,
            shell=True,
        )
        if result.stdout:
            print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
        if result.stderr:
            print(result.stderr, file=sys.stderr, end="" if result.stderr.endswith("\n") else "\n")
        if result.timed_out:
            return fail(f"test timed out: {command}")
        if result.returncode != 0:
            return fail(f"test command exited {result.returncode}: {command}")
    print(f"VERIFY_PASS: {ahead} commit(s) ahead of {base_ref}; {len(commands)} command(s) passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
