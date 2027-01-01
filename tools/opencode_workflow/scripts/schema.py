"""Ticket and report schemas for the unattended workflow."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from yamlmini import YamlError, safe_load

TICKET_ID_RE = re.compile(r"^T-[A-Za-z0-9][A-Za-z0-9._-]*$")
TICKET_TYPES = {"bug", "refactor", "feature"}
PRIORITIES = {"P0", "P1", "P2", "P3"}
SPEC_MODES = {"standalone", "openspec_full", "openspec_slice"}
VERIFICATION_MODES = {"auto", "manual"}
PLAN_LEVELS = {"pass", "refine", "rewrite"}
DEV_OUTCOMES = {"ready_for_review", "blocked"}
BLOCKED_TYPES = {"spec_ambiguous", "dependency_missing", "environment", "other", None}
VERDICTS = {"approve", "changes_requested"}
ROOT_CAUSES = {
    "spec_ambiguous",
    "design_infeasible",
    "scope_too_large",
    "bad_test_spec",
    "wrong_impl_route",
}
REDESIGN_ACTIONS = {"revise_ticket", "split_tickets", "cancel", "human_escalation"}
BRANCH_STRATEGIES = {"reset_from_base", "keep_branch"}

STATUSES = {
    "draft",
    "plan_review",
    "awaiting_plan_confirm",
    "ready",
    "in_progress",
    "verifying",
    "in_review",
    "awaiting_review_confirm",
    "changes_requested",
    "rebasing",
    "awaiting_merge_confirm",
    "approved",
    "merged",
    "needs_redesign",
    "awaiting_redesign_confirm",
    "blocked",
    "human_escalation",
    "cancelled",
}


class SchemaError(ValueError):
    def __init__(self, errors: list[str] | str):
        if isinstance(errors, str):
            errors = [errors]
        self.errors = errors
        super().__init__("; ".join(errors))


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        raise SchemaError("missing YAML frontmatter (file must start with ---)")
    end = normalized.find("\n---", 4)
    if end == -1:
        raise SchemaError("unterminated YAML frontmatter")
    header = normalized[4:end]
    rest = normalized[end + 4 :]
    if rest.startswith("\n"):
        rest = rest[1:]
    try:
        data = safe_load(header) or {}
    except YamlError as exc:
        raise SchemaError(f"invalid YAML frontmatter: {exc}") from exc
    if not isinstance(data, dict):
        raise SchemaError("YAML frontmatter must be a mapping")
    return data, rest


def parse_frontmatter_file(path: Path) -> tuple[dict[str, Any], str]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise SchemaError(f"file not found: {path}") from exc
    return split_frontmatter(text)


def load_ticket_yaml(path: Path) -> dict[str, Any]:
    try:
        data = safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError as exc:
        raise SchemaError(f"ticket.yaml not found: {path}") from exc
    except YamlError as exc:
        raise SchemaError(f"invalid ticket.yaml: {exc}") from exc
    if not isinstance(data, dict):
        raise SchemaError("ticket.yaml must be a mapping")
    return data


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def validate_ticket_data(ticket: dict[str, Any], ticket_dir: Path | None = None) -> list[str]:
    errors: list[str] = []
    expected_types: dict[str, type | tuple[type, ...]] = {
        "id": str,
        "revision": int,
        "type": str,
        "priority": str,
        "base_branch": str,
        "autonomy_override": (str, type(None)),
        "enable_plan_review": (bool, str),
        "high_risk": bool,
        "spec_mode": str,
        "openspec_change": (str, type(None)),
        "openspec_tasks": list,
        "source_doc": (str, type(None)),
        "depends_on": list,
        "touches": list,
        "verification": str,
        "test_commands": list,
    }
    for field, expected in expected_types.items():
        if field not in ticket:
            errors.append(f"missing field: {field}")
            continue
        value = ticket[field]
        if expected is bool:
            if not isinstance(value, bool):
                errors.append(f"{field} must be boolean")
        elif expected is int:
            if isinstance(value, bool) or not isinstance(value, int):
                errors.append(f"{field} must be integer")
        elif expected is str:
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{field} must be a non-empty string")
        elif expected is type(None) or isinstance(expected, tuple):
            if not isinstance(value, expected):
                errors.append(f"{field} has invalid type")
        else:
            if not isinstance(value, expected):
                errors.append(f"{field} has invalid type")

    ticket_id = ticket.get("id")
    if isinstance(ticket_id, str) and not TICKET_ID_RE.match(ticket_id):
        errors.append("id must match T-<alphanumeric-dot-underscore>")
    if ticket_dir is not None and isinstance(ticket_id, str) and ticket_dir.name != ticket_id:
        errors.append(f"directory name {ticket_dir.name!r} does not match id {ticket_id!r}")
    if isinstance(ticket.get("revision"), int) and ticket["revision"] < 1:
        errors.append("revision must be >= 1")
    if ticket.get("type") not in TICKET_TYPES:
        errors.append(f"type must be one of {sorted(TICKET_TYPES)}")
    if ticket.get("priority") not in PRIORITIES:
        errors.append(f"priority must be one of {sorted(PRIORITIES)}")
    if ticket.get("autonomy_override") not in (None, "full_auto", "semi_auto", "step_by_step"):
        errors.append("autonomy_override must be null or a valid autonomy mode")
    if ticket.get("enable_plan_review") not in (True, False, "auto"):
        errors.append("enable_plan_review must be true, false or auto")
    if ticket.get("spec_mode") not in SPEC_MODES:
        errors.append(f"spec_mode must be one of {sorted(SPEC_MODES)}")
    if ticket.get("verification") not in VERIFICATION_MODES:
        errors.append("verification must be auto or manual")

    if not _is_str_list(ticket.get("depends_on")):
        errors.append("depends_on must be a list of strings")
    if not _is_str_list(ticket.get("touches")) or not ticket.get("touches"):
        errors.append("touches must be a non-empty list of glob strings")
    if not _is_str_list(ticket.get("openspec_tasks")):
        errors.append("openspec_tasks must be a list of strings")
    commands = ticket.get("test_commands")
    if not _is_str_list(commands):
        errors.append("test_commands must be a list of strings")
    else:
        if any(not item.strip() for item in commands):
            errors.append("test_commands must not contain empty commands")
        if ticket.get("verification") == "auto" and not commands:
            errors.append("test_commands: verification=auto requires at least one test command")

    spec_mode = ticket.get("spec_mode")
    change = ticket.get("openspec_change")
    tasks = ticket.get("openspec_tasks") or []
    if spec_mode in ("openspec_full", "openspec_slice"):
        if not isinstance(change, str) or not change.strip():
            errors.append(f"spec_mode={spec_mode} requires openspec_change")
        if spec_mode == "openspec_slice" and not tasks:
            errors.append("spec_mode=openspec_slice requires non-empty openspec_tasks")
    if spec_mode == "standalone" and tasks:
        errors.append("openspec_tasks is only valid for openspec_slice")
    return errors


def validate_ticket_dir(ticket_dir: Path, repo_root: Path) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    yaml_path = ticket_dir / "ticket.yaml"
    md_path = ticket_dir / "ticket.md"
    try:
        ticket = load_ticket_yaml(yaml_path)
    except SchemaError as exc:
        return {}, exc.errors
    errors.extend(validate_ticket_data(ticket, ticket_dir))
    if not md_path.exists():
        errors.append("ticket.md not found")
    else:
        md_text = md_path.read_text(encoding="utf-8")
        if not md_text.strip():
            errors.append("ticket.md is empty")
        if "## 4. 验收标准" not in md_text and "验收标准" not in md_text:
            errors.append("ticket.md must contain an acceptance criteria section")
    spec_mode = ticket.get("spec_mode")
    change = ticket.get("openspec_change")
    if isinstance(change, str) and change.strip() and spec_mode in ("openspec_full", "openspec_slice"):
        change_dir = repo_root / "openspec" / "changes" / change
        if not (change_dir / "proposal.md").exists():
            errors.append(f"openspec proposal not found: {change_dir / 'proposal.md'}")
        specs_dir = change_dir / "specs"
        if not specs_dir.exists() or not any(specs_dir.rglob("*")):
            errors.append(f"openspec specs not found under {specs_dir}")
        if spec_mode == "openspec_full":
            for required in ("design.md", "tasks.md"):
                if not (change_dir / required).exists():
                    errors.append(f"openspec {required} not found for openspec_full")
    return ticket, errors


def extract_title(ticket_md: Path, fallback: str) -> str:
    try:
        for line in ticket_md.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("# "):
                title = stripped[2:].strip()
                if title.startswith("["):
                    closing = title.find("]")
                    if closing != -1:
                        title = title[closing + 1 :].strip()
                return title or fallback
    except OSError:
        pass
    return fallback


def validate_plan_review(path: Path, ticket_id: str | None = None) -> dict[str, Any]:
    data, _body = parse_frontmatter_file(path)
    errors: list[str] = []
    if ticket_id and data.get("ticket") != ticket_id:
        errors.append(f"ticket must equal {ticket_id}")
    if data.get("level") not in PLAN_LEVELS:
        errors.append(f"level must be one of {sorted(PLAN_LEVELS)}")
    count = data.get("blocking_issues_found")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        errors.append("blocking_issues_found must be a non-negative integer")
    if errors:
        raise SchemaError(errors)
    return data


def validate_dev_report(path: Path, ticket_id: str | None = None, generation: int | None = None,
                        cycle: int | None = None) -> dict[str, Any]:
    data, _body = parse_frontmatter_file(path)
    errors: list[str] = []
    if ticket_id and data.get("ticket") != ticket_id:
        errors.append(f"ticket must equal {ticket_id}")
    if generation is not None and data.get("generation") != generation:
        errors.append(f"generation must equal {generation}")
    if cycle is not None and data.get("cycle") != cycle:
        errors.append(f"cycle must equal {cycle}")
    for field in ("generation", "cycle", "round"):
        value = data.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            errors.append(f"{field} must be a non-negative integer")
    outcome = data.get("outcome")
    if outcome not in DEV_OUTCOMES:
        errors.append(f"outcome must be one of {sorted(DEV_OUTCOMES)}")
    blocked_type = data.get("blocked_type")
    if blocked_type not in BLOCKED_TYPES:
        errors.append("blocked_type is invalid")
    if outcome == "ready_for_review":
        commits = data.get("commits")
        if not isinstance(commits, list) or not commits:
            errors.append("ready_for_review report requires non-empty commits list")
    if outcome == "blocked" and not blocked_type:
        errors.append("blocked report requires blocked_type")
    if errors:
        raise SchemaError(errors)
    return data


def validate_review_report(path: Path, ticket_id: str | None = None, generation: int | None = None,
                           cycle: int | None = None) -> dict[str, Any]:
    data, _body = parse_frontmatter_file(path)
    errors: list[str] = []
    if ticket_id and data.get("ticket") != ticket_id:
        errors.append(f"ticket must equal {ticket_id}")
    if generation is not None and data.get("generation") != generation:
        errors.append(f"generation must equal {generation}")
    if cycle is not None and data.get("cycle") != cycle:
        errors.append(f"cycle must equal {cycle}")
    for field in ("generation", "cycle", "round"):
        value = data.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            errors.append(f"{field} must be a non-negative integer")
    if data.get("verdict") not in VERDICTS:
        errors.append(f"verdict must be one of {sorted(VERDICTS)}")
    if not isinstance(data.get("design_concern"), bool):
        errors.append("design_concern must be boolean")
    count = data.get("blocking_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        errors.append("blocking_count must be a non-negative integer")
    if data.get("verdict") == "changes_requested" and count == 0:
        errors.append("changes_requested requires blocking_count >= 1")
    if errors:
        raise SchemaError(errors)
    return data


def validate_redesign_report(path: Path, ticket_id: str | None = None) -> dict[str, Any]:
    data, _body = parse_frontmatter_file(path)
    errors: list[str] = []
    if ticket_id and data.get("ticket") != ticket_id:
        errors.append(f"ticket must equal {ticket_id}")
    from_generation = data.get("from_generation")
    to_generation = data.get("to_generation")
    if not isinstance(from_generation, int) or isinstance(from_generation, bool) or from_generation < 0:
        errors.append("from_generation must be a non-negative integer")
    if not isinstance(to_generation, int) or isinstance(to_generation, bool) or to_generation < 0:
        errors.append("to_generation must be a non-negative integer")
    if isinstance(from_generation, int) and isinstance(to_generation, int):
        if to_generation != from_generation + 1:
            errors.append("to_generation must equal from_generation + 1")
    if data.get("root_cause") not in ROOT_CAUSES:
        errors.append(f"root_cause must be one of {sorted(ROOT_CAUSES)}")
    if data.get("action") not in REDESIGN_ACTIONS:
        errors.append(f"action must be one of {sorted(REDESIGN_ACTIONS)}")
    if data.get("branch_strategy") not in BRANCH_STRATEGIES:
        errors.append(f"branch_strategy must be one of {sorted(BRANCH_STRATEGIES)}")
    if errors:
        raise SchemaError(errors)
    return data
