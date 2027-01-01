from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TOOLKIT_DIR = Path(__file__).resolve().parent.parent
SCRIPT_DIR = TOOLKIT_DIR / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import controller as controller_module  # noqa: E402
from config import gate_decision, is_plan_review_enabled, load_config  # noqa: E402
from contract import (  # noqa: E402
    contract_files,
    snapshot_contract,
    verify_and_restore,
)
from schema import (  # noqa: E402
    validate_dev_report,
    validate_review_report,
    validate_ticket_data,
    validate_ticket_dir,
)
from yamlmini import mini_load, safe_dump  # noqa: E402


def make_executable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


MOCK_OPENCODE = r'''#!{python}
import json, re, subprocess, sys
from pathlib import Path

args = sys.argv[1:]
role = args[args.index("--agent") + 1] if "--agent" in args else "unknown"
prompt = args[-1]
kv = {{}}
for line in prompt.splitlines():
    if ": " in line:
        key, value = line.split(": ", 1)
        kv[key.strip()] = value.strip()
ticket_id = kv.get("ticket_id", "T-UNKNOWN")
scenario_path = Path("__SCENARIO__")
state = json.loads(scenario_path.read_text())
counters = state.setdefault("counters", {{}})
key = f"{{role}}:{{ticket_id}}"
counters[key] = counters.get(key, 0) + 1
idx = counters[key] - 1
scenario_path.write_text(json.dumps(state, ensure_ascii=False, indent=2))

def write_report(path_text, obj):
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["---"]
    for k, v in obj.items():
        if isinstance(v, bool):
            v = "true" if v else "false"
        if v is None:
            v = "null"
        if isinstance(v, list):
            lines.append(f"{{k}}:")
            for item in v:
                lines.append(f'  - "{{item}}"')
        else:
            lines.append(f"{{k}}: {{v}}")
    lines.append("---")
    lines.append("")
    lines.append("# mock report")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

if role in ("plan_reviewer", "pd_redesign", "developer", "reviewer"):
    if role == "plan_reviewer":
        items = state.get("plan_reviewer", [{{"level": "pass"}}])
        item = items[min(idx, len(items) - 1)] if isinstance(items, list) else items
        write_report(kv["expected_output_file"], {{
            "ticket": ticket_id,
            "level": item.get("level", "pass"),
            "blocking_issues_found": item.get("blocking_issues_found", 0),
        }})
    elif role == "developer":
        items = state.get("developer", [{{"content": "good"}}])
        item = items[min(idx, len(items) - 1)]
        outcome = item.get("outcome", "ready_for_review")
        blocked_type = item.get("blocked_type")
        if outcome == "ready_for_review":
            wt = Path(kv["worktree_dir"])
            target = wt / "src" / "fix.txt"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item.get("content", f"attempt-{{idx}}") + "\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(wt), "add", "src/fix.txt"], check=True)
            subprocess.run(
                ["git", "-C", str(wt), "commit", "-m", f"mock fix cycle {{kv.get('cycle')}}"],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            sha = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "--short", "HEAD"], text=True).strip()
        else:
            sha = "none"
        write_report(kv["expected_output_file"], {{
            "ticket": ticket_id,
            "generation": int(kv["generation"]),
            "cycle": int(kv["cycle"]),
            "round": int(kv["round"]),
            "outcome": outcome,
            "branch": kv.get("ticket_branch", ""),
            "commits": [sha],
            "blocked_type": blocked_type,
        }})
    elif role == "reviewer":
        items = state.get("reviewer", ["approve"])
        item = items[min(idx, len(items) - 1)] if isinstance(items, list) else items
        verdict = item.get("verdict", item) if isinstance(item, dict) else item
        count = 1 if verdict == "changes_requested" else 0
        write_report(kv["expected_output_file"], {{
            "ticket": ticket_id,
            "generation": int(kv["generation"]),
            "cycle": int(kv["cycle"]),
            "round": int(kv["round"]),
            "verdict": verdict,
            "design_concern": False,
            "blocking_count": count,
        }})
    elif role == "pd_redesign":
        item = state.get("pd_redesign", {{}})
        report = kv["expected_output_file"]
        gen = int(kv["generation"])
        write_report(report, {{
            "ticket": ticket_id,
            "from_generation": gen,
            "to_generation": gen + 1,
            "root_cause": item.get("root_cause", "spec_ambiguous"),
            "action": item.get("action", "revise_ticket"),
            "branch_strategy": item.get("branch_strategy", "reset_from_base"),
        }})
        ticket_yaml = Path(kv["ticket_yaml"])
        text = ticket_yaml.read_text(encoding="utf-8")
        text = re.sub(r"revision: \d+", "revision: 2", text, count=1)
        ticket_yaml.write_text(text, encoding="utf-8")
        ticket_md = Path(kv["ticket_md"])
        ticket_md.write_text(ticket_md.read_text(encoding="utf-8") + "\nRedesigned by mock PD.\n", encoding="utf-8")
sys.exit(0)
'''.replace("__SCENARIO__", "{scenario}")


MOCK_GH = r'''#!{python}
import json, sys
from pathlib import Path

state_path = Path("__STATE__")
state = json.loads(state_path.read_text())
args = sys.argv[1:]

def save():
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2))

def opt(name, default=None):
    if name in args:
        i = args.index(name)
        return args[i + 1] if i + 1 < len(args) else default
    return default

if args[:2] == ["pr", "list"]:
    head = opt("--head")
    rows = []
    for num, pr in state["prs"].items():
        if pr.get("head") == head and pr.get("state", "open") == "open":
            rows.append({{"number": int(num), "url": pr["url"]}})
    print(json.dumps(rows))
elif args[:2] == ["pr", "create"]:
    head = opt("--head")
    for num, pr in state["prs"].items():
        if pr.get("head") == head and pr.get("state", "open") == "open":
            print(pr["url"])
            raise SystemExit(0)
    num = state.get("next_pr", 1)
    state["next_pr"] = num + 1
    url = f"https://github.example/owner/repo/pull/{{num}}"
    state["prs"][str(num)] = {{
        "number": num,
        "url": url,
        "head": head,
        "base": opt("--base"),
        "title": opt("--title"),
        "state": "open",
        "merged": False,
        "comments": [],
    }}
    state.setdefault("labels", {{}}).setdefault(str(num), [])
    save()
    print(url)
elif args[:1] == ["api"]:
    path = args[1]
    fields = {{}}
    i = 2
    while i < len(args):
        if args[i] == "-f" and i + 1 < len(args):
            k, v = args[i + 1].split("=", 1)
            fields[k] = v
            i += 2
        else:
            i += 1
    parts = path.split("/")
    if "statuses" in parts:
        sha = parts[-1]
        state.setdefault("statuses", {{}}).setdefault(sha, {{}})[fields.get("context", "")] = {{
            "state": fields.get("state"),
            "description": fields.get("description"),
        }}
        save()
    print("{{}}")
elif args[:2] == ["pr", "comment"]:
    num = args[2]
    body = opt("--body-file")
    text = Path(body).read_text(encoding="utf-8") if body else ""
    state["prs"].setdefault(num, {{}})["comments"] = state["prs"].get(num, {{}}).get("comments", []) + [text]
    save()
    print("")
elif args[:2] == ["pr", "view"]:
    num = args[2]
    field = opt("--json")
    pr = state["prs"].get(num, {{}})
    if field == "mergeable":
        print(state.get("mergeable", "MERGEABLE"))
    elif field == "labels":
        labels = [{{"name": item}} for item in state.get("labels", {{}}).get(num, [])]
        print(json.dumps({{"labels": labels}}))
    elif field == "mergeCommit":
        print(pr.get("merge_commit", "fakemerge123"))
    else:
        print(json.dumps(pr))
elif args[:2] == ["pr", "merge"]:
    num = args[2]
    if num in state["prs"]:
        state["prs"][num]["merged"] = True
        state["prs"][num]["state"] = "merged"
        state["prs"][num]["merge_commit"] = "fakemerge123"
        save()
    print("merged")
elif args[:2] == ["pr", "edit"]:
    num = args[2]
    label = opt("--remove-label")
    labels = state.get("labels", {{}}).get(num, [])
    if label in labels:
        labels.remove(label)
        save()
    print("")
elif args[:2] == ["pr", "close"]:
    num = args[2]
    if num in state["prs"]:
        state["prs"][num]["state"] = "closed"
        save()
    print("")
else:
    print("", file=sys.stderr)
    raise SystemExit(1)
'''

MOCK_GH = MOCK_GH.replace("__STATE__", "{state}")
MOCK_OPENCODE = MOCK_OPENCODE.replace("__SCENARIO__", "{scenario}")


def init_repo(root: Path, *, with_remote: bool = False) -> Path:
    repo = root / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    (repo / "check.py").write_text(
        "from pathlib import Path\n"
        "content = Path('src/fix.txt').read_text().strip()\n"
        "assert content in ('good', 'good2', 'c1', 'c2', 'c3', 'c4', 'c5'), content\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# temp repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, stdout=subprocess.DEVNULL)
    if with_remote:
        remote = root / "remote.git"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=repo, check=True)
        subprocess.run(["git", "push", "-u", "origin", "main"], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return repo


def write_ticket(workflow_dir: Path, ticket_id: str, *, type_: str = "feature",
                 enable_plan_review: object = True, test_commands: list[str] | None = None,
                 touches: list[str] | None = None, base_branch: str = "main",
                 high_risk: bool = False, verification: str = "auto") -> Path:
    ticket_dir = workflow_dir / "tasks" / ticket_id
    ticket_dir.mkdir(parents=True, exist_ok=True)
    ticket = {
        "id": ticket_id,
        "revision": 1,
        "type": type_,
        "priority": "P1",
        "base_branch": base_branch,
        "autonomy_override": None,
        "enable_plan_review": enable_plan_review,
        "high_risk": high_risk,
        "spec_mode": "standalone",
        "openspec_change": None,
        "openspec_tasks": [],
        "source_doc": None,
        "depends_on": [],
        "touches": touches or ["src/**"],
        "verification": verification,
        "test_commands": test_commands if test_commands is not None else ["python3 check.py"],
    }
    (ticket_dir / "ticket.yaml").write_text(safe_dump(ticket), encoding="utf-8")
    (ticket_dir / "ticket.md").write_text(
        f"# [{ticket_id}] mock ticket\n\n## 4. 验收标准（Acceptance Criteria）\n"
        "- [ ] **AC-1**：src/fix.txt has expected content\n",
        encoding="utf-8",
    )
    return ticket_dir


def make_installed(root: Path, repo: Path, *, github_repo: str | None = None,
                   autonomy_mode: str = "semi_auto") -> Path:
    workflow_dir = root / "workflow"
    cmd = [
        sys.executable,
        str(TOOLKIT_DIR / "install.py"),
        "--repo-root",
        str(repo),
        "--workflow-dir",
        str(workflow_dir),
        "--autonomy-mode",
        autonomy_mode,
        "--force",
    ]
    if github_repo:
        cmd.extend(["--github-repo", github_repo])
    else:
        cmd.append("--no-github")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return workflow_dir


class SchemaAndGateTests(unittest.TestCase):
    def test_mini_yaml_parser_roundtrip(self) -> None:
        text = """
id: T-001
revision: 1
high_risk: false
autonomy_override: null
touches:
  - "app/auth/**"
  - "tests/test_auth.py"
nested:
  - action: edit
    resource: "*"
    effect: allow
  - action: shell
    resource: "git push *"
    effect: deny
"""
        data = mini_load(text)
        self.assertEqual(data["id"], "T-001")
        self.assertEqual(data["touches"], ["app/auth/**", "tests/test_auth.py"])
        self.assertEqual(data["nested"][1]["effect"], "deny")
        self.assertIsNone(data["autonomy_override"])
        self.assertIs(data["high_risk"], False)

    def test_ticket_schema_validation(self) -> None:
        good = {
            "id": "T-20270102-001",
            "revision": 1,
            "type": "bug",
            "priority": "P1",
            "base_branch": "main",
            "autonomy_override": None,
            "enable_plan_review": "auto",
            "high_risk": False,
            "spec_mode": "standalone",
            "openspec_change": None,
            "openspec_tasks": [],
            "source_doc": None,
            "depends_on": [],
            "touches": ["src/**"],
            "verification": "auto",
            "test_commands": ["true"],
        }
        self.assertEqual(validate_ticket_data(good), [])
        bad = dict(good, touches=[], test_commands=[], id="bad")
        errors = validate_ticket_data(bad)
        self.assertTrue(any("id" in e for e in errors))
        self.assertTrue(any("touches" in e for e in errors))
        self.assertTrue(any("test_commands" in e for e in errors))

    def test_contract_hash_detects_and_restores_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ticket_dir = root / "tasks" / "T-001"
            ticket_dir.mkdir(parents=True)
            (ticket_dir / "ticket.yaml").write_text("id: T-001\n", encoding="utf-8")
            (ticket_dir / "ticket.md").write_text("# original\n", encoding="utf-8")
            ticket = {"spec_mode": "standalone", "openspec_change": None}
            files = contract_files(ticket_dir, root, ticket)
            snap = root / "snap"
            expected = snapshot_contract(files, snap)
            (ticket_dir / "ticket.md").write_text("# tampered\n", encoding="utf-8")
            self.assertFalse(verify_and_restore(files, snap, expected))
            self.assertEqual((ticket_dir / "ticket.md").read_text(encoding="utf-8"), "# original\n")

    def test_gate_matrix_and_hard_safety_floor(self) -> None:
        cfg = {"gates": {}}
        self.assertEqual(gate_decision(cfg, "after_plan_review", "semi_auto", plan_level="pass"), "auto")
        self.assertEqual(gate_decision(cfg, "after_plan_review", "semi_auto", plan_level="rewrite"), "confirm")
        self.assertEqual(gate_decision(cfg, "after_plan_review", "full_auto", plan_level="rewrite"), "auto")
        self.assertEqual(gate_decision(cfg, "after_redesign", "full_auto"), "auto")
        self.assertEqual(gate_decision(cfg, "after_redesign", "semi_auto"), "confirm")
        self.assertEqual(gate_decision(cfg, "before_merge", "full_auto"), "auto")
        self.assertEqual(
            gate_decision(cfg, "before_merge", "full_auto", high_risk=True), "confirm"
        )
        self.assertEqual(
            gate_decision(cfg, "before_merge", "full_auto", verification="manual"), "confirm"
        )
        self.assertEqual(gate_decision(cfg, "before_review", "step_by_step"), "confirm")

    def test_plan_review_auto_detection(self) -> None:
        self.assertTrue(is_plan_review_enabled({"enable_plan_review": True}))
        self.assertFalse(is_plan_review_enabled({"enable_plan_review": False}))
        self.assertTrue(
            is_plan_review_enabled({"enable_plan_review": "auto", "type": "feature", "touches": []})
        )
        self.assertTrue(
            is_plan_review_enabled(
                {"enable_plan_review": "auto", "type": "bug", "touches": ["a", "b", "c", "d"]}
            )
        )
        self.assertFalse(
            is_plan_review_enabled(
                {"enable_plan_review": "auto", "type": "bug", "touches": ["a"]}
            )
        )

    def test_report_schema_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dev = root / "dev-1.md"
            dev.write_text(
                "---\nticket: T-1\ngeneration: 0\ncycle: 1\nround: 1\n"
                "outcome: ready_for_review\nbranch: fix/T-1-g0\ncommits:\n  - abc1234\n---\nbody\n",
                encoding="utf-8",
            )
            data = validate_dev_report(dev, "T-1", 0, 1)
            self.assertEqual(data["outcome"], "ready_for_review")
            review = root / "review-1.md"
            review.write_text(
                "---\nticket: T-1\ngeneration: 0\ncycle: 1\nround: 1\n"
                "verdict: changes_requested\ndesign_concern: false\nblocking_count: 1\n---\nbody\n",
                encoding="utf-8",
            )
            self.assertEqual(validate_review_report(review, "T-1", 0, 1)["verdict"], "changes_requested")
            bad = root / "review-bad.md"
            bad.write_text(
                "---\nticket: T-1\ngeneration: 0\ncycle: 1\nround: 1\n"
                "verdict: approve\ndesign_concern: false\nblocking_count: 0\n---\n",
                encoding="utf-8",
            )
            self.assertEqual(validate_review_report(bad, "T-1", 0, 1)["verdict"], "approve")

    def test_openspec_validation_contract_and_archive_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            change = repo / "openspec" / "changes" / "add-auth"
            (change / "specs" / "auth").mkdir(parents=True)
            (change / "proposal.md").write_text("# proposal\n", encoding="utf-8")
            (change / "design.md").write_text("# design\n", encoding="utf-8")
            (change / "tasks.md").write_text("# tasks\n", encoding="utf-8")
            (change / "specs" / "auth" / "spec.md").write_text("# spec\n", encoding="utf-8")
            workflow = root / "workflow"
            workflow.mkdir()
            ticket_id = "T-OPENSPEC"
            ticket_dir = workflow / "tasks" / ticket_id
            ticket_dir.mkdir(parents=True)
            base = {
                "id": ticket_id,
                "revision": 1,
                "type": "feature",
                "priority": "P1",
                "base_branch": "main",
                "autonomy_override": None,
                "enable_plan_review": True,
                "high_risk": False,
                "spec_mode": "openspec_full",
                "openspec_change": "add-auth",
                "openspec_tasks": [],
                "source_doc": None,
                "depends_on": [],
                "touches": ["app/auth/**"],
                "verification": "auto",
                "test_commands": ["true"],
            }
            (ticket_dir / "ticket.yaml").write_text(safe_dump(base), encoding="utf-8")
            (ticket_dir / "ticket.md").write_text("# [T-OPENSPEC] auth\n\n## 4. 验收标准\n- AC-1\n", encoding="utf-8")
            data, errors = validate_ticket_dir(ticket_dir, repo)
            self.assertEqual(errors, [])
            files = contract_files(ticket_dir, repo, data)
            keys = [key for key, _ in files]
            self.assertIn("repo:openspec/changes/add-auth/proposal.md", keys)
            self.assertIn("repo:openspec/changes/add-auth/specs/auth/spec.md", keys)
            snap = root / "snap"
            expected = snapshot_contract(files, snap)
            (change / "proposal.md").write_text("# tampered\n", encoding="utf-8")
            self.assertFalse(verify_and_restore(files, snap, expected))
            self.assertEqual((change / "proposal.md").read_text(encoding="utf-8"), "# proposal\n")
            shutil.rmtree(ticket_dir)
            # openspec_slice requires openspec_tasks and all sibling tickets merged before archive marker.
            slice_ok = dict(base, spec_mode="openspec_slice", openspec_tasks=["1.1"])
            self.assertEqual(validate_ticket_data(slice_ok), [])
            self.assertTrue(validate_ticket_data(dict(slice_ok, openspec_tasks=[])))
            # archive marker requires both tickets merged.
            cfg = {
                "repo_root": str(repo),
                "github": {"enabled": False},
                "github_repo": "",
                "commands": {"git": "git", "gh": "gh", "opencode": "opencode", "python": sys.executable},
                "models": {},
                "limits": {
                    "max_review_rounds": 3,
                    "max_generations": 2,
                    "max_dev_attempts_per_round": 2,
                    "max_merge_retries": 3,
                    "dev_lease_minutes": 90,
                    "verify_timeout_minutes": 2,
                    "review_lease_minutes": 45,
                    "plan_review_lease_minutes": 30,
                    "pd_lease_minutes": 60,
                    "poll_seconds": 1,
                    "max_concurrent_dev": 1,
                    "max_concurrent_review": 1,
                },
                "hooks": {},
                "_workflow_dir": str(workflow),
            }
            for tid in ("T-SLICE-1", "T-SLICE-2"):
                tdir = workflow / "tasks" / tid
                tdir.mkdir()
                entry = dict(slice_ok, id=tid)
                (tdir / "ticket.yaml").write_text(safe_dump(entry), encoding="utf-8")
                (tdir / "ticket.md").write_text("# [T] x\n\n## 4. 验收标准\n- AC\n", encoding="utf-8")
            ctl = controller_module.Controller(workflow, cfg)
            try:
                for tid in ("T-SLICE-1", "T-SLICE-2"):
                    ctl.db.create_ticket(tid, title=tid, ticket_dir=str(workflow / "tasks" / tid))
                    ctl.db.update_ticket(tid, status="merged")
                ctl._mark_openspec_archive_ready("T-SLICE-1", dict(slice_ok, id="T-SLICE-1"))
                self.assertTrue((workflow / "archive-ready" / "add-auth.json").exists())
            finally:
                ctl.close()


class VerifyScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = init_repo(self.root)
        self.workflow_dir = self.root / "workflow"
        self.workflow_dir.mkdir()
        self.config_path = self.workflow_dir / "config.json"
        self.config_path.write_text(
            json.dumps(
                {
                    "repo_root": str(self.repo),
                    "commands": {"git": "git", "opencode": "opencode", "gh": "gh", "python": sys.executable},
                    "limits": {"verify_timeout_minutes": 2},
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _create_worktree(self, command: str, ticket_id: str = "T-VERIFY") -> Path:
        ticket_dir = write_ticket(
            self.workflow_dir, ticket_id, test_commands=[command], enable_plan_review=False
        )
        self.assertTrue(ticket_dir.exists())
        wt = self.root / f"wt-{ticket_id}"
        branch = f"fix/{ticket_id}-g0"
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "add", "-b", branch, str(wt), "main"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return wt

    def _verify(self, ticket_id: str, wt: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT_DIR / "verify_ticket.py"),
                ticket_id,
                str(wt),
                "--workflow-dir",
                str(self.workflow_dir),
            ],
            text=True,
            capture_output=True,
        )

    def test_verify_cases(self) -> None:
        wt = self._create_worktree("python3 -c \"import sys; sys.exit(0)\"")
        # dirty worktree
        (wt / "dirty.txt").write_text("x", encoding="utf-8")
        r = self._verify("T-VERIFY", wt)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not clean", r.stdout)
        (wt / "dirty.txt").unlink()
        # no commit ahead
        r = self._verify("T-VERIFY", wt)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no commit ahead", r.stdout)
        # commit then pass
        (wt / "src").mkdir()
        (wt / "src" / "fix.txt").write_text("good\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(wt), "add", "."], check=True)
        subprocess.run(["git", "-C", str(wt), "commit", "-m", "fix"], check=True, stdout=subprocess.DEVNULL)
        r = self._verify("T-VERIFY", wt)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("VERIFY_PASS", r.stdout)

    def test_verify_failing_test_command(self) -> None:
        wt = self._create_worktree("python3 -c \"import sys; sys.exit(3)\"", "T-FAIL")
        (wt / "src").mkdir()
        (wt / "src" / "fix.txt").write_text("bad\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(wt), "add", "."], check=True)
        subprocess.run(["git", "-C", str(wt), "commit", "-m", "fix"], check=True, stdout=subprocess.DEVNULL)
        r = self._verify("T-FAIL", wt)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("exited 3", r.stdout)


class IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.repo = init_repo(self.root, with_remote=True)
        self.scenario_path = self.root / "scenario.json"
        self.gh_state_path = self.root / "gh_state.json"
        self.mock_opencode = self.root / "mock_opencode.py"
        self.mock_opencode.write_text(
            MOCK_OPENCODE.format(python=sys.executable, scenario=str(self.scenario_path)),
            encoding="utf-8",
        )
        make_executable(self.mock_opencode)
        self.mock_gh = self.root / "mock_gh.py"
        self.mock_gh.write_text(
            MOCK_GH.format(python=sys.executable, state=str(self.gh_state_path)),
            encoding="utf-8",
        )
        make_executable(self.mock_gh)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _configure(self, workflow_dir: Path, *, github_enabled: bool, autonomy: str = "semi_auto") -> None:
        cfg_path = workflow_dir / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["autonomy_mode"] = autonomy
        cfg["commands"]["opencode"] = str(self.mock_opencode)
        cfg["commands"]["gh"] = str(self.mock_gh)
        cfg["commands"]["python"] = sys.executable
        cfg["github"]["enabled"] = github_enabled
        cfg["github_repo"] = "owner/repo" if github_enabled else ""
        cfg["plan_reviewer"]["driver"] = "cli"
        cfg["plan_reviewer"]["cli_command"] = (
            f"{self.mock_opencode} run --archived --auto --standalone --agent plan_reviewer"
        )
        cfg["limits"]["poll_seconds"] = 0.05
        cfg["limits"]["max_generations"] = 2
        cfg["limits"]["max_review_rounds"] = 3
        cfg["limits"]["max_dev_attempts_per_round"] = 2
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    def _run_until(self, workflow_dir: Path, predicate, *, max_ticks: int = 800):
        config = load_config(workflow_dir)
        controller = controller_module.Controller(workflow_dir, config)
        for _ in range(max_ticks):
            controller.tick()
            ticket = next(iter(controller.db.list_tickets()), None)
            if ticket is not None and predicate(controller.db, ticket):
                return controller, ticket
            time.sleep(0.03)
        tickets = controller.db.list_tickets()
        controller.close()
        raise AssertionError(f"condition not reached; tickets={tickets}")

    def test_full_path_verify_retry_review_reject_then_merge_with_github_gate(self) -> None:
        workflow_dir = make_installed(self.root, self.repo, github_repo="owner/repo", autonomy_mode="full_auto")
        self._configure(workflow_dir, github_enabled=True, autonomy="full_auto")
        self.scenario_path.write_text(
            json.dumps(
                {
                    "plan_reviewer": [{"level": "pass"}],
                    "developer": [{"content": "bad"}, {"content": "good"}, {"content": "good2"}],
                    "reviewer": ["changes_requested", "approve"],
                }
            ),
            encoding="utf-8",
        )
        self.gh_state_path.write_text(
            json.dumps({"next_pr": 1, "prs": {}, "statuses": {}, "labels": {}}),
            encoding="utf-8",
        )
        ticket_id = "T-PATH1"
        write_ticket(workflow_dir, ticket_id, type_="feature", enable_plan_review=True)
        env_patch = {
            "MOCK_SCENARIO_FILE": str(self.scenario_path),
            "MOCK_GH_STATE": str(self.gh_state_path),
        }
        with mock.patch.dict(os.environ, env_patch):
            controller, ticket = self._run_until(
                workflow_dir,
                lambda db, row: row["status"] == "merged",
                max_ticks=1200,
            )
            events = controller.db.list_events(ticket_id)
            controller.close()
        self.assertEqual(ticket["status"], "merged")
        self.assertEqual(ticket["generation"], 0)
        self.assertEqual(ticket["review_round"], 1)
        self.assertEqual(ticket["dev_attempts"], 0)
        self.assertIsNotNone(ticket["merge_commit"])
        ticket_dir = workflow_dir / "tasks" / ticket_id
        self.assertTrue((ticket_dir / "plan" / "review-1.md").exists())
        for name in ("dev-1.md", "verify-1.log", "dev-2.md", "verify-2.log",
                     "review-2.md", "dev-3.md", "verify-3.log", "review-3.md"):
            self.assertTrue((ticket_dir / "runs" / "gen-0" / name).exists(), name)
        self.assertFalse((ticket_dir / "runs" / "gen-0" / "review-1.md").exists())
        event_types = [event["event_type"] for event in events]
        self.assertIn("verify_failed", event_types)
        self.assertIn("reviewer_rejected", event_types)
        self.assertIn("reviewer_approved", event_types)
        self.assertIn("merged", event_types)
        gh_state = json.loads(self.gh_state_path.read_text(encoding="utf-8"))
        prs = gh_state["prs"]
        self.assertEqual(len(prs), 1)
        pr = next(iter(prs.values()))
        self.assertTrue(pr["merged"])
        self.assertEqual(len(pr["comments"]), 2)
        # Final head must have both green statuses; earlier rejected head remains red on reviewer.
        final_sha = ticket["head_sha"]
        statuses = gh_state["statuses"]
        self.assertEqual(statuses[final_sha]["ai-workflow/verify"]["state"], "success")
        self.assertEqual(statuses[final_sha]["ai-workflow/reviewer"]["state"], "success")
        any_reviewer_failure = any(
            contexts.get("ai-workflow/reviewer", {}).get("state") == "failure"
            for contexts in statuses.values()
        )
        self.assertTrue(any_reviewer_failure)

    def test_three_rejections_redesign_generation_isolation(self) -> None:
        workflow_dir = make_installed(self.root, self.repo, github_repo=None, autonomy_mode="full_auto")
        self._configure(workflow_dir, github_enabled=False, autonomy="full_auto")
        self.scenario_path.write_text(
            json.dumps(
                {
                    "developer": [{"content": "c1"}, {"content": "c2"}, {"content": "c3"}, {"content": "c4"}],
                    "reviewer": ["changes_requested", "changes_requested", "changes_requested", "changes_requested"],
                    "pd_redesign": {"action": "revise_ticket", "root_cause": "spec_ambiguous"},
                }
            ),
            encoding="utf-8",
        )
        ticket_id = "T-PATH2"
        write_ticket(workflow_dir, ticket_id, type_="bug", enable_plan_review=False)
        with mock.patch.dict(os.environ, {"MOCK_SCENARIO_FILE": str(self.scenario_path)}):
            controller, ticket = self._run_until(
                workflow_dir,
                lambda db, row: row["generation"] >= 1 and row["cycle"] >= 1 and (
                    workflow_dir / "tasks" / row["id"] / "runs" / "gen-1" / "dev-1.md"
                ).exists(),
                max_ticks=1500,
            )
            events = controller.db.list_events(ticket_id)
            controller.close()
        self.assertEqual(ticket["generation"], 1)
        self.assertEqual(ticket["review_round"], 0)
        ticket_dir = workflow_dir / "tasks" / ticket_id
        gen0 = ticket_dir / "runs" / "gen-0"
        for name in ("dev-1.md", "dev-2.md", "dev-3.md", "review-1.md", "review-2.md", "review-3.md"):
            self.assertTrue((gen0 / name).exists(), name)
        self.assertTrue((ticket_dir / "runs" / "gen-1" / "dev-1.md").exists())
        self.assertTrue((ticket_dir / "pd" / "redesign-1.md").exists())
        event_types = [event["event_type"] for event in events]
        self.assertIn("reviewer_rejected", event_types)
        self.assertIn("redesign_ready_for_confirm" if False else "generation_advanced", event_types)
        # Original generation files must not be overwritten by new generation.
        self.assertIn("mock report", (gen0 / "dev-1.md").read_text(encoding="utf-8"))

    def test_step_by_step_manual_approval_and_label(self) -> None:
        workflow_dir = make_installed(self.root, self.repo, github_repo="owner/repo", autonomy_mode="step_by_step")
        self._configure(workflow_dir, github_enabled=True, autonomy="step_by_step")
        self.scenario_path.write_text(
            json.dumps(
                {
                    "plan_reviewer": [{"level": "pass"}],
                    "developer": [{"content": "good"}],
                    "reviewer": ["approve"],
                }
            ),
            encoding="utf-8",
        )
        self.gh_state_path.write_text(
            json.dumps({"next_pr": 1, "prs": {}, "statuses": {}, "labels": {}}),
            encoding="utf-8",
        )
        ticket_id = "T-STEP"
        write_ticket(workflow_dir, ticket_id, type_="feature", enable_plan_review=True)
        env_patch = {
            "MOCK_SCENARIO_FILE": str(self.scenario_path),
            "MOCK_GH_STATE": str(self.gh_state_path),
        }
        with mock.patch.dict(os.environ, env_patch):
            controller, ticket = self._run_until(
                workflow_dir,
                lambda db, row: row["status"] == "awaiting_plan_confirm",
                max_ticks=400,
            )
            controller.approve_ticket(ticket_id)
            controller.close()
            controller, ticket = self._run_until(
                workflow_dir,
                lambda db, row: row["status"] == "awaiting_review_confirm",
                max_ticks=600,
            )
            controller.approve_ticket(ticket_id)
            controller.close()
            controller, ticket = self._run_until(
                workflow_dir,
                lambda db, row: row["status"] == "awaiting_merge_confirm",
                max_ticks=600,
            )
            # Approve merge via GitHub label instead of ctl.
            gh_state = json.loads(self.gh_state_path.read_text(encoding="utf-8"))
            pr_num = ticket["pr_number"]
            gh_state.setdefault("labels", {}).setdefault(str(pr_num), []).append("workflow:approve")
            self.gh_state_path.write_text(json.dumps(gh_state), encoding="utf-8")
            controller, ticket = self._run_until(
                workflow_dir,
                lambda db, row: row["status"] == "merged",
                max_ticks=400,
            )
            events = [e["event_type"] for e in controller.db.list_events(ticket_id)]
            controller.close()
        self.assertEqual(ticket["status"], "merged")
        self.assertIn("human_approved", events)

    def test_agent_files_and_worktree_permission_rendering(self) -> None:
        workflow_dir = make_installed(self.root, self.repo, github_repo=None, autonomy_mode="semi_auto")
        agents_dir = self.repo / ".opencode" / "agents"
        for name in ("pd.md", "plan_reviewer.md", "developer.md", "reviewer.md"):
            self.assertTrue((agents_dir / name).exists(), name)
        reviewer = (agents_dir / "reviewer.md").read_text(encoding="utf-8")
        self.assertIn("effect: deny", reviewer)
        self.assertIn("review-*.md", reviewer)
        self.assertNotIn("<WORKFLOW_DIR>", reviewer)
        opencode_cfg = json.loads((self.repo / ".opencode" / "opencode.jsonc").read_text(encoding="utf-8"))
        self.assertEqual(opencode_cfg["$schema"], "https://opencode.ai/config.json")
        self.assertTrue(any(p["action"] == "external_directory" for p in opencode_cfg["permissions"]))
        # Installed scripts are runnable.
        result = subprocess.run(
            [
                sys.executable,
                str(workflow_dir / "scripts" / "controller.py"),
                "ctl",
                "status",
                "--json",
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [])


if __name__ == "__main__":
    unittest.main()
