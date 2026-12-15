"""Comprehensive tests for sg.py — SpecGate deterministic contract & review gate CLI.

Runs against the real sg.py CLI via subprocess in isolated temp git repos.

Run: python3 -m pytest specgate/test_sg.py -v
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path
import pytest

SG_PY = Path(__file__).parent / "sg.py"


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return r.stdout.strip()


def sg(repo: Path, args: list[str], env: dict[str, str] | None = None) -> tuple[int, dict]:
    r = subprocess.run(
        ["python3", str(SG_PY), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
    )
    stdout = r.stdout.strip()
    try:
        data = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError:
        data = {"_raw": stdout, "_stderr": r.stderr.strip()}
    return r.returncode, data


def _review_and_close(repo, phase):
    _, packet = sg(repo, ["review-packet", phase])
    report = repo / packet["expected_review_json"]
    ref = "a.go:2" if phase == "p1" else "c.go:2"
    report.write_text(json.dumps({
        "phase_id": phase, "reviewed_sha": packet["reviewed_sha"],
        "contract_hash": packet["contract_hash"], "findings": [],
        "traceability": [{"req_id": "REQ-" + phase[1:], "status": "PASS",
                          "evidence": {"implementation": [ref], "observed_behavior": "Function exported"}}],
    }))
    assert sg(repo, ["accept-review", phase, str(report)])[0] == 0
    return sg(repo, ["close-phase", phase])


def test_contract_revision_and_evidence(repo):
    phase = {"id": "p", "strict_gate_cmd": "true", "requirements": [{"id": "R", "summary": "Original"}]}
    future = {"id": "q", "strict_gate_cmd": "true", "requirements": [{"id": "Q", "summary": "Next"}]}
    data = {"phases": [phase, future]}
    path = _write_manifest(repo, data)
    assert sg(repo, ["init", "integrity", "--manifest", str(path)])[0] == 0
    _, start = sg(repo, ["start-phase", "p"])
    future["strict_gate_cmd"] = "false"
    _write_manifest(repo, data)
    assert sg(repo, ["check-phase", "p"])[0] == 0
    report = repo / ".specgate/report.json"
    ev = {"observed_behavior": "Heading present"}
    body = {"phase_id": "p", "reviewed_sha": start["start_sha"], "contract_hash": start["contract_hash"],
            "findings": [], "traceability": [{"req_id": "R", "status": "PASS", "evidence": ev}]}
    accept = ["accept-review", "p", str(report)]
    (repo / "src").mkdir()
    (repo / "src/a").write_text("source\n")
    _git(repo, "add", "src/a")
    _git(repo, "commit", "-qm", "add evidence tree")
    body["reviewed_sha"] = _git(repo, "rev-parse", "HEAD")
    assert sg(repo, ["check-phase", "p"])[0] == 0
    ev.update(implementation=["src/a:1"], verification=["src:1"])
    report.write_text(json.dumps(body))
    assert sg(repo, accept)[0] == 2
    del ev["verification"]
    ev["implementation"] = ["src:1"]
    report.write_text(json.dumps(body))
    assert sg(repo, accept)[0] == 2
    for refs in ([], ["missing:1"], ["README.md:1-2"], ["README.md:2-1"], ["../README.md:1"]):
        ev["implementation"] = refs
        report.write_text(json.dumps(body))
        assert sg(repo, accept)[0] == 2
    ev["implementation"] = ["README.md:1"]
    report.write_text(json.dumps(body))
    assert sg(repo, accept)[0] == 0
    phase["requirements"][0]["summary"] = "Revised"
    _write_manifest(repo, data)
    code, drift = sg(repo, ["close-phase", "p"])
    assert code == 1
    assert sg(repo, ["start-phase", "p"])[0] == 1
    amend = ["amend-phase", "p", "--reason", "Clarified scope", "--approve"]
    assert sg(repo, amend + ["wrong"])[0] == 1
    assert sg(repo, amend + [drift["proposed"]])[0] == 0
    assert sg(repo, accept)[0] == 1
    assert sg(repo, ["check-phase", "p"])[0] == 0
    assert sg(repo, accept)[0] == 2
    assert sg(repo, ["close-phase", "p"])[0] == 1


def test_blind_then_compare(repo):
    plan = repo / ".specgate/plan.md"
    plan.parent.mkdir()
    plan.write_text("## Phase p: Title\n- Blind-Review: true\n- Gate: `true`\n### REQ-1: Private criterion\n")
    assert sg(repo, ["compile-manifest", str(plan), "--no-vale"])[0] == 0
    assert sg(repo, ["init", "cold", "--manifest", ".specgate/contracts.json"])[0] == 0
    _, start = sg(repo, ["start-phase", "p"])
    assert sg(repo, ["check-phase", "p"])[0] == 0
    packet = ["review-packet", "p"]
    _, cold = sg(repo, packet)
    assert cold["stage"] == "blind"
    assert "Private criterion" not in (repo / cold["packet_file"]).read_text()
    obs = plan.with_suffix(".json")
    obs.write_text(json.dumps({"reviewed_sha": "old", "observations": "No changes"}))
    assert sg(repo, packet + ["--observations", str(obs)])[0] == 1
    obs.write_text(json.dumps({"reviewed_sha": start["start_sha"], "observations": "No changes"}))
    _, full = sg(repo, packet + ["--observations", str(obs)])
    text = (repo / full["packet_file"]).read_text()
    assert "Private criterion" in text and "No changes" in text
    report = repo / full["expected_review_json"]
    body = {"phase_id": "p", "reviewed_sha": start["start_sha"], "contract_hash": start["contract_hash"],
            "findings": [], "traceability": [{"req_id": "REQ-1", "status": "MISSING"}]}
    report.write_text(json.dumps(body))
    accept = ["accept-review", "p", str(report)]
    assert sg(repo, accept)[0] == 2
    body.update(blind_comparison="Matches existing heading")
    body["traceability"] = [{"req_id": "REQ-1", "status": "PASS",
                            "evidence": {"implementation": ["README.md:1"], "observed_behavior": "Heading"}}]
    body["findings"] = [{"severity": "low", "id": "F1", "file": "README.md:1", "issue": "Heading typo"}]
    report.write_text(json.dumps(body))
    assert sg(repo, accept)[0] == 0
    (repo / "README.md").write_text("# Updated\n")
    _git(repo, "commit", "-qam", "polish")
    body["reviewed_sha"] = _git(repo, "rev-parse", "HEAD")
    obs.write_text(json.dumps({"reviewed_sha": body["reviewed_sha"], "observations": "New heading"}))
    assert sg(repo, ["check-phase", "p"])[0] == 0
    assert sg(repo, packet + ["--observations", str(obs)])[0] == 0
    assert sg(repo, ["close-phase", "p", "--verify-polish"])[0] == 1
    body.update(blind_comparison="No implementation", recommendation_conflict="Remove vs preserve")
    report.write_text(json.dumps(body))
    assert sg(repo, accept)[1]["progress"]["pause"]


def test_fast_gate_and_post_handoff(repo):
    plan = repo / ".specgate/plan.md"
    plan.parent.mkdir()
    plan.write_text("## Phase p1: Core\n- Fast-Gate: `test -f a.go`\n- Gate: `true`\n### REQ-1: Export A\n")
    assert sg(repo, ["compile-manifest", str(plan), "--no-vale"])[0] == 0
    assert sg(repo, ["init", "quick", "--manifest", ".specgate/contracts.json"])[0] == 0
    assert sg(repo, ["start-phase", "p1"])[0] == 0
    quick = ["check-phase", "p1", "--fast"]
    assert sg(repo, quick)[0] == 1
    (repo / "a.go").write_text("package a\nfunc A() {}\n")
    _git(repo, "add", "a.go")
    _git(repo, "commit", "-qm", "export A")
    assert sg(repo, quick)[0] == 0
    assert sg(repo, ["review-packet", "p1"])[0] == 1
    feedback = ["feedback", "p1", "--type", "false-positive", "--category", "lint",
                "--note", "Flagged valid export", "--check", "lint", "--requirement"]
    assert sg(repo, feedback + ["REQ-1"])[0] == 1
    assert sg(repo, ["check-phase", "p1"])[0] == 0
    assert _review_and_close(repo, "p1")[0] == 0
    assert sg(repo, feedback + ["unknown"])[0] == 1
    assert sg(repo, feedback + ["REQ-1"])[0] == 0
    outcomes = sg(repo, ["retro"])[1]["outcomes"]
    assert outcomes["counts"] == {"false-positive": 1}
    assert outcomes["feedback"][0]["end_sha"] == _git(repo, "rev-parse", "HEAD")
    assert "investigate noise" in outcomes["checks"]["lint"]["recommendations"][0]
    assert "Flagged valid export" in sg(repo, ["retro", "--markdown"])[1]["_raw"]


def test_final_build_becomes_required_on_deferral(repo):
    phases = [{"id": name, "strict_gate_cmd": "true", "requirements": [{"id": name, "summary": name}]}
              for name in ("one", "two")]
    _write_manifest(repo, {"phases": phases, "final_build_cmd": "false"})
    assert sg(repo, ["init", "build", "--manifest", ".specgate/contracts.json"])[0] == 0
    assert sg(repo, ["start-phase", "one"])[0] == 0
    assert sg(repo, ["check-phase", "one"])[0] == 0
    assert sg(repo, ["defer-phase", "two", "--reason", "No longer needed"])[0] == 0
    code, drift = sg(repo, ["review-packet", "one"])
    assert code == 1
    assert sg(repo, ["amend-phase", "one", "--approve", drift["proposed"], "--reason", "Build now"])[0] == 0
    code, check = sg(repo, ["check-phase", "one"])
    assert code == 1 and not check["checks"]["final_build"]["passed"]
    _write_manifest(repo, {"phases": phases})
    code, drift = sg(repo, ["defer-phase", "one", "--force", "--reason", "Skip build"])
    assert code == 1 and "Contract changed" in drift["error"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "proj"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "test@example.com")
    _git(r, "config", "user.name", "Test")
    (r / "README.md").write_text("# Demo\n")
    _git(r, "add", "README.md")
    _git(r, "commit", "-q", "-m", "initial")
    return r


def _write_manifest(repo: Path, data: dict, rel: str = ".specgate/contracts.json") -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2) + "\n")
    return p


class TestCompileAndValidateManifest:
    def test_compile_manifest_from_structured_markdown(self, repo: Path):
        plan = repo / "plan.md"
        plan.write_text(
            "# Unified Design System\n\n"
            "## Phase p1-tokens: Typography & Density\n"
            "- Mode: direct\n"
            "- Gate: `true`\n"
            "- Max-Files: 12\n\n"
            "### REQ-DENSITY: Row density tokens scale list rows\n"
            "- Define: `--row-height-list`, `useDensityRowHeight`\n"
            "- Consume: `var\\(--row-height-list\\)` (>=1 file, regex), `useDensityRowHeight` (>=2 files)\n"
            "- Forbid: `fontSize.*px` in `src/theme/`\n"
            "- Counterparts: `src/index.css`, `src/VirtualList.tsx`\n"
            "- Negative-Boundary: tooltip hover must not suppress j/k\n"
            "- Verify: `true`\n"
        )
        code, out = sg(repo, ["compile-manifest", "plan.md"])
        assert code == 0
        assert out["ok"] is True
        assert out["phases"] == 1
        assert out["requirements"] == 1

        compiled = json.loads((repo / ".specgate/contracts.json").read_text())
        req = compiled["phases"][0]["requirements"][0]
        assert req["id"] == "REQ-DENSITY"
        assert req["must_define"] == ["--row-height-list", "useDensityRowHeight"]
        assert req["must_consume_in_non_test"][0]["consume_pattern"] == r"var\(--row-height-list\)"
        assert req["must_consume_in_non_test"][0]["min_files"] == 1
        assert req["must_consume_in_non_test"][1]["symbol"] == "useDensityRowHeight"
        assert req["must_consume_in_non_test"][1]["min_files"] == 2
        assert req["must_not_exist"][0]["paths"] == ["src/theme/"]
        assert req["counterpart_files"] == ["src/index.css", "src/VirtualList.tsx"]
        assert req["negative_boundaries"] == ["tooltip hover must not suppress j/k"]

    def test_compile_manifest_from_embedded_specgate_block(self, repo: Path):
        plan = repo / "plan.md"
        plan.write_text(
            "# Embedded Plan\n\n```specgate\n"
            + json.dumps({
                "phases": [{
                    "id": "p1",
                    "strict_gate_cmd": "true",
                    "requirements": [{"id": "REQ-1", "summary": "Embedded req"}],
                }]
            })
            + "\n```\n"
        )
        code, out = sg(repo, ["compile-manifest", "plan.md"])
        assert code == 0
        assert out["phases"] == 1

    def test_swarm_without_mechanical_oracle_rejected(self, repo: Path):
        mp = _write_manifest(repo, {
            "phases": [{
                "id": "p-swarm",
                "execution_mode": "swarm",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Migrate controls"}],
            }]
        })
        code, out = sg(repo, ["validate-manifest", str(mp)])
        assert code == 1
        assert out["ok"] is False
        assert any("mechanical_oracle_cmd" in e for e in out["errors"])

    def test_duplicate_requirement_id_and_oversized_direct_cap_warning(self, repo: Path):
        mp = _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "max_files": 25,
                "strict_gate_cmd": "true",
                "requirements": [
                    {"id": "REQ-1", "summary": "First"},
                    {"id": "REQ-1", "summary": "Duplicate"},
                ],
            }]
        })
        code, out = sg(repo, ["validate-manifest", str(mp)])
        assert code == 1
        assert any("Duplicate requirement id" in e for e in out["errors"])
        assert any("exceeds recommended direct-phase cap" in w for w in out["warnings"])


class TestMechanicalGate:
    def test_dead_primitive_fails_even_with_multiple_test_files(self, repo: Path):
        """A symbol defined in 1 production file + 2 test files MUST FAIL min_files=2."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{
                    "id": "REQ-TEXT",
                    "summary": "Text primitive must be consumed in production UI",
                    "must_define": ["export function Text"],
                    "must_consume_in_non_test": [{"symbol": "Text", "min_files": 2}],
                }],
            }]
        })
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "src").mkdir()
        (repo / "src" / "text.ts").write_text("export function Text() { return 'hi'; }\n")
        (repo / "src" / "text.test.ts").write_text("import { Text } from './text';\nText();\n")
        (repo / "src" / "other.spec.ts").write_text("import { Text } from './text';\nText();\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "add dead Text primitive")

        code, out = sg(repo, ["check-phase", "p1"])
        assert code == 1
        assert any(f["check"] == "must_consume_in_non_test" and f["symbol"] == "Text" for f in out["failures"])

        (repo / "src" / "app.ts").write_text("import { Text } from './text';\nexport const view = Text();\n")
        _git(repo, "add", "src/app.ts")
        _git(repo, "commit", "-q", "-m", "consume Text in app.ts")

        assert sg(repo, ["check-phase", "p1"])[0] == 0

    def test_single_file_css_token_consumption_with_min_occurrences_and_consume_pattern(self, repo: Path):
        """Same-file CSS token definition + var(--tok) usage passes; definition alone fails."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{
                    "id": "REQ-CSS",
                    "summary": "Single-file CSS token is actually consumed via var()",
                    "must_define": ["--row-gap"],
                    "must_consume_in_non_test": [
                        {"symbol": "--row-gap", "min_files": 1},
                        {"consume_pattern": r"var\(--row-gap\)", "min_files": 1},
                    ],
                }],
            }]
        })
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "styles.css").write_text(":root { --row-gap: 8px; }\n")
        _git(repo, "add", "styles.css")
        _git(repo, "commit", "-q", "-m", "define unused token")

        code, out = sg(repo, ["check-phase", "p1"])
        assert code == 1
        assert len(out["failures"]) == 2

        (repo / "styles.css").write_text(":root { --row-gap: 8px; }\n.list { gap: var(--row-gap); }\n")
        _git(repo, "add", "styles.css")
        _git(repo, "commit", "-q", "-m", "consume token in same stylesheet")

        assert sg(repo, ["check-phase", "p1"])[0] == 0

    def test_must_not_exist_and_dead_code_markers_fail(self, repo: Path):
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{
                    "id": "REQ-CLEAN",
                    "summary": "No banned SQL or TODO markers",
                    "must_not_exist": [{"pattern": "INSERT OR REPLACE", "paths": ["internal/"]}],
                }],
            }]
        })
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "internal").mkdir()
        (repo / "internal" / "store.go").write_text(
            "package store\n// TODO: clean up\nconst q = \"INSERT OR REPLACE INTO items VALUES (1)\"\n"
        )
        _git(repo, "add", "internal/")
        _git(repo, "commit", "-q", "-m", "bad code")

        code, out = sg(repo, ["check-phase", "p1"])
        assert code == 1
        failed_checks = {f["check"] for f in out["failures"]}
        assert "must_not_exist" in failed_checks
        assert "dead_code_markers" in failed_checks

        (repo / "internal" / "store.go").write_text(
            "package store\nconst q = \"INSERT INTO items VALUES (1) ON CONFLICT DO UPDATE\"\n"
        )
        _git(repo, "add", "internal/")
        _git(repo, "commit", "-q", "-m", "fix violations")

        assert sg(repo, ["check-phase", "p1"])[0] == 0

    def test_blast_radius_emits_warning_not_hard_block_and_surfaces_in_review_packet(self, repo: Path):
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "max_files": 2,
                "requirements": [{
                    "id": "REQ-1",
                    "summary": "Small phase",
                    "counterparts": ["parser.py <-> renderer.py"],
                    "negative_boundaries": ["passive tooltip does not suppress keyboard"],
                }],
            }]
        })
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "src").mkdir()
        for i in range(3):
            (repo / "src" / f"f{i}.py").write_text(f"x = {i}\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "touch 3 files")

        code, out = sg(repo, ["check-phase", "p1"])
        assert code == 0  # Advisory warning, never a runtime blocker
        assert any(w["check"] == "blast_radius" for w in out["warnings"])

        code, pkt = sg(repo, ["review-packet", "p1"])
        assert code == 0
        packet_text = (repo / pkt["packet_file"]).read_text()
        assert "Elevated Scrutiny Warnings" in packet_text
        assert "reviewer/CHECKLIST-CATALOG.md" in packet_text
        assert "parser.py <-> renderer.py" in packet_text
        assert "passive tooltip does not suppress keyboard" in packet_text


class TestReviewGateAndPhaseLifecycle:
    def test_objective_count_gating_not_float_score_plus_sibling_sweep_and_stale_sha(self, repo: Path):
        _write_manifest(repo, {
            "phases": [
                {
                    "id": "phase-1",
                    "strict_gate_cmd": "true",
                    "requirements": [{
                        "id": "REQ-A",
                        "summary": "Guard async handlers against cross-entity switch",
                        "counterpart_files": ["src/handlers.ts"],
                    }],
                },
                {
                    "id": "phase-2",
                    "strict_gate_cmd": "true",
                    "requirements": [{"id": "REQ-B", "summary": "Second phase"}],
                },
            ]
        })
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json", "--max-medium", "1"])[0] == 0

        # Cannot start phase-2 before phase-1 is closed
        assert sg(repo, ["start-phase", "phase-2"])[0] == 1
        assert sg(repo, ["start-phase", "phase-1"])[0] == 0

        (repo / "src").mkdir()
        (repo / "src" / "handlers.ts").write_text(
            "export function h1() { return commands.saveA(); }\n"
            "export function h2() { return commands.saveB(); }\n"
            "export function h3() { return commands.saveC(); }\n"
        )
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "add handlers")

        assert sg(repo, ["check-phase", "phase-1"])[0] == 0
        code, pkt = sg(repo, ["review-packet", "phase-1"])
        assert code == 0
        head1 = pkt["reviewed_sha"]
        review_path = repo / pkt["expected_review_json"]

        # Even with a high float score (4.9), 1 High finding MUST FAIL and trigger sibling sweep!
        review_path.write_text(json.dumps({
            "phase_id": "phase-1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": head1,
            "score": 4.9,
            "traceability": [{"req_id": "REQ-A", "status": "PASS", "evidence": {"implementation": ["src/handlers.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "F1",
                "severity": "high",
                "category": "race",
                "file": "src/handlers.ts:1",
                "issue": "Missing activeIdRef guard",
                "recommendation": "Guard all sibling commands.* calls",
                "sibling_pattern": r"commands\.\w+\(",
                "scope_paths": ["src/"],
            }],
            "summary": "High finding despite inflated score.",
        }))
        code, acc = sg(repo, ["accept-review", "phase-1", str(review_path)])
        assert code == 1
        assert acc["fix_cycles"] == 1
        assert acc["sibling_sweep"][0]["match_count"] == 3

        # Fix all 3 handlers
        (repo / "src" / "handlers.ts").write_text(
            "export function h1(ref: any) { return ref.ok && commands.saveA(); }\n"
            "export function h2(ref: any) { return ref.ok && commands.saveB(); }\n"
            "export function h3(ref: any) { return ref.ok && commands.saveC(); }\n"
        )
        _git(repo, "add", "src/handlers.ts")
        _git(repo, "commit", "-q", "-m", "guard all 3 sibling handlers")
        assert sg(repo, ["check-phase", "phase-1"])[0] == 0
        head2 = _git(repo, "rev-parse", "HEAD")

        # Stale review SHA rejected
        assert sg(repo, ["accept-review", "phase-1", str(review_path)])[0] == 2

        # Clean objective counts (0 crit/high, 0 med, 100% PASS) PASS even with omitted score!
        review_path.write_text(json.dumps({
            "phase_id": "phase-1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": head2,
            "traceability": [{"req_id": "REQ-A", "status": "PASS", "evidence": {"implementation": ["src/handlers.ts:1-3"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [],
            "summary": "Clean.",
        }))
        code, acc2 = sg(repo, ["accept-review", "phase-1", str(review_path)])
        assert code == 0
        assert acc2["ok"] is True

        # Unreviewed post-review edit invalidates close-phase
        (repo / "src" / "handlers.ts").write_text("// unreviewed tweak\n")
        _git(repo, "add", "src/handlers.ts")
        _git(repo, "commit", "-q", "-m", "unreviewed tweak")
        assert sg(repo, ["close-phase", "phase-1"])[0] == 1

        # Re-check + re-review -> close unlocks phase-2
        assert sg(repo, ["check-phase", "phase-1"])[0] == 0
        head3 = _git(repo, "rev-parse", "HEAD")
        review_path.write_text(json.dumps({
            "phase_id": "phase-1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": head3,
            "score": 4.2,  # Lower telemetry float still passes when objective counts are clean!
            "traceability": [{"req_id": "REQ-A", "status": "PASS", "evidence": {"implementation": ["src/handlers.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [],
            "summary": "Clean.",
        }))
        assert sg(repo, ["accept-review", "phase-1", str(review_path)])[0] == 0
        code, closed = sg(repo, ["close-phase", "phase-1"])
        assert code == 0
        assert closed["next_phase"] == "phase-2"
        assert sg(repo, ["start-phase", "phase-2"])[0] == 0


class TestValePlanLint:
    def test_lint_plan_skips_gracefully_when_vale_not_on_path(self, repo: Path):
        plan = repo / "plan.md"
        plan.write_text("# Plan\n\nHandle errors cleanly and TBD.\n")
        # Provide a PATH containing python3 + git (e.g. /usr/bin) without /opt/homebrew/bin/vale
        minimal_env = {**os.environ, "PATH": "/usr/bin:/bin"}
        if shutil.which("vale", path="/usr/bin:/bin"):
            pytest.skip("vale installed in /usr/bin or /bin")
        code, out = sg(repo, ["lint-plan", "plan.md"], env=minimal_env)
        assert code == 0
        assert out["ok"] is True
        assert out["skipped"] is True

    @pytest.mark.skipif(shutil.which("vale") is None, reason="vale not installed on PATH")
    def test_lint_plan_and_compile_manifest_with_real_vale_stelite(self, repo: Path):
        plan = repo / "plan.md"
        plan.write_text(
            "# Vague Plan\n\n"
            "## Phase p1: Core\n"
            "- Mode: direct\n"
            "- Gate: `true`\n\n"
            "### REQ-1: Handle errors cleanly and properly\n"
            "- Input must be validated before saving.\n"
            "- The service should probably retry.\n"
            "- It updates the row when the state is cached and closed.\n"
            "- The handler needs to emit an event.\n"
            "- This sentence intentionally exceeds fifty distinct English words by adding extra prose clauses and redundant technical explanations and additional filler phrases so that the bundled Vale occurrence check confirms compound requirements hiding multiple unrelated behaviors inside a single sprawling rambling paragraph still trigger a suggestion alert during Step zero planning before contract compilation runs.\n"
            "\n```ts\n// TODO: cleanly inside code fence must be ignored\n```\n"
        )
        code, out = sg(repo, ["lint-plan", "plan.md"])
        assert code == 1
        assert out["skipped"] is False
        checks_fired = {a["check"] for a in out["alerts"]}
        assert "STELite.WeaselWords" in checks_fired
        assert "STELite.PassiveModal" in checks_fired
        assert "STELite.HedgingModals" in checks_fired
        assert "STELite.DanglingLeadPronoun" in checks_fired
        assert "STELite.NormativeVerb" in checks_fired
        assert "STELite.LongSentence" in checks_fired
        # Code fence TODO/cleanly must NOT trigger
        assert not any(a["match"] == "TODO" for a in out["alerts"])
        # State descriptions ("is cached", "closed") must NOT trigger PassiveModal
        assert not any("cached" in a["match"] or "closed" in a["match"] for a in out["alerts"])

        # compile-manifest rejects the vague plan by default, allows --no-vale override
        code_c, out_c = sg(repo, ["compile-manifest", "plan.md"])
        assert code_c == 1
        assert out_c["plan_lint"]["counts"]["error"] >= 2
        assert sg(repo, ["compile-manifest", "plan.md", "--no-vale"])[0] == 0

        # Rewriting with crisp STE-lite + RFC 2119 passes lint-plan (0 errors, 0 warnings) & compile-manifest
        plan.write_text(
            "# Crisp Plan\n\n"
            "## Phase p1: Core\n"
            "- Mode: direct\n"
            "- Gate: `true`\n\n"
            "### REQ-1: Validator MUST reject empty input with exit code 1\n"
            "- `Validator` MUST validate input before saving.\n"
            "- `RetryPolicy` SHOULD retry transient 503 responses up to 3 times.\n"
            "- `Cache` MAY emit a debug metric.\n"
        )
        code_clean, out_clean = sg(repo, ["lint-plan", "plan.md", "--strict"])
        assert code_clean == 0
        assert out_clean["counts"] == {"error": 0, "warning": 0, "suggestion": 0}
        assert sg(repo, ["compile-manifest", "plan.md"])[0] == 0

        # init copies vale.ini and styles/ into .specgate/
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert (repo / ".specgate" / "vale.ini").exists()
        assert (repo / ".specgate" / "styles" / "STELite" / "WeaselWords.yml").exists()


class TestSharedWorktreeResilience:
    def test_preexisting_dirty_files_auto_ignored_without_tainting_gates_or_packet(self, repo: Path):
        """Pre-existing tracked & untracked dirty files at start-phase do not block or taint gates."""
        # Create tracked unrelated file before phase begins
        (repo / "other").mkdir()
        (repo / "other" / "unrelated.ts").write_text("export const clean = 1;\n")
        _git(repo, "add", "other/unrelated.ts")
        _git(repo, "commit", "-q", "-m", "add unrelated file")

        # Dirty both tracked and untracked unrelated files BEFORE init/start-phase
        # Include a TODO marker and a forbidden pattern to prove they do not falsely fail check-phase!
        (repo / "other" / "unrelated.ts").write_text(
            "export const clean = 2;\n// TODO: user wip\nconst bad = 'BANNED_API';\n"
        )
        (repo / "scratch").mkdir()
        (repo / "scratch" / "notes.ts").write_text("// FIXME: scratch\nexport const FakeSym = 1;\n")

        _write_manifest(repo, {
            "phases": [
                {
                    "id": "phase-1",
                    "max_files": 1,
                    "strict_gate_cmd": "true",
                    "requirements": [{
                        "id": "REQ-1",
                        "summary": "Implement widget cleanly in committed HEAD",
                        "must_define": ["export function widget"],
                        "must_not_exist": [{"pattern": "BANNED_API"}],
                        "counterpart_files": ["src/widget.ts"],
                    }],
                },
                {
                    "id": "phase-2",
                    "strict_gate_cmd": "true",
                    "requirements": [{"id": "REQ-2", "summary": "Next phase"}],
                },
            ]
        })

        code, init_out = sg(repo, ["init", "shared-wt", "--manifest", ".specgate/contracts.json"])
        assert code == 0
        assert sorted(init_out["baseline_dirty_files"]) == ["other/unrelated.ts", "scratch/notes.ts"]

        code, start_out = sg(repo, ["start-phase", "phase-1"])
        assert code == 0
        assert sorted(start_out["baseline_dirty_files"]) == ["other/unrelated.ts", "scratch/notes.ts"]

        # Implement and selectively commit ONLY phase-1's file
        (repo / "src").mkdir()
        (repo / "src" / "widget.ts").write_text("export function widget() { return 42; }\n")
        _git(repo, "add", "src/widget.ts")
        _git(repo, "commit", "-q", "-m", "add widget")

        # check-phase passes: unrelated dirty TODO/BANNED_API/blast-radius do not taint phase-1
        code, chk = sg(repo, ["check-phase", "phase-1"])
        assert code == 0
        assert chk["changed_non_test_files"] == 1
        assert chk["warnings"] == []
        assert chk["blocking_dirty_files"] == []
        assert chk["ignored_dirty_files"] == ["other/unrelated.ts", "scratch/notes.ts"]

        # status reports 0 blocking dirty files and 2 ignored dirty files
        code, st = sg(repo, ["status"])
        assert code == 0
        assert st["dirty_files"] == 0
        assert st["ignored_dirty_files"] == 2

        # review-packet succeeds, lists ONLY committed phase file in Changed files, and notes Shared Worktree Context
        code, pkt = sg(repo, ["review-packet", "phase-1"])
        assert code == 0
        assert pkt["changed_files"] == 1
        assert pkt["ignored_dirty_files"] == ["other/unrelated.ts", "scratch/notes.ts"]
        packet_text = (repo / pkt["packet_file"]).read_text()
        assert "Shared Worktree Context" in packet_text
        assert "`other/unrelated.ts`" in packet_text
        assert "`scratch/notes.ts`" in packet_text
        # Changed files section lists src/widget.ts, not unrelated files
        changed_section = packet_text.split("Changed files (1):", 1)[1].split("Spec doc:", 1)[0]
        assert "`src/widget.ts`" in changed_section
        assert "unrelated.ts" not in changed_section

        # accept-review + close-phase succeed while unrelated dirty files stay untouched
        review_path = repo / pkt["expected_review_json"]
        review_path.write_text(json.dumps({
            "phase_id": "phase-1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["src/widget.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [],
            "summary": "Clean.",
        }))
        assert sg(repo, ["accept-review", "phase-1", str(review_path)])[0] == 0
        code, closed = sg(repo, ["close-phase", "phase-1"])
        assert code == 0
        assert closed["next_phase"] == "phase-2"
        assert closed["ignored_dirty_files"] == ["other/unrelated.ts", "scratch/notes.ts"]

        # Unrelated dirty files were never altered
        assert "user wip" in (repo / "other" / "unrelated.ts").read_text()
        assert "FakeSym" in (repo / "scratch" / "notes.ts").read_text()

    def test_baseline_dirty_modified_further_blocks_until_acknowledged(self, repo: Path):
        """If a pre-existing dirty file changes after start-phase, baseline fingerprint rejects silent ignore."""
        (repo / "notes.md").write_text("initial scratch\n")
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Phase 1"}],
            }]
        })
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "src").mkdir()
        (repo / "src" / "a.ts").write_text("export const a = 1;\n")
        _git(repo, "add", "src/a.ts")
        _git(repo, "commit", "-q", "-m", "add a")
        assert sg(repo, ["check-phase", "p1"])[0] == 0

        # Another edit changes notes.md fingerprint after start-phase
        (repo / "notes.md").write_text("modified scratch\n")
        code, pkt_fail = sg(repo, ["review-packet", "p1"])
        assert code == 1
        assert pkt_fail["dirty_files"] == ["notes.md"]
        assert pkt_fail["modified_since_baseline"] == ["notes.md"]
        assert "ignore-dirty" in pkt_fail["hint"]

        # Explicitly registering unrelated path unblocks review-packet even across ongoing edits
        code, ig = sg(repo, ["ignore-dirty", "notes.md"])
        assert code == 0
        assert ig["blocking_dirty_files"] == []
        assert ig["ignored_dirty_files"] == ["notes.md"]

        (repo / "notes.md").write_text("modified a third time by sibling agent\n")
        code, pkt_ok = sg(repo, ["review-packet", "p1"])
        assert code == 0
        assert pkt_ok["ignored_dirty_files"] == ["notes.md"]

    def test_concurrent_unrelated_dirty_files_ignore_dirty_and_one_shot_flag(self, repo: Path):
        """Mid-phase unrelated dirty files block by default, then unblock with explicit path/glob."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Add core feature"}],
            }]
        })
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "src").mkdir()
        (repo / "src" / "core.ts").write_text("export const core = 1;\n")
        _git(repo, "add", "src/core.ts")
        _git(repo, "commit", "-q", "-m", "add core")
        assert sg(repo, ["check-phase", "p1"])[0] == 0

        # Sibling agent dirties an unrelated subtree mid-phase
        (repo / "billing").mkdir()
        (repo / "billing" / "invoice.ts").write_text("export const wip = true;\n")

        # Blocked by default
        code, fail_out = sg(repo, ["review-packet", "p1"])
        assert code == 1
        assert fail_out["dirty_files"] == ["billing/invoice.ts"]

        # Catch-all globs are strictly rejected
        for bad_glob in ["*", "**", "**/*", ".", "../outside.ts"]:
            assert sg(repo, ["ignore-dirty", bad_glob])[0] == 2
            assert sg(repo, ["review-packet", "p1", "--ignore-dirty", bad_glob])[0] == 2

        # One-shot --ignore-dirty works for review-packet & close-phase
        code, pkt = sg(repo, ["review-packet", "p1", "--ignore-dirty", "billing/**"])
        assert code == 0
        assert pkt["ignored_dirty_files"] == ["billing/invoice.ts"]

        review_path = repo / pkt["expected_review_json"]
        review_path.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["src/core.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [],
            "summary": "Clean.",
        }))
        assert sg(repo, ["accept-review", "p1", str(review_path)])[0] == 0

        # Without flag or persisted rule, close-phase still blocks
        assert sg(repo, ["close-phase", "p1"])[0] == 1
        # With persisted ignore-dirty, close-phase passes
        assert sg(repo, ["ignore-dirty", "billing/**"])[0] == 0
        code, closed = sg(repo, ["close-phase", "p1"])
        assert code == 0
        assert closed["ignored_dirty_files"] == ["billing/invoice.ts"]

    def test_protected_phase_files_and_counterparts_can_never_be_ignored(self, repo: Path):
        """Dirty files in git diff start_sha..HEAD or counterpart_files ALWAYS block even with ignore-dirty."""
        (repo / "src").mkdir()
        (repo / "src" / "seam.ts").write_text("export const seam = 1;\n")
        _git(repo, "add", "src/seam.ts")
        _git(repo, "commit", "-q", "-m", "add seam")

        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{
                    "id": "REQ-1",
                    "summary": "Touch feature with seam counterpart",
                    "counterpart_files": ["src/seam.ts"],
                }],
            }]
        })
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "src" / "feature.ts").write_text("export const f = 1;\n")
        _git(repo, "add", "src/feature.ts")
        _git(repo, "commit", "-q", "-m", "add feature")
        assert sg(repo, ["check-phase", "p1"])[0] == 0

        # 1. Dirty committed phase file cannot be ignored
        (repo / "src" / "feature.ts").write_text("export const f = 2; // uncommitted edit\n")
        code, ig_fail = sg(repo, ["ignore-dirty", "src/feature.ts"])
        assert code == 1
        assert "src/feature.ts" in ig_fail["protected_dirty_files"]
        code, pkt_fail = sg(repo, ["review-packet", "p1", "--ignore-dirty", "src/feature.ts"])
        assert code == 1
        assert pkt_fail["protected_dirty_files"] == ["src/feature.ts"]

        # Restore feature.ts, now dirty counterpart_file src/seam.ts
        _git(repo, "checkout", "--", "src/feature.ts")
        (repo / "src" / "seam.ts").write_text("export const seam = 999;\n")
        code, ig_fail2 = sg(repo, ["ignore-dirty", "src/seam.ts"])
        assert code == 1
        assert "src/seam.ts" in ig_fail2["protected_dirty_files"]
        code, pkt_fail2 = sg(repo, ["review-packet", "p1", "--ignore-dirty", "src/**"])
        assert code == 1
        assert pkt_fail2["protected_dirty_files"] == ["src/seam.ts"]

    def test_untracked_ignored_file_cannot_fake_must_define_or_bypass_via_post_check_ignore(self, repo: Path):
        """An untracked file cannot satisfy must_define via ignore-dirty, even if ignored after check-phase."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{
                    "id": "REQ-1",
                    "summary": "Define realSymbol in committed production file",
                    "must_define": ["export function realSymbol"],
                }],
            }]
        })
        assert sg(repo, ["init", "demo", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        # Commit a file without realSymbol, leave realSymbol in an UNTRACKED file
        (repo / "src").mkdir()
        (repo / "src" / "stub.ts").write_text("export const x = 1;\n")
        _git(repo, "add", "src/stub.ts")
        _git(repo, "commit", "-q", "-m", "commit stub")
        (repo / "src" / "uncommitted.ts").write_text("export function realSymbol() { return 1; }\n")

        # check-phase passes on working tree, but records checked_clean=False because uncommitted.ts is unignored
        code, chk1 = sg(repo, ["check-phase", "p1"])
        assert code == 0
        assert chk1["blocking_dirty_files"] == ["src/uncommitted.ts"]

        # Attempting to ignore src/uncommitted.ts AFTER check-phase MUST NOT let review-packet pass!
        assert sg(repo, ["ignore-dirty", "src/uncommitted.ts"])[0] == 0
        code, pkt_fail = sg(repo, ["review-packet", "p1"])
        assert code == 1
        assert "unignored dirty files" in pkt_fail["error"]

        # Re-running check-phase now excludes ignored untracked src/uncommitted.ts -> must_define FAILS!
        code, chk2 = sg(repo, ["check-phase", "p1"])
        assert code == 1
        assert any(f["check"] == "must_define" for f in chk2["failures"])

    def test_manifest_ignore_dirty_globs_validation(self, repo: Path):
        mp_bad = _write_manifest(repo, {
            "ignore_dirty_globs": ["**"],
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Test"}],
            }],
        })
        code, out = sg(repo, ["validate-manifest", str(mp_bad)])
        assert code == 1
        assert any("ignore_dirty_globs" in e for e in out["errors"])

        mp_ok = _write_manifest(repo, {
            "ignore_dirty_globs": ["local-notes/**"],
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Test"}],
            }],
        })
        assert sg(repo, ["validate-manifest", str(mp_ok)])[0] == 0

    def test_plan_selection_flag_and_env_var_plus_concurrent_plan_warning(self, repo: Path):
        """--plan and SPECGATE_PLAN isolate multiple plans in one checkout; init warns on concurrent active plans."""
        mp_a = _write_manifest(repo, {
            "phases": [{
                "id": "p-a",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-A", "summary": "Plan A"}],
            }]
        }, rel=".specgate/plan-a/contracts.json")
        mp_b = _write_manifest(repo, {
            "phases": [{
                "id": "p-b",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-B", "summary": "Plan B"}],
            }]
        }, rel=".specgate/plan-b/contracts.json")

        code, init_a = sg(repo, ["init", "plan-a", "--manifest", str(mp_a)])
        assert code == 0
        assert init_a["concurrent_active_plans"] == []
        assert sg(repo, ["start-phase", "p-a", "--plan", "plan-a"])[0] == 0

        # Initializing plan-b while plan-a is unfinished warns and suggests git worktree / --plan
        code, init_b = sg(repo, ["init", "plan-b", "--manifest", str(mp_b)])
        assert code == 0
        assert init_b["concurrent_active_plans"] == ["plan-a"]
        assert init_b["active_plan_preserved"] is True
        assert any("git worktree" in w and "SPECGATE_PLAN=plan-b" in w for w in init_b["warnings"])

        # .specgate/active-plan stays on unfinished plan-a unless --set-active is passed
        code, st_def = sg(repo, ["status"])
        assert code == 0
        assert st_def["plan_name"] == "plan-a"

        # --plan (both positions) and SPECGATE_PLAN target plan-b explicitly
        code, st_top = sg(repo, ["--plan", "plan-b", "status"])
        assert code == 0
        assert st_top["plan_name"] == "plan-b"
        assert st_top["phases"][0]["id"] == "p-b"

        code, st_sub = sg(repo, ["status", "--plan", "plan-b"])
        assert code == 0
        assert st_sub["plan_name"] == "plan-b"

        env = dict(os.environ)
        env["SPECGATE_PLAN"] = "plan-b"
        code, st_env = sg(repo, ["status"], env=env)
        assert code == 0
        assert st_env["plan_name"] == "plan-b"
        # Subcommand operations work cleanly against plan-a via --plan
        assert sg(repo, ["check-phase", "p-a", "--plan", "plan-a"])[0] == 0
        code, pkt = sg(repo, ["review-packet", "p-a", "--plan", "plan-a"])
        assert code == 0
        assert "plan-a" in pkt["packet_file"]


class TestFeedbackImprovements:
    def test_closed_phase_status_uses_end_sha_and_markdown_summary(self, repo: Path):
        """Closed phases MUST keep mechanical_pass/review_pass=True after HEAD moves forward; --markdown emits table."""
        _write_manifest(repo, {
            "phases": [
                {
                    "id": "phase-1",
                    "strict_gate_cmd": "true",
                    "requirements": [{"id": "REQ-1", "summary": "First phase"}],
                },
                {
                    "id": "phase-2",
                    "strict_gate_cmd": "true",
                    "requirements": [{"id": "REQ-2", "summary": "Second phase"}],
                },
            ]
        })
        assert sg(repo, ["init", "p", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "phase-1"])[0] == 0
        (repo / "a.txt").write_text("v1\n")
        _git(repo, "add", "a.txt")
        _git(repo, "commit", "-q", "-m", "p1")
        assert sg(repo, ["check-phase", "phase-1"])[0] == 0
        code, pkt = sg(repo, ["review-packet", "phase-1"])
        assert code == 0
        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "phase-1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "score": 4.9,
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["a.txt:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [],
            "summary": "Clean.",
        }))
        assert sg(repo, ["accept-review", "phase-1", str(rev)])[0] == 0
        assert sg(repo, ["close-phase", "phase-1"])[0] == 0

        # Advance HEAD in phase-2
        assert sg(repo, ["start-phase", "phase-2"])[0] == 0
        (repo / "b.txt").write_text("v2\n")
        _git(repo, "add", "b.txt")
        _git(repo, "commit", "-q", "-m", "p2")

        code, st = sg(repo, ["status"])
        assert code == 0
        p1 = st["phases"][0]
        assert p1["status"] == "closed"
        assert p1["mechanical_pass"] is True
        assert p1["review_pass"] is True
        assert p1["end_sha"] == pkt["reviewed_sha"]

        r_md = subprocess.run(
            ["python3", str(SG_PY), "status", "--markdown"],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert r_md.returncode == 0
        assert "| `phase-1` | closed |" in r_md.stdout
        assert "| 4.9 |" in r_md.stdout

    def test_init_excludes_specgate_in_git_info_exclude_and_worktree(self, repo: Path, tmp_path: Path):
        """sg.py init adds .specgate/ to git info/exclude (worktree-safe) without touching .gitignore."""
        mp = _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Demo"}],
            }]
        })
        code, init_out = sg(repo, ["init", "demo", "--manifest", str(mp)])
        assert code == 0
        assert init_out["git_excluded"] is True
        assert not (repo / ".gitignore").exists()
        assert ".specgate/" not in _git(repo, "status", "--porcelain")

        # Also works in a git worktree where .git is a file
        wt = tmp_path / "wt-demo"
        _git(repo, "worktree", "add", "-q", "-b", "wt-branch", str(wt))
        mp_wt = _write_manifest(wt, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Demo"}],
            }]
        })
        code_wt, init_wt = sg(wt, ["init", "wt-demo", "--manifest", str(mp_wt)])
        assert code_wt == 0
        assert init_wt["git_excluded"] is True
        assert ".specgate/" not in _git(wt, "status", "--porcelain")

    def test_compile_markdown_preserves_summary_min_occurrences_and_ignore_dirty(self, repo: Path):
        plan = repo / "plan.md"
        plan.write_text(
            "# Full Plan\n"
            "- Ignore-Dirty: `ui/pnpm-lock.yaml`, `notes.md`\n\n"
            "## Phase p1: Core\n"
            "- Mode: direct\n"
            "- Gate: `true`\n"
            "- Max-Files: 18\n\n"
            "### REQ-1: Short title\n"
            "- Summary: `Foo` MUST validate `Bar` before returning.\n"
            "- Consume: `Foo` (>=1 file, min_occurrences: 3)\n"
        )
        code, out = sg(repo, ["compile-manifest", "plan.md", "--no-vale"])
        assert code == 0
        assert out["warnings"] == []  # 18 is within direct-phase cap
        compiled = json.loads((repo / ".specgate/contracts.json").read_text())
        assert compiled["ignore_dirty_globs"] == ["ui/pnpm-lock.yaml", "notes.md"]
        req = compiled["phases"][0]["requirements"][0]
        assert req["summary"] == "`Foo` MUST validate `Bar` before returning."
        assert req["must_consume_in_non_test"][0]["min_occurrences"] == 3

    def test_check_phase_dedupes_verify_cmd_and_detects_tool_dirty_churn(self, repo: Path):
        """Identical verify_cmd runs once; files dirtied by gate command are caught immediately."""
        counter = repo / ".specgate" / "count.txt"
        counter.parent.mkdir(parents=True, exist_ok=True)
        vcmd = f"python3 -c \"from pathlib import Path; p=Path('{counter}'); p.write_text(str(int(p.read_text())+1 if p.exists() else 1))\""
        (repo / "lock.yaml").write_text("v1\n")
        _git(repo, "add", "lock.yaml")
        _git(repo, "commit", "-q", "-m", "add lockfile")

        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "python3 -c \"from pathlib import Path; Path('lock.yaml').write_text('v2\\n')\"",
                "requirements": [
                    {"id": "REQ-1", "summary": "One", "verify_cmd": vcmd},
                    {"id": "REQ-2", "summary": "Two", "verify_cmd": vcmd},
                    {"id": "REQ-3", "summary": "Three", "verify_cmd": vcmd},
                ],
            }]
        })
        assert sg(repo, ["init", "dedupe", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        code, out = sg(repo, ["check-phase", "p1"])
        assert code == 0
        assert counter.read_text().strip() == "1"
        assert "lock.yaml" in out["blocking_dirty_files"]
        assert any(w.get("check") == "tool_dirty_churn" for w in out["warnings"])

    def test_accept_review_failure_emits_blocking_findings_and_caps_inline_sweep(self, repo: Path):
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Guard calls"}],
            }]
        })
        assert sg(repo, ["init", "sweep", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "src").mkdir()
        (repo / "src" / "a.ts").write_text("\n".join(f"commands.call{i}()" for i in range(8)) + "\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "add 8 calls")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code, pkt = sg(repo, ["review-packet", "p1"])
        assert code == 0
        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["src/a.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "F1",
                "severity": "high",
                "category": "bug",
                "file": "src/a.ts:1",
                "issue": "Unguarded command call",
                "recommendation": "Guard all calls",
                "sibling_pattern": r"commands\.call\d+\(",
                "scope_paths": ["src/"],
            }],
            "summary": "High finding.",
        }))
        code, acc = sg(repo, ["accept-review", "p1", str(rev)])
        assert code == 1
        assert acc["blocking_findings"] == [{
            "id": "F1",
            "severity": "high",
            "file": "src/a.ts:1",
            "issue": "Unguarded command call",
            "recommendation": "Guard all calls",
            "sibling_hits": 8,
        }]
        assert acc["sibling_sweep"][0]["match_count"] == 8
        assert len(acc["sibling_sweep"][0]["matches"]) == 5
        assert acc["sibling_sweep"][0]["matches_truncated"] is True
        full_sweep = json.loads((repo / acc["sibling_sweep_file"]).read_text())
        assert len(full_sweep[0]["matches"]) == 8

    def test_start_phase_emits_contract_checklist(self, repo: Path):
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{
                    "id": "REQ-1",
                    "summary": "Emit seam checklist upfront",
                    "must_define": ["MySym"],
                    "must_consume_in_non_test": [{"symbol": "MySym", "min_files": 2}],
                    "must_not_exist": [{"pattern": "LegacyCall"}],
                    "counterpart_files": ["src/a.ts", "src/b.ts"],
                    "counterparts": ["a.ts and b.ts share schema"],
                    "negative_boundaries": ["Do not mutate unrelated rows"],
                }],
            }]
        })
        assert sg(repo, ["init", "cl", "--manifest", ".specgate/contracts.json"])[0] == 0
        code, out = sg(repo, ["start-phase", "p1"])
        assert code == 0
        assert len(out["checklist"]) == 1
        item = out["checklist"][0]
        assert item["id"] == "REQ-1"
        assert item["must_define"] == ["MySym"]
        assert item["must_not_exist"] == ["LegacyCall"]
        assert item["counterpart_files"] == ["src/a.ts", "src/b.ts"]
        assert item["negative_boundaries"] == ["Do not mutate unrelated rows"]

    def test_check_phase_generic_error_excerpt_ignores_warning_flood_and_writes_log(self, repo: Path):
        """Generic warning lines on stderr MUST NOT hide real stdout failures; full log saved on disk."""
        fail_cmd = (
            "python3 -c \""
            "import sys; "
            "print('--- FAIL: TestWidget (0.01s)'); "
            "print('    widget_test.go:42: expected 2, got 1'); "
            "print('FAIL\\tpkg/widget\\t0.02s'); "
            "[print(f'tool: warning: benign line {i}', file=sys.stderr) for i in range(35)]; "
            "sys.exit(1)\""
        )
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": fail_cmd,
                "requirements": [{"id": "REQ-1", "summary": "Test error excerpt"}],
            }]
        })
        assert sg(repo, ["init", "errlog", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        code, out = sg(repo, ["check-phase", "p1"])
        assert code == 1
        f0 = out["failures"][0]
        assert "--- FAIL: TestWidget" in f0["output_tail"]
        assert "widget_test.go:42: expected 2, got 1" in f0["output_tail"]
        assert "benign line 34" not in f0["output_tail"]
        log_file = repo / f0["log_file"]
        assert log_file.exists()
        assert "benign line 34" in log_file.read_text()

    def test_blast_radius_excludes_static_assets(self, repo: Path):
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "max_files": 2,
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Vendor fonts"}],
            }]
        })
        assert sg(repo, ["init", "assets", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "fonts").mkdir()
        for i in range(5):
            (repo / "fonts" / f"font-{i}.woff2").write_bytes(b"woff2")
        (repo / "fonts" / "LICENSE").write_text("OFL\n")
        (repo / "app.ts").write_text("export const x = 1;\n")
        _git(repo, "add", "fonts/", "app.ts")
        _git(repo, "commit", "-q", "-m", "add fonts and app.ts")
        code, out = sg(repo, ["check-phase", "p1"])
        assert code == 0
        assert out["changed_non_test_files"] == 1
        assert out["changed_asset_files"] == 6
        assert out["checks"]["blast_radius"]["within_cap"] is True
        assert not any(w.get("check") == "blast_radius" for w in out["warnings"])

    def test_test_harness_notes_forbid_pattern_and_unprocessed_review_warning(self, repo: Path):
        plan = repo / "plan.md"
        plan.write_text(
            "# Harness Plan\n"
            "- Test-Harness: ui/src tests use lightweight MiniDom without jsdom\n\n"
            "## Phase p1: Core\n"
            "- Mode: direct\n"
            "- Gate: `true`\n\n"
            "### REQ-1: No stale filter\n"
            "- Forbid-Pattern: `OLD_IDS\\.filter` in `src/`\n"
        )
        code, _ = sg(repo, ["compile-manifest", "plan.md", "--no-vale"])
        assert code == 0
        compiled = json.loads((repo / ".specgate/contracts.json").read_text())
        assert compiled["test_harness_notes"] == ["ui/src tests use lightweight MiniDom without jsdom"]
        assert compiled["phases"][0]["requirements"][0]["must_not_exist"][0]["pattern"] == r"OLD_IDS\.filter"

        assert sg(repo, ["init", "hn", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "src").mkdir()
        (repo / "src" / "a.ts").write_text("export const ok = 1;\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "c1")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code, pkt1 = sg(repo, ["review-packet", "p1"])
        assert code == 0
        pkt_text = (repo / pkt1["packet_file"]).read_text()
        assert "## Test Harness Constraints" in pkt_text
        assert "lightweight MiniDom without jsdom" in pkt_text

        # Simulate reviewer writing report for c1, then agent committing c2 WITHOUT calling accept-review
        rev = repo / pkt1["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt1["contract_hash"],
            "reviewed_sha": pkt1["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["src/a.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{"id": "F1", "severity": "high", "issue": "Bug", "file": "src/a.ts:1"}],
            "summary": "Needs fix.",
        }))
        (repo / "src" / "a.ts").write_text("export const ok = 2;\n")
        _git(repo, "add", "src/a.ts")
        _git(repo, "commit", "-q", "-m", "c2")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code, pkt2 = sg(repo, ["review-packet", "p1"])
        assert code == 0
        assert any(w.get("check") == "unprocessed_review" for w in pkt2["warnings"])
        skipped = json.loads(rev.read_text())
        skipped["findings"][0]["severity"] = "HiGh"
        for version in (3, 4):
            skipped["reviewed_sha"] = _git(repo, "rev-parse", "HEAD")
            rev.write_text(json.dumps(skipped))
            (repo / "src/a.ts").write_text(f"export const ok = {version};\n")
            _git(repo, "commit", "-qam", "another attempt")
            assert sg(repo, ["check-phase", "p1"])[0] == 0
            code, result = sg(repo, ["review-packet", "p1"])
        assert code == 1 and result["progress"]["persistent"] == ["src/a.ts:Bug"]

    def test_review_packet_delta_context_on_fix_cycle_and_rebase_fallback(self, repo: Path):
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Fix race condition"}],
            }]
        })
        assert sg(repo, ["init", "delta", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "a.ts").write_text("export const a = 1;\n")
        (repo / "b.ts").write_text("export const b = 1;\n")
        _git(repo, "add", "a.ts", "b.ts")
        _git(repo, "commit", "-q", "-m", "r1")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code, pkt1 = sg(repo, ["review-packet", "p1"])
        assert code == 0
        assert "delta_from_sha" not in pkt1

        rev = repo / pkt1["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt1["contract_hash"],
            "reviewed_sha": pkt1["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PARTIAL", "evidence": "a.ts:1"}],
            "findings": [{
                "id": "F1",
                "severity": "high",
                "file": "a.ts:1",
                "issue": "Missing race token check",
                "recommendation": "Check token",
            }],
            "summary": "Race found.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 1

        # Fix only a.ts in round 2
        (repo / "a.ts").write_text("export const a = 2;\n")
        _git(repo, "add", "a.ts")
        _git(repo, "commit", "-q", "-m", "r2 fix")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code, pkt2 = sg(repo, ["review-packet", "p1"])
        assert code == 0
        assert pkt2["delta_from_sha"] == pkt1["reviewed_sha"]
        assert pkt2["delta_changed_files"] == 1
        pkt2_text = (repo / pkt2["packet_file"]).read_text()
        assert "## Fix-Cycle Delta Context" in pkt2_text
        assert f"git diff {pkt1['reviewed_sha']}..{pkt2['reviewed_sha']}" in pkt2_text
        assert "Missing race token check" in pkt2_text
        assert "`a.ts`" in pkt2_text

    def test_ansi_warning_flood_and_pre_fail_compiler_errors_and_additive_asset_globs(self, repo: Path):
        fail_cmd = (
            "python3 -c \""
            "import sys; "
            "print('pkg/a.go:10:2: undefined: Foo'); "
            "print('pkg/a.go:12:5: too many arguments'); "
            "print('FAIL\\tpkg/a [build failed]'); "
            "[print(f'\\x1b[33mwarning:\\x1b[0m noisy line {i}', file=sys.stderr) for i in range(30)]; "
            "sys.exit(1)\""
        )
        _write_manifest(repo, {
            "asset_globs": ["generated/**"],
            "phases": [{
                "id": "p1",
                "max_files": 1,
                "strict_gate_cmd": fail_cmd,
                "requirements": [{"id": "REQ-1", "summary": "Verify excerpt and additive asset globs"}],
            }]
        })
        assert sg(repo, ["init", "ansi", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "generated").mkdir()
        (repo / "generated" / "models.ts").write_text("// gen\n")
        (repo / "font.woff2").write_bytes(b"w")
        (repo / "app.ts").write_text("export const x = 1;\n")
        _git(repo, "add", "generated/", "font.woff2", "app.ts")
        _git(repo, "commit", "-q", "-m", "add files")
        code, out = sg(repo, ["check-phase", "p1"])
        assert code == 1
        tail = out["failures"][0]["output_tail"]
        assert "pkg/a.go:10:2: undefined: Foo" in tail
        assert "pkg/a.go:12:5: too many arguments" in tail
        assert "noisy line 29" not in tail
        # Both custom generated/** AND default *.woff2 excluded from blast_radius
        assert out["changed_non_test_files"] == 1
        assert out["changed_asset_files"] == 2

    def test_no_trickle_fix_gate_ack_untouched_and_same_head_unprocessed_block(self, repo: Path):
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Fix both files"}],
            }]
        })
        assert sg(repo, ["init", "trickle", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "a.ts").write_text("export const a = 1;\n")
        (repo / "b.ts").write_text("export const b = 1;\n")
        _git(repo, "add", "a.ts", "b.ts")
        _git(repo, "commit", "-q", "-m", "r1")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code, pkt1 = sg(repo, ["review-packet", "p1"])
        assert code == 0

        rev = repo / pkt1["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt1["contract_hash"],
            "reviewed_sha": pkt1["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PARTIAL", "evidence": "a.ts:1"}],
            "findings": [
                {"id": "F1", "severity": "high", "file": "a.ts:1", "issue": "Bug A", "recommendation": "Fix A"},
                {"id": "F2", "severity": "high", "file": "b.ts:1", "issue": "Bug B", "recommendation": "Fix B"},
            ],
            "summary": "Two highs.",
        }))
        # Same-HEAD re-run of review-packet before accept-review MUST hard-fail
        code_same, _ = sg(repo, ["review-packet", "p1"])
        assert code_same == 1

        code_acc, acc = sg(repo, ["accept-review", "p1", str(rev)])
        assert code_acc == 1
        assert acc["blocking_findings"][0]["recommendation"] == "Fix A"

        # Trickle-fix only a.ts (leave b.ts untouched) -> review-packet MUST hard-fail
        (repo / "a.ts").write_text("export const a = 2;\n")
        _git(repo, "add", "a.ts")
        _git(repo, "commit", "-q", "-m", "fix only a")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code_blk, blk = sg(repo, ["review-packet", "p1"])
        assert code_blk == 1
        assert [f["id"] for f in blk["untouched_findings"]] == ["F2"]

        # Explicit --ack-untouched unblocks and injects rationale into packet for reviewer verification
        code_ack, pkt2 = sg(repo, ["review-packet", "p1", "--ack-untouched", "F2=Fixed via shared helper in a.ts"])
        assert code_ack == 0
        pkt2_text = (repo / pkt2["packet_file"]).read_text()
        assert "Fixed via shared helper in a.ts" in pkt2_text

    def test_cycle_3_pivot_warning_and_hard_circuit_breaker_with_force_cycle(self, repo: Path):
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Converge cleanly"}],
            }]
        })
        assert sg(repo, ["init", "cb", "--manifest", ".specgate/contracts.json", "--max-fix-cycles", "3"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "a.ts").write_text("export const a = 0;\n")
        _git(repo, "add", "a.ts")
        _git(repo, "commit", "-q", "-m", "c0")

        for i in range(1, 5):
            (repo / "a.ts").write_text(f"export const a = {i};\n")
            _git(repo, "add", "a.ts")
            _git(repo, "commit", "-q", "-m", f"c{i}")
            assert sg(repo, ["check-phase", "p1"])[0] == 0
            code_p, pkt = sg(repo, ["review-packet", "p1"])
            if i == 4:
                assert code_p == 1 and pkt["progress"]["persistent"] == ["req:REQ-1"]
                code_p, pkt = sg(repo, ["review-packet", "p1", "--force-cycle"])
            assert code_p == 0
            rev = repo / pkt["expected_review_json"]
            rev.write_text(json.dumps({
                "phase_id": "p1",
                "contract_hash": pkt["contract_hash"],
                "reviewed_sha": pkt["reviewed_sha"],
                "traceability": [{"req_id": "REQ-1", "status": "PARTIAL", "evidence": "a.ts:1"}],
                "findings": [{"id": "F1", "severity": "high", "file": "a.ts:1", "issue": f"Still broken {i}", "recommendation": "Fix root cause"}],
                "summary": "Failing.",
            }))
            code_a, acc = sg(repo, ["accept-review", "p1", str(rev)])
            assert code_a == 1
            if i == 3:
                assert "pivot_warning" in acc
                assert "a.ts" in acc["repeat_files"]
            if i == 4:
                assert acc["escalate_to_user"] is True
                assert "escalation_hint" in acc

        # Cycle 4 > max_fix_cycles=3 -> review-packet MUST hard-stop unless --force-cycle
        (repo / "a.ts").write_text("export const a = 99;\n")
        _git(repo, "add", "a.ts")
        _git(repo, "commit", "-q", "-m", "c5")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code_stop, stop = sg(repo, ["review-packet", "p1"])
        assert code_stop == 1
        assert stop["escalate_to_user"] is True
        assert "a.ts" in stop["repeat_files"]

        # --force-cycle unblocks after user approval
        code_force, _ = sg(repo, ["review-packet", "p1", "--force-cycle"])
        assert code_force == 0

    def test_dead_code_marker_catches_bare_void_var_without_false_positives(self, repo: Path):
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "No hollow void var silencers"}],
            }]
        })
        assert sg(repo, ["init", "voidchk", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        # Valid uses: void asyncFn(); void 0; type T = void;
        (repo / "ok.ts").write_text(
            "type T = void;\n"
            "export function run(fn: () => Promise<void>) { void fn(); return void 0; }\n"
        )
        _git(repo, "add", "ok.ts")
        _git(repo, "commit", "-q", "-m", "valid void uses")
        assert sg(repo, ["check-phase", "p1"])[0] == 0

        # Hollow unused-variable silencer: void clampedTopPaths;
        (repo / "bad.ts").write_text("export function f(x: number) { void x; }\n")
        _git(repo, "add", "bad.ts")
        _git(repo, "commit", "-q", "-m", "add hollow void x")
        code, out = sg(repo, ["check-phase", "p1"])
        assert code == 1
        assert any(f["check"] == "dead_code_markers" for f in out["failures"])

    def test_cwd_flag_and_review_packet_working_directory_in_worktree(self, repo: Path, tmp_path: Path):
        """sg.py -C/--cwd works before or after subcommand and review-packet embeds absolute Working directory."""
        wt = tmp_path / "wt-cwd"
        _git(repo, "worktree", "add", "-q", "-b", "wt-cwd-branch", str(wt))
        mp = _write_manifest(wt, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Worktree cwd test"}],
            }]
        })
        # Invoke sg.py from the MAIN repo using -C <worktree> (before and after subcommand)
        code_init, init_out = sg(repo, ["-C", str(wt), "init", "wtplan", "--manifest", str(mp)])
        assert code_init == 0
        assert init_out["plan_name"] == "wtplan"
        assert sg(repo, ["start-phase", "p1", "--cwd", str(wt)])[0] == 0
        (wt / "f.ts").write_text("export const v = 1;\n")
        _git(wt, "add", "f.ts")
        _git(wt, "commit", "-q", "-m", "wt commit")
        assert sg(repo, ["-C", str(wt), "check-phase", "p1"])[0] == 0
        code_pkt, pkt = sg(repo, ["review-packet", "p1", "-C", str(wt)])
        assert code_pkt == 0
        pkt_text = (wt / pkt["packet_file"]).read_text()
        assert f"Working directory: `{wt.resolve()}`" in pkt_text

    def test_actionable_keys_appear_first_in_stdout_json(self, repo: Path):
        """failures/blocking_findings/checklist MUST appear before verbose dirty-file/sweep keys."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "false",
                "requirements": [{"id": "REQ-1", "summary": "Key order check"}],
            }]
        })
        assert sg(repo, ["init", "ko", "--manifest", ".specgate/contracts.json"])[0] == 0
        _, st = sg(repo, ["start-phase", "p1"])
        st_keys = list(st.keys())
        assert st_keys.index("checklist") < st_keys.index("baseline_dirty_files")

        _, chk = sg(repo, ["check-phase", "p1"])
        chk_keys = list(chk.keys())
        assert chk_keys.index("failures") < chk_keys.index("ignored_dirty_files")
        assert chk_keys.index("failures") < chk_keys.index("checks")

    def test_gate_sha_placeholders_stale_manifest_gate_summary_and_deferred_mediums(self, repo: Path):
        """{base_sha}/{start_sha} expand in Gate:, stale plan warns, gate summary enters review-packet, and deferred mediums show in status --markdown."""
        plan = repo / "plan.md"
        plan.write_text(
            "# Placeholder Plan\n\n"
            "## Phase p1: Core\n"
            "- Mode: direct\n"
            "- Gate: `python3 -c \"assert len('{base_sha}') == 40 and len('{start_sha}') == 40\"`\n\n"
            "### REQ-1: Verify placeholders and summary\n"
        )
        assert sg(repo, ["compile-manifest", "plan.md", "--no-vale"])[0] == 0
        assert sg(repo, ["init", "ph", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "a.ts").write_text("export const x = 1;\n")
        _git(repo, "add", "a.ts")
        _git(repo, "commit", "-q", "-m", "c1")

        # Edit plan.md without recompiling -> stale_manifest warning emitted, placeholders still expand cleanly
        plan.write_text(plan.read_text() + "\n<!-- prose note -->\n")
        _git(repo, "add", "plan.md")
        _git(repo, "commit", "-q", "-m", "edit plan without recompile")
        code_chk, chk = sg(repo, ["check-phase", "p1"])
        assert code_chk == 0
        assert any(w.get("check") == "stale_manifest" for w in chk["warnings"])

        # review-packet embeds Verified Mechanical Gate (at HEAD)
        code_pkt, pkt = sg(repo, ["review-packet", "p1"])
        assert code_pkt == 0
        pkt_text = (repo / pkt["packet_file"]).read_text()
        assert "## Verified Mechanical Gate (at HEAD)" in pkt_text

        # Accept with 1 non-blocking medium finding -> close -> status --markdown lists it under Deferred Findings
        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "score": 4.7,
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["a.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "F1",
                "severity": "medium",
                "file": "a.ts:1",
                "issue": "Add explicit timeout",
                "recommendation": "Set 30s timeout",
            }],
            "summary": "1 medium.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 0
        assert sg(repo, ["close-phase", "p1"])[0] == 0

        r_md = subprocess.run(
            ["python3", str(SG_PY), "status", "--markdown"],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert r_md.returncode == 0
        assert "#### Deferred Findings (Accepted Medium)" in r_md.stdout
        assert "Add explicit timeout" in r_md.stdout

    def test_review_packet_economy_convention_guidance_and_test_sibling_sweep(self, repo: Path):
        """review-packet includes module E/subtraction/neighbor guidance and sibling_sweep covers test files for test findings."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Add guard"}],
            }]
        })
        assert sg(repo, ["init", "eco", "--manifest", ".specgate/contracts.json", "--max-medium", "0"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "src").mkdir()
        (repo / "src" / "guard.ts").write_text("export const ok = (x: number) => x > 0;\n")
        (repo / "src" / "a.test.ts").write_text("expect(mockFn).toHaveBeenCalledWith(1);\n")
        (repo / "src" / "b.test.ts").write_text("expect(mockFn).toHaveBeenCalledWith(2);\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "add guard and bloated mock tests")

        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code_pkt, pkt = sg(repo, ["review-packet", "p1"])
        assert code_pkt == 0
        pkt_text = (repo / pkt["packet_file"]).read_text()
        assert "Universal `C, S, U, E, T, A, P, D`" in pkt_text
        assert "1–2 untouched sibling source/test files" in pkt_text
        assert "Subtraction, convention & idiom audit" in pkt_text
        assert "simplicity | convention | idiom | perf" in pkt_text

        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "modules_applied": ["C", "S", "U", "E", "T", "A", "P", "D", "TS"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["src/guard.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "F1",
                "severity": "medium",
                "category": "test",
                "file": "src/a.test.ts:1",
                "issue": "T11 tautological mock wiring assertion instead of observable return value",
                "recommendation": "Assert ok(1) === true directly in existing table test",
                "sibling_pattern": r"toHaveBeenCalledWith\(",
                "scope_paths": ["src/"],
            }],
            "summary": "Tautological mock-wiring tests across suite.",
        }))
        code_acc, acc = sg(repo, ["accept-review", "p1", str(rev)])
        assert code_acc == 1
        assert acc["sibling_sweep"][0]["match_count"] == 2

    def test_five_run3_improvements_duration_carryforward_deferred_and_pretty_triage(self, repo: Path):
        """Verifies gate_duration_regression, carry_forward_invariants, scoped Verified Mechanical Gate, --pretty/stderr triage, and deferred Medium/Low ledger."""
        shared_gate = "python3 -c 'import os, time; time.sleep(float(os.environ.get(\"TEST_GATE_SLEEP\", \"0.15\")))'"
        _write_manifest(repo, {
            "phases": [
                {
                    "id": "p1",
                    "strict_gate_cmd": shared_gate,
                    "requirements": [{"id": "REQ-1", "summary": "Phase 1 lifecycle"}],
                },
                {
                    "id": "p2",
                    "strict_gate_cmd": shared_gate,
                    "requirements": [{"id": "REQ-2", "summary": "Phase 2 mock-oidc"}],
                },
            ]
        })
        assert sg(repo, ["init", "run3", "--manifest", ".specgate/contracts.json", "--max-medium", "2"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "up.go").write_text("package cmd\nfunc up() {}\n")
        _git(repo, "add", "up.go")
        _git(repo, "commit", "-q", "-m", "p1 r1")

        code_c1, chk1 = sg(repo, ["check-phase", "p1"])
        assert code_c1 == 0
        assert isinstance(chk1["gate_duration_sec"], float)
        _, pkt1 = sg(repo, ["review-packet", "p1"])
        rev1 = repo / pkt1["expected_review_json"]

        # R1 fails with F1 (high) + F2 (high) -> verify concise triage on stderr AND --pretty stdout
        rev1.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt1["contract_hash"],
            "reviewed_sha": pkt1["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["up.go:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [
                {
                    "id": "F1",
                    "severity": "high",
                    "category": "bug",
                    "file": "up.go:2",
                    "issue": "Detached rollback missing state.Save()",
                    "recommendation": "Persist state.Save() on rollback path",
                },
                {
                    "id": "F2",
                    "severity": "high",
                    "category": "race",
                    "file": "up.go:2",
                    "issue": "Foreground cleanup defer runs after save",
                    "recommendation": "Guard cleanup with sync.Once before state.Save()",
                },
            ],
            "summary": "2 lifecycle bugs.",
        }))
        r_rej = subprocess.run(
            ["python3", str(SG_PY), "accept-review", "p1", str(rev1)],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert r_rej.returncode == 1
        rej_json = json.loads(r_rej.stdout)
        assert len(rej_json["triage_summary"]) == 2
        assert "[HIGH] F1 up.go:2" in r_rej.stderr
        assert "[HIGH] F2 up.go:2" in r_rej.stderr
        assert list(rej_json.keys()).index("triage_summary") < list(rej_json.keys()).index("blocking_findings")

        # Fix R1 findings and pass R2 with 1 Medium + 1 Low
        (repo / "up.go").write_text("package cmd\nfunc up() { /* saved + sync.Once */ }\n")
        _git(repo, "add", "up.go")
        _git(repo, "commit", "-q", "-m", "p1 r2 fix")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        _, pkt1_r2 = sg(repo, ["review-packet", "p1"])
        rev1.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt1_r2["contract_hash"],
            "reviewed_sha": pkt1_r2["reviewed_sha"],
            "score": 4.6,
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["up.go:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [
                {
                    "id": "M1",
                    "severity": "medium",
                    "category": "bug",
                    "file": "up.go:2",
                    "issue": "Ambient ROX_API_TOKEN shadows ROX_API_TOKEN_FILE",
                    "recommendation": "Prefer explicit token file over ambient env",
                },
                {
                    "id": "L1",
                    "severity": "low",
                    "category": "idiom",
                    "file": "up.go:2",
                    "issue": "Use slices.Contains instead of manual loop",
                    "recommendation": "Replace loop with slices.Contains",
                },
            ],
            "summary": "Passed with 1 medium and 1 low follow-up.",
        }))
        code_acc1, acc1 = sg(repo, ["accept-review", "p1", str(rev1)])
        assert code_acc1 == 0
        assert len(acc1["accepted_followups"]) == 2
        code_cl1, cl1 = sg(repo, ["close-phase", "p1"])
        assert code_cl1 == 0
        assert len(cl1["accepted_followups"]) == 2

        # Start p2 -> carry_forward_invariants auto-injected from p1's resolved High findings (F1, F2)!
        code_st2, st2 = sg(repo, ["start-phase", "p2"])
        assert code_st2 == 0
        assert len(st2["carry_forward_invariants"]) == 2
        assert "Detached rollback missing state.Save()" in st2["carry_forward_invariants"][0]["summary"]

        (repo / "oidc.go").write_text("package cmd\nfunc oidc() {}\n")
        _git(repo, "add", "oidc.go")
        _git(repo, "commit", "-q", "-m", "p2 impl")

        # p2 runs the same Gate: command taking ~1.35s vs p1 ~0.15s (>2x AND +1.2s >= 1.0s) -> gate_duration_regression warning!
        code_c2, chk2 = sg(repo, ["check-phase", "p2"], env=dict(os.environ, TEST_GATE_SLEEP="1.35"))
        assert code_c2 == 0
        assert any(w.get("check") == "gate_duration_regression" for w in chk2["warnings"])

        # p2 review-packet embeds Verified Mechanical Gate scoping + Carry-Forward Invariants + duration warning
        code_pkt2, pkt2 = sg(repo, ["review-packet", "p2"])
        assert code_pkt2 == 0
        assert pkt2["carry_forward_invariants"] == 2
        pkt2_text = (repo / pkt2["packet_file"]).read_text()
        assert "Do NOT re-run the full gate suite" in pkt2_text
        assert "-race -run '<ChangedOrSiblingTests>'" in pkt2_text
        assert "## Carry-Forward Invariants (from Prior Phases' Resolved Critical/High Findings)" in pkt2_text
        assert "Detached rollback missing state.Save()" in pkt2_text
        assert "Gate duration regressed" in pkt2_text

        # Check --pretty on rejection prints human-readable block on stdout
        rev2 = repo / pkt2["expected_review_json"]
        rev2.write_text(json.dumps({
            "phase_id": "p2",
            "contract_hash": pkt2["contract_hash"],
            "reviewed_sha": pkt2["reviewed_sha"],
            "traceability": [{"req_id": "REQ-2", "status": "PASS", "evidence": {"implementation": ["oidc.go:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "F1",
                "severity": "high",
                "file": "oidc.go:2",
                "issue": "Hybrid redirect missing fragment",
                "recommendation": "Support code id_token fragment",
            }],
            "summary": "1 high.",
        }))
        r_pretty = subprocess.run(
            ["python3", str(SG_PY), "accept-review", "p2", str(rev2), "--pretty"],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert r_pretty.returncode == 1
        assert "=== SpecGate Review Rejected: phase 'p2'" in r_pretty.stdout
        assert "[HIGH] F1 oidc.go:2 — Hybrid redirect missing fragment" in r_pretty.stdout

        # Fix p2 and pass with 1 Medium -> close final phase -> deferred_followup_ledger & sg.py deferred include p1+p2 items!
        (repo / "oidc.go").write_text("package cmd\nfunc oidc() { /* fixed */ }\n")
        _git(repo, "add", "oidc.go")
        _git(repo, "commit", "-q", "-m", "p2 fix")
        assert sg(repo, ["check-phase", "p2"])[0] == 0
        _, pkt2_r2 = sg(repo, ["review-packet", "p2"])
        rev2.write_text(json.dumps({
            "phase_id": "p2",
            "contract_hash": pkt2_r2["contract_hash"],
            "reviewed_sha": pkt2_r2["reviewed_sha"],
            "score": 4.8,
            "traceability": [{"req_id": "REQ-2", "status": "PASS", "evidence": {"implementation": ["oidc.go:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "M2",
                "severity": "medium",
                "file": "oidc.go:2",
                "issue": "Default --bind overrides non-loopback --advertise-host",
                "recommendation": "Derive default bind from advertise-host",
            }],
            "summary": "1 medium polish item.",
        }))
        assert sg(repo, ["accept-review", "p2", str(rev2)])[0] == 0
        code_cl2, cl2 = sg(repo, ["close-phase", "p2"])
        assert code_cl2 == 0
        assert cl2["all_phases_closed"] is True
        assert len(cl2["deferred_followup_ledger"]) == 3  # M1, L1 from p1 + M2 from p2

        code_def, def_out = sg(repo, ["deferred"])
        assert code_def == 0
        assert def_out["count"] == 3
        assert def_out["severity_counts"] == {"medium": 2, "low": 1}

        r_def_md = subprocess.run(
            ["python3", str(SG_PY), "deferred", "--markdown"],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert r_def_md.returncode == 0
        assert "Ambient ROX_API_TOKEN shadows ROX_API_TOKEN_FILE" in r_def_md.stdout
        assert "Use slices.Contains instead of manual loop" in r_def_md.stdout
        assert "Default --bind overrides non-loopback --advertise-host" in r_def_md.stdout

    def test_review_packet_out_alias_and_stdout_redirect_clobber_guard(self, repo: Path):
        """review-packet supports --out and guards against `> review-packet-p1.md` overwriting the prompt top with JSON."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Test redirect safety"}],
            }]
        })
        assert sg(repo, ["init", "clob", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "a.go").write_text("package a\n")
        _git(repo, "add", "a.go")
        _git(repo, "commit", "-q", "-m", "add a")
        assert sg(repo, ["check-phase", "p1"])[0] == 0

        # 1. --out alias writes custom packet cleanly
        code_out, pkt_custom = sg(repo, ["review-packet", "p1", "--out", ".specgate/clob/custom-pkt.md"])
        assert code_out == 0
        assert pkt_custom["packet_file"] == ".specgate/clob/custom-pkt.md"
        assert (repo / ".specgate/clob/custom-pkt.md").read_text().startswith("# Targeted Fresh-Context Adversarial Review")

        # Reset last_processed_review_sha was not set yet, so test actual shell `>` redirect onto default packet path!
        pkt_rel = ".specgate/clob/review-packet-p1.md"
        r_redir = subprocess.run(
            f"python3 {shlex.quote(str(SG_PY))} review-packet p1 > {pkt_rel}",
            shell=True,
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert r_redir.returncode == 0
        pkt_content = (repo / pkt_rel).read_text()
        assert pkt_content.startswith("# Targeted Fresh-Context Adversarial Review — Phase `p1`")
        assert "exit_code: 0" in pkt_content
        assert "json.dumps" in pkt_content
        stderr_meta = json.loads(r_redir.stderr)
        assert stderr_meta["stdout_redirect_guarded"] is True

    def test_unscoped_gate_warning_check_gate_and_cross_package_coverage_drift(self, repo: Path):
        """compile-manifest warns on Max-Files<=12 + unscoped Gate:, check-gate dry-runs Step 0, and check-phase catches uncovered packages."""
        plan = repo / "plan.md"
        plan.write_text(
            "# Scoped Plan\n\n"
            "## Phase p1: UI Slice\n"
            "- Mode: direct\n"
            "- Max-Files: 10\n"
            "- Gate: `pnpm --dir ui test`\n\n"
            "### REQ-1: Render list\n"
            "- Summary: List view MUST render items.\n"
        )
        code_cm, cm_out = sg(repo, ["compile-manifest", "plan.md", "--no-vale"])
        assert code_cm == 0
        assert any("unscoped full-suite test runner" in w for w in cm_out["warnings"])

        # Step 0 check-gate before `sg.py init` catches failing baseline gate and passes on healthy gate
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "false",
                "requirements": [{"id": "REQ-1", "summary": "Check gate fail"}],
            }]
        })
        code_cg_fail, cg_fail = sg(repo, ["check-gate", "p1"])
        assert code_cg_fail == 1
        assert cg_fail["results"][0]["passed"] is False

        # Scoped Go gate covering internal/store + internal/integrations, while fix cycle touches internal/sync/passes.go
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "python3 -c 'pass' && go test ./internal/store/... ./internal/integrations/...",
                "requirements": [{"id": "REQ-1", "summary": "Sync passes"}],
            }]
        })
        # Replace `go test` with a stub script on PATH so check-gate & check-phase run fast and deterministically
        bin_dir = repo / ".fakebin"
        bin_dir.mkdir()
        go_stub = bin_dir / "go"
        go_stub.write_text("#!/bin/sh\nexit 0\n")
        go_stub.chmod(0o755)
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")

        code_cg_ok, cg_ok = sg(repo, ["check-gate", "--all"], env=env)
        assert code_cg_ok == 0
        assert cg_ok["results"][0]["passed"] is True

        assert sg(repo, ["init", "cov", "--manifest", ".specgate/contracts.json", "--ignore-dirty", ".fakebin/**"], env=env)[0] == 0
        assert sg(repo, ["start-phase", "p1"], env=env)[0] == 0
        (repo / "internal" / "store").mkdir(parents=True)
        (repo / "internal" / "sync").mkdir(parents=True)
        (repo / "internal" / "store" / "db.go").write_text("package store\n")
        (repo / "internal" / "sync" / "passes.go").write_text("package sync\n")
        _git(repo, "add", "internal/")
        _git(repo, "commit", "-q", "-m", "touch store and sync")

        # Default: emits uncovered_gate_packages warning naming internal/sync
        code_chk, chk = sg(repo, ["check-phase", "p1"], env=env)
        assert code_chk == 0
        assert any(
            w.get("check") == "uncovered_gate_packages" and w.get("uncovered_packages") == ["internal/sync"]
            for w in chk["warnings"]
        )

        # With --strict-gate-coverage: hard-fails on uncovered package!
        code_strict, chk_strict = sg(repo, ["check-phase", "p1", "--strict-gate-coverage"], env=env)
        assert code_strict == 1
        assert any(f.get("check") == "uncovered_gate_packages" for f in chk_strict["failures"])

    def test_close_phase_verify_polish_workflow_and_guards(self, repo: Path):
        """close-phase --verify-polish closes cleanly on <=3-file polish commit passing check-phase + sibling_sweep, and blocks >3 files or lingering siblings."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Sync count"}],
            }]
        })
        assert sg(repo, ["init", "pol", "--manifest", ".specgate/contracts.json", "--max-medium", "2"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "src").mkdir()
        (repo / "src" / "github.go").write_text("package sync\nvar count = legacyAdded\n")
        (repo / "src" / "keep.go").write_text("package sync\nvar minor = 1\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "initial p1")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        _, pkt = sg(repo, ["review-packet", "p1"])
        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "score": 4.7,
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["src/github.go:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [
                {
                    "id": "M1",
                    "severity": "medium",
                    "file": "src/github.go:2",
                    "issue": "GitHub sync uses legacyAdded instead of newCount",
                    "recommendation": "Replace legacyAdded with newCount",
                    "sibling_pattern": r"\blegacyAdded\b",
                    "scope_paths": ["src/"],
                },
                {
                    "id": "L1",
                    "severity": "low",
                    "file": "src/keep.go:2",
                    "issue": "Optional comment nit",
                    "recommendation": "Leave for later",
                },
            ],
            "summary": "Pass with 1 medium and 1 low.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 0

        # 1. Incomplete polish leaving `legacyAdded` in src/github.go -> --verify-polish MUST reject via sibling_sweep!
        (repo / "src" / "github.go").write_text("package sync\n// comment\nvar count = legacyAdded\n")
        _git(repo, "add", "src/github.go")
        _git(repo, "commit", "-q", "-m", "incomplete polish")
        code_bad_sw, bad_sw = sg(repo, ["close-phase", "p1", "--verify-polish"])
        assert code_bad_sw == 1
        assert any("sibling_sweep" in e for e in bad_sw["errors"])

        # 2. Fix M1 properly in src/github.go (1 file <= 3) -> --verify-polish auto-runs check-phase + sibling_sweep and closes!
        (repo / "src" / "github.go").write_text("package sync\nvar count = newCount\n")
        _git(repo, "add", "src/github.go")
        _git(repo, "commit", "-q", "-m", "complete polish M1")
        code_ok, cl_ok = sg(repo, ["close-phase", "p1", "--verify-polish"])
        assert code_ok == 0
        assert cl_ok["verified_polish"] is True
        assert cl_ok["polish_from_reviewed_sha"] == pkt["reviewed_sha"]
        assert cl_ok["polish_files"] == ["src/github.go"]
        assert [f["id"] for f in cl_ok["polished_followups"]] == ["M1"]
        assert [f["id"] for f in cl_ok["accepted_followups"]] == ["L1"]  # Untouched L1 stays in deferred ledger!

    def test_close_phase_verify_polish_rejects_oversized_delta(self, repo: Path):
        """--verify-polish rejects >3 modified files between accepted review SHA and HEAD."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Cap test"}],
            }]
        })
        assert sg(repo, ["init", "polcap", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "f0.ts").write_text("export const x = 0;\n")
        _git(repo, "add", "f0.ts")
        _git(repo, "commit", "-q", "-m", "base")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        _, pkt = sg(repo, ["review-packet", "p1"])
        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["f0.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [],
            "summary": "Pass.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 0

        for i in range(1, 5):
            (repo / f"f{i}.ts").write_text(f"export const v{i} = {i};\n")
        _git(repo, "add", ".")
        _git(repo, "commit", "-q", "-m", "touch 4 files")
        code_over, over_out = sg(repo, ["close-phase", "p1", "--verify-polish"])
        assert code_over == 1
        assert any("exceeding --max-polish-files=3" in e for e in over_out["errors"])

    def test_isolation_relaxation_warns_on_removed_clone_or_lock_and_ignores_pure_move(self, repo: Path):
        """Removing .CloneVT() / .Lock() emits isolation_relaxation warning + surfaces in review-packet; moving the same line does not."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Optimize image construction"}],
            }]
        })
        (repo / "img.go").write_text(
            "package img\n"
            "func Build(in *Img) *Img {\n"
            "    out := in.CloneVT()\n"
            "    return out\n"
            "}\n"
        )
        _git(repo, "add", "img.go")
        _git(repo, "commit", "-q", "-m", "base with CloneVT")

        assert sg(repo, ["init", "iso", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        # Pure line movement (CloneVT still present verbatim) MUST NOT trigger isolation_relaxation
        (repo / "img.go").write_text(
            "package img\n"
            "func Build(in *Img) *Img {\n"
            "    // moved line\n"
            "    out := in.CloneVT()\n"
            "    return out\n"
            "}\n"
        )
        _git(repo, "add", "img.go")
        _git(repo, "commit", "-q", "-m", "move CloneVT line")
        code_mv, out_mv = sg(repo, ["check-phase", "p1"])
        assert code_mv == 0
        assert out_mv["checks"]["isolation_relaxation"]["hits"] == 0
        assert not any(w.get("check") == "isolation_relaxation" for w in out_mv["warnings"])

        # Replacing CloneVT with shallow copy MUST trigger isolation_relaxation warning + mention 0 counterpart_files
        (repo / "img.go").write_text(
            "package img\n"
            "func Build(in *Img) *Img {\n"
            "    shallow := *in\n"
            "    return &shallow\n"
            "}\n"
        )
        _git(repo, "add", "img.go")
        _git(repo, "commit", "-q", "-m", "replace CloneVT with shallow copy")
        code_rm, out_rm = sg(repo, ["check-phase", "p1"])
        assert code_rm == 0
        assert out_rm["checks"]["isolation_relaxation"]["hits"] == 1
        iso_warns = [w for w in out_rm["warnings"] if w.get("check") == "isolation_relaxation"]
        assert len(iso_warns) == 1
        assert "NO `counterpart_files`" in iso_warns[0]["message"]

        code_pkt, pkt = sg(repo, ["review-packet", "p1"])
        assert code_pkt == 0
        pkt_text = (repo / pkt["packet_file"]).read_text()
        assert "Defensive copy/lock/isolation code removed" in pkt_text
        assert "Exception — Ownership, Cloning, Caching, or Lock Relaxation" in pkt_text
        assert "Ban superficial non-mutation tests" in pkt_text

    def test_scoped_duration_regression_ts_build_coverage_and_test_only_delta(self, repo: Path):
        """Duration regression compares identical gates (incl. same-phase cycles); full-tree TS lint/build covers testless dirs; review-packet flags test-only fix deltas."""
        _write_manifest(repo, {
            "phases": [
                {
                    "id": "p1",
                    "strict_gate_cmd": "python3 -c 'import time; time.sleep(0.15)'",
                    "requirements": [{"id": "REQ-1", "summary": "Fast pkg"}],
                },
                {
                    "id": "p2",
                    "strict_gate_cmd": "python3 -c 'import os, time; time.sleep(float(os.environ.get(\"P2_SLEEP\", \"1.35\")))'",
                    "requirements": [{"id": "REQ-2", "summary": "Different heavier pkg"}],
                },
            ]
        })
        assert sg(repo, ["init", "scope", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "a.go").write_text("package a\nfunc A() {}\n")
        _git(repo, "add", "a.go")
        _git(repo, "commit", "-q", "-m", "p1")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        assert _review_and_close(repo, "p1")[0] == 0

        # p2 has a DIFFERENT strict_gate_cmd taking 1.35s vs p1's 0.15s -> MUST NOT warn!
        assert sg(repo, ["start-phase", "p2"])[0] == 0
        (repo / "b.go").write_text("package b\nfunc B() {}\n")
        (repo / "b_test.go").write_text("package b\nfunc TestB() {}\n")
        _git(repo, "add", "b.go", "b_test.go")
        _git(repo, "commit", "-q", "-m", "p2 r1")
        code_p2_r1, chk_p2_r1 = sg(repo, ["check-phase", "p2"], env=dict(os.environ, P2_SLEEP="0.2"))
        assert code_p2_r1 == 0
        assert not any(w.get("check") == "gate_duration_regression" for w in chk_p2_r1["warnings"])

        # Reject review on test file only -> fix only b_test.go -> test_only_delta=True + same-phase duration regression fires!
        _, pkt_r1 = sg(repo, ["review-packet", "p2"])
        rev = repo / pkt_r1["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p2",
            "contract_hash": pkt_r1["contract_hash"],
            "reviewed_sha": pkt_r1["reviewed_sha"],
            "traceability": [{"req_id": "REQ-2", "status": "PASS", "evidence": {"implementation": ["b.go:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "F1",
                "severity": "high",
                "category": "test",
                "file": "b_test.go:2",
                "issue": "TestB does not assert store rows",
                "recommendation": "Assert 0 vs 1 rows in TestB",
            }],
            "summary": "Test assertion gap only.",
        }))
        assert sg(repo, ["accept-review", "p2", str(rev)])[0] == 1

        (repo / "b_test.go").write_text("package b\nfunc TestB() { /* asserts rows */ }\n")
        _git(repo, "add", "b_test.go")
        _git(repo, "commit", "-q", "-m", "p2 r2 test-only fix")
        code_p2_r2, chk_p2_r2 = sg(repo, ["check-phase", "p2"], env=dict(os.environ, P2_SLEEP="1.4"))
        assert code_p2_r2 == 0
        reg_warns = [w for w in chk_p2_r2["warnings"] if w.get("check") == "gate_duration_regression"]
        assert len(reg_warns) == 1
        assert reg_warns[0]["prev_phase"] == "p2"

        code_pkt_r2, pkt_r2 = sg(repo, ["review-packet", "p2"])
        assert code_pkt_r2 == 0
        assert pkt_r2["test_only_delta"] is True
        pkt_r2_text = (repo / pkt_r2["packet_file"]).read_text()
        assert "Test-only fix cycle (`0` non-test files changed" in pkt_r2_text
        assert "Skip loading full checklist catalogs" in pkt_r2_text

        # Full-tree TS lint/build in uncovered_gate_packages: testless dirs covered, dir with unrun colocated test still warns
        (repo / "ui" / "src" / "core").mkdir(parents=True)
        (repo / "ui" / "src" / "views" / "detail").mkdir(parents=True)
        (repo / "ui" / "src" / "views" / "workbench").mkdir(parents=True)
        (repo / "ui" / "src" / "core" / "api.ts").write_text("export const x = 1;\n")
        (repo / "ui" / "src" / "views" / "detail" / "Detail.tsx").write_text("export const D = () => null;\n")
        (repo / "ui" / "src" / "views" / "workbench" / "WB.tsx").write_text("export const W = () => null;\n")
        (repo / "ui" / "src" / "views" / "workbench" / "WB.test.tsx").write_text("test('w', () => {});\n")

        import importlib.util
        spec = importlib.util.spec_from_file_location("sg_mod", str(SG_PY))
        sg_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sg_mod)
        changed_ts = [
            "ui/src/core/api.ts",
            "ui/src/views/detail/Detail.tsx",
            "ui/src/views/workbench/WB.tsx",
        ]
        cmd_with_build = "cd ui && npm run lint && npm run build && npx vitest run src/views/workbench/WB.test.tsx"
        assert sg_mod._detect_uncovered_gate_packages(cmd_with_build, changed_ts, root=repo) == []

        # Without full-tree lint/build, testless dirs still warn
        cmd_test_only = "cd ui && npx vitest run src/views/workbench/WB.test.tsx"
        assert sg_mod._detect_uncovered_gate_packages(cmd_test_only, changed_ts, root=repo) == [
            "ui/src/core",
            "ui/src/views/detail",
        ]

        # Adding an unrun colocated test in ui/src/core MUST still warn even with npm run lint && npm run build!
        (repo / "ui" / "src" / "core" / "api.test.ts").write_text("test('api', () => {});\n")
        assert sg_mod._detect_uncovered_gate_packages(cmd_with_build, changed_ts, root=repo) == ["ui/src/core"]

    def test_project_checks_dir_pass_warn_fail_and_custom_checks_dir(self, repo: Path):
        """check-phase executes project checks in .specgate/checks/ and manifest checks_dir (0=pass, 2=warn->review-packet, 1=fail)."""
        plan = repo / "plan.md"
        plan.write_text(
            "# Project Checks Plan\n"
            "- Checks-Dir: `scripts/sg-checks`\n\n"
            "## Phase p1: Core\n"
            "- Mode: direct\n"
            "- Gate: `python3 -c 'import sys; sys.stderr.write(\"FALLBACK_TRIGGERED\\n\")'`\n\n"
            "### REQ-1: Core handler\n"
            "- Summary: `run` MUST handle input cleanly.\n"
        )
        code_cmp, cmp_out = sg(repo, ["compile-manifest", "plan.md", "--no-vale", "--out", ".specgate/contracts.json"])
        assert code_cmp == 0
        compiled = json.loads((repo / ".specgate/contracts.json").read_text())
        assert compiled["checks_dir"] == "scripts/sg-checks"

        assert sg(repo, ["init", "pchecks", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "src").mkdir()
        (repo / "src" / "app.py").write_text("def run():\n    return 1\n")
        _git(repo, "add", "src/app.py")
        _git(repo, "commit", "-q", "-m", "add app")

        # 1. Local .specgate/checks/ script reads SPECGATE_GATE_LOG & SPECGATE_CHANGED_FILES, exits 2 -> warning!
        local_checks = repo / ".specgate" / "checks"
        local_checks.mkdir(parents=True)
        (local_checks / "README.md").write_text("non-executable doc ignored\n")
        (local_checks / ".hidden.sh").write_text("#!/bin/sh\nexit 1\n")
        (local_checks / ".hidden.sh").chmod(0o755)

        warn_script = local_checks / "10-gate-log-warn.py"
        warn_script.write_text(
            "#!/usr/bin/env python3\n"
            "import os, pathlib, sys\n"
            "log = pathlib.Path(os.environ['SPECGATE_GATE_LOG']).read_text()\n"
            "changed = pathlib.Path(os.environ['SPECGATE_CHANGED_FILES']).read_text().splitlines()\n"
            "assert 'src/app.py' in changed, changed\n"
            "if 'FALLBACK_TRIGGERED' in log:\n"
            "    print('Fallback detected in gate output')\n"
            "    sys.exit(2)\n"
        )
        warn_script.chmod(0o755)

        # 2. Committed checks_dir script exits 0 -> pass
        custom_checks = repo / "scripts" / "sg-checks"
        custom_checks.mkdir(parents=True)
        pass_script = custom_checks / "20-pass.sh"
        pass_script.write_text("#!/bin/sh\n[ -n \"$SPECGATE_PHASE_ID\" ] && [ -n \"$SPECGATE_HEAD_SHA\" ]\n")
        pass_script.chmod(0o755)
        _git(repo, "add", "scripts/sg-checks/20-pass.sh")
        _git(repo, "commit", "-q", "-m", "add committed check")

        code_chk, chk = sg(repo, ["check-phase", "p1"])
        assert code_chk == 0
        assert chk["checks"]["project_checks"]["count"] == 2
        assert chk["checks"]["project_checks"]["passed"] is True
        assert any(
            w.get("check") == "project_check" and "Fallback detected in gate output" in w.get("message", "")
            for w in chk["warnings"]
        )

        code_pkt, pkt = sg(repo, ["review-packet", "p1"])
        assert code_pkt == 0
        pkt_text = (repo / pkt["packet_file"]).read_text()
        assert "Fallback detected in gate output" in pkt_text
        assert "omitted/default path" in pkt_text

        # 3. Failing script (exit 1) hard-blocks check-phase
        fail_script = local_checks / "30-fail.sh"
        fail_script.write_text("#!/bin/sh\necho 'forbidden runtime state' >&2\nexit 1\n")
        fail_script.chmod(0o755)
        code_fail, chk_fail = sg(repo, ["check-phase", "p1"])
        assert code_fail == 1
        assert chk_fail["checks"]["project_checks"]["passed"] is False
        assert any(
            f.get("check") == "project_check" and f.get("script") == ".specgate/checks/30-fail.sh"
            for f in chk_fail["failures"]
        )

    def test_test_category_finding_on_prod_file_satisfied_by_sibling_test_delta(self, repo: Path):
        """A category='test' finding pointing at foo.go is satisfied when foo_test.go is edited in the fix cycle."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Command handler"}],
            }]
        })
        assert sg(repo, ["init", "testcat", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "cmd.go").write_text("package cmd\nfunc Run() {}\n")
        (repo / "cmd_test.go").write_text("package cmd\nfunc TestRun() {}\n")
        _git(repo, "add", "cmd.go", "cmd_test.go")
        _git(repo, "commit", "-q", "-m", "initial")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        _, pkt1 = sg(repo, ["review-packet", "p1"])
        rev = repo / pkt1["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt1["contract_hash"],
            "reviewed_sha": pkt1["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["cmd.go:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "F1",
                "severity": "high",
                "category": "test",
                "file": "cmd.go:2",
                "issue": "Missing edge-case unit test for Run()",
                "recommendation": "Add edge-case test in cmd_test.go",
            }],
            "summary": "Needs test coverage.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 1

        # Fix only cmd_test.go (not cmd.go) -> review-packet succeeds without --ack-untouched and marks test_only_delta=True
        (repo / "cmd_test.go").write_text("package cmd\nfunc TestRun() { /* edge case */ }\n")
        _git(repo, "add", "cmd_test.go")
        _git(repo, "commit", "-q", "-m", "add edge-case test")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code_pkt2, pkt2 = sg(repo, ["review-packet", "p1"])
        assert code_pkt2 == 0
        assert pkt2["test_only_delta"] is True

    def test_external_repo_finding_not_untouched_and_untouched_sibling_hits_surfaced(self, repo: Path, tmp_path: Path):
        """Findings pointing outside repo root never trigger untouched_findings; fix-cycle review-packet surfaces untouched sibling_pattern matches without false-blocking guarded callsites."""
        ext_dir = tmp_path / "ext-dep"
        ext_dir.mkdir()
        ext_file = ext_dir / "sync.go"
        ext_file.write_text("package ext\nfunc Sync() {}\n")

        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Guard sibling handlers"}],
            }]
        })
        assert sg(repo, ["init", "extsib", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "src").mkdir()
        (repo / "src" / "a.ts").write_text("export function a() { return api.callA(); }\n")
        (repo / "src" / "b.ts").write_text("export function b() { return api.callB(); }\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "initial")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        _, pkt1 = sg(repo, ["review-packet", "p1"])
        rev = repo / pkt1["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt1["contract_hash"],
            "reviewed_sha": pkt1["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["src/a.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [
                {
                    "id": "F1",
                    "severity": "high",
                    "category": "bug",
                    "file": f"{ext_file}:2",
                    "issue": "External dependency bug",
                    "recommendation": "Fix in external repo",
                },
                {
                    "id": "F2",
                    "severity": "high",
                    "category": "race",
                    "file": "src/a.ts:1",
                    "issue": "Missing guard on api.call*",
                    "recommendation": "Guard all api.call* sites",
                    "sibling_pattern": r"api\.call\w+\(",
                    "scope_paths": ["src/"],
                },
            ],
            "summary": "External + sibling race.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 1

        # Fix only src/a.ts (keeping guarded api.callA()) and leave src/b.ts untouched:
        # - F1 (outside repo) MUST NOT block as untouched_findings
        # - F2's guarded callsite in src/a.ts MUST NOT false-block
        # - src/b.ts MUST be surfaced under untouched_sibling_hits in packet!
        (repo / "src" / "a.ts").write_text("export function a(ok: boolean) { return ok && api.callA(); }\n")
        _git(repo, "add", "src/a.ts")
        _git(repo, "commit", "-q", "-m", "guard a only")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code_pkt2, pkt2 = sg(repo, ["review-packet", "p1"])
        assert code_pkt2 == 0
        assert pkt2["untouched_sibling_hits"][0]["finding_id"] == "F2"
        assert pkt2["untouched_sibling_hits"][0]["untouched_files"] == ["src/b.ts"]
        pkt2_text = (repo / pkt2["packet_file"]).read_text()
        assert "Untouched sibling-sweep matches still present outside this delta" in pkt2_text
        assert "src/b.ts" in pkt2_text

    def test_diagnostic_mode_events_note_and_retro_buckets(self, repo: Path):
        """init --diag passively logs gate events to events.jsonl; note + retro separate Generic Skill vs Local Repo signals."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Diag flow"}],
            }]
        })
        assert sg(repo, ["init", "diagplan", "--manifest", ".specgate/contracts.json", "--diag"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "a.go").write_text("package a\nfunc A() {}\n")
        _git(repo, "add", "a.go")
        _git(repo, "commit", "-q", "-m", "p1")

        assert sg(repo, ["check-phase", "p1"])[0] == 0
        _, pkt = sg(repo, ["review-packet", "p1"])
        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["a.go:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "F1",
                "severity": "high",
                "category": "race",
                "file": "a.go:2",
                "issue": "Race condition",
                "recommendation": "Add mutex",
            }],
            "summary": "Race.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 1
        assert sg(repo, ["note", "Reviewer missed manual-only UI flaw", "--scope", "repo", "--phase", "p1"])[0] == 0
        assert sg(repo, ["note", "Consider faster test-only cycle", "--scope", "generic", "--phase", "p1"])[0] == 0

        (repo / "a.go").write_text("package a\nfunc A() { /* locked */ }\n")
        _git(repo, "add", "a.go")
        _git(repo, "commit", "-q", "-m", "fix race")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        _, pkt2 = sg(repo, ["review-packet", "p1"])
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt2["contract_hash"],
            "reviewed_sha": pkt2["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["a.go:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [],
            "summary": "Clean.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 0
        code_cl, cl = sg(repo, ["close-phase", "p1"])
        assert code_cl == 0
        assert "retro --plan diagplan --markdown" in cl["diag_retro_cmd"]

        code_r, retro = sg(repo, ["retro"])
        assert code_r == 0
        assert retro["diag_enabled"] is True
        assert retro["event_count"] >= 7
        assert retro["generic_skill_signals"]["notes"][0]["message"] == "Consider faster test-only cycle"
        assert retro["local_repo_signals"]["notes"][0]["message"] == "Reviewer missed manual-only UI flaw"
        assert retro["local_repo_signals"]["recurring_finding_categories"] == {"race": 1}

        r_md = subprocess.run(["python3", str(SG_PY), "retro", "--markdown"], cwd=repo, capture_output=True, text=True)
        assert r_md.returncode == 0
        assert "### Generic Skill Signals" in r_md.stdout
        assert "### Local Repo Signals" in r_md.stdout

    def test_forbid_vacuous_paths_comma_split_skip_comments_asset_globs_and_verify_polish_errors(self, repo: Path):
        """Forbid splits comma paths, hard-fails vacuous 0-file paths, supports (code-only); Asset-Globs/Ignore-Dirs compile; --verify-polish returns inner check-phase failures."""
        plan = repo / "plan.md"
        plan.write_text(
            "# Polish & Ban Plan\n"
            "- Asset-Globs: `gen/**`\n"
            "- Ignore-Dirs: `vendor_gen`\n\n"
            "## Phase p1: Core\n"
            "- Mode: direct\n"
            "- Gate: `true`\n\n"
            "### REQ-1: Clean ban & comments\n"
            "- Summary: `run` MUST avoid banned token in code.\n"
            "- Forbid: `BANNED_TOK` in `src/a.ts,src/b.ts` (code-only)\n"
        )
        code_cmp, _ = sg(repo, ["compile-manifest", "plan.md", "--no-vale", "--out", ".specgate/contracts.json"])
        assert code_cmp == 0
        compiled = json.loads((repo / ".specgate/contracts.json").read_text())
        assert compiled["asset_globs"] == ["gen/**"]
        assert compiled["ignore_dirs"] == ["vendor_gen"]
        ban = compiled["phases"][0]["requirements"][0]["must_not_exist"][0]
        assert ban["paths"] == ["src/a.ts", "src/b.ts"]
        assert ban["skip_comments"] is True

        assert sg(repo, ["init", "banfix", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        # 1. Vacuous ban paths (src/a.ts, src/b.ts don't exist yet) MUST hard-fail!
        (repo / "gen").mkdir()
        (repo / "gen" / "models.ts").write_text("// @ts-ignore: generated\nexport const g = 1;\n")
        _git(repo, "add", "gen/")
        _git(repo, "commit", "-q", "-m", "add generated asset only")
        code_vac, chk_vac = sg(repo, ["check-phase", "p1"])
        assert code_vac == 1
        assert any(f.get("check") == "must_not_exist" and "0 files" in f.get("reason", "") for f in chk_vac["failures"])
        # Asset-Globs: gen/** MUST NOT fail dead_code_markers on // @ts-ignore
        assert chk_vac["checks"]["dead_code_markers"]["passed"] is True

        # 2. Comment-only BANNED_TOK passes under (code-only), while code occurrence fails!
        (repo / "src").mkdir()
        (repo / "src" / "a.ts").write_text("// mentions BANNED_TOK in doc comment\nexport const a = 1;\n")
        (repo / "src" / "b.ts").write_text("/* multi-line\n * BANNED_TOK in block comment\n */\nexport const b = 2;\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "comment-only mentions")
        assert sg(repo, ["check-phase", "p1"])[0] == 0

        # Pass review at current HEAD so we can test --verify-polish failure detail propagation
        _, pkt = sg(repo, ["review-packet", "p1"])
        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["src/a.ts:2"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [],
            "summary": "Clean.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 0

        # Introduce BANNED_TOK in real code in src/b.ts -> --verify-polish MUST fail AND include polish_failures details!
        (repo / "src" / "b.ts").write_text("export const b = BANNED_TOK;\n")
        _git(repo, "add", "src/b.ts")
        _git(repo, "commit", "-q", "-m", "polish breaks ban")
        code_vp, vp = sg(repo, ["close-phase", "p1", "--verify-polish"])
        assert code_vp == 1
        assert any(f.get("check") == "must_not_exist" and "src/b.ts:1" in f.get("hits", []) for f in vp.get("polish_failures", []))

        # 3. Direct `eslint .` recognized as full-tree static check in _detect_uncovered_gate_packages
        import importlib.util
        spec = importlib.util.spec_from_file_location("sg_mod2", str(SG_PY))
        sg_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sg_mod)
        (repo / "ui" / "src" / "views").mkdir(parents=True)
        (repo / "ui" / "src" / "core").mkdir(parents=True)
        (repo / "ui" / "src" / "core" / "flags.ts").write_text("export const f = 1;\n")
        (repo / "ui" / "src" / "views" / "V.tsx").write_text("export const V = () => null;\n")
        (repo / "ui" / "src" / "views" / "V.test.tsx").write_text("test('v', () => {});\n")
        assert sg_mod._detect_uncovered_gate_packages(
            "cd ui && npx eslint . && npx tsc --noEmit && npx vitest run src/views/V.test.tsx",
            ["ui/src/core/flags.ts", "ui/src/views/V.tsx"],
            root=repo,
        ) == []

    def test_project_checks_test_files_env_gitignored_untouched_and_delta_hoisted(self, repo: Path):
        """check-phase exports SPECGATE_CHANGED_TEST_FILES/ALL; gitignored finding paths don't block untouched_findings; Fix-Cycle Delta Context is hoisted above Methodology."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Env and delta checks"}],
            }]
        })
        assert sg(repo, ["init", "envdelta", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "src").mkdir()
        (repo / "src" / "a.ts").write_text("export const a = 1;\n")
        (repo / "src" / "a.test.ts").write_text("test('a', () => {});\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "p1 initial")

        checks_dir = repo / ".specgate" / "checks"
        checks_dir.mkdir(parents=True)
        chk_script = checks_dir / "10-check-env.py"
        chk_script.write_text(
            "#!/usr/bin/env python3\n"
            "import os, pathlib\n"
            "prod = pathlib.Path(os.environ['SPECGATE_CHANGED_FILES']).read_text().splitlines()\n"
            "tests = pathlib.Path(os.environ['SPECGATE_CHANGED_TEST_FILES']).read_text().splitlines()\n"
            "all_f = pathlib.Path(os.environ['SPECGATE_ALL_CHANGED_FILES']).read_text().splitlines()\n"
            "assert 'src/a.ts' in prod and 'src/a.test.ts' not in prod, prod\n"
            "assert 'src/a.test.ts' in tests, tests\n"
            "assert 'src/a.ts' in all_f and 'src/a.test.ts' in all_f, all_f\n"
        )
        chk_script.chmod(0o755)
        assert sg(repo, ["check-phase", "p1"])[0] == 0

        _, pkt1 = sg(repo, ["review-packet", "p1"])
        rev = repo / pkt1["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt1["contract_hash"],
            "reviewed_sha": pkt1["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["src/a.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "F1",
                "severity": "high",
                "category": "bug",
                "file": ".specgate/sg.py:1",
                "issue": "Gitignored local tool file",
                "recommendation": "Fix local tool",
            }],
            "summary": "Gitignored file finding.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 1

        (repo / "src" / "a.ts").write_text("export const a = 2;\n")
        _git(repo, "add", "src/a.ts")
        _git(repo, "commit", "-q", "-m", "p1 r2")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        # .specgate/sg.py is gitignored -> MUST NOT fail as untouched_findings; Fix-Cycle Delta Context hoisted before Methodology!
        code_pkt2, pkt2 = sg(repo, ["review-packet", "p1"])
        assert code_pkt2 == 0
        pkt2_text = (repo / pkt2["packet_file"]).read_text()
        assert pkt2_text.index("## Fix-Cycle Delta Context") < pkt2_text.index("## Methodology")
        assert "Delta-only scope (Round 2+)" in pkt2_text

    def test_isolation_relaxation_ignores_whitespace_realignment_and_vite_build_vitest_exclude(self, repo: Path):
        """gofmt-style whitespace realignment on sync.RWMutex MUST NOT trigger isolation_relaxation; pnpm exec vite build + vitest --exclude handled cleanly."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Struct alignment"}],
            }]
        })
        (repo / "srv.go").write_text("package srv\ntype S struct {\n\tmu sync.RWMutex\n}\n")
        _git(repo, "add", "srv.go")
        _git(repo, "commit", "-q", "-m", "base struct")

        assert sg(repo, ["init", "wsiso", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        # gofmt re-aligns spacing between `mu` and `sync.RWMutex` when adding a longer field name
        (repo / "srv.go").write_text("package srv\ntype S struct {\n\tmu          sync.RWMutex\n\tlongerField int\n}\n")
        _git(repo, "add", "srv.go")
        _git(repo, "commit", "-q", "-m", "gofmt align struct")
        code_chk, chk = sg(repo, ["check-phase", "p1"])
        assert code_chk == 0
        assert chk["checks"]["isolation_relaxation"]["hits"] == 0
        assert not any(w.get("check") == "isolation_relaxation" for w in chk["warnings"])

        # pnpm --dir ui exec vite build covers testless ui/src/types; vitest --exclude path is NOT treated as a covered target
        import importlib.util
        spec = importlib.util.spec_from_file_location("sg_mod3", str(SG_PY))
        sg_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sg_mod)
        (repo / "ui" / "src" / "types").mkdir(parents=True)
        (repo / "ui" / "src" / "views").mkdir(parents=True)
        (repo / "ui" / "src" / "list").mkdir(parents=True)
        (repo / "ui" / "src" / "types" / "api.ts").write_text("export type X = number;\n")
        (repo / "ui" / "src" / "views" / "V.tsx").write_text("export const V = () => null;\n")
        (repo / "ui" / "src" / "views" / "V.test.tsx").write_text("test('v', () => {});\n")
        (repo / "ui" / "src" / "list" / "Table.tsx").write_text("export const T = () => null;\n")
        (repo / "ui" / "src" / "list" / "Table.test.tsx").write_text("test('t', () => {});\n")
        cmd = "pnpm --dir ui exec vite build && pnpm --dir ui exec vitest run --exclude src/list/Table.test.tsx src/views/"
        # ui/src/types (no tests) covered by vite build; ui/src/views covered by vitest; ui/src/list has unrun Table.test.tsx (excluded!) -> warns ONLY on ui/src/list!
        assert sg_mod._detect_uncovered_gate_packages(
            cmd,
            ["ui/src/types/api.ts", "ui/src/views/V.tsx", "ui/src/list/Table.tsx"],
            root=repo,
        ) == ["ui/src/list"]

    def test_defer_phase_preserves_audit_trail_and_unlocks_next_phase(self, repo: Path):
        """defer-phase records reason, unlocks subsequent phases, refuses closed/committed active phases without --force, and completes plan cleanly."""
        _write_manifest(repo, {
            "phases": [
                {"id": "p1", "strict_gate_cmd": "true", "requirements": [{"id": "REQ-1", "summary": "Phase 1"}]},
                {"id": "p2", "strict_gate_cmd": "true", "requirements": [{"id": "REQ-2", "summary": "Phase 2 upstream"}]},
                {"id": "p3", "strict_gate_cmd": "true", "requirements": [{"id": "REQ-3", "summary": "Phase 3"}]},
            ]
        })
        assert sg(repo, ["init", "deferplan", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "a.go").write_text("package a\nfunc A() {}\n")
        _git(repo, "add", "a.go")
        _git(repo, "commit", "-q", "-m", "p1")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        assert _review_and_close(repo, "p1")[0] == 0

        # Cannot defer already closed phase
        assert sg(repo, ["defer-phase", "p1", "--reason", "too late"])[0] == 1

        # Defer pending p2 with audit reason -> unlocks p3
        code_d, d_out = sg(repo, ["defer-phase", "p2", "--reason", "Belongs in upstream library"])
        assert code_d == 0
        assert d_out["status"] == "deferred"
        assert d_out["next_phase"] == "p3"
        assert d_out["all_phases_closed"] is False

        # Starting deferred p2 fails, while starting p3 succeeds!
        assert sg(repo, ["start-phase", "p2"])[0] == 1
        assert sg(repo, ["start-phase", "p3"])[0] == 0
        (repo / "c.go").write_text("package c\nfunc C() {}\n")
        _git(repo, "add", "c.go")
        _git(repo, "commit", "-q", "-m", "p3")
        # Active phase with committed changes refuses defer without --force
        assert sg(repo, ["defer-phase", "p3", "--reason", "abandon"])[0] == 1

        assert sg(repo, ["check-phase", "p3"])[0] == 0
        code_cl3, cl3 = _review_and_close(repo, "p3")
        assert code_cl3 == 0
        assert cl3["all_phases_closed"] is True

        r_md = subprocess.run(["python3", str(SG_PY), "status", "--markdown"], cwd=repo, capture_output=True, text=True)
        assert r_md.returncode == 0
        assert "deferred (Belongs in upstream library)" in r_md.stdout
        assert "All phases closed" in r_md.stdout

    def test_gate_changed_placeholders_counterpart_dedup_and_line_anchors(self, repo: Path):
        """{changed_files}/{changed_test_files} expand in Gate:; counterpart_files deduplicate diff files while preserving file:start-end anchors and dirty protection."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "python3 -c 'import sys; args=sys.argv[1:]; assert \"src/a.ts\" in args and \"src/a.test.ts\" in args, args' {changed_files} {changed_test_files}",
                "requirements": [{
                    "id": "REQ-1",
                    "summary": "Verify changed placeholders and anchored counterparts",
                    "counterpart_files": ["src/a.ts", "src/a.ts:10-20", "src/big.ts:100-140"],
                }],
            }]
        })
        # Step 0 check-gate skips {changed_*} cleanly before any phase edits
        code_cg, cg = sg(repo, ["check-gate", "p1"])
        assert code_cg == 0
        assert cg["results"][0]["skipped"] is True

        assert sg(repo, ["init", "pholder", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "src").mkdir()
        (repo / "src" / "a.ts").write_text("export const a = 1;\n")
        (repo / "src" / "a.test.ts").write_text("test('a', () => {});\n")
        (repo / "src" / "big.ts").write_text("export const big = 1;\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "p1 impl")

        # Dirtying src/big.ts (referenced via src/big.ts:100-140) MUST still be protected!
        (repo / "src" / "big.ts").write_text("export const big = 2;\n")
        code_ig, _ = sg(repo, ["ignore-dirty", "src/big.ts"])
        assert code_ig == 1
        _git(repo, "checkout", "--", "src/big.ts")

        code_chk, chk = sg(repo, ["check-phase", "p1"])
        assert code_chk == 0
        assert "src/a.ts" in chk["checks"]["strict_gate"]["cmd"]
        assert "src/a.test.ts" in chk["checks"]["strict_gate"]["cmd"]

        code_pkt, pkt = sg(repo, ["review-packet", "p1"])
        assert code_pkt == 0
        pkt_text = (repo / pkt["packet_file"]).read_text()
        # Whole-file src/a.ts (already in diff) deduplicated, while anchored src/a.ts:10-20 and src/big.ts:100-140 remain!
        cp_line = next(l for l in pkt_text.splitlines() if "Counterpart seam files to read" in l)
        assert "`src/a.ts`," not in cp_line
        assert "`src/a.ts:10-20`" in cp_line
        assert "`src/big.ts:100-140`" in cp_line

    def test_check_phase_working_tree_dry_run_and_accept_review_polish_hint(self, repo: Path):
        """check-phase --working-tree validates uncommitted edits without pinning checked_sha; accept-review emits polish_hint when Medium/Low followups exist."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Precheck and polish hint", "must_define": ["Widget"]}],
            }]
        })
        assert sg(repo, ["init", "wtchk", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        # Uncommitted edit satisfies must_define -> --working-tree exits 0 without pinning checked_sha
        (repo / "widget.ts").write_text("export const Widget = 1;\n")
        code_wt, wt_out = sg(repo, ["check-phase", "p1", "--working-tree"])
        assert code_wt == 0
        assert wt_out["working_tree"] is True
        # review-packet still refuses because checked_sha was NOT pinned!
        assert sg(repo, ["review-packet", "p1"])[0] == 1

        # Commit and run real check-phase -> review-packet succeeds; accept-review with Low finding emits polish_hint
        _git(repo, "add", "widget.ts")
        _git(repo, "commit", "-q", "-m", "add widget")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        _, pkt = sg(repo, ["review-packet", "p1"])
        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["widget.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "L1",
                "severity": "low",
                "category": "idiom",
                "file": "widget.ts:1",
                "issue": "Minor naming polish",
                "recommendation": "Rename constant",
            }],
            "summary": "Pass with 1 low.",
        }))
        code_acc, acc = sg(repo, ["accept-review", "p1", str(rev)])
        assert code_acc == 0
        assert "--verify-polish" in acc["polish_hint"]

    def test_generated_files_excluded_from_blast_radius_and_single_file_consume_hint(self, repo: Path):
        """Generated files with DO NOT EDIT header are excluded from blast_radius/dead_code_markers; single-file 2+ occ consume failure emits hint."""
        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "max_files": 1,
                "strict_gate_cmd": "true",
                "requirements": [{
                    "id": "REQ-1",
                    "summary": "Check generated exclusion and hint",
                    "must_consume_in_non_test": [{"symbol": "localHelper", "min_files": 2}],
                }],
            }]
        })
        assert sg(repo, ["init", "genhint", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "src").mkdir()
        (repo / "src" / "hand.ts").write_text("function localHelper() { return 1; }\nexport const x = localHelper();\n")
        (repo / "src" / "gen.ts").write_text("// Code generated by tool. DO NOT EDIT.\n// @ts-ignore\nexport const g = 1;\n")
        _git(repo, "add", "src/")
        _git(repo, "commit", "-q", "-m", "add hand + generated")

        code_chk, chk = sg(repo, ["check-phase", "p1"])
        assert code_chk == 1
        # gen.ts excluded from blast_radius (1 <= max_files=1) and dead_code_markers!
        assert chk["changed_non_test_files"] == 1
        assert chk["changed_asset_files"] == 1
        assert chk["checks"]["blast_radius"]["within_cap"] is True
        assert chk["checks"]["dead_code_markers"]["passed"] is True
        # Single-file 2-occ consume failure includes actionable hint
        cons_fail = next(f for f in chk["failures"] if f.get("check") == "must_consume_in_non_test")
        assert "min_occurrences: 2" in cons_fail.get("hint", "")

    def test_file_scoped_eslint_coverage_and_verify_polish_ack_sweep(self, repo: Path):
        """File-scoped eslint paths cover their testless dirs; close-phase --verify-polish --ack-polish-sweep allows valid in-place fixes matching a callsite-locator pattern."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("sg_mod4", str(SG_PY))
        sg_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sg_mod)

        (repo / "ui" / "src" / "router").mkdir(parents=True)
        (repo / "ui" / "src" / "pulse").mkdir(parents=True)
        (repo / "ui" / "src" / "router" / "routes.ts").write_text("export const r = 1;\n")
        (repo / "ui" / "src" / "pulse" / "Pulse.tsx").write_text("export const P = () => null;\n")
        (repo / "ui" / "src" / "pulse" / "Pulse.test.tsx").write_text("test('p', () => {});\n")
        cmd = "cd ui && npx eslint src/router/routes.ts src/pulse/Pulse.tsx && npx vitest run src/pulse/Pulse.test.tsx"
        assert sg_mod._detect_uncovered_gate_packages(
            cmd,
            ["ui/src/router/routes.ts", "ui/src/pulse/Pulse.tsx"],
            root=repo,
        ) == []

        _write_manifest(repo, {
            "phases": [{
                "id": "p1",
                "strict_gate_cmd": "true",
                "requirements": [{"id": "REQ-1", "summary": "Handle async error"}],
            }]
        })
        assert sg(repo, ["init", "acksw", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "app.ts").write_text("export function go() { void commands.run(); }\n")
        _git(repo, "add", "app.ts")
        _git(repo, "commit", "-q", "-m", "initial")
        assert sg(repo, ["check-phase", "p1"])[0] == 0
        _, pkt = sg(repo, ["review-packet", "p1"])
        rev = repo / pkt["expected_review_json"]
        rev.write_text(json.dumps({
            "phase_id": "p1",
            "contract_hash": pkt["contract_hash"],
            "reviewed_sha": pkt["reviewed_sha"],
            "traceability": [{"req_id": "REQ-1", "status": "PASS", "evidence": {"implementation": ["app.ts:1"], "observed_behavior": "Requirement satisfied by cited implementation"}}],
            "findings": [{
                "id": "M1",
                "severity": "medium",
                "category": "bug",
                "file": "app.ts:1",
                "issue": "Unhandled rejection on void commands.run()",
                "recommendation": "Append .catch(() => {})",
                "sibling_pattern": r"void commands\.run\(",
                "scope_paths": ["app.ts"],
            }],
            "summary": "Pass with 1 medium.",
        }))
        assert sg(repo, ["accept-review", "p1", str(rev)])[0] == 0

        # Valid in-place fix appends .catch() while keeping `void commands.run(` prefix
        (repo / "app.ts").write_text("export function go() { void commands.run().catch(() => {}); }\n")
        _git(repo, "add", "app.ts")
        _git(repo, "commit", "-q", "-m", "append catch")
        # Without --ack-polish-sweep -> rejected; with --ack-polish-sweep -> closes cleanly!
        assert sg(repo, ["close-phase", "p1", "--verify-polish"])[0] == 1
        code_ok, cl_ok = sg(repo, ["close-phase", "p1", "--verify-polish", "--ack-polish-sweep", "M1=appended .catch() in place"])
        assert code_ok == 0
        assert cl_ok["verified_polish"] is True

    def test_final_build_gate_runs_only_on_final_phase_and_spec_refs_surface_in_packet(self, repo: Path):
        """Build-Gate: runs only on the final active phase; Source-Spec: + Spec-Ref: compile and appear in review-packet."""
        plan = repo / "plan.md"
        plan.write_text(
            "# Spec & Final Build Plan\n"
            "- Source-Spec: `docs/design-spec.md`\n"
            "- Build-Gate: `python3 -c 'import os, sys; sys.exit(0 if os.environ.get(\"ALLOW_BUILD\") == \"1\" else 1)'`\n\n"
            "## Phase p1: First\n"
            "- Mode: direct\n"
            "- Gate: `true`\n"
            "- Spec-Ref: `docs/design-spec.md:10-45`\n\n"
            "### REQ-1: First req\n"
            "- Summary: `first` MUST return 1.\n\n"
            "## Phase p2: Final\n"
            "- Mode: direct\n"
            "- Gate: `true`\n"
            "- Spec-Ref: `docs/design-spec.md:46-90, docs/design-spec.md:120-140`\n\n"
            "### REQ-2: Final req\n"
            "- Summary: `second` MUST return 2.\n"
        )
        assert sg(repo, ["compile-manifest", "plan.md", "--no-vale", "--out", ".specgate/contracts.json"])[0] == 0
        compiled = json.loads((repo / ".specgate/contracts.json").read_text())
        assert compiled["source_spec"] == "docs/design-spec.md"
        assert "ALLOW_BUILD" in compiled["final_build_cmd"]
        assert compiled["phases"][0]["spec_refs"] == ["docs/design-spec.md:10-45"]
        assert compiled["phases"][1]["spec_refs"] == ["docs/design-spec.md:46-90", "docs/design-spec.md:120-140"]

        assert sg(repo, ["init", "fbplan", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "a.go").write_text("package a\nfunc First() int { return 1 }\n")
        _git(repo, "add", "a.go")
        _git(repo, "commit", "-q", "-m", "p1")
        # Phase 1 is NOT final -> Build-Gate MUST NOT run (so ALLOW_BUILD unset still passes!)
        code_c1, chk1 = sg(repo, ["check-phase", "p1"])
        assert code_c1 == 0
        assert "final_build" not in chk1["checks"]

        _, pkt1 = sg(repo, ["review-packet", "p1"])
        pkt1_text = (repo / pkt1["packet_file"]).read_text()
        assert "docs/design-spec.md" in pkt1_text
        assert "`docs/design-spec.md:10-45`" in pkt1_text
        assert _review_and_close(repo, "p1")[0] == 0

        # Phase 2 IS final -> Build-Gate MUST run and hard-fail when ALLOW_BUILD != 1!
        assert sg(repo, ["start-phase", "p2"])[0] == 0
        (repo / "b.go").write_text("package b\nfunc Second() int { return 2 }\n")
        _git(repo, "add", "b.go")
        _git(repo, "commit", "-q", "-m", "p2")
        code_c2_fail, chk2_fail = sg(repo, ["check-phase", "p2"])
        assert code_c2_fail == 1
        assert chk2_fail["checks"]["final_build"]["passed"] is False
        assert any(f.get("check") == "final_build" for f in chk2_fail["failures"])

        code_c2_ok, chk2_ok = sg(repo, ["check-phase", "p2"], env=dict(os.environ, ALLOW_BUILD="1"))
        assert code_c2_ok == 0
        assert chk2_ok["checks"]["final_build"]["passed"] is True

        # Test-only delta after final_build passed -> skips final_build (even with ALLOW_BUILD unset!)
        (repo / "b_test.go").write_text("package b\n")
        _git(repo, "add", "b_test.go")
        _git(repo, "commit", "-q", "-m", "test-only polish")
        code_c2_skip, chk2_skip = sg(repo, ["check-phase", "p2"])
        assert code_c2_skip == 0
        assert chk2_skip["checks"]["final_build"]["skipped_test_only_delta"] is True

        # Production file change invalidates skip -> final_build runs again and fails when ALLOW_BUILD unset
        (repo / "b.go").write_text("package b\nfunc Second() int { return 3 }\n")
        _git(repo, "add", "b.go")
        _git(repo, "commit", "-q", "-m", "prod change")
        code_c2_rerun, chk2_rerun = sg(repo, ["check-phase", "p2"])
        assert code_c2_rerun == 1
        assert chk2_rerun["checks"]["final_build"]["passed"] is False

    def test_counterpart_file_fix_clears_untouched_finding(self, repo: Path):
        """A finding on a counterpart_files entry is cleared when another counterpart_files entry is modified in the delta."""
        (repo / "plan.md").write_text(
            "# Counterpart Fix Plan\n\n"
            "## Phase p1: Seam\n"
            "- Gate: `true`\n\n"
            "### REQ-1: Seam\n"
            "- Summary: CSS selector and component attribute stay aligned.\n"
            "- Counterparts: `ui/index.css`, `ui/Component.tsx`\n"
        )
        assert sg(repo, ["compile-manifest", "plan.md", "--no-vale", "--out", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["init", "cpplan", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "ui").mkdir(exist_ok=True)
        (repo / "ui/index.css").write_text("[data-hoisted='true'] { color: red; }\n")
        (repo / "ui/Component.tsx").write_text("export const C = () => '<div/>';\n")
        _git(repo, "add", "ui/index.css", "ui/Component.tsx")
        _git(repo, "commit", "-q", "-m", "initial ui")
        sha1 = _git(repo, "rev-parse", "HEAD")

        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code_pkt1, pkt1 = sg(repo, ["review-packet", "p1"])
        assert code_pkt1 == 0

        review_path = repo / pkt1["expected_review_json"]
        review_path.write_text(json.dumps({
            "contract_hash": pkt1["contract_hash"],
            "reviewed_sha": sha1,
            "traceability": [{"req_id": "REQ-1", "status": "PARTIAL", "evidence": "missing data-hoisted"}],
            "findings": [{
                "id": "F1",
                "severity": "high",
                "category": "correctness",
                "file": "ui/index.css:1",
                "summary": "Dead selector: Component.tsx never sets data-hoisted",
                "recommendation": "Add data-hoisted='true' in ui/Component.tsx",
            }],
        }))
        code_acc, _ = sg(repo, ["accept-review", "p1", str(review_path)])
        assert code_acc in (1, 2)

        # Fix in ui/Component.tsx (counterpart) without touching ui/index.css
        (repo / "ui/Component.tsx").write_text("export const C = () => '<div data-hoisted=\"true\"/>';\n")
        _git(repo, "add", "ui/Component.tsx")
        _git(repo, "commit", "-q", "-m", "fix counterpart")

        assert sg(repo, ["check-phase", "p1"])[0] == 0
        code_pkt2, pkt2 = sg(repo, ["review-packet", "p1"])
        assert code_pkt2 == 0, pkt2

    def test_gate_coverage_targeted_suppresses_uncovered_warning(self, repo: Path):
        """Gate-Coverage: targeted suppresses uncovered_gate_packages warnings unless --strict-gate-coverage is passed."""
        (repo / "pkg_a").mkdir(exist_ok=True)
        (repo / "pkg_b").mkdir(exist_ok=True)
        (repo / "pkg_a/a.test.ts").write_text("export const t = 1;\n")
        (repo / "pkg_b/b.test.ts").write_text("export const t = 1;\n")
        _git(repo, "add", "pkg_a/a.test.ts", "pkg_b/b.test.ts")
        _git(repo, "commit", "-q", "-m", "seed tests")

        (repo / "plan.md").write_text(
            "# Targeted Gate Plan\n"
            "- Gate-Coverage: targeted\n\n"
            "## Phase p1: Targeted\n"
            "- Gate: `vitest run pkg_a/a.test.ts && true || true`\n\n"
            "### REQ-1: Targeted\n"
            "- Summary: Modify pkg_b while running targeted pkg_a test.\n"
        )
        assert sg(repo, ["compile-manifest", "plan.md", "--no-vale", "--out", ".specgate/contracts.json"])[0] == 0
        compiled = json.loads((repo / ".specgate/contracts.json").read_text())
        assert compiled["gate_coverage"] == "targeted"

        assert sg(repo, ["init", "tgplan", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0
        (repo / "pkg_b/b.ts").write_text("export const b = 2;\n")
        _git(repo, "add", "pkg_b/b.ts")
        _git(repo, "commit", "-q", "-m", "touch pkg_b")

        code_ok, chk_ok = sg(repo, ["check-phase", "p1"])
        assert code_ok == 0
        assert chk_ok["checks"]["gate_package_coverage"]["gate_coverage"] == "targeted"
        assert not any(w.get("check") == "uncovered_gate_packages" for w in chk_ok.get("warnings", []))

        # Explicit --strict-gate-coverage still overrides targeted opt-out
        code_strict, chk_strict = sg(repo, ["check-phase", "p1", "--strict-gate-coverage"])
        assert code_strict == 1
        assert any(f.get("check") == "uncovered_gate_packages" for f in chk_strict.get("failures", []))

    def test_adapter_globs_exclude_transport_wrappers_and_aliases_compile(self, repo: Path):
        """Adapter-Globs prevents bindings/dispatch alone from satisfying Consume; Generated-Globs and Runtime-Gate compile."""
        (repo / "plan.md").write_text(
            "# Adapter Wiring Plan\n"
            "- Generated-Globs: `ui/bindings/**`\n"
            "- Adapter-Globs: `ui/bindings/**`, `ui/src/dispatch.ts`\n\n"
            "## Phase p1: RPC Wiring\n"
            "- Gate: `true`\n"
            "- Runtime-Gate: `true`\n\n"
            "### REQ-1: Cleanup RPC\n"
            "- Summary: UI entrypoint MUST call `cleanupStale`.\n"
            "- Define: `cleanupStale`\n"
            "- Consume: `cleanupStale` (>=1 file)\n"
        )
        assert sg(repo, ["compile-manifest", "plan.md", "--no-vale", "--out", ".specgate/contracts.json"])[0] == 0
        compiled = json.loads((repo / ".specgate/contracts.json").read_text())
        assert compiled["asset_globs"] == ["ui/bindings/**"]
        assert compiled["adapter_globs"] == ["ui/bindings/**", "ui/src/dispatch.ts"]
        assert compiled["phases"][0]["live_smoke_cmd"] == "true"

        assert sg(repo, ["init", "adplan", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "ui/bindings").mkdir(parents=True, exist_ok=True)
        (repo / "ui/src").mkdir(parents=True, exist_ok=True)
        (repo / "ui/bindings/rpc.ts").write_text("export function cleanupStale() { return 0; }\n")
        (repo / "ui/src/dispatch.ts").write_text("import { cleanupStale } from '../bindings/rpc';\nexport const runCleanup = () => cleanupStale();\n")
        _git(repo, "add", "ui/bindings/rpc.ts", "ui/src/dispatch.ts")
        _git(repo, "commit", "-q", "-m", "adapter wrappers only")

        # Only adapter files match -> MUST hard-fail must_consume_in_non_test
        code_fail, chk_fail = sg(repo, ["check-phase", "p1"])
        assert code_fail == 1
        cons_fails = [f for f in chk_fail["failures"] if f.get("check") == "must_consume_in_non_test"]
        assert len(cons_fails) == 1
        assert "excluded_adapter_files" in cons_fails[0]
        assert "ui/src/dispatch.ts" in cons_fails[0]["excluded_adapter_files"]
        assert "adapter_globs" in cons_fails[0].get("hint", "")

        # Wire a real UI consumer (1 call in 1 non-adapter file) -> MUST pass!
        (repo / "ui/src/View.tsx").write_text("import { cleanupStale } from '../bindings/rpc';\nexport const Btn = () => cleanupStale();\n")
        _git(repo, "add", "ui/src/View.tsx")
        _git(repo, "commit", "-q", "-m", "wire UI button")

        code_ok, chk_ok = sg(repo, ["check-phase", "p1"])
        assert code_ok == 0, chk_ok

    def test_glob_zero_depth_doublestar_and_dir_prefix_in_cli(self, repo: Path):
        """Generated-Globs and Adapter-Globs support root `**/*.ext`, zero-depth `dir/**/file`, and `dir/` prefixes."""
        (repo / "plan.md").write_text(
            "# Generic Glob Plan\n"
            "- Generated-Globs: `gen/`, `**/*.pb.go`\n"
            "- Adapter-Globs: `src/**/client.ts`\n\n"
            "## Phase p1: Generic Globs\n"
            "- Gate: `true`\n"
            "- Max-Files: 1\n\n"
            "### REQ-1: Entrypoint wiring\n"
            "- Summary: Non-adapter caller MUST call `invokeEndpoint`.\n"
            "- Define: `invokeEndpoint`\n"
            "- Consume: `invokeEndpoint` (>=1 file)\n"
        )
        assert sg(repo, ["compile-manifest", "plan.md", "--no-vale", "--out", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["init", "globplan", "--manifest", ".specgate/contracts.json"])[0] == 0
        assert sg(repo, ["start-phase", "p1"])[0] == 0

        (repo / "gen/proto").mkdir(parents=True, exist_ok=True)
        (repo / "src").mkdir(parents=True, exist_ok=True)
        (repo / "gen/proto/types.go").write_text("package proto\n")
        (repo / "root.pb.go").write_text("package main\n")
        # Zero intermediate dirs under src/**/client.ts -> MUST be excluded as adapter
        (repo / "src/client.ts").write_text("export function invokeEndpoint() { return 1; }\n")
        _git(repo, "add", "gen/proto/types.go", "root.pb.go", "src/client.ts")
        _git(repo, "commit", "-q", "-m", "generated and zero-depth adapter")

        code_fail, chk_fail = sg(repo, ["check-phase", "p1"])
        assert code_fail == 1
        assert any(
            f.get("check") == "must_consume_in_non_test" and "src/client.ts" in f.get("excluded_adapter_files", [])
            for f in chk_fail["failures"]
        )
        # gen/proto/types.go and root.pb.go excluded from blast_radius (only src/client.ts counted <= Max-Files 1)
        assert not any(w.get("check") == "blast_radius" for w in chk_fail.get("warnings", []))

        # Non-adapter caller outside src/**/client.ts satisfies Consume
        (repo / "src/main.ts").write_text("import { invokeEndpoint } from './client';\nexport const run = () => invokeEndpoint();\n")
        _git(repo, "add", "src/main.ts")
        _git(repo, "commit", "-q", "-m", "wire entrypoint")
        code_ok, chk_ok = sg(repo, ["check-phase", "p1"])
        assert code_ok == 0, chk_ok

