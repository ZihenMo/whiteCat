"""Git worktree and branch helpers used by the controller and hooks."""

from __future__ import annotations

import shutil
from pathlib import Path

from platform_utils import run_command


class GitError(RuntimeError):
    def __init__(self, message: str, result: object | None = None):
        super().__init__(message)
        self.result = result


def git(
    git_bin: str,
    repo: Path | str,
    args: list[str],
    *,
    env: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> str:
    result = run_command([git_bin, "-C", str(repo), *args], env=env, timeout=timeout)
    if result.returncode != 0:
        raise GitError(
            f"git {' '.join(args)} failed ({result.returncode}): {result.stderr.strip()}",
            result,
        )
    return result.stdout.strip()


def git_result(
    git_bin: str,
    repo: Path | str,
    args: list[str],
    *,
    env: dict[str, str] | None = None,
    timeout: float = 120.0,
):
    return run_command([git_bin, "-C", str(repo), *args], env=env, timeout=timeout)


def branch_exists(git_bin: str, repo: Path, branch: str) -> bool:
    result = git_result(git_bin, repo, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"])
    return result.returncode == 0


def ref_exists(git_bin: str, repo: Path, ref: str) -> bool:
    result = git_result(git_bin, repo, ["rev-parse", "--verify", "--quiet", ref])
    return result.returncode == 0


def resolve_base_ref(git_bin: str, repo: Path, base_branch: str) -> str:
    origin = f"origin/{base_branch}"
    if ref_exists(git_bin, repo, origin):
        return origin
    if ref_exists(git_bin, repo, base_branch):
        return base_branch
    raise GitError(f"base branch ref not found: {base_branch}")


def ensure_dev_worktree(
    git_bin: str,
    repo: Path,
    worktree_path: Path,
    branch: str,
    base_branch: str,
    *,
    reset_from_base: bool = True,
    source_branch: str | None = None,
    env: dict[str, str] | None = None,
) -> None:
    if worktree_path.exists() and (worktree_path / ".git").exists():
        return
    worktree_path.parent.mkdir(parents=True, exist_ok=True)
    if worktree_path.exists():
        shutil.rmtree(worktree_path, ignore_errors=True)
    if branch_exists(git_bin, repo, branch):
        git(git_bin, repo, ["worktree", "add", str(worktree_path), branch], env=env)
        return
    start_ref = base_branch
    if not reset_from_base and source_branch:
        start_ref = source_branch
    elif reset_from_base:
        start_ref = resolve_base_ref(git_bin, repo, base_branch)
    if not ref_exists(git_bin, repo, start_ref):
        raise GitError(f"start ref not found: {start_ref}")
    git(git_bin, repo, ["worktree", "add", "-b", branch, str(worktree_path), start_ref], env=env)


def remove_worktree(git_bin: str, repo: Path, worktree_path: Path) -> None:
    if not worktree_path.exists():
        return
    result = git_result(git_bin, repo, ["worktree", "remove", "--force", str(worktree_path)])
    if result.returncode != 0:
        shutil.rmtree(worktree_path, ignore_errors=True)
    git_result(git_bin, repo, ["worktree", "prune"])


def create_detached_worktree(git_bin: str, repo: Path, worktree_path: Path, ref: str) -> None:
    remove_worktree(git_bin, repo, worktree_path)
    worktree_path.parent.mkdir(parents=True, exist_ok=True)
    git(git_bin, repo, ["worktree", "add", "--detach", str(worktree_path), ref])


def delete_branch(git_bin: str, repo: Path, branch: str) -> None:
    if branch_exists(git_bin, repo, branch):
        git_result(git_bin, repo, ["branch", "-D", branch])


def head_sha(git_bin: str, path: Path) -> str:
    return git(git_bin, path, ["rev-parse", "HEAD"])


def status_porcelain(git_bin: str, path: Path) -> str:
    return git(git_bin, path, ["status", "--porcelain"])


def diff_names(git_bin: str, path: Path, base_ref: str, head_ref: str = "HEAD") -> list[str]:
    result = git_result(git_bin, path, ["diff", "--name-only", f"{base_ref}...{head_ref}"])
    if result.returncode != 0:
        raise GitError(f"git diff failed: {result.stderr.strip()}", result)
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def current_branch(git_bin: str, path: Path) -> str:
    result = git_result(git_bin, path, ["rev-parse", "--abbrev-ref", "HEAD"])
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def local_squash_merge(git_bin: str, repo: Path, base_branch: str, branch: str, message: str,
                       env: dict[str, str] | None = None) -> str:
    """Local-only merge fallback for tests or repositories without GitHub."""
    if status_porcelain(git_bin, repo):
        raise GitError("local merge requires a clean main worktree")
    if not branch_exists(git_bin, repo, branch):
        raise GitError(f"branch not found: {branch}")
    current = current_branch(git_bin, repo)
    if current != base_branch:
        # Use a temporary worktree to avoid checking out the base branch while it is active elsewhere.
        raise GitError(f"local merge expects {base_branch!r} to be checked out, found {current!r}")
    try:
        git(git_bin, repo, ["merge", "--squash", branch], env=env)
        git(git_bin, repo, ["commit", "-m", message], env=env)
    except GitError:
        git_result(git_bin, repo, ["reset", "--hard", "HEAD"])
        raise
    return head_sha(git_bin, repo)
