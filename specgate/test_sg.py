"""Comprehensive tests for sg.py — SpecGate deterministic contract & review gate CLI.

Runs against the real sg.py CLI via subprocess in isolated temp git repos.

Run: python3 -m pytest specgate/test_sg.py -v
"""
from __future__ import annotations

import json
import os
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
            "reviewed_sha": head1,
            "score": 4.9,
            "traceability": [{"req_id": "REQ-A", "status": "PASS", "evidence": "src/handlers.ts:1"}],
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
            "reviewed_sha": head2,
            "traceability": [{"req_id": "REQ-A", "status": "PASS", "evidence": "src/handlers.ts:1-3"}],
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
            "reviewed_sha": head3,
            "score": 4.2,  # Lower telemetry float still passes when objective counts are clean!
            "traceability": [{"req_id": "REQ-A", "status": "PASS", "evidence": "src/handlers.ts:1"}],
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
            "- This sentence intentionally exceeds thirty five distinct English words by adding extra prose clauses so that the bundled Vale occurrence check confirms compound requirements hiding multiple behaviors inside a single rambling paragraph trigger a warning during Step zero planning.\n"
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
