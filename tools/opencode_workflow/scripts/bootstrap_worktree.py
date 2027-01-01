#!/usr/bin/env python3
"""Post-create hook for ticket worktrees."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from config import load_config, resolve_workflow_dir  # noqa: E402
from platform_utils import run_command, worker_env  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticket_id")
    parser.add_argument("worktree_path")
    parser.add_argument("--workflow-dir")
    args = parser.parse_args(argv)

    workflow_dir = resolve_workflow_dir(args.workflow_dir)
    config = load_config(workflow_dir)
    worktree = Path(args.worktree_path).expanduser().resolve()
    repo_root = Path(config["repo_root"]).expanduser().resolve()
    worktree.mkdir(parents=True, exist_ok=True)

    bootstrap = config.get("bootstrap") or {}
    for relative in bootstrap.get("symlinks") or []:
        source = repo_root / relative
        target = worktree / relative
        if not source.exists() or target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(source, target, target_is_directory=source.is_dir())
            print(f"bootstrap: symlink {relative} -> {source}")
        except OSError as exc:
            print(f"bootstrap: warning: cannot symlink {relative}: {exc}", file=sys.stderr)

    for command in bootstrap.get("commands") or []:
        result = run_command(
            [str(command)],
            cwd=worktree,
            env=worker_env(),
            timeout=600.0,
            shell=True,
        )
        if result.returncode != 0:
            print(
                f"bootstrap: command failed ({result.returncode}): {command}\n{result.stdout}\n{result.stderr}",
                file=sys.stderr,
            )
            return result.returncode or 1
        if result.stdout:
            print(result.stdout, end="")
    print(f"bootstrap: ready {args.ticket_id} at {worktree}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
