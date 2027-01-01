"""Structured dispatch prompts for role workers."""

from __future__ import annotations

from pathlib import Path


def _key_values(**items: object) -> str:
    lines: list[str] = []
    for key, value in items.items():
        if value is None or value == "":
            continue
        lines.append(f"{key}: {value}")
    return "\n".join(lines)


def developer_prompt(
    *,
    ticket_id: str,
    generation: int,
    cycle: int,
    round_number: int,
    workflow_dir: Path,
    ticket_dir: Path,
    repo_root: Path,
    worktree: Path,
    branch: str,
    base_branch: str,
    expected_output: Path,
    latest_review: Path | None = None,
    prev_verify_log: Path | None = None,
    rebase: bool = False,
) -> str:
    mode = "rebase_conflict" if rebase else "implement"
    header = (
        "Execute the developer role for exactly one ticket. Work only inside the provided worktree."
    )
    if rebase:
        header += (
            f" This is a conflict-rebase cycle: run `git fetch origin {base_branch}` and "
            f"`git rebase origin/{base_branch}` (fall back to `{base_branch}` if no origin remote), "
            "resolve conflicts, commit the result, and do not push or merge into main."
        )
    block = _key_values(
        ticket_id=ticket_id,
        generation=generation,
        cycle=cycle,
        round=round_number,
        mode=mode,
        workflow_dir=str(workflow_dir),
        ticket_yaml=str(ticket_dir / "ticket.yaml"),
        ticket_md=str(ticket_dir / "ticket.md"),
        repo_root=str(repo_root),
        worktree_dir=str(worktree),
        base_branch=base_branch,
        ticket_branch=branch,
        latest_review_md=str(latest_review) if latest_review else None,
        prev_verify_log=str(prev_verify_log) if prev_verify_log else None,
        expected_output_file=str(expected_output),
    )
    footer = (
        "Read ticket.yaml, ticket.md, and the latest review/verify artifacts before editing. "
        "Do not modify ticket.yaml, ticket.md, or any hash-locked OpenSpec contract file. "
        "Commit all changes and leave git status clean. Write the report to expected_output_file. "
        "If blocked, write outcome: blocked with blocked_type and details, then exit."
    )
    return header + "\n\n" + block + "\n\n" + footer


def reviewer_prompt(
    *,
    ticket_id: str,
    generation: int,
    cycle: int,
    round_number: int,
    workflow_dir: Path,
    ticket_dir: Path,
    repo_root: Path,
    review_worktree: Path,
    branch: str,
    base_branch: str,
    head_sha: str,
    verify_log: Path,
    expected_output: Path,
    latest_dev_report: Path,
) -> str:
    header = (
        "Execute the reviewer role for exactly one ticket in the detached read-only review worktree. "
        "Do not modify source code, tests, or configuration. Only write the review report."
    )
    block = _key_values(
        ticket_id=ticket_id,
        generation=generation,
        cycle=cycle,
        round=round_number,
        workflow_dir=str(workflow_dir),
        ticket_yaml=str(ticket_dir / "ticket.yaml"),
        ticket_md=str(ticket_dir / "ticket.md"),
        repo_root=str(repo_root),
        review_worktree=str(review_worktree),
        base_branch=base_branch,
        ticket_branch=branch,
        head_sha=head_sha,
        diff_range=f"{base_branch}...{head_sha}",
        verify_log=str(verify_log),
        latest_dev_report=str(latest_dev_report),
        expected_output_file=str(expected_output),
    )
    footer = (
        "Verify every acceptance criterion with code and test evidence. Audit whether tests were weakened or skipped. "
        "Use approve only when no blocking issue exists; otherwise write changes_requested with concrete findings. "
        "Never edit code. Write the review report to expected_output_file."
    )
    return header + "\n\n" + block + "\n\n" + footer


def pd_redesign_prompt(
    *,
    ticket_id: str,
    generation: int,
    next_generation: int,
    workflow_dir: Path,
    ticket_dir: Path,
    repo_root: Path,
    expected_output: Path,
    review_reports: list[Path],
    dev_reports: list[Path],
    verify_logs: list[Path],
) -> str:
    header = (
        "Execute the pd redesign role for one ticket after the configured number of failed code review rounds. "
        "Diagnose the root cause and revise the ticket or recommend split/cancel/human escalation. "
        "Do not edit application source code."
    )
    block = _key_values(
        ticket_id=ticket_id,
        generation=generation,
        next_generation=next_generation,
        workflow_dir=str(workflow_dir),
        ticket_yaml=str(ticket_dir / "ticket.yaml"),
        ticket_md=str(ticket_dir / "ticket.md"),
        repo_root=str(repo_root),
        expected_output_file=str(expected_output),
        review_reports=", ".join(str(path) for path in review_reports),
        dev_reports=", ".join(str(path) for path in dev_reports),
        verify_logs=", ".join(str(path) for path in verify_logs),
    )
    footer = (
        "Read all reports from the current generation. Increment ticket.yaml revision and update ticket.md if revising. "
        "Write the redesign report with valid frontmatter. Do not simply ask the developer to try again."
    )
    return header + "\n\n" + block + "\n\n" + footer
