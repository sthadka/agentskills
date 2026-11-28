"""Tests for bf.py — BeadFlow quality layer.

Runs against the real bf.py CLI via subprocess, using isolated temp directories
with mock .beads/ structures. Tests that don't need `bd` use a stub script.

Run: python3 -m pytest beadflow/test_bf.py -x -q
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import textwrap
from pathlib import Path

import pytest

BF_PY = Path(__file__).parent / "bf.py"

_bf_module = None


def _load_bf():
    global _bf_module
    if _bf_module is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("bf", BF_PY)
        _bf_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_bf_module)
    return _bf_module


# ── Fixtures ──────────────────────────────────────────────────


@pytest.fixture
def workspace(tmp_path):
    """Create a minimal workspace with .beads/ and git init."""
    repo = tmp_path / "repo"
    repo.mkdir()
    beads = repo / ".beads"
    beads.mkdir()

    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / ".gitkeep").write_text("")
    subprocess.run(["git", "add", ".gitkeep"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init", "-q"], cwd=repo, check=True)

    shutil.copy2(BF_PY, beads / "bf.py")
    return repo


@pytest.fixture
def bd_stub(workspace):
    """Create a stub bd binary that returns configurable JSON responses.

    Routes by subcommand: BD_STUB_READY, BD_STUB_LIST, BD_STUB_SHOW,
    BD_STUB_SHOW_MAP (JSON map of bead_id -> bead dict), BD_STUB_CLOSE,
    BD_STUB_DEP, BD_STUB_CREATE.
    """
    stub = workspace / ".beads" / "bd-stub"
    stub.write_text(textwrap.dedent("""\
        #!/usr/bin/env python3
        import json, os, sys
        args = sys.argv[1:]
        if "--version" in args:
            print("bd 0.0.0-stub")
            sys.exit(int(os.environ.get("BD_STUB_VERSION_EXIT", "0")))
        cmd = ""
        for a in args:
            if a in ("ready", "list", "show", "close", "dep", "create"):
                cmd = a.upper()
                break
        if cmd == "SHOW" and os.environ.get("BD_STUB_SHOW_MAP"):
            m = json.loads(os.environ["BD_STUB_SHOW_MAP"])
            idx = args.index("show")
            bid = args[idx + 1] if idx + 1 < len(args) else ""
            if bid in m:
                print(json.dumps([m[bid]]))
                sys.exit(0)
        resp = os.environ.get(f"BD_STUB_{cmd}") or os.environ.get("BD_STUB_RESPONSE") or "{}"
        print(resp)
        stderr = os.environ.get("BD_STUB_STDERR", "")
        if stderr:
            sys.stderr.write(stderr + "\\n")
        sys.exit(int(os.environ.get("BD_STUB_EXIT", "0")))
    """))
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    return str(stub)


def bf(workspace, args: list[str], env=None) -> dict:
    """Run bf.py in the workspace and return parsed JSON output."""
    cmd_env = os.environ.copy()
    # Keep cloud env vars isolated unless a test explicitly sets them.
    for v in ("GOOGLE_CLOUD_PROJECT", "GOOGLE_APPLICATION_CREDENTIALS",
              "ANTHROPIC_VERTEX_PROJECT_ID", "AWS_PROFILE", "OPENAI_API_KEY"):
        cmd_env.pop(v, None)
    if env:
        cmd_env.update(env)
    r = subprocess.run(
        ["python3", str(BF_PY)] + args,
        cwd=workspace,
        capture_output=True,
        text=True,
        env=cmd_env,
    )
    stdout = r.stdout.strip()
    if not stdout:
        return {"_exit": r.returncode, "_stderr": r.stderr.strip()}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        return {"_raw": stdout, "_exit": r.returncode, "_stderr": r.stderr.strip()}


def bf_raw(workspace, args: list[str], env=None) -> subprocess.CompletedProcess:
    cmd_env = os.environ.copy()
    if env:
        cmd_env.update(env)
    return subprocess.run(
        ["python3", str(BF_PY)] + args,
        cwd=workspace,
        capture_output=True,
        text=True,
        env=cmd_env,
    )


# ── Init ──────────────────────────────────────────────────────


class TestInit:
    def test_init_copies_bf_py_and_updates_gitignore(self, workspace, bd_stub):
        result = bf(workspace, ["init", "--bd-path", bd_stub])
        assert result["ok"] is True
        assert result["bd_ok"] is True
        assert result["gitignore_updated"] is True
        assert (workspace / ".beads" / "bf.py").exists()
        assert ".beads/" in (workspace / ".gitignore").read_text()

        # Idempotent on second run
        result2 = bf(workspace, ["init", "--bd-path", bd_stub])
        assert result2["gitignore_updated"] is False

    def test_init_stores_bd_path(self, workspace, bd_stub):
        bf(workspace, ["init", "--bd-path", bd_stub])
        stored = (workspace / ".beads" / "bf-bd-path").read_text().strip()
        assert stored == bd_stub

    def test_init_reports_broken_bd(self, workspace, bd_stub):
        result = bf(workspace, ["init", "--bd-path", bd_stub], env={"BD_STUB_VERSION_EXIT": "1"})
        assert result["ok"] is True
        assert result["bd_ok"] is False

    def test_init_no_beads_dir(self, tmp_path):
        repo = tmp_path / "empty"
        repo.mkdir()
        r = subprocess.run(
            ["python3", str(BF_PY), "init"],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        result = json.loads(r.stdout.strip())
        assert result["ok"] is False
        assert ".beads/" in result["error"]


# ── Ready ─────────────────────────────────────────────────────


class TestReady:
    def test_ready_filters_epics_by_type_and_issue_type(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        beads_json = json.dumps([
            {"id": "BF-001", "title": "Epic A", "type": "epic", "status": "open"},
            {"id": "BF-002", "title": "Epic B", "issue_type": "epic", "status": "open"},
            {"id": "BF-003", "title": "Task A", "type": "task", "status": "open"},
        ])
        result = bf(workspace, ["ready"], env={
            "BD_STUB_READY": beads_json,
            "BD_STUB_LIST": "[]",
        })
        assert result["ok"] is True
        ids = [b["id"] for b in result["ready"]]
        assert ids == ["BF-003"]

    def test_ready_supplements_from_list(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["ready"], env={
            "BD_STUB_READY": "[]",
            "BD_STUB_LIST": json.dumps([
                {"id": "BF-003", "title": "Missed", "type": "task", "status": "open"},
            ]),
            "BD_STUB_SHOW": json.dumps([{"id": "BF-003", "dependencies": []}]),
        })
        assert result["ok"] is True
        assert result["supplemented"] == 1
        assert any(b["id"] == "BF-003" for b in result["ready"])

    def test_ready_fast_skips_supplement(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["ready", "--fast"], env={
            "BD_STUB_READY": json.dumps([{"id": "BF-001", "title": "Ready", "type": "task", "status": "open"}]),
            "BD_STUB_LIST": json.dumps([{"id": "BF-002", "title": "Open", "type": "task", "status": "open"}]),
        })
        assert result["ok"] is True
        assert result["supplemented"] == 0
        assert [b["id"] for b in result["ready"]] == ["BF-001"]

    def test_ready_includes_description(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        beads_json = json.dumps([
            {"id": "BF-010", "title": "Task", "type": "task", "status": "open",
             "description": "Do the thing"},
        ])
        result = bf(workspace, ["ready", "--fast"], env={"BD_STUB_READY": beads_json})
        assert result["ready"][0].get("description") == "Do the thing"


# ── Verify ────────────────────────────────────────────────────


class TestVerify:
    def test_verify_clean(self, workspace):
        result = bf(workspace, ["verify"])
        assert result["ok"] is True

    def test_verify_detects_untracked_no_files(self, workspace):
        (workspace / "dirty.py").write_text("x = 1")
        result = bf(workspace, ["verify"])
        assert result["ok"] is False
        assert any("dirty.py" in e for e in result.get("errors", []))

    def test_verify_detects_unstaged_tracked_modification(self, workspace):
        f = workspace / "tracked.py"
        f.write_text("x = 1\n")
        subprocess.run(["git", "add", "tracked.py"], cwd=workspace, check=True)
        subprocess.run(["git", "commit", "-m", "add tracked", "-q"], cwd=workspace, check=True)
        # Modify without staging (git status --porcelain outputs " M tracked.py")
        f.write_text("x = 2\n")
        result = bf(workspace, ["verify"])
        assert result["ok"] is False
        assert any("tracked.py" in e for e in result.get("errors", []))

    def test_verify_detects_untracked_specific_file(self, workspace):
        (workspace / "brand_new.py").write_text("x = 1\n")
        result = bf(workspace, ["verify", "--files", "brand_new.py"])
        assert result["ok"] is False
        assert any("untracked file: brand_new.py" in e for e in result.get("errors", []))

    def test_verify_detects_staged_specific_file(self, workspace):
        f = workspace / "dirty.py"
        f.write_text("x = 1")
        subprocess.run(["git", "add", "dirty.py"], cwd=workspace, check=True)
        result = bf(workspace, ["verify", "--files", "dirty.py"])
        assert result["ok"] is False
        assert any("staged but uncommitted" in e for e in result.get("errors", []))

    def test_verify_ignores_beads_dir(self, workspace):
        (workspace / ".beads" / "notes.md").write_text("some notes")
        result = bf(workspace, ["verify"])
        assert result["ok"] is True

    def test_verify_blocks_newly_added_dead_code_markers(self, workspace):
        f = workspace / "code.py"
        f.write_text("# TODO fix this\nx = 1\n")
        subprocess.run(["git", "add", "code.py"], cwd=workspace, check=True)
        subprocess.run(["git", "commit", "-m", "add code", "-q"], cwd=workspace, check=True)
        result = bf(workspace, ["verify", "--files", "code.py"])
        assert result["ok"] is False
        assert any("dead-code marker" in e and "code.py" in e for e in result.get("errors", []))

    def test_verify_ignores_preexisting_legacy_dead_code_markers(self, workspace):
        f = workspace / "legacy.py"
        f.write_text("# TODO old tech debt\nx = 1\n")
        subprocess.run(["git", "add", "legacy.py"], cwd=workspace, check=True)
        subprocess.run(["git", "commit", "-m", "legacy file", "-q"], cwd=workspace, check=True)
        # New commit adds clean code without touching the legacy TODO
        f.write_text("# TODO old tech debt\nx = 1\ny = 2\n")
        subprocess.run(["git", "add", "legacy.py"], cwd=workspace, check=True)
        subprocess.run(["git", "commit", "-m", "add clean line", "-q"], cwd=workspace, check=True)
        result = bf(workspace, ["verify", "--files", "legacy.py"])
        assert result["ok"] is True
        assert "errors" not in result
    def test_verify_detects_task_number_in_commit(self, workspace):
        f = workspace / "code.py"
        f.write_text("x = 1\n")
        subprocess.run(["git", "add", "code.py"], cwd=workspace, check=True)
        subprocess.run(["git", "commit", "-m", "Task 5: do thing", "-q"], cwd=workspace, check=True)
        result = bf(workspace, ["verify"])
        assert result["ok"] is False
        assert any("task number" in e for e in result.get("commit_errors", []))


# ── Close ─────────────────────────────────────────────────────


class TestClose:
    def test_close_success_no_noisy_ac_warning(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["close", "BF-001", "--summary", "implemented auth", "--files", "a.py"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "closed"}]),
        })
        assert result["ok"] is True
        assert result["status"] == "closed"
        assert "warnings" not in result

    def test_close_blocks_on_uncommitted(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        (workspace / "dirty.py").write_text("x = 1")
        result = bf(workspace, ["close", "BF-001", "--summary", "done"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "in_progress"}]),
        })
        assert result["ok"] is False
        assert any("uncommitted" in e for e in result.get("errors", []))

    def test_close_blocks_on_untracked_declared_file(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        (workspace / "new.py").write_text("x = 1")
        result = bf(workspace, ["close", "BF-001", "--files", "new.py", "--summary", "done"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "in_progress"}]),
        })
        assert result["ok"] is False
        assert any("untracked file: new.py" in e for e in result.get("errors", []))

    def test_close_force_skips_checks(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        (workspace / "dirty.py").write_text("x = 1")
        result = bf(workspace, ["close", "BF-001", "--summary", "done", "--force"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "closed"}]),
        })
        assert result["ok"] is True

    def test_close_ac_results_pass(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        ac = json.dumps([{"ac": "login returns token", "passed": True, "evidence": "pytest green"}])
        result = bf(workspace, ["close", "BF-001", "--ac-results", ac], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "closed"}]),
        })
        assert result["ok"] is True

    def test_close_blocks_newly_added_dead_code_marker(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        f = workspace / "stub.py"
        f.write_text("# FIXME finish later\nx = 1\n")
        subprocess.run(["git", "add", "stub.py"], cwd=workspace, check=True)
        subprocess.run(["git", "commit", "-m", "add stub", "-q"], cwd=workspace, check=True)
        result = bf(workspace, ["close", "BF-001", "--files", "stub.py"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "in_progress"}]),
        })
        assert result["ok"] is False
        assert any("dead-code marker" in e for e in result["errors"])

    def test_close_ac_results_blocks_on_failure(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        ac = json.dumps([
            {"ac": "login works", "passed": True, "evidence": "ok"},
            {"ac": "logout revokes", "passed": False, "evidence": "500 error"},
        ])
        result = bf(workspace, ["close", "BF-001", "--ac-results", ac], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "in_progress"}]),
        })
        assert result["ok"] is False
        assert any("logout revokes" in e for e in result["errors"])

    def test_close_ac_results_requires_evidence_and_zero_exit(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        ac = json.dumps([
            {"ac": "empty evidence", "passed": True, "evidence": ""},
            {"ac": "bad exit", "passed": True, "evidence": "ran cmd", "exit_code": 1},
        ])
        result = bf(workspace, ["close", "BF-001", "--ac-results", ac], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "in_progress"}]),
        })
        assert result["ok"] is False
        assert any("missing evidence" in e for e in result["errors"])
        assert any("exit_code" in e for e in result["errors"])

    def test_close_ac_results_invalid_json(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["close", "BF-001", "--ac-results", "{not-json"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "in_progress"}]),
        })
        assert result["ok"] is False
        assert any("invalid JSON" in e for e in result["errors"])
    def test_close_already_closed(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["close", "BF-001"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "closed"}]),
        })
        assert result["ok"] is True
        assert result.get("already") is True

    def test_close_bad_status(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["close", "BF-001"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "blocked"}]),
        })
        assert result["ok"] is False
        assert any("blocked" in e for e in result.get("errors", []))

    def test_close_blocks_on_task_number_commit(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        f = workspace / "code.py"
        f.write_text("x = 1\n")
        subprocess.run(["git", "add", "code.py"], cwd=workspace, check=True)
        subprocess.run(["git", "commit", "-m", "Task 3: implement", "-q"], cwd=workspace, check=True)
        result = bf(workspace, ["close", "BF-001"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "status": "in_progress"}]),
        })
        assert result["ok"] is False
        assert any("task number" in e for e in result.get("errors", []))


# ── Smoke Test ────────────────────────────────────────────────


class TestSmokeTest:
    def test_smoke_test_build_pass(self, workspace):
        result = bf(workspace, ["smoke-test", "--build-cmd", "true"])
        assert result["build"] == "pass"
        assert "env_warning" not in result

    def test_smoke_test_build_fail_captures_stderr(self, workspace):
        result = bf(workspace, ["smoke-test", "--build-cmd", "echo 'compile err on stderr' >&2; exit 1"])
        assert result["build"] == "fail"
        assert "compile err on stderr" in result["build_output"]

    def test_smoke_test_warns_on_cloud_env(self, workspace):
        result = bf(workspace, ["smoke-test", "--build-cmd", "true"], env={"GOOGLE_CLOUD_PROJECT": "my-proj"})
        assert result["build"] == "pass"
        assert "GOOGLE_CLOUD_PROJECT" in result.get("env_warning", "")

    def test_smoke_test_skip(self, workspace):
        result = bf(workspace, ["smoke-test"])
        assert result["build"] == "skip"

    def test_smoke_test_wiring_check(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        (workspace / "a.py").write_text("x = 1")
        result = bf(workspace, ["smoke-test", "--beads", "BF-001"], env={
            "BD_STUB_SHOW": json.dumps([{
                "id": "BF-001",
                "description": "",
                "close_reason": "SUMMARY: done. FILES: a.py",
            }]),
        })
        assert result["wiring"] == [{"bead": "BF-001", "file": "a.py", "exists": True}]

    def test_smoke_test_missing_file(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["smoke-test", "--beads", "BF-001"], env={
            "BD_STUB_SHOW": json.dumps([{
                "id": "BF-001",
                "description": "",
                "close_reason": "SUMMARY: done. FILES: nonexistent.py",
            }]),
        })
        assert result["wiring"][0]["exists"] is False

    def test_smoke_test_spec_trace_missing_spec_skips(self, workspace):
        result = bf(workspace, ["smoke-test", "--spec", "missing-spec.md"])
        st = result["spec_trace"]
        assert st["skipped"] is True
        assert "warning" in st

    def test_smoke_test_spec_trace_separates_prod_from_tests_and_css_symbols(self, workspace):
        (workspace / "spec.md").write_text(
            "CLI supports `--dry-run`, `--missing-flag`, `--row-height-list`.\n"
            "Exposes `DensityProvider` and `DeadWidget`.\n"
            "Calls `compute_score(x)`.\n"
        )
        # Two production files -> covered
        (workspace / "cli.py").write_text('flag = "--dry-run"\ncompute_score(1)\n')
        (workspace / "engine.py").write_text('OPT = "--dry-run"\ndef compute_score(x): return x\n')
        # CSS custom property across 2 CSS files -> covered
        (workspace / "tokens.css").write_text(":root { --row-height-list: 36px; }\n")
        (workspace / "list.css").write_text(".row { height: var(--row-height-list); }\n")
        # PascalCase symbol across 2 TSX files -> covered
        (workspace / "DensityProvider.tsx").write_text("export function DensityProvider() {}\n")
        (workspace / "App.tsx").write_text("import { DensityProvider } from './DensityProvider';\n")
        # Dead primitive: 1 prod file + 1 test file must NOT count as covered
        (workspace / "DeadWidget.tsx").write_text("export function DeadWidget() {}\n")
        (workspace / "DeadWidget.test.tsx").write_text("import { DeadWidget } from './DeadWidget';\n")

        result = bf(workspace, ["smoke-test", "--spec", "spec.md"])
        st = result["spec_trace"]
        assert st["ok"] is False
        covered_vals = {c["value"] for c in st["covered"]}
        dead_vals = {d["value"] for d in st["dead_primitives"]}
        missing_vals = {m["value"] for m in st["missing"]}
        assert {"--dry-run", "compute_score", "--row-height-list", "DensityProvider"} <= covered_vals
        assert "DeadWidget" in dead_vals
        assert "DeadWidget" not in covered_vals
        assert "--missing-flag" in missing_vals

        # --strict-spec exits non-zero when missing or dead_primitives > 0
        raw = bf_raw(workspace, ["smoke-test", "--spec", "spec.md", "--strict-spec"])
        assert raw.returncode == 1
        assert json.loads(raw.stdout)["spec_trace"]["ok"] is False

# ── Conflict Check ────────────────────────────────────────────


class TestConflictCheck:
    def test_no_conflicts(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        show_map = {
            "BF-001": {"id": "BF-001", "description": "Files (new): src/a.py"},
            "BF-002": {"id": "BF-002", "description": "Files (new): src/b.py"},
        }
        result = bf(workspace, ["conflict-check", "--beads", "BF-001,BF-002"], env={
            "BD_STUB_SHOW_MAP": json.dumps(show_map),
        })
        assert result["conflicts"] == {}
        assert result["safe"] == ["BF-001", "BF-002"]

    def test_detects_conflicts(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        show_map = {
            "BF-001": {"id": "BF-001", "description": "Files (modifies): src/shared.py"},
            "BF-002": {"id": "BF-002", "description": "Files (modifies): src/shared.py"},
        }
        result = bf(workspace, ["conflict-check", "--beads", "BF-001,BF-002"], env={
            "BD_STUB_SHOW_MAP": json.dumps(show_map),
        })
        assert "src/shared.py" in result["conflicts"]
        assert "src/shared.py" in result["modify_conflicts"]
        assert result["safe"] == []

    def test_section_aware_low_risk(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        show_map = {
            "BF-001": {"id": "BF-001", "description": "Files (modifies): src/config.py [DatabaseConfig]"},
            "BF-002": {"id": "BF-002", "description": "Files (modifies): src/config.py [AuthConfig]"},
        }
        result = bf(workspace, ["conflict-check", "--beads", "BF-001,BF-002"], env={
            "BD_STUB_SHOW_MAP": json.dumps(show_map),
        })
        assert result["conflicts"] == {}
        assert "src/config.py" in result["low_risk"]
        assert result["safe"] == ["BF-001", "BF-002"]

    def test_inferred_files_from_title_and_description(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        show_map = {
            "BF-001": {"id": "BF-001", "title": "Implement src/sources/jira.py", "description": "Fetch issues"},
            "BF-002": {"id": "BF-002", "title": "Auth", "description": "Update `src/handlers/auth.py`"},
        }
        result = bf(workspace, ["conflict-check", "--beads", "BF-001,BF-002"], env={
            "BD_STUB_SHOW_MAP": json.dumps(show_map),
        })
        assert set(result["inferred"]) == {"BF-001", "BF-002"}
        assert result["safe"] == ["BF-001", "BF-002"]

    def test_sibling_roles_flagged_and_silenced_by_signature(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        show_map = {
            "BF-001": {"id": "BF-001", "description": "Files (new): src/sources/jira.py"},
            "BF-002": {"id": "BF-002", "description": "Files (new): src/sources/slack.py"},
            "BF-003": {"id": "BF-003", "description": "Files (new): src/sources/github.py"},
        }
        result = bf(workspace, ["conflict-check", "--beads", "BF-001,BF-002,BF-003"], env={
            "BD_STUB_SHOW_MAP": json.dumps(show_map),
        })
        assert len(result["sibling_roles"]) == 1
        assert result["sibling_roles"][0]["role_dir"] == "src/sources"

        # Adding Signature: to each bead silences the warning
        for v in show_map.values():
            v["description"] += "\nSignature: gather(scope: Scope) -> list[Item]"
        result2 = bf(workspace, ["conflict-check", "--beads", "BF-001,BF-002,BF-003"], env={
            "BD_STUB_SHOW_MAP": json.dumps(show_map),
        })
        assert "sibling_roles" not in result2

    def test_unparseable_files(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["conflict-check", "--beads", "BF-001"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "description": "Do some refactoring"}]),
        })
        assert "BF-001" in result.get("unparseable", [])

    def test_soft_deps_detected(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["conflict-check", "--beads", "BF-001"], env={
            "BD_STUB_SHOW": json.dumps([{"id": "BF-001", "description": "Files (new): src/b.py\ndepends_on: Task A"}]),
        })
        assert "BF-001" in result.get("soft_deps", {})


# ── Dep ───────────────────────────────────────────────────────


class TestDep:
    def test_dep_success(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["dep", "BF-001", "BF-002"])
        assert result["ok"] is True
        assert result["blocker"] == "BF-001"
        assert result["blocked"] == "BF-002"

    def test_dep_idempotent(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["dep", "BF-001", "BF-002"], env={
            "BD_STUB_EXIT": "1",
            "BD_STUB_STDERR": "UNIQUE constraint failed",
        })
        assert result["ok"] is True
        assert result["already_existed"] is True

    def test_dep_remove_success(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["dep", "BF-001", "BF-002", "--remove"])
        assert result == {"ok": True, "blocker": "BF-001", "blocked": "BF-002", "removed": True}

    def test_dep_remove_idempotent_not_found(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["dep", "BF-001", "BF-002", "--remove"], env={
            "BD_STUB_EXIT": "1",
            "BD_STUB_STDERR": "dependency not found",
        })
        assert result == {"ok": True, "blocker": "BF-001", "blocked": "BF-002", "removed": False}

    def test_dep_real_error(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["dep", "BF-001", "BF-002"], env={
            "BD_STUB_EXIT": "1",
            "BD_STUB_STDERR": "some real error",
        })
        assert result["ok"] is False


# ── Validate Graph ────────────────────────────────────────────


class TestValidateGraph:
    def test_detects_serial_chain_and_plan_mismatch(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        (workspace / "plan.md").write_text("## Phase 1 [parallel]\n- A\n- B\n- C\n")
        beads = [
            {"id": "B1", "title": "A", "type": "task", "dependencies": []},
            {"id": "B2", "title": "B", "type": "task", "dependencies": [{"dependency_type": "blocks", "depends_on": "B1"}]},
            {"id": "B3", "title": "C", "type": "task", "dependencies": [{"dependency_type": "blocks", "depends_on": "B2"}]},
        ]
        result = bf(workspace, ["validate-graph", "--plan", "plan.md"], env={
            "BD_STUB_LIST": json.dumps(beads),
        })
        assert result["ok"] is True
        assert result["chain_count"] == 1
        assert result["suspected_serial_chains"][0]["beads"] == ["B1", "B2", "B3"]
        assert result["plan_parallel_markers"] == 1
        assert "mismatch" in result
        assert "bf.py dep" in result["hint"]

    def test_detects_under_linked_test_bead(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        beads = [
            {"id": "B1", "title": "Implement cache", "type": "task", "description": "Files (new): src/cache.py", "dependencies": []},
            {"id": "B2", "title": "Integration test for cache", "type": "task", "description": "Verify cache behavior end-to-end", "dependencies": []},
        ]
        result = bf(workspace, ["validate-graph"], env={"BD_STUB_LIST": json.dumps(beads)})
        assert result["ok"] is True
        assert len(result["under_linked"]) == 1
        assert result["under_linked"][0]["bead"] == "B2"
        assert result["under_linked"][0]["suggested_blockers"] == ["B1"]


# ── Import Graph ──────────────────────────────────────────────


class TestImportGraph:
    def test_import_graph_file_not_found(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        result = bf(workspace, ["import-graph", "nonexistent.jsonl"])
        assert result["ok"] is False
        assert "not found" in result["error"]

    def test_import_graph_rejects_markdown(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        (workspace / "plan.md").write_text("# Plan")
        result = bf(workspace, ["import-graph", "plan.md"])
        assert result["ok"] is False
        assert "Markdown" in result["error"]

    def test_import_graph_success(self, workspace, bd_stub):
        (workspace / ".beads" / "bf-bd-path").write_text(bd_stub)
        (workspace / "graph.jsonl").write_text('{"nodes": [], "edges": []}')
        result = bf(workspace, ["import-graph", "graph.jsonl"], env={
            "BD_STUB_CREATE": json.dumps({"ids": {"epic": "BF-E01", "task1": "BF-001"}}),
        })
        assert result["ok"] is True
        assert result["created"] == 2


# ── Internal helpers (unit tests via importlib) ───────────────


class TestFileExtraction:
    def test_extract_files_basic(self):
        bf_mod = _load_bf()
        assert bf_mod._extract_files_from_description("Files (new): src/a.py, src/b.py") == ["src/a.py", "src/b.py"]

    def test_extract_files_modifies(self):
        bf_mod = _load_bf()
        assert bf_mod._extract_files_from_description("Files (modifies): src/config.rs") == ["src/config.rs"]

    def test_extract_files_with_sections(self):
        bf_mod = _load_bf()
        result = bf_mod._extract_files_with_sections("Files (modifies): src/config.rs [StorageConfig], src/main.rs")
        assert ("src/config.rs", "StorageConfig") in result
        assert ("src/main.rs", "") in result

    def test_extract_files_detailed(self):
        bf_mod = _load_bf()
        result = bf_mod._extract_files_detailed("Files (new): src/a.py\nFiles (modifies): src/b.py")
        assert result["new"] == ["src/a.py"]
        assert result["modifies"] == ["src/b.py"]

    def test_infer_files_backtick(self):
        bf_mod = _load_bf()
        assert "src/handlers/auth.py" in bf_mod._infer_files_from_description("Update `src/handlers/auth.py`")

    def test_infer_files_bare_path(self):
        bf_mod = _load_bf()
        assert "config/settings.yaml" in bf_mod._infer_files_from_description("Modify config in config/settings.yaml")

    def test_infer_files_no_paths(self):
        bf_mod = _load_bf()
        assert bf_mod._infer_files_from_description("Do some general cleanup") == []

    def test_extract_files_synonym_headers(self):
        bf_mod = _load_bf()
        assert bf_mod._extract_files_from_description("Modified files: src/a.py, src/b.py") == ["src/a.py", "src/b.py"]
        assert bf_mod._extract_files_from_description("Target files: src/main.go") == ["src/main.go"]

    def test_parse_file_entry(self):
        bf_mod = _load_bf()
        assert bf_mod._parse_file_entry("`src/config.rs [StorageConfig]`") == ("src/config.rs", "StorageConfig")
        assert bf_mod._parse_file_entry("src/main.py") == ("src/main.py", "")


class TestParseBdJson:
    def test_parse_variants(self):
        bf_mod = _load_bf()
        assert bf_mod._parse_bd_json('[{"id": "BF-001"}]') == [{"id": "BF-001"}]
        assert bf_mod._parse_bd_json('{"issues": [{"id": "BF-001"}]}') == [{"id": "BF-001"}]
        assert bf_mod._parse_bd_json('warning: something\n[{"id": "BF-001"}]') == [{"id": "BF-001"}]
        assert bf_mod._parse_bd_json("") == []
        assert bf_mod._parse_bd_json("not json at all") == []


class TestBeadsDir:
    def test_finds_beads_in_cwd_and_ancestors(self, workspace):
        bf_mod = _load_bf()
        subdir = workspace / "src" / "deep"
        subdir.mkdir(parents=True)
        orig = os.getcwd()
        try:
            os.chdir(workspace)
            assert bf_mod._beads_dir() == workspace / ".beads"
            os.chdir(subdir)
            assert bf_mod._beads_dir() == workspace / ".beads"
        finally:
            os.chdir(orig)


class TestCLI:
    def test_no_args_shows_help(self, workspace):
        assert bf_raw(workspace, []).returncode == 1

    def test_unknown_command(self, workspace):
        assert bf_raw(workspace, ["bogus"]).returncode != 0
