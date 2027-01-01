#!/usr/bin/env python3
"""Install the reusable OpenCode workflow toolkit into a repository and board dir."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
from pathlib import Path
from typing import Any

TOOLKIT_DIR = Path(__file__).resolve().parent
SCRIPT_DIR = TOOLKIT_DIR / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from config import DEFAULT_CONFIG, _deep_merge  # noqa: E402
from db import StateDB  # noqa: E402


def display_path(path: Path) -> str:
    resolved = path.expanduser().resolve()
    home = Path.home().resolve()
    try:
        relative = resolved.relative_to(home)
        return f"$HOME/{relative.as_posix()}"
    except ValueError:
        return resolved.as_posix()


def copy_tree_contents(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        if item.name == "__pycache__" or item.suffix in (".pyc", ".pyo"):
            continue
        destination = target / item.name
        if item.is_dir():
            shutil.copytree(
                item,
                destination,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
        else:
            shutil.copy2(item, destination)


def render_template(text: str, *, workflow_display: str, repo_display: str) -> str:
    return text.replace("<WORKFLOW_DIR>", workflow_display).replace(
        "<REPO_ROOT>", repo_display
    )


def install(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).expanduser().resolve()
    if not (repo_root / ".git").exists():
        print(f"warning: {repo_root} does not look like a git repository root", file=sys.stderr)
    repo_name = args.repo_name or repo_root.name
    workflow_dir = (
        Path(args.workflow_dir).expanduser().resolve()
        if args.workflow_dir
        else (Path.home() / "opencode-workflow" / repo_name).resolve()
    )
    workflow_display = display_path(workflow_dir)
    repo_display = display_path(repo_root)

    for sub in ("tasks", "worktrees", "snapshots", "logs", "templates", "scripts", "state"):
        (workflow_dir / sub).mkdir(parents=True, exist_ok=True)
    copy_tree_contents(SCRIPT_DIR, workflow_dir / "scripts")
    copy_tree_contents(TOOLKIT_DIR / "templates", workflow_dir / "templates")
    for script in (workflow_dir / "scripts").glob("*.sh"):
        try:
            script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            pass
    readme_src = TOOLKIT_DIR / "README.md"
    if readme_src.exists():
        shutil.copy2(readme_src, workflow_dir / "README.md")

    config_path = workflow_dir / "config.json"
    if config_path.exists() and not args.force:
        print(f"keeping existing config: {config_path}")
    else:
        config = _deep_merge(
            DEFAULT_CONFIG,
            {
                "repo_root": str(repo_root),
                "repo_name": repo_name,
                "github_repo": args.github_repo or "",
                "autonomy_mode": args.autonomy_mode,
                "github": {
                    "enabled": bool(args.github_repo) and not args.no_github,
                },
            },
        )
        if args.model:
            for item in args.model:
                if "=" not in item:
                    raise SystemExit(f"--model expects role=provider/model: {item}")
                role, model = item.split("=", 1)
                if role not in config["models"]:
                    raise SystemExit(f"unknown model role: {role}")
                config["models"][role] = model
        tmp = config_path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(config, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        tmp.replace(config_path)
        print(f"wrote config: {config_path}")

    db = StateDB(workflow_dir / "state.db")
    try:
        db.export_index(workflow_dir)
    finally:
        db.close()

    opencode_dir = repo_root / ".opencode"
    agents_dir = opencode_dir / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    agent_template_dir = TOOLKIT_DIR / "templates" / "agents"
    for template in sorted(agent_template_dir.glob("*.md")):
        destination = agents_dir / template.name
        if destination.exists() and not args.force:
            print(f"keeping existing agent: {destination}")
            continue
        text = render_template(
            template.read_text(encoding="utf-8"),
            workflow_display=workflow_display,
            repo_display=repo_display,
        )
        destination.write_text(text, encoding="utf-8")
        print(f"wrote agent: {destination}")

    config_file = opencode_dir / "opencode.jsonc"
    if config_file.exists() and not args.force:
        print(f"keeping existing OpenCode config: {config_file}")
    else:
        opencode_config: dict[str, Any] = {
            "$schema": "https://opencode.ai/config.json",
            "permissions": [
                {
                    "action": "external_directory",
                    "resource": f"{workflow_display}/*",
                    "effect": "allow",
                },
                {"action": "read", "resource": f"{workflow_display}/*", "effect": "allow"},
                {"action": "edit", "resource": f"{workflow_display}/*", "effect": "allow"},
            ],
        }
        config_file.write_text(
            json.dumps(opencode_config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"wrote OpenCode config: {config_file}")

    print()
    print("Workflow installed.")
    print(f"  repo_root : {repo_root}")
    print(f"  workflow  : {workflow_dir}")
    print(f"  display   : {workflow_display}")
    print()
    print("Next steps:")
    print(f"  1. Review {config_path} (models, github_repo, autonomy_mode, hooks).")
    print(f"  2. cd {workflow_dir} && python3 {workflow_dir / 'scripts' / 'controller.py'} ctl status")
    print("  3. Configure GitHub branch protection for main (ai-workflow/verify, ai-workflow/reviewer).")
    print("  4. Create the one-shot approval label: gh label create 'workflow:approve' --repo <owner/repo>")
    print("  5. Start the daemon in tmux: python3 scripts/controller.py daemon")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", default=os.getcwd())
    parser.add_argument("--workflow-dir", default=None)
    parser.add_argument("--repo-name", default=None)
    parser.add_argument("--github-repo", default=None, help="owner/repo; enables GitHub PR gate")
    parser.add_argument("--no-github", action="store_true", help="disable GitHub gate (local test mode)")
    parser.add_argument("--autonomy-mode", choices=["full_auto", "semi_auto", "step_by_step"], default="semi_auto")
    parser.add_argument("--model", action="append", default=[], help="role=provider/model, repeatable")
    parser.add_argument("--force", action="store_true", help="overwrite existing config and agent files")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return install(args)


if __name__ == "__main__":
    raise SystemExit(main())
