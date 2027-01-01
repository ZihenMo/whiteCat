"""Zero-trust contract hashing and snapshot rollback."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any


def _safe_key(path: Path) -> str:
    return path.as_posix().lstrip("/")


def contract_files(ticket_dir: Path, repo_root: Path, ticket: dict[str, Any]) -> list[tuple[str, Path]]:
    """Return stable keys and absolute paths for hash-locked contract files."""
    files: list[tuple[str, Path]] = [
        ("ticket.yaml", ticket_dir / "ticket.yaml"),
        ("ticket.md", ticket_dir / "ticket.md"),
    ]
    spec_mode = ticket.get("spec_mode")
    change = ticket.get("openspec_change")
    if isinstance(change, str) and change.strip() and spec_mode in ("openspec_full", "openspec_slice"):
        change_dir = repo_root / "openspec" / "changes" / change
        proposal = change_dir / "proposal.md"
        files.append((f"repo:openspec/changes/{change}/proposal.md", proposal))
        specs_dir = change_dir / "specs"
        if specs_dir.exists():
            for path in sorted(p for p in specs_dir.rglob("*") if p.is_file()):
                relative = path.relative_to(repo_root).as_posix()
                files.append((f"repo:{relative}", path))
    return files


def locked_repo_paths(ticket: dict[str, Any]) -> list[str]:
    spec_mode = ticket.get("spec_mode")
    change = ticket.get("openspec_change")
    if not isinstance(change, str) or spec_mode not in ("openspec_full", "openspec_slice"):
        return []
    prefix = f"openspec/changes/{change}"
    return [f"{prefix}/proposal.md", f"{prefix}/specs/**"]


def compute_hash(files: list[tuple[str, Path]]) -> str:
    digest = hashlib.sha256()
    for key, path in sorted(files, key=lambda item: item[0]):
        digest.update(key.encode("utf-8"))
        digest.update(b"\0")
        if path.exists():
            data = path.read_bytes()
            digest.update(str(len(data)).encode("ascii"))
            digest.update(b"\0")
            digest.update(data)
        else:
            digest.update(b"MISSING")
        digest.update(b"\0")
    return digest.hexdigest()


def snapshot_contract(files: list[tuple[str, Path]], snapshot_dir: Path) -> str:
    if snapshot_dir.exists():
        shutil.rmtree(snapshot_dir)
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    for key, path in files:
        if not path.exists():
            continue
        target = snapshot_dir / _safe_key(Path(key.replace(":", "__")))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    return compute_hash(files)


def verify_and_restore(files: list[tuple[str, Path]], snapshot_dir: Path, expected_hash: str) -> bool:
    if compute_hash(files) == expected_hash:
        return True
    for key, path in files:
        backup = snapshot_dir / _safe_key(Path(key.replace(":", "__")))
        if backup.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup, path)
    return False


def snapshot_path(workflow_dir: Path, ticket_id: str, generation: int, cycle: int) -> Path:
    return workflow_dir / "snapshots" / ticket_id / f"gen-{generation}-cycle-{cycle}"


def cleanup_snapshot(workflow_dir: Path, ticket_id: str, generation: int, cycle: int) -> None:
    path = snapshot_path(workflow_dir, ticket_id, generation, cycle)
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
