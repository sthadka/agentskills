#!/usr/bin/env python3
"""sg.py — SpecGate deterministic phase-gate & contract enforcement CLI.

Language-agnostic, zero-dependency (Python 3.10+ stdlib only) gate engine that
enforces spec completeness, producer->consumer wiring (excluding test files,
with single-file occurrence / regex support for CSS tokens), ban patterns,
diff-scoped dead-code markers, SHA-pinned targeted fresh-context reviews
(composing with the `reviewer` skill), and automated class-wide sibling sweeps.

All commands emit compact single-line JSON to stdout and exit 0 on pass, 1 on
gate failure, or 2 on usage/schema error.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SPECGATE_DIR = ".specgate"
ACTIVE_PLAN_FILE = "active-plan"
STATE_FILE = "state.json"

DEFAULT_TEST_GLOBS = [
    "*_test.*",
    "*.test.*",
    "*.spec.*",
    "test_*.*",
    "*/test/*",
    "*/tests/*",
    "*/__tests__/*",
    "*/testdata/*",
    "*/fixtures/*",
]

DEFAULT_IGNORE_DIRS = {
    ".git",
    ".beads",
    ".specgate",
    "node_modules",
    "dist",
    "build",
    "target",
    "vendor",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    ".nuxt",
    "coverage",
    ".pytest_cache",
}

DEFAULT_DEAD_CODE_MARKER_RE = (
    r"#\[allow\(dead_code\)\]|# noqa:\s*F841|//\s*@ts-ignore\b|\bTODO\b|\bFIXME\b|\bHACK\b"
)

VALID_EXEC_MODES = ("direct", "swarm")
VALID_REQ_STATUSES = ("PASS", "PARTIAL", "MISSING")
VALID_SEVERITIES = ("critical", "high", "medium", "low", "info")


# ── Helpers ─────────────────────────────────────────────────────


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _out(obj: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(obj, separators=(",", ":")))
    if exit_code != 0:
        sys.exit(exit_code)


def _fail(msg: str, exit_code: int = 1, **extra: Any) -> None:
    payload: dict[str, Any] = {"ok": False, "error": msg}
    payload.update(extra)
    _out(payload, exit_code=exit_code)


def _run(cmd: str, cwd: Path | None = None, timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        shell=True,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _repo_root() -> Path:
    r = _run("git rev-parse --show-toplevel")
    if r.returncode == 0 and r.stdout.strip():
        return Path(r.stdout.strip()).resolve()
    return Path.cwd().resolve()


def _head_sha(root: Path) -> str:
    r = _run("git rev-parse HEAD", cwd=root)
    if r.returncode != 0 or not r.stdout.strip():
        return ""
    return r.stdout.strip()


def _specgate_root(root: Path) -> Path:
    return root / SPECGATE_DIR


def _active_state_path(root: Path, plan_name: str = "") -> Path:
    sg_dir = _specgate_root(root)
    if not plan_name:
        active = sg_dir / ACTIVE_PLAN_FILE
        if not active.exists():
            _fail("No active SpecGate plan. Run `sg.py init <plan-name> --manifest <path>` first.", exit_code=2)
        plan_name = active.read_text().strip()
    if not plan_name:
        _fail("Empty .specgate/active-plan. Run `sg.py init <plan-name>` first.", exit_code=2)
    return sg_dir / plan_name / STATE_FILE


def _load_state(root: Path, plan_name: str = "") -> tuple[dict[str, Any], Path]:
    sp = _active_state_path(root, plan_name)
    if not sp.exists():
        _fail(f"State file not found at {sp}", exit_code=2)
    return json.loads(sp.read_text()), sp


def _save_state(state: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    tmp.replace(path)


def _load_manifest(manifest_path: Path) -> dict[str, Any]:
    if not manifest_path.exists():
        _fail(f"Manifest not found: {manifest_path}", exit_code=2)
    try:
        data = json.loads(manifest_path.read_text())
    except json.JSONDecodeError as e:
        _fail(f"Manifest invalid JSON: {e}", exit_code=2)
    if not isinstance(data, dict):
        _fail("Manifest root must be a JSON object.", exit_code=2)
    return data


def _is_test_file(rel_path: str, test_globs: list[str]) -> bool:
    norm = rel_path.replace("\\", "/")
    name = norm.rsplit("/", 1)[-1]
    for pat in test_globs:
        if fnmatch.fnmatch(norm, pat) or fnmatch.fnmatch(name, pat):
            return True
    return False


def _matches_any_glob(rel_path: str, globs: list[str]) -> bool:
    if not globs:
        return True
    norm = rel_path.replace("\\", "/")
    name = norm.rsplit("/", 1)[-1]
    for pat in globs:
        p = pat.rstrip("/")
        if norm == p or norm.startswith(p + "/"):
            return True
        if fnmatch.fnmatch(norm, pat) or fnmatch.fnmatch(name, pat):
            return True
    return False


def _iter_repo_files(
    root: Path,
    ignore_dirs: set[str] | None = None,
    include_paths: list[str] | None = None,
    exclude_paths: list[str] | None = None,
) -> list[str]:
    """Return sorted repo-relative POSIX paths of text-searchable files."""
    ig = ignore_dirs if ignore_dirs is not None else DEFAULT_IGNORE_DIRS
    r = _run("git ls-files --cached --others --exclude-standard", cwd=root)
    candidates: list[str] = []
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            rel = line.strip()
            if not rel:
                continue
            parts = Path(rel).parts
            if any(p in ig for p in parts):
                continue
            if (root / rel).is_file():
                candidates.append(rel.replace("\\", "/"))
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in ig]
            for fn in filenames:
                full = Path(dirpath) / fn
                rel = full.relative_to(root).as_posix()
                candidates.append(rel)

    out: list[str] = []
    for rel in sorted(set(candidates)):
        if include_paths and not _matches_any_glob(rel, include_paths):
            continue
        if exclude_paths and _matches_any_glob(rel, exclude_paths):
            continue
        out.append(rel)
    return out


def _read_text_safe(path: Path, max_bytes: int = 2_000_000) -> str | None:
    try:
        st = path.stat()
        if st.st_size > max_bytes:
            return None
        raw = path.read_bytes()
        if b"\x00" in raw[:4096]:
            return None
        return raw.decode("utf-8", errors="ignore")
    except OSError:
        return None


def _changed_files_since(root: Path, start_sha: str) -> list[str]:
    """All tracked/untracked changed files since start_sha (committed + working tree)."""
    files: set[str] = set()
    if start_sha:
        r1 = _run(f"git diff --name-only {start_sha} HEAD", cwd=root)
        if r1.returncode == 0:
            files.update(f.strip() for f in r1.stdout.splitlines() if f.strip())
    r2 = _run("git diff --name-only", cwd=root)
    if r2.returncode == 0:
        files.update(f.strip() for f in r2.stdout.splitlines() if f.strip())
    r3 = _run("git diff --cached --name-only", cwd=root)
    if r3.returncode == 0:
        files.update(f.strip() for f in r3.stdout.splitlines() if f.strip())
    r4 = _run("git ls-files --others --exclude-standard", cwd=root)
    if r4.returncode == 0:
        files.update(f.strip() for f in r4.stdout.splitlines() if f.strip())
    return sorted(
        f for f in files
        if not f.startswith(SPECGATE_DIR + "/") and not f.startswith(".beads/")
    )


def _added_diff_lines(root: Path, start_sha: str, rel_paths: list[str] | None = None) -> list[tuple[str, int, str]]:
    """Return list of (file, line_no, text) for lines added since start_sha."""
    if not start_sha:
        return []
    pathspec = ""
    if rel_paths:
        pathspec = " -- " + " ".join(shlex.quote(p) for p in rel_paths)
    r = _run(f"git diff -U0 {start_sha}{pathspec}", cwd=root)
    if r.returncode != 0:
        return []
    hits: list[tuple[str, int, str]] = []
    cur_file = ""
    cur_line = 0
    for line in r.stdout.splitlines():
        if line.startswith("+++ b/"):
            cur_file = line[6:].strip()
        elif line.startswith("@@ "):
            m = re.search(r"\+(\d+)", line)
            cur_line = int(m.group(1)) if m else 0
        elif line.startswith("+") and not line.startswith("+++"):
            hits.append((cur_file, cur_line, line[1:]))
            cur_line += 1
    return hits


def _git_dirty_files(root: Path) -> list[str]:
    r = _run("git status --porcelain", cwd=root)
    if r.returncode != 0:
        return []
    dirty: list[str] = []
    for line in r.stdout.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip()
        if path.startswith(SPECGATE_DIR + "/") or path.startswith(".beads/"):
            continue
        dirty.append(path)
    return sorted(dirty)


# ── Markdown Plan -> Contract Manifest Compiler ─────────────────


def _extract_backtick_tokens(text: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(r"`([^`]+)`", text) if m.group(1).strip()]


def compile_markdown_plan(md_text: str, default_name: str = "compiled-plan") -> dict[str, Any]:
    """Compile a markdown plan/spec into a SpecGate contract manifest.

    Supports two forms (single source of truth in plan.md):
      1. An embedded ```specgate JSON block inside plan.md (takes precedence).
      2. Structured markdown headings & indented contract keys:
         ## Phase <id>: <title>
         - Mode: direct | swarm
         - Gate: `<strict_gate_cmd>`
         - Oracle: `<mechanical_oracle_cmd>`
         - Live: `<live_smoke_cmd>`
         - Max-Files: 15
         ### <REQ-ID>: <summary>
         - Define: `symA`, `symB`
         - Consume: `symA` (>=2 files), `var(--tok)` (>=1 file, regex)
         - Forbid: `INSERT OR REPLACE` in `internal/`
         - Counterparts: `src/parser.ts`, `src/renderer.tsx`
         - Negative-Boundary: hovering tooltip does not suppress j/k
         - Verify: `go test -race ./...`
    """
    # Form 1: embedded ```specgate JSON block
    block_m = re.search(r"```specgate\s*\n(.*?)\n```", md_text, re.DOTALL)
    if block_m:
        data = json.loads(block_m.group(1))
        if isinstance(data, dict):
            data.setdefault("name", default_name)
            return data

    # Form 2: structured markdown phases + requirements
    title_m = re.search(r"^#\s+(.+)$", md_text, re.MULTILINE)
    plan_name = title_m.group(1).strip() if title_m else default_name

    phases: list[dict[str, Any]] = []
    cur_phase: dict[str, Any] | None = None
    cur_req: dict[str, Any] | None = None

    phase_re = re.compile(r"^#{2,3}\s+Phase\s+([A-Za-z0-9._-]+)(?:\s*[:—-]\s*(.+))?$", re.IGNORECASE)
    req_heading_re = re.compile(r"^#{3,4}\s+([A-Z][A-Z0-9._-]+)\s*[:—-]\s*(.+)$")
    req_bullet_re = re.compile(r"^[-*]\s+\*\*([A-Z][A-Z0-9._-]+)\*\*\s*[:—-]\s*(.+)$")

    for raw_line in md_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        pm = phase_re.match(line)
        if pm:
            cur_phase = {
                "id": pm.group(1).strip(),
                "title": (pm.group(2) or "").strip(),
                "execution_mode": "direct",
                "max_files": 15,
                "strict_gate_cmd": "",
                "requirements": [],
            }
            phases.append(cur_phase)
            cur_req = None
            continue

        if cur_phase is None:
            continue

        rm = req_heading_re.match(line) or req_bullet_re.match(line)
        if rm:
            cur_req = {
                "id": rm.group(1).strip(),
                "summary": rm.group(2).strip(),
            }
            cur_phase["requirements"].append(cur_req)
            continue

        # Parse metadata key: value bullets (either phase-level or requirement-level)
        kv_m = re.match(r"^(?:[-*]\s+)?(?:\*\*)?([A-Za-z][A-Za-z0-9_-]*)(?:\*\*)?\s*:\s*(.+)$", line)
        if not kv_m:
            continue
        key = kv_m.group(1).strip().lower()
        val = kv_m.group(2).strip()

        if cur_req is None:
            if key == "mode":
                cur_phase["execution_mode"] = val.strip("` ").lower()
            elif key in ("gate", "strict_gate_cmd", "strict-gate"):
                toks = _extract_backtick_tokens(val)
                cur_phase["strict_gate_cmd"] = toks[0] if toks else val
            elif key in ("oracle", "mechanical_oracle_cmd", "mechanical-oracle"):
                toks = _extract_backtick_tokens(val)
                cur_phase["mechanical_oracle_cmd"] = toks[0] if toks else val
            elif key in ("live", "live_smoke_cmd", "live-smoke"):
                toks = _extract_backtick_tokens(val)
                cur_phase["live_smoke_cmd"] = toks[0] if toks else val
            elif key in ("max-files", "max_files"):
                num_m = re.search(r"\d+", val)
                if num_m:
                    cur_phase["max_files"] = int(num_m.group(0))
        else:
            if key in ("define", "must-define", "must_define"):
                toks = _extract_backtick_tokens(val) or [v.strip() for v in val.split(",") if v.strip()]
                cur_req.setdefault("must_define", []).extend(toks)
            elif key in ("consume", "must-consume", "must_consume_in_non_test"):
                # Parse entries like: `Foo` (>=2 files), `var(--tok)` (>=1 file, regex, >=2 occurrences)
                for part in re.split(r",\s*(?=`)", val):
                    toks = _extract_backtick_tokens(part)
                    if not toks:
                        continue
                    sym = toks[0]
                    mf_m = re.search(r">=\s*(\d+)\s*file", part, re.IGNORECASE)
                    mo_m = re.search(r">=\s*(\d+)\s*occ", part, re.IGNORECASE)
                    is_regex = bool(re.search(r"\bregex\b", part, re.IGNORECASE))
                    entry: dict[str, Any] = {}
                    if is_regex:
                        entry["consume_pattern"] = sym
                        entry["symbol"] = sym
                    else:
                        entry["symbol"] = sym
                    if mf_m:
                        entry["min_files"] = int(mf_m.group(1))
                    if mo_m:
                        entry["min_occurrences"] = int(mo_m.group(1))
                    cur_req.setdefault("must_consume_in_non_test", []).append(entry)
            elif key in ("forbid", "ban", "must-not-exist", "must_not_exist"):
                toks = _extract_backtick_tokens(val)
                if toks:
                    ban: dict[str, Any] = {"pattern": toks[0]}
                    if len(toks) > 1:
                        ban["paths"] = toks[1:]
                    cur_req.setdefault("must_not_exist", []).append(ban)
            elif key in ("counterparts", "counterpart-files", "counterpart_files"):
                toks = _extract_backtick_tokens(val)
                if toks:
                    cur_req.setdefault("counterpart_files", []).extend(toks)
                else:
                    cur_req.setdefault("counterparts", []).append(val)
            elif key in ("negative-boundary", "negative_boundary", "negative-boundaries"):
                cur_req.setdefault("negative_boundaries", []).append(val)
            elif key in ("verify", "verify_cmd", "verify-cmd"):
                toks = _extract_backtick_tokens(val)
                cur_req["verify_cmd"] = toks[0] if toks else val

    return {"name": plan_name, "phases": phases}


# ── Manifest Validation ─────────────────────────────────────────


def validate_manifest_data(data: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Validate contract manifest structure; return (errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []
    phases = data.get("phases")
    if not isinstance(phases, list) or len(phases) == 0:
        errors.append("Manifest must define a non-empty 'phases' array.")
        return errors, warnings

    seen_phases: set[str] = set()
    seen_reqs: set[str] = set()

    for idx, ph in enumerate(phases):
        prefix = f"phases[{idx}]"
        if not isinstance(ph, dict):
            errors.append(f"{prefix} must be an object.")
            continue
        pid = ph.get("id")
        if not isinstance(pid, str) or not pid.strip():
            errors.append(f"{prefix}.id must be a non-empty string.")
        elif pid in seen_phases:
            errors.append(f"Duplicate phase id: '{pid}'.")
        else:
            seen_phases.add(pid)
            prefix = f"phase '{pid}'"

        mode = ph.get("execution_mode", "direct")
        if mode not in VALID_EXEC_MODES:
            errors.append(f"{prefix}.execution_mode must be one of {VALID_EXEC_MODES}, got '{mode}'.")
        if mode == "swarm" and not str(ph.get("mechanical_oracle_cmd", "")).strip():
            errors.append(
                f"{prefix}: execution_mode='swarm' requires a non-empty 'mechanical_oracle_cmd' "
                "(parallel write workers are only allowed when a compiler/linter oracle enforces completeness)."
            )

        if not str(ph.get("strict_gate_cmd", "")).strip():
            errors.append(f"{prefix}.strict_gate_cmd must be a non-empty shell command.")

        max_files = ph.get("max_files", 15)
        if not isinstance(max_files, int) or max_files < 1:
            errors.append(f"{prefix}.max_files must be a positive integer.")
        elif mode == "direct" and max_files > 15:
            warnings.append(
                f"{prefix}: max_files={max_files} exceeds recommended direct-phase cap (15); consider splitting."
            )

        reqs = ph.get("requirements")
        if not isinstance(reqs, list) or len(reqs) == 0:
            errors.append(f"{prefix}.requirements must be a non-empty array.")
            continue

        for ridx, req in enumerate(reqs):
            rprefix = f"{prefix}.requirements[{ridx}]"
            if not isinstance(req, dict):
                errors.append(f"{rprefix} must be an object.")
                continue
            rid = req.get("id")
            if not isinstance(rid, str) or not rid.strip():
                errors.append(f"{rprefix}.id must be a non-empty string.")
            elif rid in seen_reqs:
                errors.append(f"Duplicate requirement id: '{rid}'.")
            else:
                seen_reqs.add(rid)
                rprefix = f"{prefix}/{rid}"

            if not isinstance(req.get("summary"), str) or not req["summary"].strip():
                errors.append(f"{rprefix}.summary must be a non-empty string.")

            for entry in req.get("must_consume_in_non_test", []):
                if not isinstance(entry, dict):
                    errors.append(f"{rprefix}.must_consume_in_non_test entries must be objects.")
                    continue
                sym = str(entry.get("symbol", "")).strip()
                cpat = str(entry.get("consume_pattern", "")).strip()
                if not sym and not cpat:
                    errors.append(f"{rprefix}.must_consume_in_non_test requires 'symbol' or 'consume_pattern'.")
                if cpat:
                    try:
                        re.compile(cpat)
                    except re.error as e:
                        errors.append(f"{rprefix}.must_consume_in_non_test invalid consume_pattern '{cpat}': {e}")
                mf = entry.get("min_files", 2)
                if not isinstance(mf, int) or mf < 1:
                    errors.append(f"{rprefix}.must_consume_in_non_test['{sym or cpat}'].min_files must be >= 1.")
                if "min_occurrences" in entry:
                    mo = entry["min_occurrences"]
                    if not isinstance(mo, int) or mo < 1:
                        errors.append(f"{rprefix}.must_consume_in_non_test['{sym or cpat}'].min_occurrences must be >= 1.")

            for ban in req.get("must_not_exist", []):
                if not isinstance(ban, dict) or not str(ban.get("pattern", "")).strip():
                    errors.append(f"{rprefix}.must_not_exist entries require non-empty 'pattern'.")
                else:
                    try:
                        re.compile(ban["pattern"])
                    except re.error as e:
                        errors.append(f"{rprefix}.must_not_exist invalid regex '{ban['pattern']}': {e}")

    return errors, warnings


def _get_phase(manifest: dict[str, Any], phase_id: str) -> tuple[int, dict[str, Any]]:
    for idx, ph in enumerate(manifest.get("phases", [])):
        if ph.get("id") == phase_id:
            return idx, ph
    _fail(f"Phase '{phase_id}' not found in manifest.", exit_code=2)
    raise AssertionError("unreachable")


# ── Commands ────────────────────────────────────────────────────


def _run_vale_plan_lint(
    plan_path: Path,
    config_path: Path | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Run bundled STELite Vale prose linter if `vale` is on PATH; skip gracefully otherwise."""
    vale_bin = shutil.which("vale")
    if not vale_bin:
        return {
            "ok": True,
            "skipped": True,
            "reason": "vale not found on PATH",
            "counts": {"error": 0, "warning": 0, "suggestion": 0},
            "alerts": [],
        }

    cfg = config_path if config_path else (Path(__file__).resolve().parent / "vale.ini")
    if not cfg.exists():
        return {
            "ok": True,
            "skipped": True,
            "reason": f"vale config not found at {cfg}",
            "counts": {"error": 0, "warning": 0, "suggestion": 0},
            "alerts": [],
        }

    r = subprocess.run(
        [vale_bin, "--no-global", f"--config={cfg}", "--output=JSON", str(plan_path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    raw_out = r.stdout.strip()
    try:
        parsed = json.loads(raw_out) if raw_out else {}
    except json.JSONDecodeError:
        return {
            "ok": False,
            "skipped": False,
            "error": f"vale returned non-JSON output (exit {r.returncode}): {(r.stderr or raw_out)[:200]}",
            "counts": {"error": 1, "warning": 0, "suggestion": 0},
            "alerts": [],
        }

    counts = {"error": 0, "warning": 0, "suggestion": 0}
    alerts: list[dict[str, Any]] = []
    for _, items in parsed.items():
        if not isinstance(items, list):
            continue
        for item in items:
            sev = str(item.get("Severity", "suggestion")).lower()
            if sev in counts:
                counts[sev] += 1
            span = item.get("Span") or [0, 0]
            alerts.append({
                "line": item.get("Line", 0),
                "col": span[0] if isinstance(span, list) and span else 0,
                "severity": sev,
                "check": item.get("Check", ""),
                "match": item.get("Match", ""),
                "message": item.get("Message", ""),
            })

    alerts.sort(key=lambda a: (a["line"], a["col"]))
    passed = counts["error"] == 0 and (not strict or counts["warning"] == 0)
    return {
        "ok": passed,
        "skipped": False,
        "config": str(cfg),
        "counts": counts,
        "alerts": alerts,
    }


def cmd_lint_plan(args: argparse.Namespace) -> None:
    root = _repo_root()
    src = Path(args.plan_md)
    if not src.is_absolute():
        src = root / src
    if not src.exists():
        _fail(f"Plan markdown not found: {src}", exit_code=2)
    cfg = Path(args.config) if args.config else None
    if cfg and not cfg.is_absolute():
        cfg = root / cfg
    res = _run_vale_plan_lint(src, config_path=cfg, strict=bool(args.strict))
    res["plan"] = os.path.relpath(src.resolve(), root)
    _out(res, exit_code=0 if res["ok"] else 1)


def cmd_compile_manifest(args: argparse.Namespace) -> None:
    root = _repo_root()
    src = Path(args.plan_md)
    if not src.is_absolute():
        src = root / src
    if not src.exists():
        _fail(f"Plan markdown not found: {src}", exit_code=2)

    try:
        manifest = compile_markdown_plan(src.read_text(), default_name=src.stem)
    except json.JSONDecodeError as e:
        _fail(f"Embedded ```specgate block invalid JSON: {e}", exit_code=2)
    plan_lint = (
        {"ok": True, "skipped": True, "reason": "--no-vale specified", "counts": {"error": 0, "warning": 0, "suggestion": 0}, "alerts": []}
        if getattr(args, "no_vale", False)
        else _run_vale_plan_lint(src)
    )

    errors, warnings = validate_manifest_data(manifest)
    if not plan_lint["ok"]:
        errors.append(
            f"Vale STELite reported {plan_lint['counts']['error']} error(s) in {src.name}; clarify vague/unfinished plan wording before compiling (or pass --no-vale)."
        )
    if errors:
        _out({"ok": False, "source": str(src), "errors": errors, "warnings": warnings, "plan_lint": plan_lint}, exit_code=1)

    out_path = Path(args.out) if args.out else (_specgate_root(root) / "contracts.json")
    if not out_path.is_absolute():
        out_path = root / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, indent=2) + "\n")

    _out({
        "ok": True,
        "source": os.path.relpath(src.resolve(), root),
        "manifest": os.path.relpath(out_path.resolve(), root),
        "phases": len(manifest["phases"]),
        "requirements": sum(len(p["requirements"]) for p in manifest["phases"]),
        "warnings": warnings,
        "plan_lint": plan_lint,
    })

def cmd_validate_manifest(args: argparse.Namespace) -> None:
    root = _repo_root()
    mp = Path(args.manifest)
    if not mp.is_absolute():
        mp = root / mp
    data = _load_manifest(mp)
    errors, warnings = validate_manifest_data(data)
    if errors:
        _out({"ok": False, "manifest": str(mp), "errors": errors, "warnings": warnings}, exit_code=1)
    phases = data["phases"]
    total_reqs = sum(len(p["requirements"]) for p in phases)
    _out({
        "ok": True,
        "manifest": str(mp),
        "phases": len(phases),
        "requirements": total_reqs,
        "warnings": warnings,
    })


def cmd_init(args: argparse.Namespace) -> None:
    root = _repo_root()
    sg_dir = _specgate_root(root)
    plan_dir = sg_dir / args.plan_name
    plan_dir.mkdir(parents=True, exist_ok=True)

    mp = Path(args.manifest)
    if not mp.is_absolute():
        mp = root / mp
    manifest = _load_manifest(mp)
    errors, warnings = validate_manifest_data(manifest)
    if errors:
        _out({"ok": False, "errors": errors, "warnings": warnings}, exit_code=1)

    manifest_rel = os.path.relpath(mp.resolve(), root)
    spec_rel = ""
    if args.spec:
        sp = Path(args.spec)
        if not sp.is_absolute():
            sp = root / sp
        spec_rel = os.path.relpath(sp.resolve(), root)
    invariants_rel = ""
    if args.invariants:
        ip = Path(args.invariants)
        if not ip.is_absolute():
            ip = root / ip
        invariants_rel = os.path.relpath(ip.resolve(), root)

    # Copy sg.py (and bundled vale.ini + styles/ if present) into .specgate/
    local_sg = sg_dir / "sg.py"
    src_sg = Path(__file__).resolve()
    if src_sg != local_sg.resolve():
        shutil.copy2(src_sg, local_sg)
        src_vale = src_sg.parent / "vale.ini"
        if src_vale.exists():
            shutil.copy2(src_vale, sg_dir / "vale.ini")
        src_styles = src_sg.parent / "styles"
        if src_styles.is_dir():
            dst_styles = sg_dir / "styles"
            if dst_styles.exists():
                shutil.rmtree(dst_styles)
            shutil.copytree(src_styles, dst_styles)
    base_sha = _head_sha(root)
    phase_states = {
        ph["id"]: {
            "status": "pending",
            "execution_mode": ph.get("execution_mode", "direct"),
            "start_sha": "",
            "checked_sha": "",
            "reviewed_sha": "",
            "end_sha": "",
            "mechanical_pass": False,
            "review_pass": False,
            "fix_cycles": 0,
            "last_score": None,
            "last_warnings": [],
        }
        for ph in manifest["phases"]
    }

    state = {
        "plan_name": args.plan_name,
        "manifest": manifest_rel,
        "spec": spec_rel,
        "invariants": invariants_rel,
        "base_sha": base_sha,
        "created_at": _now(),
        "thresholds": {
            "max_medium": args.max_medium,
            "max_fix_cycles": args.max_fix_cycles,
        },
        "phases": phase_states,
    }
    state_path = plan_dir / STATE_FILE
    _save_state(state, state_path)
    (sg_dir / ACTIVE_PLAN_FILE).write_text(args.plan_name + "\n")

    _out({
        "ok": True,
        "plan_name": args.plan_name,
        "state_path": str(state_path),
        "base_sha": base_sha,
        "phases": list(phase_states.keys()),
        "thresholds": state["thresholds"],
        "warnings": warnings,
    })


def cmd_start_phase(args: argparse.Namespace) -> None:
    root = _repo_root()
    state, state_path = _load_state(root)
    manifest = _load_manifest(root / state["manifest"])
    idx, phase = _get_phase(manifest, args.phase_id)

    for prev in manifest["phases"][:idx]:
        prev_st = state["phases"].get(prev["id"], {}).get("status")
        if prev_st != "closed":
            _fail(
                f"Cannot start phase '{args.phase_id}' before prior phase '{prev['id']}' is closed (status='{prev_st}').",
                exit_code=1,
            )

    pstate = state["phases"][args.phase_id]
    if pstate["status"] == "closed":
        _fail(f"Phase '{args.phase_id}' is already closed.", exit_code=1)

    head = _head_sha(root)
    pstate["status"] = "active"
    if not pstate["start_sha"]:
        pstate["start_sha"] = head
    pstate["started_at"] = _now()
    _save_state(state, state_path)

    _out({
        "ok": True,
        "phase": args.phase_id,
        "execution_mode": phase.get("execution_mode", "direct"),
        "start_sha": pstate["start_sha"],
        "max_files": phase.get("max_files", 15),
        "requirements": [r["id"] for r in phase["requirements"]],
    })


def cmd_check_phase(args: argparse.Namespace) -> None:
    root = _repo_root()
    state, state_path = _load_state(root)
    manifest = _load_manifest(root / state["manifest"])
    _, phase = _get_phase(manifest, args.phase_id)
    pstate = state["phases"][args.phase_id]

    if pstate["status"] == "pending":
        _fail(f"Phase '{args.phase_id}' has not been started. Run `sg.py start-phase {args.phase_id}` first.", exit_code=1)

    test_globs = manifest.get("test_globs", DEFAULT_TEST_GLOBS)
    ignore_dirs = set(DEFAULT_IGNORE_DIRS) | set(manifest.get("ignore_dirs", []))
    all_files = _iter_repo_files(root, ignore_dirs=ignore_dirs)
    prod_files = [f for f in all_files if not _is_test_file(f, test_globs)]

    text_cache: dict[str, str | None] = {}

    def get_text(rel: str) -> str | None:
        if rel not in text_cache:
            text_cache[rel] = _read_text_safe(root / rel)
        return text_cache[rel]

    failures: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}

    # 1. Strict toolchain gate command
    strict_cmd = phase["strict_gate_cmd"]
    r_strict = _run(strict_cmd, cwd=root)
    checks["strict_gate"] = {
        "cmd": strict_cmd,
        "exit_code": r_strict.returncode,
        "passed": r_strict.returncode == 0,
    }
    if r_strict.returncode != 0:
        tail = (r_strict.stdout + "\n" + r_strict.stderr).strip().splitlines()[-20:]
        failures.append({
            "check": "strict_gate",
            "cmd": strict_cmd,
            "exit_code": r_strict.returncode,
            "output_tail": "\n".join(tail),
        })

    # 2. Mechanical oracle command (mandatory for swarm mode, optional otherwise)
    oracle_cmd = str(phase.get("mechanical_oracle_cmd", "")).strip()
    if oracle_cmd:
        r_oracle = _run(oracle_cmd, cwd=root)
        checks["mechanical_oracle"] = {
            "cmd": oracle_cmd,
            "exit_code": r_oracle.returncode,
            "passed": r_oracle.returncode == 0,
        }
        if r_oracle.returncode != 0:
            tail = (r_oracle.stdout + "\n" + r_oracle.stderr).strip().splitlines()[-15:]
            failures.append({
                "check": "mechanical_oracle",
                "cmd": oracle_cmd,
                "exit_code": r_oracle.returncode,
                "output_tail": "\n".join(tail),
            })

    # 3, 4, 5, 6. Per-requirement deterministic code invariants
    start_sha = pstate.get("start_sha") or state.get("base_sha", "")
    changed_files = _changed_files_since(root, start_sha)
    changed_prod_files = [f for f in changed_files if not _is_test_file(f, test_globs)]
    changed_test_files = [f for f in changed_files if _is_test_file(f, test_globs)]

    req_results: list[dict[str, Any]] = []
    for req in phase["requirements"]:
        rid = req["id"]
        req_failures: list[str] = []

        # 3. must_define (symbol must appear in >= 1 non-test production file)
        for sym in req.get("must_define", []):
            hits = [f for f in prod_files if (txt := get_text(f)) is not None and sym in txt]
            if not hits:
                req_failures.append(f"must_define missing in non-test files: '{sym}'")
                failures.append({"check": "must_define", "req_id": rid, "symbol": sym})

        # 4. must_consume_in_non_test (producer + consumer wiring, excluding test files;
        # supports min_files, min_occurrences, and consume_pattern regex for single-file CSS tokens!)
        for cons in req.get("must_consume_in_non_test", []):
            sym = str(cons.get("symbol", "")).strip()
            cpat_raw = str(cons.get("consume_pattern", "")).strip()
            min_files = cons.get("min_files", 2)
            # When min_files == 1 without a dedicated consume_pattern, require >= 2 occurrences
            # (e.g., definition + consumption in the same stylesheet/module).
            default_min_occ = 1 if cpat_raw else (2 if min_files == 1 else min_files)
            min_occ = cons.get("min_occurrences", default_min_occ)

            inc = cons.get("include_globs", [])
            exc = cons.get("exclude_globs", [])
            scoped_prod = [
                f for f in prod_files
                if _matches_any_glob(f, inc) and (not exc or not _matches_any_glob(f, exc))
            ]

            cpat = re.compile(cpat_raw) if cpat_raw else None
            matched_files: list[str] = []
            total_occurrences = 0
            for f in scoped_prod:
                txt = get_text(f)
                if txt is None:
                    continue
                if cpat is not None:
                    cnt = len(cpat.findall(txt))
                else:
                    cnt = txt.count(sym)
                if cnt > 0:
                    matched_files.append(f)
                    total_occurrences += cnt

            label = cpat_raw or sym
            if len(matched_files) < min_files or total_occurrences < min_occ:
                req_failures.append(
                    f"dead/under-consumed '{label}': {len(matched_files)} non-test file(s) "
                    f"({total_occurrences} occ), need >= {min_files} file(s) and >= {min_occ} occ "
                    f"(found: {matched_files[:5]})"
                )
                failures.append({
                    "check": "must_consume_in_non_test",
                    "req_id": rid,
                    "symbol": label,
                    "found_non_test_files": matched_files[:10],
                    "found_occurrences": total_occurrences,
                    "min_files": min_files,
                    "min_occurrences": min_occ,
                })

        # 5. must_not_exist (ban-pattern check)
        for ban in req.get("must_not_exist", []):
            pat = re.compile(ban["pattern"])
            ban_paths = ban.get("paths", [])
            ban_excl = ban.get("exclude_paths", [])
            include_tests = bool(ban.get("include_tests", False))
            pool = all_files if include_tests else prod_files
            scoped = [
                f for f in pool
                if _matches_any_glob(f, ban_paths) and (not ban_excl or not _matches_any_glob(f, ban_excl))
            ]
            ban_hits: list[str] = []
            for f in scoped:
                txt = get_text(f)
                if txt is None:
                    continue
                for lineno, line in enumerate(txt.splitlines(), 1):
                    if pat.search(line):
                        ban_hits.append(f"{f}:{lineno}")
                        if len(ban_hits) >= 10:
                            break
                if len(ban_hits) >= 10:
                    break
            if ban_hits:
                req_failures.append(f"forbidden pattern '{ban['pattern']}' matched: {ban_hits[:5]}")
                failures.append({
                    "check": "must_not_exist",
                    "req_id": rid,
                    "pattern": ban["pattern"],
                    "reason": ban.get("reason", ""),
                    "hits": ban_hits,
                })

        # 6. Optional per-requirement executable verify_cmd
        vcmd = str(req.get("verify_cmd", "")).strip()
        if vcmd:
            rv = _run(vcmd, cwd=root)
            if rv.returncode != 0:
                tail = (rv.stdout + "\n" + rv.stderr).strip().splitlines()[-12:]
                req_failures.append(f"verify_cmd failed (exit {rv.returncode}): {vcmd}")
                failures.append({
                    "check": "req_verify_cmd",
                    "req_id": rid,
                    "cmd": vcmd,
                    "exit_code": rv.returncode,
                    "output_tail": "\n".join(tail),
                })

        req_results.append({
            "req_id": rid,
            "passed": len(req_failures) == 0,
            "failures": req_failures,
        })

    checks["requirements"] = req_results

    # 7a. Blast-radius advisory warning (non-blocking — surfaced to reviewer & status)
    max_files = phase.get("max_files", 15)
    over_cap = len(changed_prod_files) > max_files
    checks["blast_radius"] = {
        "changed_non_test_files": len(changed_prod_files),
        "max_files": max_files,
        "within_cap": not over_cap,
    }
    if over_cap:
        warnings.append({
            "check": "blast_radius",
            "changed_non_test_files": len(changed_prod_files),
            "max_files": max_files,
            "message": f"Phase touched {len(changed_prod_files)} non-test files (recommended cap: {max_files}); reviewer should apply elevated scrutiny.",
        })

    # 7b. Dead-code / placeholder markers in newly added diff lines (non-test files)
    marker_re_str = manifest.get("dead_code_marker_regex", DEFAULT_DEAD_CODE_MARKER_RE)
    marker_hits: list[str] = []
    if marker_re_str and start_sha and not args.allow_markers:
        marker_re = re.compile(marker_re_str)
        for f, lineno, line_text in _added_diff_lines(root, start_sha, changed_prod_files):
            if _is_test_file(f, test_globs):
                continue
            if marker_re.search(line_text):
                marker_hits.append(f"{f}:{lineno}: {line_text.strip()[:100]}")
                if len(marker_hits) >= 15:
                    break
        if marker_hits:
            failures.append({
                "check": "dead_code_markers",
                "hits": marker_hits,
            })
    checks["dead_code_markers"] = {"hits": len(marker_hits), "passed": len(marker_hits) == 0}

    # 7c. Optional live smoke command
    live_cmd = str(phase.get("live_smoke_cmd", "")).strip()
    if live_cmd and not args.skip_live:
        r_live = _run(live_cmd, cwd=root)
        checks["live_smoke"] = {
            "cmd": live_cmd,
            "exit_code": r_live.returncode,
            "passed": r_live.returncode == 0,
        }
        if r_live.returncode != 0:
            tail = (r_live.stdout + "\n" + r_live.stderr).strip().splitlines()[-15:]
            failures.append({
                "check": "live_smoke",
                "cmd": live_cmd,
                "exit_code": r_live.returncode,
                "output_tail": "\n".join(tail),
            })

    passed = len(failures) == 0
    head = _head_sha(root)
    pstate["mechanical_pass"] = passed
    pstate["checked_sha"] = head if passed else ""
    pstate["last_checked_at"] = _now()
    pstate["last_warnings"] = warnings
    if pstate.get("reviewed_sha") and pstate["reviewed_sha"] != head:
        pstate["review_pass"] = False
    _save_state(state, state_path)

    _out(
        {
            "ok": passed,
            "phase": args.phase_id,
            "head_sha": head,
            "changed_non_test_files": len(changed_prod_files),
            "changed_test_files": len(changed_test_files),
            "failure_count": len(failures),
            "failures": failures,
            "warnings": warnings,
            "checks": checks,
        },
        exit_code=0 if passed else 1,
    )


def cmd_review_packet(args: argparse.Namespace) -> None:
    root = _repo_root()
    state, state_path = _load_state(root)
    manifest = _load_manifest(root / state["manifest"])
    _, phase = _get_phase(manifest, args.phase_id)
    pstate = state["phases"][args.phase_id]

    head = _head_sha(root)
    dirty = _git_dirty_files(root)
    if dirty:
        _fail(
            "Commit or stash changes before generating a review packet so the reviewer inspects an immutable SHA.",
            exit_code=1,
            dirty_files=dirty[:10],
        )
    if not pstate.get("mechanical_pass") or pstate.get("checked_sha") != head:
        _fail(
            f"Mechanical gate has not passed at current HEAD ({head[:10]}). Run `sg.py check-phase {args.phase_id}` first.",
            exit_code=1,
        )

    start_sha = pstate.get("start_sha") or state.get("base_sha", "")
    changed = _changed_files_since(root, start_sha)
    thresholds = state["thresholds"]
    phase_warnings = pstate.get("last_warnings") or []

    review_out_path = state_path.parent / f"review-{args.phase_id}.json"
    req_lines: list[str] = []
    for req in phase["requirements"]:
        req_lines.append(f"- **`{req['id']}`**: {req['summary']}")
        if req.get("must_define"):
            req_lines.append(f"  - Must define: {', '.join(f'`{s}`' for s in req['must_define'])}")
        if req.get("must_consume_in_non_test"):
            parts = []
            for c in req["must_consume_in_non_test"]:
                lbl = c.get("consume_pattern") or c.get("symbol", "")
                mf = c.get("min_files", 2)
                parts.append(f"`{lbl}` (>={mf} non-test file(s))")
            req_lines.append(f"  - Must consume: {', '.join(parts)}")
        if req.get("counterpart_files"):
            req_lines.append(f"  - Counterpart seam files to read: {', '.join(f'`{f}`' for f in req['counterpart_files'])}")
        if req.get("counterparts"):
            req_lines.append(f"  - Two-sided seam contracts to verify in real tests: {'; '.join(req['counterparts'])}")
        if req.get("negative_boundaries"):
            req_lines.append(f"  - Negative boundaries that MUST be asserted in tests: {'; '.join(req['negative_boundaries'])}")

    warn_block = ""
    if phase_warnings:
        wlines = [f"- {w.get('message') or w}" for w in phase_warnings]
        warn_block = "\n## Elevated Scrutiny Warnings\n" + "\n".join(wlines) + "\n"

    prompt = f"""# Targeted Fresh-Context Adversarial Review — Phase `{args.phase_id}`

You are an **independent, read-only adversarial code reviewer** with ZERO prior implementation context. Assume the phase implementation has spec gaps, seam bugs, or missing negative tests until proven otherwise by code and tests.

## Methodology (Compose with the `reviewer` Skill)
1. **Load the `reviewer` skill (`skill://reviewer` / `reviewer/SKILL.md` + `reviewer/CHECKLIST-CATALOG.md`)** and select ONLY the checklist modules matching the tech stack touched by this phase's diff (Universal `U, T, P, A, D` + relevant Language/Framework/Infra modules).
2. **Targeted scope (do NOT audit unrelated untouched code):**
   - Diff range: `git diff {start_sha}..{head}`
   - Changed files ({len(changed)}):
{chr(10).join(f'     - `{f}`' for f in changed) if changed else '     - (none)'}
   - Spec doc: `{state.get('spec') or '(see phase requirements below)'}`
   - Invariants doc: `{state.get('invariants') or '(none declared)'}`
   - Read changed files bottom-up (models -> logic -> handlers/UI -> tests) **plus** every declared counterpart seam file.
3. **Read-only:** Do not edit repository source files. Write ONLY the JSON report to `{os.path.relpath(review_out_path, root)}`.
4. **Seam & test-realism audit:**
   - For every declared counterpart seam and negative boundary below, inspect the actual test assertions.
   - If a test mocks away one side of a seam, uses static/SSR markup where interactive DOM/async behavior changed, or omits a declared negative boundary, file a finding.
   - Check every async callback, timer, listener, and background worker in the diff for stale-target overwrites and overlapping-call rollback bugs.
5. **Concrete findings & class-wide sibling sweep:**
   - Write each `issue` with exact `file:line`, observed behavior, and required behavior.
   - Write each `recommendation` as short active-voice imperatives naming exact symbols and any counterpart file that must stay aligned; add a `Do not ...` guardrail if a naive fix risks a regression.
   - Include `sibling_pattern` and `scope_paths` on every non-unique finding so `sg.py accept-review` sweeps all sibling sites in the module.
6. **Objective pass gate (no float score gating):** Phase passes ONLY if `critical == 0`, `high == 0`, `medium <= {thresholds['max_medium']}`, `untraced == 0`, and `100%` of phase requirements are `PASS` in `traceability`. Optional `score` is telemetry only.
{warn_block}
## Phase Requirements to Trace (EVERY ID must appear in `traceability`)
{chr(10).join(req_lines)}

## Required JSON Output Schema (write to `{os.path.relpath(review_out_path, root)}`)
```json
{{
  "phase_id": "{args.phase_id}",
  "reviewed_sha": "{head}",
  "modules_applied": ["U", "T", "P", "A", "D"],
  "score": 4.7,
  "traceability": [
    {{
      "req_id": "REQ-01",
      "status": "PASS | PARTIAL | MISSING",
      "evidence": "path/to/file.ext:123 (producer) -> path/to/caller.ext:45 (consumer)"
    }}
  ],
  "findings": [
    {{
      "id": "F1",
      "severity": "critical | high | medium | low | info",
      "category": "spec | bug | race | seam | regression | security | test | architecture",
      "file": "path/to/file.ext:42",
      "issue": "Concrete failure description",
      "recommendation": "Exact fix",
      "sibling_pattern": "regex to find all sibling instances in scope_paths (or empty string if unique)",
      "scope_paths": ["path/to/module/"]
    }}
  ],
  "summary": "1-3 sentence evidence-backed verdict"
}}
```
"""

    packet_path = Path(args.write_file) if args.write_file else (state_path.parent / f"review-packet-{args.phase_id}.md")
    if not packet_path.is_absolute():
        packet_path = root / packet_path
    packet_path.parent.mkdir(parents=True, exist_ok=True)
    packet_path.write_text(prompt)

    _out({
        "ok": True,
        "phase": args.phase_id,
        "reviewed_sha": head,
        "start_sha": start_sha,
        "changed_files": len(changed),
        "warnings": phase_warnings,
        "packet_file": os.path.relpath(packet_path, root),
        "expected_review_json": os.path.relpath(review_out_path, root),
    })


def _run_sibling_sweep(root: Path, findings: list[dict[str, Any]], test_globs: list[str]) -> list[dict[str, Any]]:
    all_files = _iter_repo_files(root, ignore_dirs=DEFAULT_IGNORE_DIRS)
    prod_files = [f for f in all_files if not _is_test_file(f, test_globs)]

    sweep_results: list[dict[str, Any]] = []
    for fnd in findings:
        pat_raw = str(fnd.get("sibling_pattern", "") or "").strip()
        if not pat_raw:
            continue
        try:
            pat = re.compile(pat_raw)
        except re.error as e:
            sweep_results.append({
                "finding_id": fnd.get("id", "?"),
                "pattern": pat_raw,
                "error": f"invalid regex: {e}",
                "matches": [],
            })
            continue
        scope_paths = fnd.get("scope_paths") or []
        if not scope_paths and fnd.get("file"):
            file_only = str(fnd["file"]).split(":", 1)[0]
            parent = str(Path(file_only).parent)
            scope_paths = [parent] if parent and parent != "." else []

        scoped = [f for f in prod_files if _matches_any_glob(f, scope_paths)]
        matches: list[dict[str, Any]] = []
        for rel in scoped:
            txt = _read_text_safe(root / rel)
            if txt is None:
                continue
            for lineno, line in enumerate(txt.splitlines(), 1):
                if pat.search(line):
                    matches.append({"location": f"{rel}:{lineno}", "line": line.strip()[:120]})
                    if len(matches) >= 50:
                        break
            if len(matches) >= 50:
                break

        sweep_results.append({
            "finding_id": fnd.get("id", "?"),
            "severity": fnd.get("severity", "?"),
            "pattern": pat_raw,
            "scope_paths": scope_paths,
            "match_count": len(matches),
            "matches": matches,
        })
    return sweep_results


def cmd_accept_review(args: argparse.Namespace) -> None:
    root = _repo_root()
    state, state_path = _load_state(root)
    manifest = _load_manifest(root / state["manifest"])
    _, phase = _get_phase(manifest, args.phase_id)
    pstate = state["phases"][args.phase_id]

    head = _head_sha(root)
    if not pstate.get("mechanical_pass") or pstate.get("checked_sha") != head:
        _fail(
            f"Mechanical gate is stale or failed for HEAD ({head[:10]}). Re-run `sg.py check-phase {args.phase_id}`.",
            exit_code=1,
        )

    rp = Path(args.review_json)
    if not rp.is_absolute():
        rp = root / rp
    if not rp.exists():
        _fail(f"Review JSON not found: {rp}", exit_code=2)
    try:
        report = json.loads(rp.read_text())
    except json.JSONDecodeError as e:
        _fail(f"Review JSON invalid: {e}", exit_code=2)

    schema_errors: list[str] = []
    if report.get("phase_id") != args.phase_id:
        schema_errors.append(f"phase_id mismatch: expected '{args.phase_id}', got '{report.get('phase_id')}'")
    rev_sha = str(report.get("reviewed_sha", "")).strip()
    if rev_sha != head:
        schema_errors.append(f"reviewed_sha '{rev_sha}' does not match current HEAD '{head}'")
    score = report.get("score")
    if score is not None and (not isinstance(score, (int, float)) or score < 0 or score > 5):
        schema_errors.append(f"optional score must be a number in [0, 5], got {score!r}")
    trace = report.get("traceability")
    findings = report.get("findings")
    if not isinstance(trace, list):
        schema_errors.append("'traceability' must be an array")
    if not isinstance(findings, list):
        schema_errors.append("'findings' must be an array")
    if schema_errors:
        _out({"ok": False, "schema_errors": schema_errors}, exit_code=2)

    expected_reqs = {r["id"] for r in phase["requirements"]}
    traced_by_id: dict[str, dict[str, Any]] = {}
    for row in trace:
        rid = row.get("req_id")
        if rid:
            traced_by_id[rid] = row
    untraced = sorted(expected_reqs - set(traced_by_id.keys()))
    non_pass_reqs = [
        {"req_id": rid, "status": traced_by_id[rid].get("status"), "evidence": traced_by_id[rid].get("evidence", "")}
        for rid in sorted(expected_reqs & set(traced_by_id.keys()))
        if traced_by_id[rid].get("status") != "PASS"
    ]

    sev_counts = {s: 0 for s in VALID_SEVERITIES}
    for fnd in findings:
        sev = str(fnd.get("severity", "")).lower()
        if sev in sev_counts:
            sev_counts[sev] += 1

    thresholds = state["thresholds"]
    max_medium = thresholds["max_medium"]
    max_fix_cycles = thresholds["max_fix_cycles"]

    # Gate purely on objective discrete counts (never uncalibrated float scores).
    reasons: list[str] = []
    if untraced:
        reasons.append(f"Untraced requirement IDs in review report: {untraced}")
    if non_pass_reqs:
        reasons.append(f"{len(non_pass_reqs)} requirement(s) not PASS")
    if sev_counts["critical"] > 0:
        reasons.append(f"{sev_counts['critical']} critical finding(s)")
    if sev_counts["high"] > 0:
        reasons.append(f"{sev_counts['high']} high finding(s)")
    if sev_counts["medium"] > max_medium:
        reasons.append(f"{sev_counts['medium']} medium findings exceed max_medium={max_medium}")

    accepted = len(reasons) == 0
    if score is not None:
        pstate["last_score"] = score
    pstate["last_reviewed_at"] = _now()

    test_globs = manifest.get("test_globs", DEFAULT_TEST_GLOBS)
    sibling_sweep: list[dict[str, Any]] = []
    if accepted:
        pstate["review_pass"] = True
        pstate["reviewed_sha"] = head
    else:
        pstate["review_pass"] = False
        pstate["reviewed_sha"] = ""
        pstate["fix_cycles"] = int(pstate.get("fix_cycles", 0)) + 1
        sibling_sweep = _run_sibling_sweep(root, findings, test_globs)
        sweep_path = state_path.parent / f"sibling-sweep-{args.phase_id}.json"
        sweep_path.write_text(json.dumps(sibling_sweep, indent=2) + "\n")

    _save_state(state, state_path)

    payload: dict[str, Any] = {
        "ok": accepted,
        "phase": args.phase_id,
        "reviewed_sha": head,
        "score": score,
        "severity_counts": sev_counts,
        "untraced_requirements": untraced,
        "non_pass_requirements": non_pass_reqs,
        "reasons": reasons,
        "fix_cycles": pstate["fix_cycles"],
        "max_fix_cycles": max_fix_cycles,
    }
    if not accepted:
        payload["escalate_to_user"] = pstate["fix_cycles"] > max_fix_cycles
        payload["sibling_sweep"] = sibling_sweep
    _out(payload, exit_code=0 if accepted else 1)


def cmd_sibling_sweep(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve() if args.root else _repo_root()
    rp = Path(args.review_json)
    if not rp.is_absolute():
        rp = root / rp
    if not rp.exists():
        _fail(f"Review JSON not found: {rp}", exit_code=2)
    report = json.loads(rp.read_text())
    findings = report.get("findings", [])
    results = _run_sibling_sweep(root, findings, DEFAULT_TEST_GLOBS)
    _out({"ok": True, "sweeps": results})


def cmd_close_phase(args: argparse.Namespace) -> None:
    root = _repo_root()
    state, state_path = _load_state(root)
    manifest = _load_manifest(root / state["manifest"])
    idx, _ = _get_phase(manifest, args.phase_id)
    pstate = state["phases"][args.phase_id]

    head = _head_sha(root)
    dirty = _git_dirty_files(root)
    errors: list[str] = []
    if dirty:
        errors.append(f"Uncommitted changes in working tree: {dirty[:5]}")
    if not pstate.get("mechanical_pass") or pstate.get("checked_sha") != head:
        errors.append(f"Mechanical gate not passed at current HEAD ({head[:10]}).")
    if not args.skip_review:
        if not pstate.get("review_pass") or pstate.get("reviewed_sha") != head:
            errors.append(f"Adversarial review not accepted at current HEAD ({head[:10]}).")

    if errors:
        _out({"ok": False, "phase": args.phase_id, "errors": errors}, exit_code=1)

    pstate["status"] = "closed"
    pstate["end_sha"] = head
    pstate["closed_at"] = _now()
    _save_state(state, state_path)

    next_phase = manifest["phases"][idx + 1]["id"] if idx + 1 < len(manifest["phases"]) else None
    _out({
        "ok": True,
        "phase": args.phase_id,
        "end_sha": head,
        "score": pstate.get("last_score"),
        "next_phase": next_phase,
        "all_phases_closed": next_phase is None,
    })


def cmd_status(args: argparse.Namespace) -> None:
    root = _repo_root()
    state, _ = _load_state(root)
    head = _head_sha(root)
    dirty = _git_dirty_files(root)

    summary = []
    next_action = "All phases closed — ready for handoff."
    for pid, ps in state["phases"].items():
        stale_mech = ps["mechanical_pass"] and ps.get("checked_sha") != head
        stale_rev = ps["review_pass"] and ps.get("reviewed_sha") != head
        summary.append({
            "id": pid,
            "status": ps["status"],
            "mode": ps.get("execution_mode", "direct"),
            "mechanical_pass": ps["mechanical_pass"] and not stale_mech,
            "review_pass": ps["review_pass"] and not stale_rev,
            "score": ps.get("last_score"),
            "fix_cycles": ps.get("fix_cycles", 0),
            "warnings": len(ps.get("last_warnings") or []),
        })
        if next_action.startswith("All phases closed"):
            if ps["status"] == "pending":
                next_action = f"Run `sg.py start-phase {pid}`"
            elif ps["status"] == "active":
                if not ps["mechanical_pass"] or stale_mech:
                    next_action = f"Implement & run `sg.py check-phase {pid}`"
                elif not ps["review_pass"] or stale_rev:
                    next_action = f"Run `sg.py review-packet {pid}`, run targeted `reviewer` skill, then `sg.py accept-review {pid} ...`"
                else:
                    next_action = f"Run `sg.py close-phase {pid}`"

    _out({
        "ok": True,
        "plan_name": state["plan_name"],
        "head_sha": head,
        "dirty_files": len(dirty),
        "thresholds": state["thresholds"],
        "phases": summary,
        "next_action": next_action,
    })


# ── CLI Wiring ──────────────────────────────────────────────────


def main() -> None:
    p = argparse.ArgumentParser(prog="sg.py", description="SpecGate deterministic contract & review gate CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("lint-plan", help="Lint a markdown plan with bundled STELite Vale rules (skips cleanly if vale is not on PATH)")
    s.add_argument("plan_md")
    s.add_argument("--config", default="", help="Override vale.ini path (default: bundled specgate/vale.ini)")
    s.add_argument("--strict", action="store_true", help="Fail on warnings in addition to errors")

    s = sub.add_parser("compile-manifest", help="Compile a markdown plan/spec into a validated contracts.json")
    s.add_argument("plan_md")
    s.add_argument("--out", default="", help="Output JSON path (default: .specgate/contracts.json)")
    s.add_argument("--no-vale", action="store_true", dest="no_vale", help="Skip optional bundled Vale plan lint")
    s = sub.add_parser("validate-manifest", help="Validate a contract manifest JSON file")
    s.add_argument("manifest")

    s = sub.add_parser("init", help="Initialize a SpecGate plan from a contract manifest")
    s.add_argument("plan_name")
    s.add_argument("--manifest", required=True)
    s.add_argument("--spec", default="")
    s.add_argument("--invariants", default="")
    s.add_argument("--max-medium", type=int, default=2, dest="max_medium")
    s.add_argument("--max-fix-cycles", type=int, default=2, dest="max_fix_cycles")

    s = sub.add_parser("start-phase", help="Start the next sequential phase")
    s.add_argument("phase_id")

    s = sub.add_parser("check-phase", help="Run all hard-fail mechanical contract checks for a phase")
    s.add_argument("phase_id")
    s.add_argument("--allow-markers", action="store_true", dest="allow_markers")
    s.add_argument("--skip-live", action="store_true", dest="skip_live")

    s = sub.add_parser("review-packet", help="Generate a targeted fresh-context reviewer prompt composing with the reviewer skill")
    s.add_argument("phase_id")
    s.add_argument("--write-file", default="", dest="write_file")

    s = sub.add_parser("accept-review", help="Validate reviewer JSON against objective counts & emit sibling sweeps on failure")
    s.add_argument("phase_id")
    s.add_argument("review_json")

    s = sub.add_parser("sibling-sweep", help="Sweep module/subsystem for sibling occurrences of every finding pattern")
    s.add_argument("review_json")
    s.add_argument("--root", default="")

    s = sub.add_parser("close-phase", help="Close phase after mechanical + review gates pass at current HEAD")
    s.add_argument("phase_id")
    s.add_argument("--skip-review", action="store_true", dest="skip_review")

    sub.add_parser("status", help="Show plan progress, SHA staleness, and next required action")

    args = p.parse_args()
    dispatch = {
        "lint-plan": cmd_lint_plan,
        "compile-manifest": cmd_compile_manifest,
        "validate-manifest": cmd_validate_manifest,
        "init": cmd_init,
        "start-phase": cmd_start_phase,
        "check-phase": cmd_check_phase,
        "review-packet": cmd_review_packet,
        "accept-review": cmd_accept_review,
        "sibling-sweep": cmd_sibling_sweep,
        "close-phase": cmd_close_phase,
        "status": cmd_status,
    }
    dispatch[args.cmd](args)


if __name__ == "__main__":
    main()
