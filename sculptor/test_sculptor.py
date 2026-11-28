from __future__ import annotations
"""Comprehensive tests for sculptor.py — sculptor validation tool.

Tests pure functions via direct import and CLI commands via subprocess.
No external dependencies (bd) required — all tests use filesystem fixtures.

Run: uv run --with pytest pytest sculptor/test_sculptor.py -v
"""

import importlib.util
import json
import subprocess
import textwrap
from pathlib import Path

import pytest

SCULPTOR_PY = Path(__file__).parent / "sculptor.py"

# Load sculptor.py as a module directly (it's a standalone script, not a package)
import sys
_spec = importlib.util.spec_from_file_location("sculptor_mod", SCULPTOR_PY)
sculptor_mod = importlib.util.module_from_spec(_spec)
sys.modules["sculptor_mod"] = sculptor_mod
_spec.loader.exec_module(sculptor_mod)


# ── Helpers ──────────────────────────────────────────────────────


def sculptor(args: list[str], cwd: Path | None = None) -> dict:
    """Run sculptor.py and return parsed output."""
    r = subprocess.run(
        ["python3", str(SCULPTOR_PY)] + args,
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    return {
        "stdout": r.stdout.strip(),
        "stderr": r.stderr.strip(),
        "returncode": r.returncode,
    }


@pytest.fixture
def idea_dir(tmp_path):
    """Create a minimal idea directory with standard files."""
    d = tmp_path / "test-idea"
    d.mkdir()
    return d


def write_file(path: Path, content: str):
    path.write_text(textwrap.dedent(content).lstrip())


# ── parse_annotations Tests ──────────────────────────────────────


class TestParseAnnotations:
    def test_extracts_annotations(self):
        from sculptor_mod import parse_annotations

        p = Path("/tmp/test_ann.md")
        p.write_text("# Title\n>> fix this\n## Section\n>> ? why\n")
        result = parse_annotations(p)
        p.unlink()

        assert len(result) == 2
        assert result[0]["line"] == 2
        assert result[0]["text"] == "fix this"
        assert result[1]["prefix"] == "?"

    def test_ignores_annotations_in_code_blocks(self):
        from sculptor_mod import parse_annotations

        p = Path("/tmp/test_ann_code.md")
        p.write_text("```python\n>> not an annotation\n```\n>> real annotation\n")
        result = parse_annotations(p)
        p.unlink()

        assert len(result) == 1
        assert result[0]["text"] == "real annotation"

    def test_all_prefix_types(self):
        from sculptor_mod import parse_annotations

        p = Path("/tmp/test_ann_prefix.md")
        p.write_text(
            ">> plain\n>> ? question\n>> + addition\n>> - remove\n>> * strong\n"
        )
        result = parse_annotations(p)
        p.unlink()

        assert len(result) == 5
        assert result[0]["prefix"] == ""
        assert result[1]["prefix"] == "?"
        assert result[2]["prefix"] == "+"
        assert result[3]["prefix"] == "-"
        assert result[4]["prefix"] == "*"

    def test_empty_file(self):
        from sculptor_mod import parse_annotations

        p = Path("/tmp/test_ann_empty.md")
        p.write_text("")
        result = parse_annotations(p)
        p.unlink()

        assert result == []

    def test_span_fence_all_delimiters(self):
        from sculptor_mod import parse_annotations

        p = Path("/tmp/test_span.md")
        p.write_text(
            ">>{\nbody a\n>>} curly\n"
            ">> [\nbody b\n>> ] bracket\n"
            ">>(\nbody c\n>>) paren\n"
            ">> //\nbody d\n>> // slash\n"
        )
        r = parse_annotations(p)
        p.unlink()

        spans = [a for a in r if a["kind"] == "span"]
        assert len(spans) == 4
        assert [s["text"] for s in spans] == ["curly", "bracket", "paren", "slash"]
        assert spans[0]["anchor"] == "body a"
        assert spans[0]["line"] == 1 and spans[0]["end_line"] == 3

    def test_unterminated_span_surfaces(self):
        from sculptor_mod import parse_annotations

        p = Path("/tmp/test_unterminated.md")
        p.write_text(">>{\nbody with no close\n")
        r = parse_annotations(p)
        p.unlink()

        assert len(r) == 1
        assert "unterminated" in r[0]["text"]

    def test_inline_quote_target(self):
        from sculptor_mod import parse_annotations

        p = Path("/tmp/test_inline_quote.md")
        p.write_text("a line that goes on and on here\n"
                     '>> "goes on and on" should be forever\n')
        r = parse_annotations(p)
        p.unlink()

        assert r[0]["target"] == "goes on and on"
        assert r[0]["text"] == "should be forever"

    def test_caret_inline_slice(self):
        from sculptor_mod import parse_annotations

        p = Path("/tmp/test_caret.md")
        # carets aligned to absolute columns of "polling" (index 9..15)
        p.write_text("The word polling is wrong\n" + ">>" + " " * 7 + "^" * 7 + " fix this\n")
        r = parse_annotations(p)
        p.unlink()

        assert r[0]["target"] == "polling"
        assert r[0]["text"] == "fix this"

    def test_anchor_and_heading_capture(self):
        from sculptor_mod import parse_annotations

        p = Path("/tmp/test_anchor.md")
        p.write_text("## Data Model\nStores token in SQLite.\n>> ? why SQLite\n")
        r = parse_annotations(p)
        p.unlink()

        assert r[0]["heading"] == "Data Model"
        assert r[0]["anchor"] == "Stores token in SQLite."
        assert r[0]["prefix"] == "?"


# ── cmd_annotations Tests (CLI) ──────────────────────────────────


class TestAnnotationsCLI:
    def test_shows_annotations(self, tmp_path):
        f = tmp_path / "doc.md"
        f.write_text("# Doc\n>> fix typo\n>> ? why this\n")
        r = sculptor(["annotations", str(f)])
        assert r["returncode"] == 0
        assert "2 annotation(s)" in r["stdout"]
        assert "fix typo" in r["stdout"]

    def test_no_annotations(self, tmp_path):
        f = tmp_path / "clean.md"
        f.write_text("# Clean doc\nNo annotations here.\n")
        r = sculptor(["annotations", str(f)])
        assert r["returncode"] == 0
        assert "No annotations" in r["stdout"]

    def test_missing_file(self):
        r = sculptor(["annotations", "/nonexistent/file.md"])
        assert r["returncode"] == 1


# ── cmd_verify_clean Tests ───────────────────────────────────────


class TestVerifyClean:
    def test_pass_no_annotations(self, tmp_path):
        f = tmp_path / "clean.md"
        f.write_text("# Title\nClean content.\n")
        r = sculptor(["verify-clean", str(f)])
        assert r["returncode"] == 0
        assert "PASS" in r["stdout"]

    def test_fail_with_annotations(self, tmp_path):
        f = tmp_path / "dirty.md"
        f.write_text("# Title\n>> leftover\n")
        r = sculptor(["verify-clean", str(f)])
        assert r["returncode"] == 1
        assert "FAIL" in r["stdout"]
        assert "1 unaddressed" in r["stdout"]


# ── git-aware annotations + report ────────────────────────────────


def _git_repo(tmp_path):
    import subprocess as sp
    d = tmp_path / "repo"
    d.mkdir()
    for a in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        sp.run(["git", "-C", str(d), *a], check=True, capture_output=True)
    return d


def _git(d, *a):
    import subprocess as sp
    sp.run(["git", "-C", str(d), *a], check=True, capture_output=True)


class TestAnnotationsGitMode:
    def test_tracked_file_uses_word_diff(self, tmp_path):
        d = _git_repo(tmp_path)
        f = d / "idea.md"
        f.write_text("# I\n\nUses polling.\n")
        _git(d, "add", "idea.md")
        _git(d, "commit", "-qm", "base")
        f.write_text("# I\n\nUses websockets.\n")  # uncommitted edit = the annotation
        r = sculptor(["annotations", str(f)])
        assert r["returncode"] == 0
        assert "word-diff" in r["stdout"]
        assert "websockets" in r["stdout"]

    def test_untracked_file_falls_back_to_infile_with_context(self, tmp_path):
        d = _git_repo(tmp_path)
        f = d / "idea.md"
        f.write_text("Uses polling to sync.\n>> switch to websockets\n")  # never added
        r = sculptor(["annotations", str(f)])
        assert r["returncode"] == 0
        assert "annotation(s)" in r["stdout"]           # in-file mode header
        assert "switch to websockets" in r["stdout"]
        assert "Uses polling to sync." in r["stdout"]   # context window present

    def test_no_git_flag_forces_infile(self, tmp_path):
        d = _git_repo(tmp_path)
        f = d / "idea.md"
        f.write_text("Body line here.\n>> a note\n")
        _git(d, "add", "idea.md")
        _git(d, "commit", "-qm", "base")
        r = sculptor(["annotations", str(f), "--no-git"])
        assert r["returncode"] == 0
        assert "annotation(s)" in r["stdout"]
        assert "a note" in r["stdout"]


class TestReportCLI:
    def test_report_scaffold(self, tmp_path):
        f = tmp_path / "idea.md"
        f.write_text("## Model\nStores in SQLite.\n>> ? why SQLite\n>> * must scale\n")
        r = sculptor(["report", str(f), "--round", "2"])
        assert r["returncode"] == 0
        assert "Round 2 resolutions" in r["stdout"]
        assert "why SQLite" in r["stdout"]
        assert "[ ]" in r["stdout"]


# ── cmd_phase Tests ──────────────────────────────────────────────


class TestPhase:
    def test_empty_dir_is_phase_1(self, idea_dir):
        r = sculptor(["phase", str(idea_dir)])
        assert r["returncode"] == 0
        assert "Phase 1" in r["stdout"]
        assert "INTAKE" in r["stdout"]

    def test_research_is_phase_2(self, idea_dir):
        (idea_dir / "research.md").write_text("# Research\n")
        r = sculptor(["phase", str(idea_dir)])
        assert "Phase 2" in r["stdout"]

    def test_spec_and_plan_is_phase_5(self, idea_dir):
        (idea_dir / "research.md").write_text("# Research\n")
        (idea_dir / "idea.md").write_text("# Idea\n")
        (idea_dir / "spec.md").write_text("# Spec\n")
        (idea_dir / "plan.md").write_text("# Plan\n")
        r = sculptor(["phase", str(idea_dir)])
        assert "Phase 5" in r["stdout"]

    def test_pending_annotations_shown(self, idea_dir):
        (idea_dir / "research.md").write_text("# Research\n>> unresolved\n")
        r = sculptor(["phase", str(idea_dir)])
        assert "Pending annotations" in r["stdout"]
        assert "research.md" in r["stdout"]


# ── extract_code_blocks Tests ────────────────────────────────────


class TestExtractCodeBlocks:
    def test_extracts_typed_blocks(self):
        from sculptor_mod import extract_code_blocks

        text = "Prose\n```typescript\nconst x = 1;\n```\nMore\n```python\ny = 2\n```\n"
        ts = extract_code_blocks(text, "typescript")
        assert len(ts) == 1
        assert "const x = 1;" in ts[0]

        all_blocks = extract_code_blocks(text)
        assert len(all_blocks) == 2

    def test_empty_text(self):
        from sculptor_mod import extract_code_blocks

        assert extract_code_blocks("", "python") == []


# ── extract_type_names Tests ─────────────────────────────────────


class TestExtractTypeNames:
    def test_extracts_types(self):
        from sculptor_mod import extract_type_names

        code = "interface Foo { x: number }\ntype Bar = string\nenum Baz { A, B }\nclass Qux {}"
        names = extract_type_names(code)
        assert names == {"Foo", "Bar", "Baz", "Qux"}

    def test_no_types(self):
        from sculptor_mod import extract_type_names

        assert extract_type_names("const x = 1;\nlet y = 2;") == set()


# ── parse_spec_coverage_table Tests ──────────────────────────────


class TestParseSpecCoverageTable:
    def test_parses_table(self):
        from sculptor_mod import parse_spec_coverage_table

        text = textwrap.dedent("""\
            ## Spec Coverage

            | Spec Section | Task |
            |---|---|
            | Architecture | S1: Init scaffold |
            | Data Model | 1.1: Build client |
            | API Surface | 2.1: Auth module |

            ## Dependencies
        """)
        rows = parse_spec_coverage_table(text)
        assert len(rows) == 3
        assert rows[0] == {"spec_section": "Architecture", "task_ref": "S1: Init scaffold"}
        assert rows[2] == {"spec_section": "API Surface", "task_ref": "2.1: Auth module"}

    def test_no_table(self):
        from sculptor_mod import parse_spec_coverage_table

        text = "## Dependencies\nStuff\n## Risks\n"
        assert parse_spec_coverage_table(text) == []

    def test_empty_text(self):
        from sculptor_mod import parse_spec_coverage_table

        assert parse_spec_coverage_table("") == []

    def test_ignores_header_row(self):
        from sculptor_mod import parse_spec_coverage_table

        text = textwrap.dedent("""\
            ## Spec Coverage

            | Spec Section | Task |
            |:---|:---|
            | Architecture | S1: Init |
        """)
        rows = parse_spec_coverage_table(text)
        assert len(rows) == 1
        assert rows[0]["spec_section"] == "Architecture"


# ── cmd_lint_spec Tests ──────────────────────────────────────────


class TestLintSpec:
    def test_clean_spec_passes(self, tmp_path):
        f = tmp_path / "spec.md"
        f.write_text("# Spec\n## Architecture\nClean spec.\n")
        r = sculptor(["lint-spec", str(f)])
        assert r["returncode"] == 0
        assert "PASS" in r["stdout"]

    def test_detects_todo(self, tmp_path):
        f = tmp_path / "spec.md"
        f.write_text("# Spec\n## Architecture\nTODO: finish this\n")
        r = sculptor(["lint-spec", str(f)])
        assert r["returncode"] == 1
        assert "TODO" in r["stdout"]

    def test_detects_dead_type(self, tmp_path):
        f = tmp_path / "spec.md"
        f.write_text(
            "# Spec\n```typescript\ninterface DeadType { x: number }\n```\n"
        )
        r = sculptor(["lint-spec", str(f)])
        assert r["returncode"] == 1
        assert "Dead type" in r["stdout"]
        assert "DeadType" in r["stdout"]

    def test_live_type_not_flagged(self, tmp_path):
        f = tmp_path / "spec.md"
        f.write_text(
            "# Spec\n```typescript\ninterface Foo { x: number }\n```\n"
            "Uses Foo for config.\n"
        )
        r = sculptor(["lint-spec", str(f)])
        assert r["returncode"] == 0

    def test_detects_untagged_code_block(self, tmp_path):
        f = tmp_path / "spec.md"
        f.write_text(
            "# Spec\n```\nconst x = 1;\nfunction foo() {\n  return x;\n}\n```\n"
        )
        r = sculptor(["lint-spec", str(f)])
        assert r["returncode"] == 1
        assert "without language tag" in r["stdout"]

    def test_detects_remaining_annotations(self, tmp_path):
        f = tmp_path / "spec.md"
        f.write_text("# Spec\n>> leftover\n")
        r = sculptor(["lint-spec", str(f)])
        assert r["returncode"] == 1
        assert "annotation" in r["stdout"]


# ── cmd_lint_plan Tests ──────────────────────────────────────────


class TestLintPlan:
    GOOD_PLAN = textwrap.dedent("""\
        # Implementation Plan: Test

        ## Setup
        - [ ] S1: Init
          - AC: scaffold created

        ## Phase 1: Core
        - [ ] 1.1: Build it
          - AC: it builds

        ## Cross-worker Invariants
        - All writes atomic

        ## Dependencies
        S1 blocks 1.1

        ## Risks
        None known
    """)

    def test_clean_plan_passes(self, tmp_path):
        f = tmp_path / "plan.md"
        f.write_text(self.GOOD_PLAN)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 0
        assert "PASS" in r["stdout"]

    def test_missing_ac(self, tmp_path):
        f = tmp_path / "plan.md"
        plan = self.GOOD_PLAN.replace("  - AC: it builds\n", "")
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 1
        assert "missing AC" in r["stdout"]

    def test_missing_setup(self, tmp_path):
        f = tmp_path / "plan.md"
        plan = self.GOOD_PLAN.replace("## Setup\n- [ ] S1: Init\n  - AC: scaffold created\n\n", "")
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 1
        assert "Setup" in r["stdout"]

    def test_missing_invariants(self, tmp_path):
        f = tmp_path / "plan.md"
        plan = self.GOOD_PLAN.replace(
            "## Cross-worker Invariants\n- All writes atomic\n\n", ""
        )
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 1
        assert "Invariants" in r["stdout"]

    def test_missing_risks(self, tmp_path):
        f = tmp_path / "plan.md"
        plan = self.GOOD_PLAN.replace("## Risks\nNone known\n", "")
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 1
        assert "Risks" in r["stdout"]

    # Parallelism nudge (treeflow FEEDBACK-2026-09-02 Issue 2)

    _MULTI_TASK_PHASE = (
        "## Phase 1: Core\n"
        "- [ ] 1.1: Build a\n  - AC: a\n"
        "- [ ] 1.2: Build b\n  - AC: b\n"
        "- [ ] 1.3: Build c\n  - AC: c\n"
    )

    def test_parallel_nudge_is_advisory_when_serial_tasks(self, tmp_path):
        f = tmp_path / "plan.md"
        plan = self.GOOD_PLAN.replace(
            "## Phase 1: Core\n- [ ] 1.1: Build it\n  - AC: it builds\n",
            self._MULTI_TASK_PHASE,
        )
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 0
        assert "no [parallel] markers" in r["stdout"]
    def test_no_parallel_nudge_when_marked(self, tmp_path):
        f = tmp_path / "plan.md"
        plan = self.GOOD_PLAN.replace(
            "## Phase 1: Core\n- [ ] 1.1: Build it\n  - AC: it builds\n",
            self._MULTI_TASK_PHASE.replace("## Phase 1: Core\n", "## Phase 1: Core [parallel]\n"),
        )
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        assert "no [parallel] markers" not in r["stdout"]

    def test_no_parallel_nudge_for_single_task_phase(self, tmp_path):
        # The default GOOD_PLAN has a one-task phase — must not trigger the nudge.
        f = tmp_path / "plan.md"
        f.write_text(self.GOOD_PLAN)
        r = sculptor(["lint-plan", str(f)])
        assert "no [parallel] markers" not in r["stdout"]

    def test_spec_coverage_table_validated(self, tmp_path):
        spec = tmp_path / "spec.md"
        spec.write_text("# Spec\n## Architecture\nArch\n## Data Model\nModel\n## API\nAPI\n")

        plan = tmp_path / "plan.md"
        plan_text = self.GOOD_PLAN + textwrap.dedent("""\

            ## Spec Coverage

            | Spec Section | Task |
            |---|---|
            | Architecture | S1: Init |
        """)
        plan.write_text(plan_text)

        r = sculptor(["lint-plan", str(plan), "--spec", str(spec)])
        assert r["returncode"] == 1
        assert "Data Model" in r["stdout"]
        assert "API" in r["stdout"]

    def test_spec_coverage_nested_headings(self, tmp_path):
        spec = tmp_path / "spec.md"
        spec.write_text(
            "# Spec\n## Architecture\nArch\n### Package Layout\nPkgs\n"
            "## Data Model\nModel\n### SQLite Schema\nSchema\n"
        )

        plan = tmp_path / "plan.md"
        plan_text = self.GOOD_PLAN + textwrap.dedent("""\

            ## Spec Coverage

            | Spec Section | Task |
            |---|---|
            | Architecture | S1: Init |
            | Package Layout | S1: Init |
            | Data Model | 1.1: Build it |
        """)
        plan.write_text(plan_text)

        r = sculptor(["lint-plan", str(plan), "--spec", str(spec)])
        assert r["returncode"] == 1
        assert "SQLite Schema" in r["stdout"]
        assert "Architecture" not in r["stdout"] or "not covered" not in r["stdout"].split("Architecture")[0]

    def test_spec_coverage_dangling_ref(self, tmp_path):
        # Task refs are checked as simple IDs (no spaces) split by comma.
        # "S99" is an ID-style ref that doesn't match any plan task.
        spec = tmp_path / "spec.md"
        spec.write_text("# Spec\n## Architecture\nArch\n")

        plan = tmp_path / "plan.md"
        plan_text = self.GOOD_PLAN + textwrap.dedent("""\

            ## Spec Coverage

            | Spec Section | Task |
            |---|---|
            | Architecture | S99 |
        """)
        plan.write_text(plan_text)

        r = sculptor(["lint-plan", str(plan), "--spec", str(spec)])
        assert r["returncode"] == 1
        assert "S99" in r["stdout"]

    def test_no_spec_reference_warning(self, tmp_path):
        spec = tmp_path / "spec.md"
        spec.write_text("# Spec\n## Architecture\nArch\n")

        plan = tmp_path / "plan.md"
        plan.write_text(self.GOOD_PLAN)

        r = sculptor(["lint-plan", str(plan), "--spec", str(spec)])
        assert r["returncode"] == 1
        assert "Spec Coverage" in r["stdout"] or "spec.md" in r["stdout"]


# ── cmd_lint_cross Tests ─────────────────────────────────────────


class TestLintCross:
    def test_clean_dir_passes(self, idea_dir):
        write_file(idea_dir / "spec.md", """\
            # Spec
            ## Architecture
            ```typescript
            interface Config { x: number }
            ```
        """)
        write_file(idea_dir / "plan.md", """\
            # Plan
            ## Setup
            - [ ] S1: Build Config handler
              - AC: Config interface works
        """)
        r = sculptor(["lint-cross", str(idea_dir)])
        assert r["returncode"] == 0
        assert "PASS" in r["stdout"]

    def test_broken_appendix_link(self, idea_dir):
        write_file(idea_dir / "spec.md", """\
            # Spec
            See [appendix-api.md](appendix-api.md) for details.
            See [appendix-missing.md](appendix-missing.md) for more.
        """)
        (idea_dir / "appendix-api.md").write_text("# API\n")
        r = sculptor(["lint-cross", str(idea_dir)])
        assert r["returncode"] == 1
        assert "appendix-missing.md" in r["stdout"]
        assert "appendix-api.md" not in r["stdout"]

    def test_spec_type_not_in_plan(self, idea_dir):
        write_file(idea_dir / "spec.md", """\
            # Spec
            ```typescript
            interface UserConfig { name: string }
            class AuthClient { login(): void }
            ```
        """)
        write_file(idea_dir / "plan.md", """\
            # Plan
            - [ ] Build AuthClient
              - AC: client works
        """)
        r = sculptor(["lint-cross", str(idea_dir)])
        assert r["returncode"] == 1
        assert "UserConfig" in r["stdout"]
        assert "AuthClient" not in r["stdout"]

    def test_bad_spec_section_ref(self, idea_dir):
        write_file(idea_dir / "spec.md", """\
            # Spec
            ## Architecture
            Arch details
        """)
        write_file(idea_dir / "plan.md", """\
            # Plan
            - [ ] Build it
              - AC: done
              - Spec: spec.md §Nonexistent Section
        """)
        r = sculptor(["lint-cross", str(idea_dir)])
        assert r["returncode"] == 1
        assert "Nonexistent Section" in r["stdout"]

    def test_valid_spec_section_ref(self, idea_dir):
        write_file(idea_dir / "spec.md", """\
            # Spec
            ## Architecture
            Arch details
        """)
        write_file(idea_dir / "plan.md", """\
            # Plan
            - [ ] Build it
              - AC: done
              - Spec: spec.md §Architecture
        """)
        r = sculptor(["lint-cross", str(idea_dir)])
        assert r["returncode"] == 0

    def test_nested_spec_section_ref(self, idea_dir):
        write_file(idea_dir / "spec.md", """\
            # Spec
            ## Architecture
            Arch details
            ### Package Layout
            Packages
        """)
        write_file(idea_dir / "plan.md", """\
            # Plan
            - [ ] Build it
              - AC: done
              - Spec: spec.md §Package Layout
        """)
        r = sculptor(["lint-cross", str(idea_dir)])
        assert r["returncode"] == 0

    def test_bad_nested_spec_section_ref(self, idea_dir):
        write_file(idea_dir / "spec.md", """\
            # Spec
            ## Architecture
            Arch details
            ### Package Layout
            Packages
        """)
        write_file(idea_dir / "plan.md", """\
            # Plan
            - [ ] Build it
              - AC: done
              - Spec: spec.md §Nonexistent Sub Section
        """)
        r = sculptor(["lint-cross", str(idea_dir)])
        assert r["returncode"] == 1
        assert "Nonexistent Sub Section" in r["stdout"]

    def test_missing_dir(self):
        r = sculptor(["lint-cross", "/nonexistent/dir"])
        assert r["returncode"] == 1


# ── parse_plan Tests ─────────────────────────────────────────────


class TestParsePlan:
    def test_basic_structure(self):
        from sculptor_mod import parse_plan

        text = textwrap.dedent("""\
            # Implementation Plan: My Project

            ## Setup
            - [ ] S1: Initialize
              - AC: ready

            ## Phase 1: Core [parallel]
            - [ ] 1.1: Task A
              - AC: A done
            - [ ] 1.2: Task B
              - AC: B done

            ## Phase 2: Integration
            - [ ] 2.1: Wire up
              - [ ] 2.1a: Sub wire
              - AC: wired

            ## Cross-worker Invariants
            - All writes atomic

            ## Dependencies
            Setup blocks Phase 1

            ## Risks
            None
        """)
        plan = parse_plan(text)
        assert plan["title"] == "My Project"
        assert len(plan["phases"]) == 3
        assert plan["phases"][0]["is_setup"]
        assert plan["phases"][1]["is_parallel"]
        assert not plan["phases"][2]["is_parallel"]
        assert len(plan["phases"][1]["tasks"]) == 2
        assert len(plan["phases"][2]["tasks"][0]["subtasks"]) == 1
        assert "All writes atomic" in plan["invariants"]

    def test_parallel_flag_parsed(self):
        from sculptor_mod import parse_plan

        text = "# Plan: X\n## Phase 1: Build [parallel]\n- [ ] T1\n  - AC: done\n"
        plan = parse_plan(text)
        assert plan["phases"][0]["is_parallel"]
        assert plan["phases"][0]["name"] == "Phase 1: Build"

    def test_tdd_flag_parsed(self):
        from sculptor_mod import parse_plan

        text = "# Plan: X\n## Setup\n- [ ] T1 [TDD]\n  - AC: done\n"
        plan = parse_plan(text)
        assert plan["phases"][0]["tasks"][0]["is_tdd"]

    def test_empty_plan(self):
        from sculptor_mod import parse_plan

        plan = parse_plan("")
        assert plan["phases"] == []
        assert plan["title"] == ""

    def test_task_body_preserved(self):
        from sculptor_mod import parse_plan

        text = textwrap.dedent("""\
            # Implementation Plan: Test

            ## Phase 1: Core [parallel]
            - [ ] Task 1.1: Schema types — db/schema.go
              Implement bucket name constants: BucketAdvisory, BucketDetail
              Implement Qualifier(rec) function with precedence
              Spec: spec.md §Data Model
              - AC: Qualifier produces correct keys

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        plan = parse_plan(text)
        task = plan['phases'][0]['tasks'][0]
        assert len(task['body_lines']) > 0
        body = '\n'.join(task['body_lines'])
        assert 'BucketAdvisory' in body
        assert 'Qualifier' in body
        assert 'spec.md' in body

    def test_tdd_recommended_in_body(self):
        from sculptor_mod import parse_plan

        text = textwrap.dedent("""\
            # Implementation Plan: Test

            ## Phase 1: Core
            - [ ] Task 1.1: Schema types
              TDD recommended for this task.
              - AC: Types defined

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        plan = parse_plan(text)
        task = plan['phases'][0]['tasks'][0]
        assert task['is_tdd'] is True


# ── make_task_slug Tests ─────────────────────────────────────────


class TestMakeTaskSlug:
    def test_strips_formatting(self):
        from sculptor_mod import make_task_slug

        assert make_task_slug("**`src/foo.py`** — Build handler") == "Build handler"

    def test_plain_desc(self):
        from sculptor_mod import make_task_slug

        assert make_task_slug("Build the auth client") == "Build the auth client"

    def test_path_prefix_stripped(self):
        from sculptor_mod import make_task_slug

        assert make_task_slug("src/utils/diff.py — Implement diff engine") == "Implement diff engine"


# ── generate_graph_plan Tests ──────────────────────────────────


class TestGenerateGraphPlan:
    def _make_plan(self, text: str) -> dict:
        from sculptor_mod import parse_plan
        return parse_plan(textwrap.dedent(text))

    def test_structure(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Auth System

            ## Setup
            - [ ] S1: Init project
              - AC: scaffold ready

            ## Phase 1: Core
            - [ ] 1.1: Add login
              - AC: login works

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "Build auth system")
        nodes = graph["nodes"]
        edges = graph["edges"]

        epic = next(n for n in nodes if n["key"] == "epic")
        assert epic["type"] == "epic"
        assert epic["priority"] == 0
        assert "Auth System" in epic["title"]
        assert epic["description"] == "Build auth system"

        task_nodes = [n for n in nodes if n["type"] == "task"]
        assert len(task_nodes) == 2
        for tn in task_nodes:
            assert tn["parent_key"] == "epic"

        setup_node = next(n for n in nodes if n["key"] == "setup.1")
        assert setup_node["priority"] == 1
        assert "setup" in setup_node.get("labels", [])

        core_node = next(n for n in nodes if n["key"] == "1.1")
        assert core_node["priority"] == 2

    def test_setup_deps(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Setup
            - [ ] S1: Init
              - AC: done
            - [ ] S2: Deps
              - AC: done

            ## Phase 1: Core
            - [ ] 1.1: Build
              - AC: built

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        edges = graph["edges"]

        def has_edge(f, t):
            return any(e["from_key"] == t and e["to_key"] == f for e in edges)

        assert has_edge("setup.1", "1.1")
        assert has_edge("setup.2", "1.1")

    def test_sequential_chain(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: First
              - AC: done
            - [ ] 1.2: Second
              - AC: done
            - [ ] 1.3: Third
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        edges = graph["edges"]

        def has_edge(f, t):
            return any(e["from_key"] == t and e["to_key"] == f for e in edges)

        assert has_edge("1.1", "1.2")
        assert has_edge("1.2", "1.3")

    def test_parallel_no_chain(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core [parallel]
            - [ ] 1.1: A
              - AC: done
            - [ ] 1.2: B
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        edges = graph["edges"]

        def has_edge(f, t):
            return any(e["from_key"] == t and e["to_key"] == f for e in edges)

        assert not has_edge("1.1", "1.2")
        assert not has_edge("1.2", "1.1")

    def test_cross_phase(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: A
              - AC: done
            - [ ] 1.2: B
              - AC: done

            ## Phase 2: Integrate
            - [ ] 2.1: Wire
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        edges = graph["edges"]

        def has_edge(f, t):
            return any(e["from_key"] == t and e["to_key"] == f for e in edges)

        # Last task of sequential phase 1 blocks first task of phase 2
        assert has_edge("1.2", "2.1")
        # First task of phase 1 does NOT directly block phase 2
        assert not has_edge("1.1", "2.1")

    def test_explicit_deps(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core [parallel]
            - [ ] 1.1: A
              - AC: done
            - [ ] 1.2: B
              - AC: done

            ## Phase 2: Build
            - [ ] 2.1: C
              - AC: done

            ## Phase 3: Test
            - [ ] 3.1: D
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            - Phase 3 depends on Phase 1 and Phase 2

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        edges = graph["edges"]

        def has_edge(f, t):
            return any(e["from_key"] == t and e["to_key"] == f for e in edges)

        # Phase 3 depends on both phase 1 (all parallel tasks) and phase 2
        assert has_edge("1.1", "3.1")
        assert has_edge("1.2", "3.1")
        assert has_edge("2.1", "3.1")

    def test_acceptance_criteria_in_node(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: Build widget
              - AC: widget renders
              - AC: widget responds to clicks

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        node = next(n for n in graph["nodes"] if n["key"] == "1.1")
        assert "widget renders" in node["acceptance_criteria"]
        assert "widget responds to clicks" in node["acceptance_criteria"]

    def test_graph_is_valid_json(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: JSON Test

            ## Setup
            - [ ] S1: Init
              - AC: done

            ## Phase 1: Core
            - [ ] 1.1: Build
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "desc")
        serialized = json.dumps(graph)
        parsed = json.loads(serialized)
        assert parsed["nodes"] == graph["nodes"]
        assert parsed["edges"] == graph["edges"]


# ── Files annotation from subtasks Tests ────────────────────────


class TestFilesAnnotation:
    def _make_plan(self, text: str) -> dict:
        from sculptor_mod import parse_plan
        return parse_plan(textwrap.dedent(text))

    def test_subtask_file_paths_added(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Config

            ## Phase 1: Core [parallel]
            - [ ] Task 1: Config loading (`internal/config/`)
              - [ ] `config.go`: Load YAML config
              - [ ] `defaults.go`: Default sync profiles
              - [ ] `profiles.go`: SyncProfile type
              - AC: config loads correctly

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "Build config")
        task_node = next(n for n in graph["nodes"] if n["key"] == "1.1")
        assert "Files (new):" in task_node["description"]
        assert "internal/config/config.go" in task_node["description"]
        assert "internal/config/defaults.go" in task_node["description"]
        assert "internal/config/profiles.go" in task_node["description"]

    def test_subtask_paths_with_slashes_kept_as_is(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: API

            ## Phase 1: Core
            - [ ] Task 1: API client
              - [ ] `internal/api/client.go`: HTTP client
              - [ ] `internal/api/auth.go`: Auth logic
              - AC: client works

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        task_node = next(n for n in graph["nodes"] if n["key"] == "1.1")
        assert "internal/api/client.go" in task_node["description"]
        assert "internal/api/auth.go" in task_node["description"]

    def test_no_subtasks_no_files_line(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Simple

            ## Phase 1: Core
            - [ ] Task 1: Init project
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        task_node = next(n for n in graph["nodes"] if n["key"] == "1.1")
        assert "Files (new):" not in task_node["description"]

    def test_no_backtick_paths_no_files_line(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Prose

            ## Phase 1: Core
            - [ ] Task 1: Build parser
              - [ ] Parse JSON input
              - [ ] Handle edge cases
              - AC: parser works

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        task_node = next(n for n in graph["nodes"] if n["key"] == "1.1")
        assert "Files (new):" not in task_node["description"]

    def test_deduplicates_file_paths(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Dedup

            ## Phase 1: Core
            - [ ] Task 1: Config (`internal/config/`)
              - [ ] `config.go`: Load config
              - [ ] `config.go`: Validate config
              - AC: config ready

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        task_node = next(n for n in graph["nodes"] if n["key"] == "1.1")
        count = task_node["description"].count("internal/config/config.go")
        assert count == 1


# ── read_idea_description Tests ──────────────────────────────────


class TestReadIdeaDescription:
    def test_extracts_problem_and_solution(self, tmp_path):
        from sculptor_mod import read_idea_description

        (tmp_path / "idea.md").write_text(textwrap.dedent("""\
            # My Idea

            ## Problem
            Things are broken.

            ## Solution
            Fix them.

            ## Open Questions
            None
        """))
        desc = read_idea_description(tmp_path)
        assert "Things are broken" in desc
        assert "Fix them" in desc
        assert "Open Questions" not in desc

    def test_no_idea_file(self, tmp_path):
        from sculptor_mod import read_idea_description

        assert read_idea_description(tmp_path) == ""

    def test_fallback_to_spec(self, tmp_path):
        from sculptor_mod import read_idea_description

        (tmp_path / "spec.md").write_text(textwrap.dedent("""\
            # Voir Vulnerability Scanner

            A high-performance vulnerability scanner that ingests
            advisory data from multiple sources.

            ## Architecture
            The system uses a pipeline model.
        """))
        desc = read_idea_description(tmp_path)
        assert "high-performance vulnerability scanner" in desc
        assert "Architecture" not in desc


# ── export-beads Tests (no --run, filesystem only) ───────────────


class TestExportBeads:
    def test_generates_files(self, idea_dir):
        write_file(idea_dir / "plan.md", """\
            # Implementation Plan: Test Export

            ## Setup
            - [ ] S1: Init
              - AC: scaffold ready

            ## Phase 1: Build [parallel]
            - [ ] 1.1: A
              - AC: A done
            - [ ] 1.2: B
              - AC: B done

            ## Cross-worker Invariants
            - All writes atomic

            ## Dependencies
            Setup blocks Phase 1

            ## Risks
            None
        """)

        r = sculptor(["export-beads", str(idea_dir)])
        assert r["returncode"] == 0

        beads_dir = idea_dir / ".beads"
        assert (beads_dir / "beads-graph.jsonl").exists()
        assert (beads_dir / "invariants.md").exists()

        graph = json.loads((beads_dir / "beads-graph.jsonl").read_text())
        assert "nodes" in graph
        assert "edges" in graph
        assert any(n["key"] == "epic" for n in graph["nodes"])
        assert any(e["type"] == "blocks" for e in graph["edges"])

        inv_content = (beads_dir / "invariants.md").read_text()
        assert "atomic" in inv_content

    def test_copies_glossary_when_present(self, idea_dir):
        write_file(idea_dir / "plan.md", """\
            # Implementation Plan: Glossary Test

            ## Phase 1: Build
            - [ ] 1.1: A
              - AC: A done
        """)
        write_file(idea_dir / "glossary.md", """\
            # Glossary

            ## Language

            **Materialization**:
            The cascade that resolves deferred values.
        """)

        r = sculptor(["export-beads", str(idea_dir)])
        assert r["returncode"] == 0

        glossary_out = idea_dir / ".beads" / "glossary.md"
        assert glossary_out.exists()
        assert "Materialization" in glossary_out.read_text()
        assert ".beads/glossary.md" in r["stdout"]

    def test_no_glossary_when_absent(self, idea_dir):
        write_file(idea_dir / "plan.md", """\
            # Implementation Plan: No Glossary

            ## Phase 1: Build
            - [ ] 1.1: A
              - AC: A done
        """)

        r = sculptor(["export-beads", str(idea_dir)])
        assert r["returncode"] == 0
        assert not (idea_dir / ".beads" / "glossary.md").exists()

    def test_copies_decision_tree_when_present(self, idea_dir):
        write_file(idea_dir / "plan.md", """\
            # Implementation Plan: Decision Tree Test

            ## Phase 1: Build
            - [ ] 1.1: A
              - AC: A done
        """)
        write_file(idea_dir / "decision-tree.md", """\
            # Decision Tree

            ## Tree

            ### 1. Storage engine
            - **Chosen**: SQLite
            - **Why**: single-file, zero-ops
        """)

        r = sculptor(["export-beads", str(idea_dir)])
        assert r["returncode"] == 0

        tree_out = idea_dir / ".beads" / "decision-tree.md"
        assert tree_out.exists()
        assert "SQLite" in tree_out.read_text()
        assert ".beads/decision-tree.md" in r["stdout"]

    def test_copies_spec_when_present(self, idea_dir):
        write_file(idea_dir / "plan.md", """\
            # Implementation Plan: Spec Travel Test

            ## Phase 1: Build
            - [ ] 1.1: A
              - AC: A done
        """)
        write_file(idea_dir / "spec.md", """\
            # Technical Spec

            ## CLI Surface
            The `--date-a` flag selects the start date.
        """)

        r = sculptor(["export-beads", str(idea_dir)])
        assert r["returncode"] == 0

        spec_out = idea_dir / ".beads" / "spec.md"
        assert spec_out.exists()
        assert "--date-a" in spec_out.read_text()
        assert ".beads/spec.md" in r["stdout"]

    def test_no_plan_file(self, idea_dir):
        r = sculptor(["export-beads", str(idea_dir)])
        assert r["returncode"] == 1
        assert "not found" in r["stdout"]

    def test_parallel_deps_correct(self, idea_dir):
        write_file(idea_dir / "plan.md", """\
            # Implementation Plan: Parallel Test

            ## Setup
            - [ ] S1: Init
              - AC: done

            ## Phase 1: Core [parallel]
            - [ ] 1.1: A
              - AC: done
            - [ ] 1.2: B
              - AC: done
            - [ ] 1.3: C
              - AC: done

            ## Phase 2: Integrate
            - [ ] 2.1: Wire
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)

        sculptor(["export-beads", str(idea_dir)])
        graph = json.loads((idea_dir / ".beads" / "beads-graph.jsonl").read_text())
        edges = graph["edges"]

        def has_edge(from_key, to_key):
            return any(e["from_key"] == to_key and e["to_key"] == from_key for e in edges)

        # Setup blocks all parallel phase 1 tasks
        assert has_edge("setup.1", "1.1")
        assert has_edge("setup.1", "1.2")
        assert has_edge("setup.1", "1.3")

        # No intra-phase edges for parallel phase
        assert not has_edge("1.1", "1.2")
        assert not has_edge("1.2", "1.3")

        # All parallel tasks block phase 2
        assert has_edge("1.1", "2.1")
        assert has_edge("1.2", "2.1")
        assert has_edge("1.3", "2.1")

    def test_deps_txt_used_when_present(self, idea_dir):
        write_file(idea_dir / "plan.md", """\
            # Implementation Plan: Deps Test

            ## Phase 1: Build [parallel]
            - [ ] Task 1: Alpha
              - AC: alpha done
            - [ ] Task 2: Beta
              - AC: beta done
            - [ ] Task 3: Gamma
              - AC: gamma done

            ## Phase 2: Ship
            - [ ] Task 4: Deploy
              - AC: deployed

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        write_file(idea_dir / "deps.txt", """\
# Only Task 1 and Task 2 block Task 3
"Task 1: Alpha" blocks "Task 3: Gamma"
"Task 2: Beta" blocks "Task 3: Gamma"
# Task 3 gates Phase 2
"Task 3: Gamma" blocks "Task 4: Deploy"
        """)

        sculptor(["export-beads", str(idea_dir)])
        graph = json.loads((idea_dir / ".beads" / "beads-graph.jsonl").read_text())
        edges = graph["edges"]

        def has_edge(f, t):
            return any(e["from_key"] == t and e["to_key"] == f for e in edges)

        # deps.txt edges present
        assert has_edge("1.1", "1.3")  # Task 1 → Task 3
        assert has_edge("1.2", "1.3")  # Task 2 → Task 3
        assert has_edge("1.3", "2.1")  # Task 3 → Task 4

        # fallback edges absent (without deps.txt, all Phase 1 would fan into Phase 2)
        assert not has_edge("1.1", "2.1")
        assert not has_edge("1.2", "2.1")

        assert len(edges) == 3

    def test_deps_txt_in_beads_subdir(self, idea_dir):
        write_file(idea_dir / "plan.md", """\
            # Implementation Plan: Beads Subdir

            ## Phase 1: Build
            - [ ] Task 1: Alpha
              - AC: done
            - [ ] Task 2: Beta
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        (idea_dir / ".beads").mkdir(exist_ok=True)
        write_file(idea_dir / ".beads" / "deps.txt", """\
"Task 1: Alpha" blocks "Task 2: Beta"
        """)

        sculptor(["export-beads", str(idea_dir)])
        graph = json.loads((idea_dir / ".beads" / "beads-graph.jsonl").read_text())
        edges = graph["edges"]

        def has_edge(f, t):
            return any(e["from_key"] == t and e["to_key"] == f for e in edges)

        assert has_edge("1.1", "1.2")
        assert len(edges) == 1


# ── parse_deps_txt Tests ─────────────────────────────────────────


class TestParseDeps:
    def test_basic_parsing(self):
        from sculptor_mod import parse_deps_txt
        slug_to_key = {
            "Task 1: Alpha": "1.1",
            "Task 2: Beta": "1.2",
            "Task 3: Gamma": "2.1",
        }
        text = '"Task 1: Alpha" blocks "Task 2: Beta"\n"Task 2: Beta" blocks "Task 3: Gamma"'
        edges = parse_deps_txt(text, slug_to_key)
        assert len(edges) == 2
        assert edges[0] == {"from_key": "1.2", "to_key": "1.1", "type": "blocks"}
        assert edges[1] == {"from_key": "2.1", "to_key": "1.2", "type": "blocks"}

    def test_skips_comments_and_blanks(self):
        from sculptor_mod import parse_deps_txt
        slug_to_key = {"A": "1.1", "B": "1.2"}
        text = '# comment\n\n"A" blocks "B"\n\n# another comment'
        edges = parse_deps_txt(text, slug_to_key)
        assert len(edges) == 1
        assert edges[0]["from_key"] == "1.2"

    def test_substring_match_fallback(self):
        from sculptor_mod import parse_deps_txt
        slug_to_key = {
            "Create ref/rit-readiness-check.sh": "setup.7",
            "Task 1: Build runbooks": "1.1",
        }
        text = '"Create ref/rit-readiness-check.sh" blocks "Task 1: Build runbooks"'
        edges = parse_deps_txt(text, slug_to_key)
        assert len(edges) == 1
        assert edges[0] == {"from_key": "1.1", "to_key": "setup.7", "type": "blocks"}

    def test_unresolved_warns(self, capsys):
        from sculptor_mod import parse_deps_txt
        slug_to_key = {"A": "1.1"}
        text = '"A" blocks "Nonexistent"'
        edges = parse_deps_txt(text, slug_to_key)
        assert len(edges) == 0
        captured = capsys.readouterr()
        assert "unresolved" in captured.err

    def test_deduplicates(self):
        from sculptor_mod import parse_deps_txt
        slug_to_key = {"A": "1.1", "B": "1.2"}
        text = '"A" blocks "B"\n"A" blocks "B"'
        edges = parse_deps_txt(text, slug_to_key)
        assert len(edges) == 1

    def test_empty_input(self):
        from sculptor_mod import parse_deps_txt
        edges = parse_deps_txt("", {})
        assert edges == []


# ── generate_graph_plan deps_txt Tests ───────────────────────────


class TestGraphPlanDeps:
    def _make_plan(self, text: str) -> dict:
        from sculptor_mod import parse_plan
        return parse_plan(textwrap.dedent(text))

    def test_deps_txt_overrides_fallback(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Override Test

            ## Phase 1: Build [parallel]
            - [ ] 1.1: A
              - AC: done
            - [ ] 1.2: B
              - AC: done

            ## Phase 2: Ship
            - [ ] 2.1: Deploy
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        deps_txt = '"1.1: A" blocks "2.1: Deploy"'
        graph = generate_graph_plan(plan, "", deps_txt=deps_txt)
        edges = graph["edges"]

        def has_edge(f, t):
            return any(e["from_key"] == t and e["to_key"] == f for e in edges)

        assert has_edge("1.1", "2.1")
        # Fallback would also add 1.2 → 2.1, but deps_txt overrides
        assert not has_edge("1.2", "2.1")
        assert len(edges) == 1

    def test_no_deps_txt_uses_fallback(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Fallback Test

            ## Phase 1: Build
            - [ ] 1.1: A
              - AC: done
            - [ ] 1.2: B
              - AC: done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "", deps_txt=None)
        edges = graph["edges"]

        def has_edge(f, t):
            return any(e["from_key"] == t and e["to_key"] == f for e in edges)

        # Fallback sequential chain
        assert has_edge("1.1", "1.2")


# ── CLI Smoke Tests ──────────────────────────────────────────────


class TestCLISmoke:
    def test_help(self):
        r = sculptor(["--help"])
        assert r["returncode"] == 0
        assert "sculptor" in r["stdout"]
        assert "lint-cross" in r["stdout"]

    def test_unknown_command(self):
        r = sculptor(["nonexistent-cmd"])
        assert r["returncode"] == 1
        assert "Unknown command" in r["stdout"]

    def test_all_commands_listed(self):
        r = sculptor(["--help"])
        for cmd in [
            "annotations", "verify-clean", "phase", "lint-spec",
            "lint-plan", "lint-cross", "export-beads",
        ]:
            assert cmd in r["stdout"], f"Missing command: {cmd}"


# ── PHASE_RE Regex Tests ────────────────────────────────────────


class TestPhaseRegex:
    def test_parallel_captured(self):
        import re
        from sculptor_mod import PHASE_RE

        m = PHASE_RE.match("## Phase 1: Foundation [parallel]")
        assert m is not None
        assert m.group(1) == "Phase 1: Foundation"
        assert "[parallel]" in m.group(2)

    def test_no_marker(self):
        from sculptor_mod import PHASE_RE

        m = PHASE_RE.match("## Phase 2: Integration")
        assert m is not None
        assert m.group(1) == "Phase 2: Integration"
        assert m.group(2) is None

    def test_setup(self):
        from sculptor_mod import PHASE_RE

        m = PHASE_RE.match("## Setup")
        assert m is not None
        assert m.group(1) == "Setup"

    def test_non_phase_heading_no_match(self):
        from sculptor_mod import PHASE_RE

        assert PHASE_RE.match("## Dependencies") is None
        assert PHASE_RE.match("## Cross-worker Invariants") is None
        assert PHASE_RE.match("## Risks") is None


# ── Contract Validation Tests ──────────────────────────────────


class TestContractValidation:
    PLAN_WITH_CONSUMER = textwrap.dedent("""\
        # Implementation Plan: Test

        ## Setup
        - [ ] S1: Init
          - AC: scaffold created

        ## Phase 1: Core
        - [ ] 1.1: Implement store subscriptions
          Consumed by: Task 2 (command handler)
          - AC: subscription works

        ## Cross-worker Invariants
        None

        ## Dependencies
        None

        ## Risks
        None
    """)

    def test_consumer_without_contract_warns(self, tmp_path):
        f = tmp_path / "plan.md"
        f.write_text(self.PLAN_WITH_CONSUMER)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 1
        assert "consumer reference but no Contract:" in r["stdout"]

    def test_consumer_with_contract_passes(self, tmp_path):
        f = tmp_path / "plan.md"
        plan = self.PLAN_WITH_CONSUMER.replace(
            "Consumed by: Task 2 (command handler)",
            "Contract: `add_subscription(channel_id)` — PRECONDITION: channel exists\n  Consumed by: Task 2 (command handler)"
        )
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        # Should not have the contract warning (may still have other warnings)
        assert "consumer reference but no Contract:" not in r["stdout"]


# ── Cross-Cutting Requirement Detection Tests ──────────────────


class TestCrossCuttingDetection:
    GOOD_PLAN = textwrap.dedent("""\
        # Implementation Plan: Test

        ## Setup
        - [ ] S1: Init
          - AC: scaffold created

        ## Phase 1: Core
        - [ ] 1.1: Build it
          - AC: it builds

        ## Cross-worker Invariants
        None

        ## Dependencies
        None

        ## Risks
        None
    """)

    def test_detects_uncovered_cross_cutting(self, tmp_path):
        spec = tmp_path / "spec.md"
        spec.write_text("# Spec\n## Commands\nAll commands must support the --verbose flag.\n")
        plan = tmp_path / "plan.md"
        plan.write_text(self.GOOD_PLAN)
        r = sculptor(["lint-plan", str(plan), "--spec", str(spec)])
        assert r["returncode"] == 1
        assert "Cross-cutting requirement" in r["stdout"]
        assert "--verbose" in r["stdout"] or "verbose" in r["stdout"]

    def test_no_warning_when_dedicated_task_exists(self, tmp_path):
        spec = tmp_path / "spec.md"
        spec.write_text("# Spec\n## Commands\nAll commands must support the --verbose flag.\n")
        plan = tmp_path / "plan.md"
        plan_text = self.GOOD_PLAN.replace(
            "- [ ] 1.1: Build it\n  - AC: it builds",
            "- [ ] 1.1: Build it\n  - AC: it builds\n- [ ] 1.2: Add --verbose to all commands\n  - AC: every command supports --verbose"
        )
        plan.write_text(plan_text)
        r = sculptor(["lint-plan", str(plan), "--spec", str(spec)])
        assert "Cross-cutting requirement" not in r["stdout"]


# ── Integration Test Bead Auto-Generation Tests ────────────────


class TestIntegrationTestAutoGeneration:
    def _make_plan(self, text: str) -> dict:
        from sculptor_mod import parse_plan
        return parse_plan(textwrap.dedent(text))

    def test_auto_generates_integration_bead(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core [parallel]
            - [ ] 1.1: Build A
              - AC: A done
            - [ ] 1.2: Build B
              - AC: B done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        integ_nodes = [n for n in graph["nodes"] if 'integration' in n.get('labels', [])]
        assert len(integ_nodes) == 1
        assert integ_nodes[0]["key"] == "1.integ"
        assert "Integration test" in integ_nodes[0]["title"]

        # Integration test should depend on all tasks in the phase
        integ_edges = [e for e in graph["edges"] if e["from_key"] == "1.integ"]
        dep_keys = {e["to_key"] for e in integ_edges}
        assert "1.1" in dep_keys
        assert "1.2" in dep_keys

    def test_skips_when_manual_integration_exists(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: Build A
              - AC: A done
            - [ ] 1.2: Build B
              - AC: B done
            - [ ] 1.3: Integration test — Phase 1
              - AC: integration passes

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        integ_nodes = [n for n in graph["nodes"] if 'integration' in n.get('labels', [])]
        assert len(integ_nodes) == 0

    def test_skips_single_task_phase(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: Build A
              - AC: A done

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        integ_nodes = [n for n in graph["nodes"] if 'integration' in n.get('labels', [])]
        assert len(integ_nodes) == 0

    def test_skips_setup_phase(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Setup
            - [ ] S1: Init A
              - AC: done
            - [ ] S2: Init B
              - AC: done

            ## Phase 1: Core
            - [ ] 1.1: Build
              - AC: built

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        integ_nodes = [n for n in graph["nodes"] if 'integration' in n.get('labels', [])]
        assert len(integ_nodes) == 0


# ── Edge-Case AC Injection Tests ───────────────────────────────


class TestEdgeCaseACInjection:
    def _make_plan(self, text: str) -> dict:
        from sculptor_mod import parse_plan
        return parse_plan(textwrap.dedent(text))

    def test_injects_edge_case_acs_for_command_tasks(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: Implement store info command handler
              - AC: store info displays channel count

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        node = next(n for n in graph["nodes"] if n["key"] == "1.1")
        ac = node["acceptance_criteria"]
        assert "empty" in ac.lower()
        assert "error" in ac.lower() or "missing" in ac.lower()

    def test_no_injection_for_non_command_tasks(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: Write project README
              - AC: README exists

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        node = next(n for n in graph["nodes"] if n["key"] == "1.1")
        ac = node["acceptance_criteria"]
        assert "empty collection" not in ac.lower()

    def test_no_duplicate_injection(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: Implement query endpoint
              - AC: query returns results
              - AC: Returns empty collection (not null) when no data matches

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "")
        node = next(n for n in graph["nodes"] if n["key"] == "1.1")
        ac = node["acceptance_criteria"]
        count = ac.lower().count("empty collection")
        assert count == 1


# ── Spec Coverage in Graph Metadata Tests ──────────────────────


class TestSpecCoverageInGraph:
    def _make_plan(self, text: str) -> dict:
        from sculptor_mod import parse_plan
        return parse_plan(textwrap.dedent(text))

    def test_spec_coverage_embedded_in_epic(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: Build
              - AC: built

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        coverage = [
            {"spec_section": "Architecture", "task_ref": "1.1"},
            {"spec_section": "Data Model", "task_ref": "1.2"},
        ]
        graph = generate_graph_plan(plan, "desc", spec_coverage=coverage)
        epic = next(n for n in graph["nodes"] if n["key"] == "epic")
        assert "notes" in epic
        assert "Architecture" in epic["notes"]
        assert "Data Model" in epic["notes"]

    def test_no_coverage_no_notes(self):
        from sculptor_mod import generate_graph_plan
        plan = self._make_plan("""\
            # Plan: Test

            ## Phase 1: Core
            - [ ] 1.1: Build
              - AC: built

            ## Cross-worker Invariants
            None

            ## Dependencies
            None

            ## Risks
            None
        """)
        graph = generate_graph_plan(plan, "desc")
        epic = next(n for n in graph["nodes"] if n["key"] == "epic")
        assert "notes" not in epic


# ── Phase Size Advisory & Contracts Export Tests ─────────────


class TestPhaseSizeAndContractsExport:
    def test_lint_plan_warns_when_phase_exceeds_15_files(self, tmp_path):
        subtasks = "\n".join(f"  - [ ] Create `src/f{i}.py`" for i in range(16))
        plan = (
            "# Implementation Plan: BigPhase\n\n"
            "## Setup\n"
            "- [ ] S1: Init\n"
            "  - AC: ready\n\n"
            "## Phase 1: Everything\n"
            "- [ ] 1.1: Build lots of files\n"
            f"{subtasks}\n"
            "  - AC: works\n\n"
            "## Cross-worker Invariants\nNone\n\n"
            "## Dependencies\nNone\n\n"
            "## Risks\nNone\n"
        )
        f = tmp_path / "plan.md"
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 0
        assert "declares 16 files (>15)" in r["stdout"]

    def test_export_beads_compiles_contracts_json(self, tmp_path):
        idea = tmp_path / "my-idea"
        idea.mkdir()
        (idea / "plan.md").write_text(textwrap.dedent("""\
            # Implementation Plan: ContractsDemo

            ## Setup
            - [ ] S1: Init
              - AC: ready

            ## Phase 1: Core
            - [ ] Task 1: Store module
              - AC: works
            - [ ] Task 2: Command handler
              - AC: works

            ## Interface Contracts

            | Producer Task | Consumer Task | Contract |
            |---|---|---|
            | Task 1: Store module | Task 2: Command handler | `add_subscription(channel_id)` — channel exists |

            ## Cross-worker Invariants
            - BANNED `INSERT OR REPLACE` in `internal/` — use explicit upsert

            ## Dependencies
            None

            ## Risks
            None
        """))
        r = sculptor(["export-beads", str(idea)])
        assert r["returncode"] == 0
        contracts_path = idea / ".beads" / "contracts.json"
        assert contracts_path.exists()
        data = json.loads(contracts_path.read_text())
        phases = {p["id"]: p["requirements"] for p in data["phases"]}
        assert "phase-1" in phases
        assert any("add_subscription" in req.get("must_define", []) for req in phases["phase-1"])
        assert "all" in phases
        assert any(
            item["pattern"] == "INSERT OR REPLACE" and item.get("paths") == ["internal/"]
            for req in phases["all"]
            for item in req.get("must_not_exist", [])
        )


# ── STE-lite Normative Prose & Glossary _Avoid_ Tests ────────


class TestSTELiteLints:
    def test_lint_plan_flags_vague_words_and_unless_on_normative_lines(self, tmp_path):
        plan = textwrap.dedent("""\
            # Implementation Plan: STELite

            ## Setup
            - [ ] S1: Init
              - AC: environment is cleanly set up and robust

            ## Phase 1: Core
            - [ ] 1.1: Handle webhooks
              - Contract: `handle_webhook(ev)`
                - ERROR: handles malformed payloads gracefully unless debug flag is set
              - AC: retries appropriately, etc.
              - Negative-Boundary: should ideally not overwrite existing records

            ## Cross-worker Invariants
            - Close phase unless check-phase fails
            - BANNED `INSERT OR REPLACE` in `internal/` — use explicit upsert

            ## Dependencies
            S1 blocks 1.1

            ## Risks
            Narrative prose can mention graceful degradation, clean architecture, unless noted, etc.
        """)
        f = tmp_path / "plan.md"
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 0
        out = r["stdout"]
        assert "Advisory notes:" in out
        assert "cleanly, robust" in out
        assert "gracefully" in out
        assert "appropriately, etc." in out
        assert "should ideally" in out
        assert "uses `unless`" in out
        # Non-normative narrative under Risks must not be flagged
        risks_line = next(
            i for i, l in enumerate(plan.splitlines(), 1) if "Narrative prose" in l
        )
        assert f"L{risks_line}:" not in out

    def test_lint_plan_ignores_inline_code_and_etc_paths(self, tmp_path):
        plan = textwrap.dedent("""\
            # Implementation Plan: CleanPaths

            ## Setup
            - [ ] S1: Init
              - AC: reads `/etc/hosts` and writes /etc/app.conf with mode 0644

            ## Phase 1: Core
            - [ ] 1.1: Token parser
              - AC: preserves literal `gracefully` and `unless` tokens verbatim

            ## Cross-worker Invariants
            - BANNED `gracefully_fail` in `src/` — return typed error instead

            ## Dependencies
            None

            ## Risks
            None
        """)
        f = tmp_path / "plan.md"
        f.write_text(plan)
        r = sculptor(["lint-plan", str(f)])
        assert r["returncode"] == 0
        assert "Advisory notes:" not in r["stdout"]

    def test_lint_cross_enforces_glossary_avoid_terms_in_prose_only(self, idea_dir):
        write_file(idea_dir / "glossary.md", """\
            # Shop — Glossary

            ## Language

            **Order**:
            A customer's request to buy.
            _Avoid_: purchase, payment request

            **Customer**:
            A person or organization placing orders.
            _Avoid_: client, account
        """)
        write_file(idea_dir / "spec.md", """\
            # Spec
            ## Data Model
            Each Order records a purchase from a client.
            See [appendix-purchase.md](appendix-purchase.md) for payload samples.
            Literal identifier `purchase_id` and `account` in backticks are allowed.
            ```sql
            -- purchase and client inside fenced code block are allowed
            CREATE TABLE orders (purchase_id TEXT, account TEXT);
            ```
        """)
        write_file(idea_dir / "appendix-purchase.md", "# Samples\n")
        write_file(idea_dir / "plan.md", """\
            # Plan
            ## Setup
            - [ ] S1: Init
              - AC: Order table created without handling payment request directly
        """)
        r = sculptor(["lint-cross", str(idea_dir)])
        assert r["returncode"] == 1
        out = r["stdout"]
        assert 'spec.md L3: glossary _Avoid_ term "purchase" — use "Order"' in out
        assert 'spec.md L3: glossary _Avoid_ term "client" — use "Customer"' in out
        assert 'plan.md L4: glossary _Avoid_ term "payment request" — use "Order"' in out
        # Backticked/fenced `account` and link target `appendix-purchase.md` must not trigger
        assert '"account"' not in out
        assert "spec.md L4" not in out
        assert "spec.md L5" not in out

    def test_lint_cross_passes_when_canonical_terms_used(self, idea_dir):
        write_file(idea_dir / "glossary.md", """\
            # Shop — Glossary

            **Order**:
            A customer's request to buy.
            _Avoid_: purchase, transaction
        """)
        write_file(idea_dir / "spec.md", """\
            # Spec
            ## Architecture
            Orders flow through the OrderService.
        """)
        write_file(idea_dir / "plan.md", """\
            # Plan
            ## Setup
            - [ ] S1: Build OrderService
              - Spec: spec.md §Architecture
              - AC: creates an Order and returns its id
        """)
        r = sculptor(["lint-cross", str(idea_dir)])
        assert r["returncode"] == 0
        assert "PASS" in r["stdout"]

    def test_lint_spec_runs_vale_stel_advisories_when_available(self, tmp_path):
        import shutil
        if not shutil.which("vale"):
            pytest.skip("vale not installed")
        f = tmp_path / "spec.md"
        write_file(f, """\
            # Technical Spec: Demo

            ## API Surface
            The session token is invalidated on logout.

            The server updates the cache and the session token before persisting it to storage.

            It updates the local ledger when appropriate.

            This section defines the wire format.

            This single normative requirement explains the authentication flow and the retry policy and the circuit breaker state machine and the metrics emission and the audit logging and the fallback behavior and the timeout budget all in one overly long sentence.
        """)
        r = sculptor(["lint-spec", str(f)])
        assert r["returncode"] == 0
        out = r["stdout"]
        assert "PASS" in out
        assert "Advisory notes:" in out
        assert "[STELite.PassiveVoice]" in out
        assert "[STELite.AmbiguousPronoun]" in out
        assert "[STELite.DanglingLeadPronoun]" in out
        assert "[STELite.HedgingModals]" in out
        assert "[STELite.LongSentence]" in out
        # Determiner ("This section defines...") must not trip DanglingLeadPronoun
        assert "L10 [STELite.DanglingLeadPronoun]" not in out

    def test_lint_spec_vale_absent_falls_through_cleanly(self, tmp_path, monkeypatch):
        f = tmp_path / "spec.md"
        write_file(f, """\
            # Technical Spec: Demo

            ## Architecture
            The worker validates each event and writes one row to SQLite.
        """)
        monkeypatch.setattr(sculptor_mod.shutil, "which", lambda _name: None)
        notes = sculptor_mod.run_vale_advisories(f)
        assert len(notes) == 1
        assert "vale not found" in notes[0]

    def test_lint_spec_vale_error_never_blocks_lint(self, tmp_path, monkeypatch):
        f = tmp_path / "spec.md"
        f.write_text("# Spec\n\nClean prose.\n")
        monkeypatch.setattr(sculptor_mod.shutil, "which", lambda _name: "/fake/vale")
        def _boom(*_a, **_kw):
            raise OSError("exec format error")
        monkeypatch.setattr(sculptor_mod.subprocess, "run", _boom)
        notes = sculptor_mod.run_vale_advisories(f)
        assert len(notes) == 1
        assert "vale skipped" in notes[0]
