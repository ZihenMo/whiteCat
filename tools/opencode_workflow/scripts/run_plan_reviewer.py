#!/usr/bin/env python3
"""Adapter that runs the configured plan reviewer CLI for one ticket."""

from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from config import load_config, resolve_workflow_dir  # noqa: E402
from platform_utils import run_command, worker_env  # noqa: E402
from schema import SchemaError, load_ticket_yaml  # noqa: E402


def build_prompt(config: dict, workflow_dir: Path, ticket_id: str, generation: int) -> str:
    ticket_dir = workflow_dir / "tasks" / ticket_id
    ticket = load_ticket_yaml(ticket_dir / "ticket.yaml")
    repo_root = Path(config["repo_root"])
    plan_file = ticket_dir / "plan" / f"review-{generation + 1}.md"
    openspec_dir = ""
    change = ticket.get("openspec_change")
    if isinstance(change, str) and change:
        openspec_dir = str(repo_root / "openspec" / "changes" / change)
    lines = [
        "Execute the plan_reviewer role for this ticket.",
        f"ticket_id: {ticket_id}",
        f"generation: {generation}",
        f"workflow_dir: {workflow_dir}",
        f"repo_root: {repo_root}",
        f"ticket_yaml: {ticket_dir / 'ticket.yaml'}",
        f"ticket_md: {ticket_dir / 'ticket.md'}",
        f"plan_review_dir: {ticket_dir / 'plan'}",
        f"expected_output_file: {plan_file}",
    ]
    if openspec_dir:
        lines.append(f"openspec_dir: {openspec_dir}")
        lines.append("If level is refine or rewrite, update design.md/tasks.md as allowed; do not change proposal.md core goals (use rewrite when that is required).")
    lines.append("If level is refine or rewrite, back up the original ticket.md as ticket.v0.md before editing ticket.md.")
    lines.append("Output level: pass | refine | rewrite. Every refine/rewrite finding must cite real repository evidence.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticket_id")
    parser.add_argument("--workflow-dir")
    parser.add_argument("--generation", type=int, default=0)
    args = parser.parse_args(argv)

    workflow_dir = resolve_workflow_dir(args.workflow_dir)
    config = load_config(workflow_dir)
    try:
        prompt = build_prompt(config, workflow_dir, args.ticket_id, args.generation)
    except SchemaError as exc:
        print(f"plan reviewer prompt error: {exc}", file=sys.stderr)
        return 2

    reviewer_cfg = config.get("plan_reviewer") or {}
    driver = str(reviewer_cfg.get("driver") or "cli")
    if driver == "external":
        print("plan_reviewer driver is external; waiting for external artifact")
        return 0
    command_text = str(reviewer_cfg.get("cli_command") or "").strip()
    if not command_text:
        model = str(config.get("models", {}).get("plan_reviewer") or "").strip()
        opencode = str(config.get("commands", {}).get("opencode") or "opencode")
        command_text = f"{shlex.quote(opencode)} run --archived --auto --standalone --agent plan_reviewer"
        if model:
            command_text += f" --model {shlex.quote(model)}"
    command = shlex.split(command_text)
    if command_text.startswith("opencode ") or Path(command[0]).name == "opencode":
        model = str(config.get("models", {}).get("plan_reviewer") or "").strip()
        if model and "--model" not in command:
            command.extend(["--model", model])
    command.append(prompt)
    repo_root = Path(config["repo_root"])
    result = run_command(
        command,
        cwd=repo_root,
        env=worker_env(),
        timeout=float(config.get("limits", {}).get("plan_review_lease_minutes", 30)) * 60.0,
    )
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="" if result.stderr.endswith("\n") else "\n")
    if result.timed_out:
        print("plan reviewer timed out", file=sys.stderr)
        return 124
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
