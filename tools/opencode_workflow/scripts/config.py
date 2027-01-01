"""Configuration loading, validation and autonomy gate resolution."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

AUTONOMY_MODES = ("full_auto", "semi_auto", "step_by_step")
GATE_NAMES = ("after_plan_review", "before_review", "after_redesign", "before_merge")


DEFAULT_CONFIG: dict[str, Any] = {
    "repo_root": "",
    "repo_name": "",
    "github_repo": "",
    "autonomy_mode": "semi_auto",
    "gates": {
        "after_plan_review": None,
        "before_review": None,
        "after_redesign": None,
        "before_merge": None,
    },
    "models": {
        "pd": "",
        "plan_reviewer": "",
        "developer": "",
        "reviewer": "",
    },
    "commands": {
        "opencode": "opencode",
        "gh": "gh",
        "git": "git",
        "python": sys.executable,
    },
    "github": {
        "enabled": True,
        "require_status_checks": True,
        "status_contexts": {
            "verify": "ai-workflow/verify",
            "reviewer": "ai-workflow/reviewer",
        },
        "approval_label": "workflow:approve",
        "pr_title_prefix": "",
    },
    "plan_reviewer": {
        "driver": "cli",
        "cli_command": "opencode run --archived --auto --standalone --agent plan_reviewer",
    },
    "limits": {
        "max_review_rounds": 3,
        "max_generations": 2,
        "max_dev_attempts_per_round": 2,
        "max_merge_retries": 3,
        "dev_lease_minutes": 90,
        "verify_timeout_minutes": 20,
        "review_lease_minutes": 45,
        "plan_review_lease_minutes": 30,
        "pd_lease_minutes": 60,
        "poll_seconds": 20,
        "max_concurrent_dev": 1,
        "max_concurrent_review": 1,
    },
    "hooks": {
        "worktree_bootstrap": "scripts/bootstrap-worktree.sh",
        "verify_ticket": "scripts/verify-ticket.sh",
        "run_plan_reviewer": "scripts/run-plan-reviewer.sh",
    },
    "bootstrap": {
        "symlinks": [],
        "commands": [],
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def resolve_workflow_dir(cli_value: str | None = None) -> Path:
    if cli_value:
        return Path(cli_value).expanduser().resolve()
    env_value = os.environ.get("WORKFLOW_DIR")
    if env_value:
        return Path(env_value).expanduser().resolve()
    script_dir = Path(__file__).resolve().parent
    candidate = script_dir.parent
    if (candidate / "config.json").exists():
        return candidate
    raise SystemExit("Workflow directory is unknown: pass --workflow-dir or set WORKFLOW_DIR")


def load_config(workflow_dir: Path) -> dict[str, Any]:
    config_path = workflow_dir / "config.json"
    if not config_path.exists():
        raise SystemExit(f"config.json not found in {workflow_dir}")
    with config_path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    config = _deep_merge(DEFAULT_CONFIG, raw)
    config["_workflow_dir"] = str(workflow_dir)
    repo_root = config.get("repo_root") or ""
    if repo_root:
        config["repo_root"] = str(Path(repo_root).expanduser().resolve())
    return config


def save_config(workflow_dir: Path, config: dict[str, Any]) -> None:
    config_path = workflow_dir / "config.json"
    data = {k: v for k, v in config.items() if not k.startswith("_")}
    tmp = config_path.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    tmp.replace(config_path)


def hook_command(config: dict[str, Any], hook_name: str) -> Path:
    workflow_dir = Path(config["_workflow_dir"])
    raw = config.get("hooks", {}).get(hook_name, "")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = workflow_dir / path
    return path


def resolve_model(config: dict[str, Any], role: str) -> str:
    return str(config.get("models", {}).get(role) or "").strip()


def ticket_autonomy_mode(config: dict[str, Any], autonomy_override: str | None) -> str:
    if autonomy_override:
        if autonomy_override not in AUTONOMY_MODES:
            raise ValueError(f"invalid autonomy mode: {autonomy_override}")
        return autonomy_override
    mode = config.get("autonomy_mode", "semi_auto")
    if mode not in AUTONOMY_MODES:
        raise ValueError(f"invalid global autonomy mode: {mode}")
    return mode


def gate_decision(
    config: dict[str, Any],
    gate: str,
    mode: str,
    *,
    plan_level: str | None = None,
    high_risk: bool = False,
    verification: str = "auto",
) -> str:
    """Return 'auto' or 'confirm' for a gate.

    Hard safety floor: high_risk tickets and manual verification can never
    auto-merge, even in full_auto.
    """
    if gate not in GATE_NAMES:
        raise ValueError(f"unknown gate: {gate}")
    if gate == "before_merge" and (high_risk or verification == "manual"):
        return "confirm"

    override = (config.get("gates") or {}).get(gate)
    if override is not None:
        if override not in ("auto", "always", "confirm_on_change"):
            raise ValueError(f"invalid gate override for {gate}: {override}")
        if gate == "after_plan_review":
            if override == "auto":
                return "auto"
            if override == "always":
                return "confirm"
            return "auto" if plan_level == "pass" else "confirm"
        if override == "auto":
            return "auto"
        if override == "always":
            return "confirm"
        # confirm_on_change has no meaningful change signal outside plan review.
        return "confirm"

    if mode == "full_auto":
        return "auto"
    if mode == "semi_auto":
        if gate == "after_plan_review":
            return "auto" if plan_level == "pass" else "confirm"
        if gate == "before_review":
            return "auto"
        if gate == "after_redesign":
            return "confirm"
        return "confirm"
    # step_by_step
    return "confirm"


def is_plan_review_enabled(ticket: dict[str, Any]) -> bool:
    setting = ticket.get("enable_plan_review", "auto")
    if setting is True:
        return True
    if setting is False:
        return False
    if setting != "auto":
        raise ValueError(f"invalid enable_plan_review: {setting}")
    touches = ticket.get("touches") or []
    return ticket.get("type") == "feature" or len(touches) > 3
