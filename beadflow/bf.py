#!/usr/bin/env python3
"""bf.py — BeadFlow quality layer. Thin stateless wrappers over bd for close
validation, filtered ready, conflict-check, graph validation, smoke-test
(+ spec-trace), dep management, and import-graph.

Beads is the state. All output is compact single-line JSON via _out().
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

BD_LIST_LIMIT = "500"

_BD_SEARCH_PATHS = [
    Path.home() / ".local" / "bin" / "bd",
    Path("/usr/local/bin/bd"),
    Path.home() / "go" / "bin" / "bd",
    Path.home() / ".cargo" / "bin" / "bd",
]

_CLOUD_ENV_VARS = (
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "ANTHROPIC_VERTEX_PROJECT_ID",
    "AWS_PROFILE",
    "OPENAI_API_KEY",
)

_SOURCE_EXTS = {".py", ".rs", ".go", ".ts", ".tsx", ".js", ".jsx", ".css", ".scss", ".html"}
_SKIP_DIRS = {".git", ".beads", ".venv", "venv", "node_modules", "__pycache__", "target", "dist", "build"}


def _resolve_bd() -> str:
    found = shutil.which("bd")
    if found:
        return found
    for p in _BD_SEARCH_PATHS:
        if p.exists() and os.access(p, os.X_OK):
            return str(p)
    return "bd"


_bd_path_cache: Optional[str] = None


def _bd() -> str:
    global _bd_path_cache
    if _bd_path_cache:
        return _bd_path_cache

    bd_path_file = _beads_dir() / "bf-bd-path"
    if bd_path_file.exists():
        stored = bd_path_file.read_text().strip()
        if stored:
            _bd_path_cache = stored
            return stored

    _bd_path_cache = _resolve_bd()
    return _bd_path_cache


def _beads_dir() -> Path:
    d = Path.cwd()
    while d != d.parent:
        bd = d / ".beads"
        if bd.is_dir():
            return bd
        d = d.parent
    return Path.cwd() / ".beads"


def _run(cmd: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, check=check)


def _out(obj: dict | list) -> None:
    print(json.dumps(obj, separators=(",", ":")))


def _issue_type(bead: dict) -> str:
    return (bead.get("type") or bead.get("issue_type") or "").lower()


def _parse_json_raw(stdout: str):
    """Parse first JSON value from stdout, skipping any non-JSON prefix."""
    stdout = stdout.strip()
    start = next((i for i, ch in enumerate(stdout) if ch in ("[", "{")), -1)
    if start < 0:
        return None
    try:
        return json.loads(stdout[start:])
    except json.JSONDecodeError:
        return None


def _parse_bd_json(stdout: str) -> list:
    data = _parse_json_raw(stdout)
    if isinstance(data, dict):
        return data.get("issues", [])
    return data if isinstance(data, list) else []


def _fetch_bead(bd: str, bid: str) -> Optional[dict]:
    r = _run(f"{bd} show {shlex.quote(bid)} --json")
    if r.returncode != 0:
        return None
    data = _parse_json_raw(r.stdout)
    if isinstance(data, list):
        return data[0] if data and isinstance(data[0], dict) else None
    return data if isinstance(data, dict) else None


def _ensure_gitignore(project_root: Path) -> bool:
    """Ensure .beads/ is listed in project .gitignore. Returns True if modified."""
    gi = project_root / ".gitignore"
    if gi.exists():
        lines = [line.strip() for line in gi.read_text().splitlines()]
        if any(line in (".beads", ".beads/", "/.beads", "/.beads/") for line in lines):
            return False
        content = gi.read_text()
        sep = "" if (not content or content.endswith("\n")) else "\n"
        gi.write_text(f"{content}{sep}.beads/\n")
        return True
    if (project_root / ".git").exists():
        gi.write_text(".beads/\n")
        return True
    return False


# ── File extraction from bead descriptions ──────────────────

_FILES_HEADER_RE = re.compile(
    r"^(?:\*\*)?"
    r"(?:"
    r"(?:Modified|Changed|Target)\s+files"
    r"|Files(?:\s+to\s+\S+(?:/\S+)?)?"
    r")"
    r"(?:\s*\(([^)]*)\))?"
    r":?\*?\*?\s*",
    re.IGNORECASE,
)

_SECTION_RE = re.compile(r"\[([^\]]+)\]")


def _parse_file_entry(entry: str) -> tuple[str, str]:
    entry = entry.strip().strip("`")
    m = _SECTION_RE.search(entry)
    if m:
        section = m.group(1).strip()
        path = entry[:m.start()].strip().strip("`")
        return path, section
    return entry, ""


def _parse_files_from_description(desc: str) -> list[tuple[str, str, str]]:
    """Single-pass parse of Files: headers → [(path, section, category)]."""
    parsed: list[tuple[str, str, str]] = []
    for line in desc.splitlines():
        stripped = line.strip()
        m = _FILES_HEADER_RE.match(stripped)
        if not m:
            continue
        raw_cat = (m.group(1) or "").strip().lower()
        cat = "new" if raw_cat == "new" else ("modifies" if raw_cat in ("modifies", "modify") else "all")
        for entry in stripped[m.end():].split(","):
            path, section = _parse_file_entry(entry)
            if path:
                parsed.append((path, section, cat))
    return parsed


def _extract_files_from_description(desc: str) -> list[str]:
    return [p for p, _, _ in _parse_files_from_description(desc)]


def _extract_files_with_sections(desc: str) -> list[tuple[str, str]]:
    return [(p, s) for p, s, _ in _parse_files_from_description(desc)]


def _extract_files_detailed(desc: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {"new": [], "modifies": [], "all": []}
    for path, _, cat in _parse_files_from_description(desc):
        result[cat].append(path)
    return result


def _infer_files_from_description(desc: str) -> list[str]:
    paths: list[str] = []
    for m in re.finditer(r"`([a-zA-Z0-9_./-]+\.[a-zA-Z0-9]+)`", desc):
        p = m.group(1)
        if "/" in p and not p.startswith("http"):
            paths.append(p)
    for m in re.finditer(r"\bin\s+`?([a-zA-Z0-9_/-]+\.[a-zA-Z]{1,10})`?", desc):
        p = m.group(1)
        if not p.startswith("http"):
            paths.append(p)
    if not paths:
        for m in re.finditer(r"(?<!\w)([a-zA-Z0-9_]+(?:/[a-zA-Z0-9_.]+)+\.[a-zA-Z]{1,10})(?!\w)", desc):
            paths.append(m.group(1))
    return list(dict.fromkeys(paths))


# ── Close validation checks ─────────────────────────────────

_DEAD_CODE_RE = re.compile(
    r"#\[allow\(dead_code\)\]|# noqa: F841|// @ts-ignore|\bTODO\b|\bFIXME\b|\bHACK\b"
)


def _check_uncommitted(files: list[str]) -> list[str]:
    """Check for uncommitted or untracked changes, excluding .beads/."""
    errors: list[str] = []
    if files:
        for f in files:
            qf = shlex.quote(f)
            if _run(f"git diff --name-only -- {qf}").stdout.strip():
                errors.append(f"uncommitted changes: {f}")
            if _run(f"git diff --cached --name-only -- {qf}").stdout.strip():
                errors.append(f"staged but uncommitted: {f}")
            if _run(f"git ls-files --others --exclude-standard -- {qf}").stdout.strip():
                errors.append(f"untracked file: {f}")
    else:
        r = _run("git status --porcelain")
        modified = [
            line[3:] for line in r.stdout.splitlines()
            if len(line) >= 4 and line[:2].strip() and not line[3:].startswith(".beads/")
        ]
        if modified:
            errors.append(f"uncommitted: {','.join(modified[:5])}")
    return errors


def _added_diff_lines(f: str) -> list[str]:
    """Return newly added lines for f (working tree vs HEAD, else HEAD~1..HEAD)."""
    qf = shlex.quote(f)
    if _run(f"git ls-files --others --exclude-standard -- {qf}").stdout.strip():
        p = Path(f)
        return p.read_text(errors="replace").splitlines() if p.is_file() else []
    r = _run(f"git diff -U0 HEAD -- {qf}")
    diff = r.stdout
    if not diff.strip():
        r2 = _run(f"git diff -U0 HEAD~1..HEAD -- {qf}")
        diff = r2.stdout if r2.returncode == 0 else _run(f"git show --format= -U0 HEAD -- {qf}").stdout
    return [
        line[1:] for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++ ")
    ]


def _check_dead_code(files: list[str]) -> list[str]:
    """Scan newly added diff lines for dead-code markers. Returns errors (blocks close)."""
    errors: list[str] = []
    for f in files:
        for text in _added_diff_lines(f):
            if _DEAD_CODE_RE.search(text):
                errors.append(f"dead-code marker in added line: {f}: {text.strip()}")
                if len(errors) >= 10:
                    return errors
    return errors

def _check_commit_message() -> list[str]:
    """Check last commit message for task/bead number anti-pattern."""
    msg = _run("git log -1 --pretty=%s").stdout.strip()
    if msg and re.search(r"\bTask\s+\d+", msg, re.IGNORECASE):
        return [f"commit message contains task number: '{msg}'. Amend to remove 'Task N:' prefix"]
    return []


# ── Spec trace helper ───────────────────────────────────────

_SPEC_STOP_FNS = {"the", "for", "and", "not", "this", "that", "with"}
_TEST_DIR_NAMES = {"__tests__", "tests", "test"}


def _is_test_file(rel_path: str) -> bool:
    p = Path(rel_path)
    if any(part.lower() in _TEST_DIR_NAMES for part in p.parts[:-1]):
        return True
    name = p.name.lower()
    stem = p.stem.lower()
    return (
        name.startswith("test_")
        or stem.endswith("_test")
        or ".test." in name
        or ".spec." in name
    )


def _run_spec_trace(spec_path: Path, project_root: Path) -> dict:
    """Trace greppable spec identifiers against non-test production files (pure Python)."""
    if not spec_path.exists():
        return {
            "ok": True,
            "skipped": True,
            "spec": str(spec_path),
            "warning": f"no spec file at {spec_path} — relying on bead contracts for coverage; spec-trace skipped",
        }

    spec_text = spec_path.read_text(errors="replace")
    raw_ids: list[dict] = []

    for m in re.finditer(r"`(--[a-zA-Z][\w-]*)`", spec_text):
        raw_ids.append({"type": "flag", "value": m.group(1)})
    for m in re.finditer(r"`([\w-]+(?:\s+[\w-]+){1,3})`", spec_text):
        val = m.group(1)
        if not val.startswith("--") and not any(c in val for c in "(){}="):
            raw_ids.append({"type": "command", "value": val})
    for m in re.finditer(r"`([A-Z][A-Za-z0-9]*[a-z][A-Za-z0-9]*)`", spec_text):
        if len(m.group(1)) >= 3:
            raw_ids.append({"type": "symbol", "value": m.group(1)})
    for m in re.finditer(r'"([\w_-]+)":\s', spec_text):
        raw_ids.append({"type": "field", "value": m.group(1)})
    for m in re.finditer(r"\b([a-z][\w_]{3,})\s*\(", spec_text):
        name = m.group(1)
        if name not in _SPEC_STOP_FNS:
            raw_ids.append({"type": "function", "value": name})

    seen: set[str] = set()
    unique_ids = []
    for ident in raw_ids:
        if ident["value"] not in seen:
            seen.add(ident["value"])
            unique_ids.append(ident)

    # Read source files once into memory — O(files) instead of O(ids * files) subprocesses.
    sources: list[tuple[str, bool, str]] = []
    for dirpath, dirnames, filenames in os.walk(project_root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for fname in filenames:
            fp = Path(dirpath) / fname
            if fp.suffix in _SOURCE_EXTS:
                rel = str(fp.relative_to(project_root))
                sources.append((rel, _is_test_file(rel), fp.read_text(errors="replace")))

    covered: list[dict] = []
    dead_primitives: list[dict] = []
    missing: list[dict] = []
    for ident in unique_ids:
        val = ident["value"]
        prod_matches = [rel for rel, is_test, txt in sources if not is_test and val in txt]
        test_matches = [rel for rel, is_test, txt in sources if is_test and val in txt]
        if len(prod_matches) >= 2:
            covered.append(ident)
        elif len(prod_matches) == 1:
            entry = {**ident, "files": prod_matches}
            if test_matches:
                entry["test_files"] = test_matches
            dead_primitives.append(entry)
        else:
            missing.append(ident)

    return {
        "ok": not missing and not dead_primitives,
        "covered": covered,
        "dead_primitives": dead_primitives,
        "missing": missing,
        "counts": {
            "covered": len(covered),
            "dead_primitives": len(dead_primitives),
            "missing": len(missing),
        },
    }

# ── Commands ─────────────────────────────────────────────────


def cmd_init(args: argparse.Namespace) -> None:
    """Minimal init: copy bf.py to .beads/, store bd path, ensure .gitignore, verify bd."""
    bd_dir = _beads_dir()
    if not bd_dir.exists():
        _out({"ok": False, "error": ".beads/ directory not found. Run bd init first."})
        return

    bd_path = args.bd_path or _resolve_bd()
    (bd_dir / "bf-bd-path").write_text(bd_path)

    src = Path(__file__).resolve()
    dest = bd_dir / "bf.py"
    if src != dest:
        shutil.copy2(src, dest)

    gitignore_updated = _ensure_gitignore(bd_dir.parent)
    bd_ok = _run(f"{shlex.quote(bd_path)} --version").returncode == 0
    _out({
        "ok": True,
        "bd_path": bd_path,
        "bd_ok": bd_ok,
        "bf_py": str(dest),
        "gitignore_updated": gitignore_updated,
    })


def cmd_ready(args: argparse.Namespace) -> None:
    """Filtered bd ready: no epics, optional supplement from bd list (skip with --fast)."""
    bd = _bd()
    ready_beads = [b for b in _parse_bd_json(_run(f"{bd} ready --json").stdout) if _issue_type(b) != "epic"]
    ready_ids = {b.get("id", "") for b in ready_beads}

    supplemented = 0
    if not getattr(args, "fast", False):
        all_open = _parse_bd_json(_run(f"{bd} list --status=open --limit {BD_LIST_LIMIT} --json").stdout)
        for b in all_open:
            bid = b.get("id", "")
            if bid in ready_ids or _issue_type(b) == "epic":
                continue
            if b.get("blocked_by") or b.get("blockedBy"):
                continue
            full = _fetch_bead(bd, bid)
            if full:
                deps = full.get("dependencies") or []
                if any(
                    d.get("dependency_type") == "blocks" and d.get("status") != "closed"
                    for d in deps if isinstance(d, dict)
                ):
                    continue
            ready_beads.append(b)
            ready_ids.add(bid)
            supplemented += 1

    _READY_KEYS = ("id", "title", "type", "priority", "status", "description")
    trimmed = [
        {k: (_issue_type(b) if k == "type" else b[k]) for k in _READY_KEYS if k == "type" or k in b}
        for b in ready_beads
    ]
    _out({"ok": True, "ready": trimmed, "supplemented": supplemented})


def cmd_verify(args: argparse.Namespace) -> None:
    """Run close-validation checks without closing. Use mid-task to catch issues early."""
    files = [f.strip() for f in args.files.split(",") if f.strip()] if args.files else []
    errors = _check_uncommitted(files) + _check_dead_code(files)
    commit_errors = _check_commit_message()

    result: dict = {"ok": not errors and not commit_errors}
    if errors:
        result["errors"] = errors
    if commit_errors:
        result["commit_errors"] = commit_errors
    _out(result)


def cmd_close(args: argparse.Namespace) -> None:
    """Validate quality checks (and optional --ac-results), then close bead via bd close."""
    bd = _bd()
    files = [f.strip() for f in args.files.split(",") if f.strip()] if args.files else []
    errors: list[str] = []

    if not args.force:
        errors.extend(_check_uncommitted(files))
        errors.extend(_check_commit_message())
        errors.extend(_check_dead_code(files))

        ac_str = getattr(args, "ac_results", "") or ""
        if ac_str:
            try:
                ac_data = json.loads(ac_str)
                if not isinstance(ac_data, list):
                    errors.append("--ac-results must be a JSON array")
                else:
                    for item in ac_data:
                        if not isinstance(item, dict):
                            errors.append(f"AC invalid entry: {item}")
                            continue
                        ac = item.get("ac", "?")
                        ev = str(item.get("evidence", "")).strip()
                        if not item.get("passed", False):
                            errors.append(f"AC failed: {ac} — {ev or 'no evidence'}")
                        elif not ev:
                            errors.append(f"AC missing evidence: {ac}")
                        elif "exit_code" in item and item["exit_code"] != 0:
                            errors.append(f"AC non-zero exit_code ({item['exit_code']}): {ac}")
            except json.JSONDecodeError as e:
                errors.append(f"--ac-results invalid JSON: {e}")

        if errors:
            _out({"ok": False, "errors": errors})
            return

    bead = _fetch_bead(bd, args.bead_id)
    if bead is None:
        _out({"ok": False, "errors": [f"bd show {args.bead_id} failed"]})
        return

    status = bead.get("status", "")
    if status == "closed":
        _out({"ok": True, "id": args.bead_id, "status": "closed", "already": True})
        return
    if status not in ("in_progress", "open"):
        _out({"ok": False, "errors": [f"status is '{status}', expected 'in_progress' or 'open'"]})
        return

    summary = args.summary or "completed"
    files_str = args.files or ""
    reason = f"SUMMARY: {summary}. FILES: {files_str}" if files_str else f"SUMMARY: {summary}"

    qbid = shlex.quote(args.bead_id)
    qreason = shlex.quote(reason)
    r = _run(f"{bd} close {qbid} --reason {qreason} --json")
    if r.returncode != 0:
        _out({"ok": False, "errors": [f"bd close failed: {r.stderr.strip()[:200]}"]})
        return

    bead = _fetch_bead(bd, args.bead_id)
    final_status = bead.get("status", "unknown") if bead else "unknown"
    if final_status != "closed":
        _run(f"{bd} close {qbid} --reason {qreason} --json")
        bead = _fetch_bead(bd, args.bead_id)
        final_status = bead.get("status", "unknown") if bead else "unknown"
        if final_status != "closed":
            _out({"ok": False, "errors": [f"still not closed after retry, status: {final_status}"]})
            return

    _out({"ok": True, "id": args.bead_id, "status": "closed"})


def cmd_smoke_test(args: argparse.Namespace) -> None:
    """Run build/test gate, optional file wiring check, and optional spec-trace."""
    bd = _bd()
    result: dict = {"build": "skip", "wiring": []}

    if args.build_cmd:
        cloud_vars = [v for v in _CLOUD_ENV_VARS if os.environ.get(v)]
        r = _run(args.build_cmd)
        result["build"] = "pass" if r.returncode == 0 else "fail"
        if cloud_vars:
            result["env_warning"] = (
                f"cloud env set ({','.join(cloud_vars)}) — ensure command excludes live tests unless intended"
            )
        if r.returncode != 0:
            combined = "\n".join(part for part in (r.stdout.strip(), r.stderr.strip()) if part)
            lines = combined.splitlines()
            result["build_output"] = "\n".join(lines[-20:])

    if args.beads:
        for bid in [b.strip() for b in args.beads.split(",") if b.strip()]:
            bead = _fetch_bead(bd, bid)
            if bead is None:
                result["wiring"].append({"bead": bid, "error": "cannot read bead"})
                continue

            desc = bead.get("description", "")
            close_reason = bead.get("close_reason", bead.get("reason", ""))
            files_section = ""
            for text in (close_reason, desc):
                if "FILES:" in text:
                    rest = text[text.index("FILES:") + 6:]
                    for marker in (". SUMMARY:", ". CONTEXT:", ".\n", "\n"):
                        pos = rest.find(marker)
                        if pos != -1:
                            files_section = rest[:pos].strip()
                            break
                    else:
                        files_section = rest.strip().rstrip(".")
                    break

            for fp in [f.strip() for f in files_section.split(",") if f.strip()]:
                result["wiring"].append({"bead": bid, "file": fp, "exists": Path(fp).exists()})

    spec_arg = getattr(args, "spec", "") or ""
    strict_failed = False
    if spec_arg:
        st = _run_spec_trace(Path(spec_arg), _beads_dir().parent)
        result["spec_trace"] = st
        if getattr(args, "strict_spec", False) and not st.get("skipped") and not st.get("ok", True):
            strict_failed = True

    _out(result)
    if strict_failed:
        sys.exit(1)


def cmd_conflict_check(args: argparse.Namespace) -> None:
    """Check file conflicts and sibling-role interface risks between beads."""
    bd = _bd()
    bead_ids = [b.strip() for b in args.beads.split(",") if b.strip()]

    bead_files: dict[str, list[str]] = {}
    bead_modifies: dict[str, list[str]] = {}
    bead_sections: dict[str, dict[str, set[str]]] = {}
    bead_soft_deps: dict[str, list[str]] = {}
    bead_has_sig: set[str] = set()
    inferred: list[str] = []
    unparseable: list[str] = []

    for bid in bead_ids:
        bead = _fetch_bead(bd, bid)
        if bead is None:
            continue
        desc = bead.get("description", "") or ""
        title = bead.get("title", "") or ""
        parsed = _parse_files_from_description(desc)
        if parsed:
            bead_files[bid] = [p for p, _, _ in parsed]
            mods = [p for p, _, c in parsed if c == "modifies"]
            if mods:
                bead_modifies[bid] = mods
            sec_map: dict[str, set[str]] = {}
            for path, section, _ in parsed:
                if section:
                    sec_map.setdefault(path, set()).add(section)
            if sec_map:
                bead_sections[bid] = sec_map
        else:
            files = _infer_files_from_description(f"{title}\n{desc}")
            if files:
                bead_files[bid] = files
                inferred.append(bid)
            else:
                unparseable.append(bid)

        deps = [m.group(1).strip() for m in re.finditer(r"depends_on:\s*(.+?)(?:,|$)", desc, re.IGNORECASE)]
        if deps:
            bead_soft_deps[bid] = deps
        if re.search(r"\b(Signature|Shared signature):", desc, re.IGNORECASE):
            bead_has_sig.add(bid)

    file_map: dict[str, list[str]] = {}
    for bid, files in bead_files.items():
        for f in files:
            file_map.setdefault(f, []).append(bid)

    hard_conflicts: dict[str, list[str]] = {}
    low_risk: dict[str, dict] = {}
    for f, bids in file_map.items():
        if len(bids) < 2:
            continue
        sections_per_bead = [(bid, bead_sections.get(bid, {}).get(f, set())) for bid in bids]
        if all(secs for _, secs in sections_per_bead):
            all_secs = [s for _, secs in sections_per_bead for s in secs]
            if len(all_secs) == len(set(all_secs)):
                low_risk[f] = {"beads": bids, "sections": {bid: sorted(secs) for bid, secs in sections_per_bead}}
                continue
        hard_conflicts[f] = bids

    modify_conflicts = {
        f: [bid for bid in bids if f in bead_modifies.get(bid, [])]
        for f, bids in hard_conflicts.items()
    }
    modify_conflicts = {f: mods for f, mods in modify_conflicts.items() if len(mods) > 1}

    conflicting_beads = {bid for bids in hard_conflicts.values() for bid in bids}
    safe = [bid for bid in bead_ids if bid not in conflicting_beads and bid in bead_files]

    result: dict = {"conflicts": hard_conflicts, "safe": safe}
    if low_risk:
        result["low_risk"] = low_risk
    if modify_conflicts:
        result["modify_conflicts"] = modify_conflicts
    if bead_soft_deps:
        result["soft_deps"] = bead_soft_deps
    if inferred:
        result["inferred"] = inferred
    if unparseable:
        result["unparseable"] = unparseable
    if hard_conflicts:
        serial_groups: list[list[str]] = []
        seen: set[str] = set()
        for bids in hard_conflicts.values():
            if set(bids) - seen:
                serial_groups.append(sorted(set(bids)))
                seen.update(bids)
        result["serial"] = serial_groups

    # Sibling-role detection: >=3 beads owning distinct files in one role dir without a pinned signature.
    dir_beads: dict[str, set[str]] = {}
    dir_files: dict[str, set[str]] = {}
    for bid, files in bead_files.items():
        for f in files:
            d = os.path.dirname(f) or "."
            dir_beads.setdefault(d, set()).add(bid)
            dir_files.setdefault(d, set()).add(f)
    sibling_roles = [
        {
            "role_dir": d,
            "beads": sorted(bids),
            "hint": "N implementations of one role — land one interface tracer first, "
                    "or pin the shared signature (add `Signature:` to each bead to silence).",
        }
        for d, bids in sorted(dir_beads.items())
        if len(bids) >= 3 and len(dir_files[d]) >= 3 and not bids <= bead_has_sig
    ]
    if sibling_roles:
        result["sibling_roles"] = sibling_roles

    _out(result)


def cmd_dep(args: argparse.Namespace) -> None:
    """Add (or with --remove, delete) a blocking dependency idempotently as JSON."""
    bd = _bd()
    qblocker, qblocked = shlex.quote(args.blocker), shlex.quote(args.blocked)
    if getattr(args, "remove", False):
        r = _run(f"{bd} dep remove {qblocker} --blocks {qblocked}")
        if r.returncode == 0:
            _out({"ok": True, "blocker": args.blocker, "blocked": args.blocked, "removed": True})
            return
        combined = (r.stderr + r.stdout).lower()
        if any(tok in combined for tok in ("not found", "no such", "does not exist")):
            _out({"ok": True, "blocker": args.blocker, "blocked": args.blocked, "removed": False})
            return
        _out({"ok": False, "error": f"bd dep remove failed: {r.stderr.strip()[:200]}"})
        return

    r = _run(f"{bd} dep {qblocker} --blocks {qblocked}")
    if r.returncode == 0:
        _out({"ok": True, "blocker": args.blocker, "blocked": args.blocked, "already_existed": False})
        return
    combined = (r.stderr + r.stdout).lower()
    if any(tok in combined for tok in ("unique", "duplicate", "already exists")):
        _out({"ok": True, "blocker": args.blocker, "blocked": args.blocked, "already_existed": True})
        return
    _out({"ok": False, "error": f"bd dep failed: {r.stderr.strip()[:200]}"})


_TEST_BEAD_RE = re.compile(r"\b(tests?|integration|e2e|end-to-end|composes?|verif\w*|wires?)\b", re.I)


def cmd_validate_graph(args: argparse.Namespace) -> None:
    """Detect over-linearized serial chains and under-linked test/integration beads."""
    bd = _bd()
    r = _run(f"{bd} list --limit {BD_LIST_LIMIT} --json")
    raw = _parse_json_raw(r.stdout)
    if raw is None:
        _out({"ok": False, "error": "could not parse bd list JSON"})
        return
    beads = raw.get("issues", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])

    by_id = {b.get("id"): b for b in beads if b.get("id")}
    blockers: dict[str, set[str]] = {}
    dependents: dict[str, set[str]] = {}
    for b in beads:
        bid = b.get("id")
        for dep in b.get("dependencies") or []:
            if isinstance(dep, dict) and dep.get("dependency_type") == "blocks":
                dep_on = dep.get("depends_on")
                if dep_on:
                    blockers.setdefault(bid, set()).add(dep_on)
                    dependents.setdefault(dep_on, set()).add(bid)

    # 1. Over-linearization: maximal serial chains of >=3 beads.
    chains: list[list[str]] = []
    visited: set[str] = set()
    for b in beads:
        bid = b.get("id")
        if not bid or bid in visited:
            continue
        blk = blockers.get(bid, set())
        if len(blk) == 1 and all(len(dependents.get(x, set())) <= 1 for x in blk):
            continue
        chain = [bid]
        visited.add(bid)
        cur = bid
        while True:
            deps = dependents.get(cur, set())
            if len(deps) != 1:
                break
            nxt = next(iter(deps))
            if nxt in visited or len(blockers.get(nxt, set())) != 1:
                break
            chain.append(nxt)
            visited.add(nxt)
            cur = nxt
        if len(chain) >= 3:
            chains.append(chain)

    suspects = [
        {"length": len(c), "beads": c, "titles": [by_id.get(x, {}).get("title", x) for x in c]}
        for c in sorted(chains, key=len, reverse=True)
    ]
    result: dict = {"ok": True, "suspected_serial_chains": suspects, "chain_count": len(suspects)}

    # 2. Under-linked test/integration beads referencing producer module stems not in blockers.
    bead_stems: dict[str, set[str]] = {}
    for b in beads:
        bid = b.get("id")
        if not bid or _issue_type(b) == "epic":
            continue
        title, desc = b.get("title", "") or "", b.get("description", "") or ""
        files = _extract_files_from_description(desc) or _infer_files_from_description(f"{title}\n{desc}")
        stems = {Path(f).stem for f in files if len(Path(f).stem) >= 3}
        if stems:
            bead_stems[bid] = stems

    under_linked = []
    for b in beads:
        bid = b.get("id")
        if not bid or _issue_type(b) == "epic":
            continue
        title, desc = b.get("title", "") or "", b.get("description", "") or ""
        if not _TEST_BEAD_RE.search(title):
            continue
        text = f"{title}\n{desc}"
        referenced = {
            prod for prod, stems in bead_stems.items()
            if prod != bid and any(re.search(rf"\b{re.escape(s)}\b", text) for s in stems)
        }
        declared = blockers.get(bid, set())
        missing = sorted(referenced - declared)
        if missing:
            under_linked.append({
                "bead": bid,
                "title": title,
                "declared_blockers": sorted(declared),
                "suggested_blockers": missing,
                "hint": f"add missing edges with `bf.py dep <producer> {bid}`",
            })
    if under_linked:
        result["under_linked"] = under_linked

    plan_path = getattr(args, "plan", "") or ""
    if plan_path:
        p = Path(plan_path)
        if p.exists():
            markers = p.read_text().lower().count("[parallel]")
            result["plan_parallel_markers"] = markers
            if markers and suspects:
                result["mismatch"] = (
                    f"plan declares {markers} [parallel] marker(s) but the graph has "
                    f"{len(suspects)} serial chain(s) — import likely linearized parallel work"
                )
        else:
            result["plan_warning"] = f"plan file not found: {plan_path}"

    if suspects:
        result["hint"] = "review each chain; break false edges with `bf.py dep <blocker> <blocked> --remove`"
    _out(result)


def cmd_import_graph(args: argparse.Namespace) -> None:
    """Import a beads-graph.jsonl file via bd create --graph."""
    graph_path = Path(args.file)
    if not graph_path.exists():
        _out({"ok": False, "error": f"file not found: {args.file}"})
        return
    if graph_path.suffix == ".md":
        _out({"ok": False, "error": "Markdown plans must be converted first. Run: /sculptor export-beads <idea-dir>"})
        return

    r = _run(f"{_bd()} create --graph {shlex.quote(str(graph_path))} --json")
    if r.returncode != 0:
        _out({"ok": False, "error": f"bd create --graph failed: {r.stderr.strip()[:300]}"})
        return

    parsed = _parse_json_raw(r.stdout)
    if not isinstance(parsed, dict):
        _out({"ok": False, "error": "no valid JSON object in bd create --graph output"})
        return

    ids = parsed.get("ids", {})
    _out({"ok": True, "epic_id": ids.get("epic", ""), "created": len(ids), "ids": ids})


# ── CLI ──────────────────────────────────────────────────────


def main() -> None:
    p = argparse.ArgumentParser(prog="bf", description="BeadFlow quality layer")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("init")
    s.add_argument("--bd-path", default="", dest="bd_path")

    s = sub.add_parser("ready")
    s.add_argument("--fast", action="store_true", default=False)

    s = sub.add_parser("verify")
    s.add_argument("--files", default="")

    s = sub.add_parser("close")
    s.add_argument("bead_id")
    s.add_argument("--files", default="")
    s.add_argument("--summary", default="")
    s.add_argument("--ac-results", default="", dest="ac_results")
    s.add_argument("--force", action="store_true", default=False)

    s = sub.add_parser("smoke-test")
    s.add_argument("--build-cmd", default="", dest="build_cmd")
    s.add_argument("--beads", default="")
    s.add_argument("--spec", default="")
    s.add_argument("--strict-spec", action="store_true", default=False, dest="strict_spec")
    s = sub.add_parser("conflict-check")
    s.add_argument("--beads", required=True)

    s = sub.add_parser("dep")
    s.add_argument("blocker")
    s.add_argument("blocked")
    s.add_argument("--remove", action="store_true", default=False)

    s = sub.add_parser("validate-graph")
    s.add_argument("--plan", default="")

    s = sub.add_parser("import-graph")
    s.add_argument("file")

    args = p.parse_args()
    if not args.cmd:
        p.print_help()
        sys.exit(1)

    cmds = {
        "init": cmd_init,
        "ready": cmd_ready,
        "verify": cmd_verify,
        "close": cmd_close,
        "smoke-test": cmd_smoke_test,
        "conflict-check": cmd_conflict_check,
        "dep": cmd_dep,
        "validate-graph": cmd_validate_graph,
        "import-graph": cmd_import_graph,
    }
    cmds[args.cmd](args)


if __name__ == "__main__":
    main()
