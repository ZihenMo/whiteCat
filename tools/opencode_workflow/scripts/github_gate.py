"""GitHub CLI integration: PR lifecycle, commit statuses and remote merge gate."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from platform_utils import CommandResult, run_command


class GitHubError(RuntimeError):
    def __init__(self, message: str, result: CommandResult | None = None):
        super().__init__(message)
        self.result = result


class GitHubGate:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        github = config.get("github") or {}
        self.enabled = bool(github.get("enabled", True))
        self.repo = str(config.get("github_repo") or "").strip()
        self.gh_bin = str(config.get("commands", {}).get("gh") or "gh")
        self.approval_label = str(github.get("approval_label") or "workflow:approve")
        contexts = github.get("status_contexts") or {}
        self.verify_context = str(contexts.get("verify") or "ai-workflow/verify")
        self.reviewer_context = str(contexts.get("reviewer") or "ai-workflow/reviewer")

    def _run(self, args: list[str], *, cwd: Path | None = None, timeout: float = 120.0) -> CommandResult:
        return run_command([self.gh_bin, *args], cwd=cwd, timeout=timeout)

    def _checked(self, args: list[str], *, cwd: Path | None = None, timeout: float = 120.0) -> str:
        result = self._run(args, cwd=cwd, timeout=timeout)
        if result.returncode != 0:
            raise GitHubError(
                f"gh {' '.join(args)} failed ({result.returncode}): {result.stderr.strip() or result.stdout.strip()}",
                result,
            )
        return result.stdout.strip()

    def _ensure_enabled(self) -> None:
        if not self.enabled:
            return
        if not self.repo:
            raise GitHubError("github_repo is not configured")
        if "/" not in self.repo:
            raise GitHubError(f"github_repo must be owner/repo, got {self.repo!r}")

    def ensure_pr(
        self,
        *,
        worktree: Path,
        branch: str,
        base_branch: str,
        title: str,
        body_file: Path,
    ) -> tuple[int, str]:
        self._ensure_enabled()
        if not self.enabled:
            return 0, ""
        existing = self._run(
            [
                "pr",
                "list",
                "--repo",
                self.repo,
                "--head",
                branch,
                "--state",
                "open",
                "--json",
                "number,url",
            ],
            cwd=worktree,
        )
        if existing.returncode == 0 and existing.stdout.strip():
            try:
                rows = json.loads(existing.stdout)
                if rows:
                    return int(rows[0]["number"]), str(rows[0]["url"])
            except (ValueError, KeyError, TypeError):
                pass
        output = self._checked(
            [
                "pr",
                "create",
                "--repo",
                self.repo,
                "--base",
                base_branch,
                "--head",
                branch,
                "--title",
                title,
                "--body-file",
                str(body_file),
            ],
            cwd=worktree,
        )
        match = re.search(r"/pull/(\d+)", output)
        if match:
            pr_number = int(match.group(1))
            return pr_number, output.strip()
        fallback = self._checked(
            [
                "pr",
                "list",
                "--repo",
                self.repo,
                "--head",
                branch,
                "--state",
                "open",
                "--json",
                "number,url",
            ],
            cwd=worktree,
        )
        rows = json.loads(fallback or "[]")
        if not rows:
            raise GitHubError("gh pr create succeeded but PR could not be located")
        return int(rows[0]["number"]), str(rows[0]["url"])

    def set_status(self, head_sha: str, context: str, state: str, description: str) -> None:
        self._ensure_enabled()
        if not self.enabled:
            return
        safe_description = description.replace("\n", " ")[:140]
        self._checked(
            [
                "api",
                f"repos/{self.repo}/statuses/{head_sha}",
                "-f",
                f"state={state}",
                "-f",
                f"context={context}",
                "-f",
                f"description={safe_description}",
            ]
        )

    def comment_pr(self, pr_number: int, body_file: Path) -> None:
        self._ensure_enabled()
        if not self.enabled or not pr_number:
            return
        self._checked(
            [
                "pr",
                "comment",
                str(pr_number),
                "--repo",
                self.repo,
                "--body-file",
                str(body_file),
            ]
        )

    def mergeable(self, pr_number: int) -> str:
        self._ensure_enabled()
        if not self.enabled:
            return "MERGEABLE"
        output = self._checked(
            [
                "pr",
                "view",
                str(pr_number),
                "--repo",
                self.repo,
                "--json",
                "mergeable",
                "-q",
                ".mergeable",
            ]
        )
        return output.strip().upper() or "UNKNOWN"

    def merge_pr(self, pr_number: int) -> str:
        self._ensure_enabled()
        if not self.enabled:
            return ""
        self._checked(
            [
                "pr",
                "merge",
                str(pr_number),
                "--repo",
                self.repo,
                "--squash",
                "--delete-branch",
            ],
            timeout=300.0,
        )
        output = self._run(
            [
                "pr",
                "view",
                str(pr_number),
                "--repo",
                self.repo,
                "--json",
                "mergeCommit",
                "-q",
                ".mergeCommit.oid",
            ]
        )
        return output.stdout.strip() if output.returncode == 0 else ""

    def close_pr(self, pr_number: int) -> None:
        self._ensure_enabled()
        if not self.enabled or not pr_number:
            return
        self._checked(
            ["pr", "close", str(pr_number), "--repo", self.repo, "--delete-branch"],
            timeout=120.0,
        )

    def has_approval_label(self, pr_number: int) -> bool:
        self._ensure_enabled()
        if not self.enabled or not pr_number:
            return False
        result = self._run(
            [
                "pr",
                "view",
                str(pr_number),
                "--repo",
                self.repo,
                "--json",
                "labels",
            ]
        )
        if result.returncode != 0:
            return False
        try:
            labels = json.loads(result.stdout or "{}").get("labels") or []
        except ValueError:
            return False
        names = {str(label.get("name")) for label in labels if isinstance(label, dict)}
        return self.approval_label in names

    def remove_label(self, pr_number: int, label: str | None = None) -> None:
        self._ensure_enabled()
        if not self.enabled or not pr_number:
            return
        name = label or self.approval_label
        self._checked(
            [
                "pr",
                "edit",
                str(pr_number),
                "--repo",
                self.repo,
                "--remove-label",
                name,
            ]
        )
