#!/usr/bin/env python3
"""tf.py — TreeFlow state manager. Deterministic coordination for the treeflow orchestrator.

All output is compact single-line JSON for token efficiency.
"""
import argparse
import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

REGISTRY_FILE = "registry.json"
BD_LIST_LIMIT = "500"

# Worker status constants
STATUS_ACTIVE = "active"
STATUS_IDLE = "idle"
STATUS_RETIRED = "retired"
STATUS_NEEDS_VERIFICATION = "needs_verification"

_DEFAULT_TEST_PATTERNS = (
    "*_test.*",
    "*.test.*",
    "*.spec.*",
    "test_*.*",
    "*/__tests__/*",
    "*/tests/*",
)
_SKIP_WALK_DIRS = frozenset({
    ".git", ".beads", "node_modules", ".venv", "venv",
    "dist", "build", "__pycache__", "target", ".next",
})
_CODE_EXTENSIONS = frozenset({
    ".py", ".rs", ".go", ".ts", ".tsx", ".js", ".jsx",
    ".css", ".scss", ".html", ".svelte", ".vue", ".ex", ".exs",
    ".java", ".kt", ".rb", ".c", ".cc", ".cpp", ".h", ".hpp", ".sh",
})
_PASCAL_IGNORE = frozenset({
    "JSON", "HTTP", "HTTPS", "HTML", "YAML", "TOML", "UUID", "REST",
    "CRUD", "ACID", "TODO", "FIXME", "HACK", "NOTE", "WARN", "INFO",
    "TRUE", "FALSE", "NULL", "NONE", "HEAD", "SPEC", "PLAN", "README",
    "UTF", "ASCII", "SQL", "CLI", "API", "URL", "URI", "EOF", "CSV",
    "TSV", "XML", "DOM", "CSS", "SCSS", "SQLite", "Bash", "Python",
    "TypeScript", "JavaScript", "Rust", "React", "Go", "Phase", "Task",
    "Setup", "Summary", "Status", "Files", "Error", "Result", "Option",
})


def _is_test_file(path_str: str, extra_globs: Optional[list[str]] = None) -> bool:
    """Language-agnostic test-file classifier."""
    norm = path_str.replace("\\", "/")
    base = norm.rsplit("/", 1)[-1]
    patterns = list(_DEFAULT_TEST_PATTERNS) + (extra_globs or [])
    for pat in patterns:
        if fnmatch.fnmatch(base, pat) or fnmatch.fnmatch(norm, pat) or fnmatch.fnmatch(f"/{norm}", pat):
            return True
    return False


def _git_head_sha() -> str:
    """Return current HEAD commit SHA, or empty string if repo has no commits."""
    r = _run("git rev-parse HEAD 2>/dev/null")
    return r.stdout.strip() if r.returncode == 0 else ""


def _find_worker_for_beads(reg: dict, bead_ids: list[str], explicit_worker: str = "") -> tuple[str, Optional[dict]]:
    """Resolve worker name + entry via --worker, CLAUDE_AGENT_NAME, or bead ownership in registry."""
    workers = reg.get("workers", {})
    for candidate in (explicit_worker, os.environ.get("CLAUDE_AGENT_NAME", "")):
        if candidate and candidate in workers:
            return candidate, workers[candidate]
    bid_set = set(bead_ids)
    if not bid_set:
        return "", None
    # Pass 1: active worker owning any of these beads
    for status_filter in (STATUS_ACTIVE, None):
        for wname, w in workers.items():
            if status_filter and w.get("status") != status_filter:
                continue
            wb = w.get("bead", "")
            owned = set(wb) if isinstance(wb, list) else ({wb} if wb else set())
            if owned & bid_set:
                return wname, w
    return "", None


def _iter_project_files(
    project_root: Path,
    scope_paths: Optional[list[str]] = None,
    extensions: Optional[frozenset[str]] = None,
) -> list[tuple[Path, str]]:
    """Walk project source files, skipping VCS/vendor/build dirs."""
    roots: list[Path] = []
    if scope_paths:
        for sp in scope_paths:
            p = Path(sp)
            if not p.is_absolute():
                p = project_root / p
            if p.exists():
                roots.append(p)
    else:
        roots.append(project_root)

    results: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    for root in roots:
        if root.is_file():
            resolved = root.resolve()
            if resolved not in seen:
                seen.add(resolved)
                try:
                    rel = str(root.relative_to(project_root))
                except ValueError:
                    rel = str(root)
                if extensions is None or root.suffix.lower() in extensions:
                    results.append((root, rel))
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_WALK_DIRS)
            for fname in sorted(filenames):
                fpath = Path(dirpath) / fname
                if extensions is not None and fpath.suffix.lower() not in extensions:
                    continue
                resolved = fpath.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                try:
                    rel = str(fpath.relative_to(project_root))
                except ValueError:
                    rel = str(fpath)
                results.append((fpath, rel))
    return results


def _update_shipped_apis(ctx: Path, file_paths: list[str]) -> None:
    """Update rolling shipped-apis.md with extracted exported signatures per file."""
    if not file_paths:
        return
    new_sigs = _extract_signatures_from_files(file_paths)
    if not new_sigs:
        return
    api_path = ctx / "shipped-apis.md"
    existing_sections: dict[str, str] = {}
    if api_path.exists():
        text = api_path.read_text()
        for m in re.finditer(r"(### `([^`]+)`\n```[\s\S]*?```)", text):
            existing_sections[m.group(2)] = m.group(1)
    for m in re.finditer(r"(### `([^`]+)`\n```[\s\S]*?```)", new_sigs):
        existing_sections[m.group(2)] = m.group(1)
    if not existing_sections:
        return
    body = "\n\n".join(existing_sections[k] for k in sorted(existing_sections))
    api_path.write_text(f"# Shipped APIs (Current Plan)\n\n{body}\n")


def _scan_added_lines_for_markers(files: list[str], dispatch_sha: str, pattern: str) -> list[str]:
    """Scan only newly added diff lines for dead-code markers (returns file:line: text)."""
    if not files:
        return []
    pathspec = " -- " + " ".join(shlex.quote(f) for f in files)
    if dispatch_sha:
        r = _run(f"git diff -U0 {shlex.quote(dispatch_sha)} HEAD{pathspec}")
    elif _git_head_sha():
        r = _run(f"git show -U0 --format= HEAD{pathspec}")
    else:
        r = subprocess.CompletedProcess("", 1, "", "")
    if r.returncode != 0 or not r.stdout.strip():
        return []
    regex = re.compile(pattern)
    hits: list[str] = []
    cur_file = ""
    cur_line = 0
    for raw_line in r.stdout.splitlines():
        if raw_line.startswith("+++ b/"):
            cur_file = raw_line[6:]
            continue
        if raw_line.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw_line)
            cur_line = int(m.group(1)) if m else 0
            continue
        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            code_line = raw_line[1:]
            if regex.search(code_line):
                hits.append(f"{cur_file}:{cur_line}: {code_line.strip()}")
                if len(hits) >= 10:
                    break
            cur_line += 1
    return hits

# Notification status constants
NOTIF_PENDING = "pending"
NOTIF_RECEIVED = "received"
NOTIF_RECONCILED = "reconciled"

# Context threshold constants
CTX_HIGH = 90
CTX_LOW = 40

# Common locations where bd might be installed
_BD_SEARCH_PATHS = [
    Path.home() / ".local" / "bin" / "bd",
    Path("/usr/local/bin/bd"),
    Path.home() / "go" / "bin" / "bd",
    Path.home() / ".cargo" / "bin" / "bd",
]


def _resolve_bd() -> str:
    """Resolve bd binary path. Tries shutil.which, then common install locations."""
    found = shutil.which("bd")
    if found:
        return found
    for p in _BD_SEARCH_PATHS:
        if p.exists() and os.access(p, os.X_OK):
            return str(p)
    return "bd"


def _bd(registry_path: Optional[Path] = None) -> str:
    """Get bd binary path from registry, falling back to _resolve_bd().

    IMPORTANT: Do NOT validate bd_path with Path.exists() or shutil.which().
    The orchestrator's sandbox PATH differs from the worker's. macOS sandbox
    blocks stat() on paths like ~/.local/bin/ even though execve works fine.
    Trust the stored path — the worker will fail fast on first invocation if wrong.
    """
    if registry_path:
        try:
            with open(registry_path) as f:
                reg = json.load(f)
            bd_path = reg.get("bd_path", "")
            if bd_path:
                return bd_path
        except (json.JSONDecodeError, OSError) as e:
            sys.stderr.write(f"tf.py warning: reading bd_path from registry: {e}\n")
    return _resolve_bd()


def _bd_cmd(subcmd: str, registry_path: Optional[Path] = None) -> str:
    """Build a bd command using the resolved binary path."""
    return f"{_bd(registry_path)} {subcmd}"


def _beads_dir() -> Path:
    """Find .beads/ directory by walking up from cwd."""
    d = Path.cwd()
    while d != d.parent:
        bd = d / ".beads"
        if bd.is_dir():
            return bd
        d = d.parent
    return Path.cwd() / ".beads"


def _registry_path() -> Path:
    bd = _beads_dir()
    active_plan_file = bd / "active-plan"
    if active_plan_file.exists():
        plan_name = active_plan_file.read_text().strip()
        if plan_name:
            rp = bd / f"context-{plan_name}" / REGISTRY_FILE
            if rp.exists():
                return rp
            ctx = bd / f"context-{plan_name}"
            if ctx.is_dir():
                return ctx / REGISTRY_FILE
            sys.exit(f'{{"error":"active-plan points to \'{plan_name}\' but context-{plan_name}/ does not exist. Run tf.py init {plan_name}."}}')
    sys.exit('{"error":"no .beads/active-plan found. Run tf.py init <plan-name> first."}')


def _load_registry(path: Optional[Path] = None) -> tuple:
    p = path or _registry_path()
    if not p.exists():
        sys.exit(f'{{"error":"registry not found at {p}"}}')
    with open(p) as f:
        return json.load(f), p


def _save_registry(data: dict, path: Path) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, separators=(",", ":"))
    tmp.replace(path)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(s: str) -> datetime:
    """Parse an ISO timestamp string (as produced by _now()) into a tz-aware datetime."""
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _run(cmd: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, check=check)


_CAPTURE: "list | None" = None


def _out(obj: dict) -> None:
    if _CAPTURE is not None:
        _CAPTURE.append(obj)
        return
    print(json.dumps(obj, separators=(",", ":")))


def _fetch_bead(bd: str, bid: str) -> Optional[dict]:
    """Run `bd show {bid} --json`, parse JSON, unwrap list-vs-dict. Return bead dict or None."""
    r = _run(f"{bd} show {bid} --json")
    if r.returncode != 0:
        return None
    try:
        data = json.loads(r.stdout)
        bead = data[0] if isinstance(data, list) else data
        return bead if isinstance(bead, dict) else None
    except (json.JSONDecodeError, IndexError):
        return None


def _write_context_update(bd: str, ctx: Path, bead: Optional[dict], bead_id: str, worker: str, files: str, summary: str, gotcha: str = "") -> None:
    """Write task completion context to epic file, task-summaries.md, and optionally gotcha to worker-context.md."""
    title = bead.get("title", bead.get("name", bead_id)) if bead else bead_id
    epic_slug = ""
    parent_id = bead.get("parent", "") if bead else ""
    if parent_id:
        parent = _fetch_bead(bd, parent_id)
        if parent:
            epic_slug = _slugify(parent.get("title", parent.get("name", parent_id)))
        else:
            epic_slug = _slugify(parent_id)

    summary_block = f"### BD-{bead_id}: {title}\n**Worker**: {worker} | **Files**: {files}\n{summary}"
    if epic_slug:
        epic_file = ctx / f"epic-{epic_slug}.md"
        _append_to_section(epic_file, "## Completed Tasks", summary_block)
    summaries_file = ctx / "task-summaries.md"
    _append_to_section(summaries_file, "## Completed Tasks", summary_block)

    if gotcha:
        wc = ctx / "worker-context.md"
        _append_to_section(wc, "## Known Gotchas", f"- {gotcha}")
        _cap_section(wc, "## Known Gotchas")


def _update_heartbeat(reg: dict, rp: Path, note: str, worker_name: Optional[str] = None) -> None:
    """Update heartbeat for a worker. Called implicitly by worker commands."""
    if not worker_name:
        worker_name = os.environ.get("CLAUDE_AGENT_NAME", "")
    if not worker_name or worker_name not in reg.get("workers", {}):
        return
    w = reg["workers"][worker_name]
    now = _now()
    w["last_heartbeat"] = now
    w["last_heartbeat_note"] = note
    if "heartbeat_history" not in w:
        w["heartbeat_history"] = []
    w["heartbeat_history"].append({"ts": now, "note": note})
    if len(w["heartbeat_history"]) > 20:
        w["heartbeat_history"] = w["heartbeat_history"][-20:]
    _save_registry(reg, rp)


def _is_stalled(worker: dict, threshold_mins: int = 20) -> bool:
    """Check if an active worker has gone silent beyond the threshold."""
    if worker.get("status") != STATUS_ACTIVE:
        return False
    last_hb = worker.get("last_heartbeat") or worker.get("dispatched_at")
    if not last_hb:
        return False
    now = datetime.now(timezone.utc)
    # If worker has a deadline, check both deadline AND silence — a worker past deadline
    # but still heartbeating is slow, not stalled.
    last_dt = _parse_ts(last_hb)
    elapsed = (now - last_dt).total_seconds() / 60
    expected = worker.get("expected_completion_at")
    if expected and now > _parse_ts(expected):
        return elapsed > threshold_mins
    elif expected:
        # Deadline not yet passed, but flag if silent for 2x threshold
        return elapsed > threshold_mins * 2
    return elapsed > threshold_mins


def _idle_minutes(worker: dict) -> Optional[float]:
    """Minutes since a worker became idle. None if not idle."""
    idle_since = worker.get("idle_since")
    if not idle_since or worker.get("status") != STATUS_IDLE:
        return None
    return (datetime.now(timezone.utc) - _parse_ts(idle_since)).total_seconds() / 60


def _stalled_info(wname: str, w: dict) -> dict:
    """Build a compact stalled-worker dict for output."""
    last_hb = w.get("last_heartbeat", w.get("dispatched_at", "?"))
    info: dict = {
        "w": wname,
        "bead": w.get("bead", "?"),
        "last_hb": last_hb,
    }
    note = w.get("last_heartbeat_note", "")
    if note:
        info["note"] = note
    if last_hb and last_hb != "?":
        try:
            elapsed = (datetime.now(timezone.utc) - _parse_ts(last_hb)).total_seconds() / 60
            info["silent_mins"] = round(elapsed)
        except (ValueError, TypeError, KeyError) as e:
            sys.stderr.write(f"tf.py warning: stalled_info timestamp parse: {e}\n")
    return info


# ── Subcommands ──────────────────────────────────────────────


def cmd_init(args: argparse.Namespace) -> None:
    """Initialize context directory and registry."""
    bd = _beads_dir()
    ctx = bd / f"context-{args.plan_name}"
    ctx.mkdir(parents=True, exist_ok=True)

    # Write active-plan pointer so all subsequent commands resolve deterministically
    (bd / "active-plan").write_text(args.plan_name)

    reg = ctx / REGISTRY_FILE
    if reg.exists():
        new_model = getattr(args, "worker_model", "") or ""
        new_bd = getattr(args, "bd_path", "") or ""
        new_build = getattr(args, "build_cmd", "") or ""
        if new_model or new_bd or new_build:
            data, _ = _load_registry(reg)
            updated = []
            if new_model and data.get("worker_model") != new_model:
                data["worker_model"] = new_model
                updated.append("worker_model")
            if new_bd and data.get("bd_path") != new_bd:
                data["bd_path"] = new_bd
                updated.append("bd_path")
            if new_build and data.get("build_cmd") != new_build:
                data["build_cmd"] = new_build
                updated.append("build_cmd")
            if updated:
                _save_registry(data, reg)
                _out({"ok": True, "msg": f"updated {', '.join(updated)}", "path": str(ctx)})
                return
        _out({"ok": True, "msg": "already exists", "path": str(ctx)})
        return

    bd_path = getattr(args, "bd_path", "") or _resolve_bd()
    worker_model = getattr(args, "worker_model", "") or ""
    build_cmd = getattr(args, "build_cmd", "") or ""
    dispatch_mode = getattr(args, "dispatch_mode", "") or "sequential"
    context_cap = getattr(args, "context_cap", 0) or 120000
    data = {
        "plan_name": args.plan_name,
        "bd_path": bd_path,
        "worker_model": worker_model,
        "build_cmd": build_cmd,
        "session_id": _now(),
        "settings": {
            "stall_threshold_mins": 20,
            "idle_timeout_mins": getattr(args, "idle_timeout", 0) or 8,
            "dispatch_mode": dispatch_mode,
            "context_cap": context_cap,
        },
        "workers": {},
        "routing": {},
        "phases": {},
        "last_checkpoint_sha": "",
    }
    _save_registry(data, reg)

    # Write worker-context.md stub from template if not already present
    wc_path = ctx / "worker-context.md"
    if not wc_path.exists():
        template_path = Path(__file__).resolve().parent / "WORKER-CONTEXT-TEMPLATE.md"
        if template_path.exists():
            wc_path.write_text(template_path.read_text())
        else:
            wc_path.write_text("# Worker Context\n\n## Overview\n\n## Tech Stack\n\n## Known Gotchas\n")

    # Copy tf.py to .beads/ for project-local access
    src = Path(__file__).resolve()
    dst = bd / "tf.py"
    if src != dst:
        shutil.copy2(src, dst)

    # Ensure .beads/ is gitignored to prevent git stash -u from stashing context
    repo_root = bd.parent
    gitignore = repo_root / ".gitignore"
    marker = ".beads/"
    if gitignore.exists():
        content = gitignore.read_text()
        if marker not in content.splitlines():
            with open(gitignore, "a") as f:
                f.write(f"\n# TreeFlow context (auto-added)\n{marker}\n")
    else:
        gitignore.write_text(f"# TreeFlow context (auto-added)\n{marker}\n")

    _out({"ok": True, "path": str(ctx), "bd_path": bd_path, "worker_model": worker_model})


def cmd_dispatch(args: argparse.Namespace) -> None:
    """Record worker dispatch — sets active + notification pending."""
    reg, rp = _load_registry()
    now = _now()

    r_ut = _run("git ls-files --others --exclude-standard")
    pre_untracked = [f for f in r_ut.stdout.strip().split("\n") if f]

    # Support comma-separated bead IDs
    bead_ids = [b.strip() for b in args.bead_id.split(",") if b.strip()]
    bead_value = bead_ids if len(bead_ids) > 1 else bead_ids[0] if bead_ids else args.bead_id

    reg["workers"][args.worker] = {
        "status": STATUS_ACTIVE,
        "skill": args.skill,
        "context_pct": reg.get("workers", {}).get(args.worker, {}).get("context_pct", 0),
        "bead": bead_value,
        "notification": NOTIF_PENDING,
        "dispatched_at": now,
        "dispatch_sha": _run("git rev-parse HEAD").stdout.strip(),
        "dispatch_untracked": pre_untracked,
        "last_heartbeat": now,
        "last_heartbeat_note": None,
        "heartbeat_history": [],
        "output_file": getattr(args, "output_file", "") or "",
        "agent_id": getattr(args, "agent_id", "") or "",
        "spawned_session": reg.get("session_id", ""),
    }
    _save_registry(reg, rp)
    _out({"ok": True, "worker": args.worker, "bead": bead_value})


def cmd_worker_close(args: argparse.Namespace) -> None:
    """Worker calls this to validate and close a bead. Returns ok/errors."""
    rp = _registry_path()
    bd = _bd(rp)
    ctx = _context_dir()
    errors = []
    warnings = []

    # Support --beads for batch close (multiple bead IDs)
    extra_beads = getattr(args, "beads", "")
    if extra_beads:
        bead_ids = [b.strip() for b in extra_beads.split(",") if b.strip()]
    else:
        bead_ids = [args.bead_id] if args.bead_id else []

    # 1. Resolve worker (via --worker, CLAUDE_AGENT_NAME, or bead ownership) & dispatch SHA
    dispatch_sha = ""
    pre_untracked: set[str] = set()
    worker_name = ""
    try:
        reg, _ = _load_registry(rp)
        worker_name, w_entry = _find_worker_for_beads(reg, bead_ids, getattr(args, "worker", "") or "")
        if w_entry:
            dispatch_sha = w_entry.get("dispatch_sha", "")
            pre_untracked = set(w_entry.get("dispatch_untracked", []))
    except (OSError, json.JSONDecodeError, KeyError) as e:
        sys.stderr.write(f"tf.py warning: registry read in worker-close: {e}\n")

    files = [f.strip() for f in args.files.split(",") if f.strip()] if args.files else []

    if dispatch_sha:
        # Scope the diff to the worker's own declared files so a concurrent worker's
        # uncommitted changes don't block this worker's close (FEEDBACK-2026-09-02 Issue 4).
        pathspec = (" -- " + " ".join(shlex.quote(f) for f in files)) if files else ""
        r_wt = _run(f"git diff {dispatch_sha} --name-only{pathspec}")
        r_ci = _run(f"git diff {dispatch_sha} HEAD --name-only{pathspec}")
        r_ut = _run(f"git ls-files --others --exclude-standard{pathspec}")

        wt_changed = {f for f in r_wt.stdout.strip().split("\n") if f and not f.startswith(".beads/")}
        committed = {f for f in r_ci.stdout.strip().split("\n") if f}
        untracked = {f for f in r_ut.stdout.strip().split("\n") if f and not f.startswith(".beads/")}
        new_untracked = untracked - pre_untracked

        uncommitted = (wt_changed - committed) | new_untracked
        if uncommitted:
            errors.append(f"uncommitted: {','.join(sorted(uncommitted)[:5])}")
    elif files:
        for f in files:
            qf = shlex.quote(f)
            r = _run(f"git diff --name-only -- {qf}")
            if r.stdout.strip():
                errors.append(f"uncommitted changes: {f}")
            r2 = _run(f"git diff --cached --name-only -- {qf}")
            if r2.stdout.strip():
                errors.append(f"staged but uncommitted: {f}")
            r3 = _run(f"git ls-files --others --exclude-standard -- {qf}")
            if r3.stdout.strip():
                errors.append(f"untracked uncommitted file: {f}")
    else:
        r = _run("git status --porcelain")
        modified = [
            line[3:] for line in r.stdout.strip().split("\n")
            if line and line[0] in ("M", "A", "?") and not line[3:].startswith(".beads/")
        ]
        if modified:
            errors.append(f"uncommitted: {','.join(modified[:5])}")

    if errors:
        _out({"ok": False, "errors": errors})
        return

    # Check that target files were actually modified (unless --force)
    force = getattr(args, "force", False)
    if files and dispatch_sha and not force:
        r_diff = _run(f"git diff {dispatch_sha} HEAD --name-only")
        changed_files = {f.strip() for f in r_diff.stdout.strip().split("\n") if f.strip()}
        unmodified = [f for f in files if f not in changed_files]
        if unmodified and len(unmodified) == len(files):
            warnings.append(f"no target files were modified: {','.join(unmodified[:5])}. If intentional, re-run with --force")

    # Scan newly added diff lines for dead-code markers (errors unless --allow-markers)
    if files:
        marker_pattern = r"#\[allow\(dead_code\)\]|# noqa: F841|// @ts-ignore|\bTODO\b|\bFIXME\b|\bHACK\b"
        marker_hits = _scan_added_lines_for_markers(files, dispatch_sha, marker_pattern)
        allow_markers = getattr(args, "allow_markers", False)
        for hit in marker_hits:
            msg_line = f"dead-code marker: {hit}"
            if allow_markers:
                warnings.append(msg_line)
            else:
                errors.append(msg_line)

    # Validate AC results if provided — reject close if any AC failed or lacks evidence
    ac_results_data = None
    ac_results_str = getattr(args, "ac_results", "")
    if ac_results_str:
        try:
            ac_results_data = json.loads(ac_results_str)
            if not isinstance(ac_results_data, list):
                errors.append("--ac-results must be a JSON array")
            else:
                for item in ac_results_data:
                    if not isinstance(item, dict):
                        errors.append("--ac-results items must be JSON objects")
                        continue
                    if not item.get("passed", False):
                        errors.append(f"AC failed: {item.get('ac', '?')} — {item.get('evidence', 'no evidence')}")
                    elif not str(item.get("evidence", "")).strip():
                        errors.append(f"AC missing evidence: {item.get('ac', '?')}")
        except json.JSONDecodeError as e:
            errors.append(f"--ac-results invalid JSON: {e}")

    if errors:
        _out({"ok": False, "errors": errors})
        return

    # 2. Check last commit message for task/bead number anti-pattern
    r = _run("git log -1 --pretty=%s")
    msg = r.stdout.strip()
    if msg and re.search(r'\bTask\s+\d+', msg, re.IGNORECASE):
        _out({"ok": False, "errors": [f"commit message contains task number: '{msg}'. Amend to remove 'Task N:' prefix"]})
        return

    if not bead_ids:
        _out({"ok": False, "errors": ["no bead IDs provided"]})
        return

    no_ac = getattr(args, "no_ac", False)

    # 3–6. Close each bead
    closed_beads = []
    close_errors = []
    for bid in bead_ids:
        # 3. Check bead is in_progress
        bead = _fetch_bead(bd, bid)
        if bead is None:
            close_errors.append(f"{bid}: bd show failed or returned invalid JSON")
            continue

        status = bead.get("status", "")
        if status == "closed":
            closed_beads.append({"id": bid, "already": True})
            continue
        if status != "in_progress":
            close_errors.append(f"{bid}: status is '{status}', expected 'in_progress'")
            continue

        # Enforce --ac-results when bead defines acceptance criteria (unless --no-ac or --force)
        if not ac_results_str and not no_ac and not force:
            bead_ac = (bead.get("acceptance_criteria") or "").strip() or _extract_acceptance_criteria(bead.get("description", ""))
            if bead_ac:
                close_errors.append(
                    f"{bid}: --ac-results required (bead has acceptance criteria); pass --no-ac only for trivial chores"
                )
                continue

        # 4. Build close reason
        summary = args.summary or "completed"
        files_str = args.files or ""
        ac_tag = f" AC_VERIFIED: {len(ac_results_data)}." if isinstance(ac_results_data, list) else ""
        reason = f"SUMMARY: {summary}. FILES: {files_str}.{ac_tag} CONTEXT: {args.context_pct}%"

        # 5. Close bead
        r = _run(f'{bd} close {bid} --reason {shlex.quote(reason)} --json')
        if r.returncode != 0:
            close_errors.append(f"{bid}: bd close failed: {r.stderr.strip()[:100]}")
            continue

        # 6. Verify close
        bead = _fetch_bead(bd, bid) or {}

        if bead.get("status") != "closed":
            _run(f'{bd} close {bid} --reason {shlex.quote(reason)} --json')
            bead = _fetch_bead(bd, bid) or {}
            if bead.get("status") != "closed":
                close_errors.append(f"{bid}: still not closed after retry")
                continue

        closed_beads.append({"id": bid})

    try:
        reg, reg_path = _load_registry(rp)
        _update_heartbeat(reg, reg_path, f"closed {','.join(b['id'] for b in closed_beads)}", worker_name=worker_name or None)
        if worker_name and worker_name in reg.get("workers", {}):
            reg["workers"][worker_name]["closed_self"] = True
            if isinstance(ac_results_data, list):
                reg["workers"][worker_name]["ac_results"] = ac_results_data
            _save_registry(reg, reg_path)
    except (OSError, json.JSONDecodeError, KeyError) as e:
        sys.stderr.write(f"tf.py warning: registry update in worker-close: {e}\n")

    # Keep rolling shipped-apis.md fresh for downstream sequential workers
    if files and closed_beads:
        try:
            _update_shipped_apis(ctx, files)
        except OSError as e:
            sys.stderr.write(f"tf.py warning: shipped-apis update: {e}\n")

    if close_errors and not closed_beads:
        _out({"ok": False, "errors": close_errors})
        return

    result: dict = {"ok": True, "status": "closed", "context_pct": args.context_pct, "closed": [b["id"] for b in closed_beads]}
    if len(bead_ids) == 1 and closed_beads and closed_beads[0].get("already"):
        result["already"] = True
    if close_errors:
        result["errors"] = close_errors
    if warnings:
        result["warnings"] = warnings
    _out(result)

def cmd_claim(args: argparse.Namespace) -> None:
    """Worker claims a bead — wraps bd update --status in_progress.
    Also updates the registry bead reference so the orchestrator sees the current active bead
    (important for batch workers handling multiple sequential tasks).
    """
    rp = _registry_path()
    bd = _bd(rp)
    r = _run(f"{bd} update {args.bead_id} --status in_progress --json")
    if r.returncode != 0:
        _out({"ok": False, "error": f"bd update failed: {r.stderr.strip()[:100]}"})
        return

    # Update registry: bead reference + state tracking + heartbeat
    now = _now()
    # Hoisted so it stays bound even when CLAUDE_AGENT_NAME is unset (FEEDBACK-2026-09-02 Issue 3).
    cap_warning = ""
    try:
        reg, reg_path = _load_registry(rp)
        # Default an unset agent name to "orchestrator" so the command never crashes on env leakage.
        worker_name = os.environ.get("CLAUDE_AGENT_NAME") or "orchestrator"
        if worker_name in reg.get("workers", {}):
            w = reg["workers"][worker_name]
            w["bead"] = args.bead_id
            w["state"] = "claimed"
            w["claimed_at"] = now
            expected_mins = getattr(args, "expected_mins", 0)
            if expected_mins:
                deadline = datetime.now(timezone.utc) + timedelta(minutes=expected_mins)
                w["expected_completion_at"] = deadline.strftime("%Y-%m-%dT%H:%M:%SZ")
            # Context cap warning
            ctx_cap = reg.get("settings", {}).get("context_cap", 120000)
            ctx_pct = w.get("context_pct", 0)
            if ctx_pct >= 80 and ctx_cap:
                cap_warning = f"context at {ctx_pct}% — approaching cap of {ctx_cap} tokens, consider wrapping up"
            _update_heartbeat(reg, reg_path, f"claimed {args.bead_id}", worker_name)
    except (OSError, json.JSONDecodeError, KeyError) as e:
        sys.stderr.write(f"tf.py warning: registry update in claim: {e}\n")

    result: dict = {"ok": True, "bead": args.bead_id, "status": "in_progress"}
    if cap_warning:
        result["warning"] = cap_warning
    _out(result)


def cmd_block(args: argparse.Namespace) -> None:
    """Worker marks bead blocked and creates a question task."""
    rp = _registry_path()
    bd = _bd(rp)

    # Mark bead blocked
    r = _run(f"{bd} update {args.bead_id} --status blocked --json")
    if r.returncode != 0:
        _out({"ok": False, "error": f"bd update failed: {r.stderr.strip()[:100]}"})
        return

    # Create question task
    q_title = shlex.quote(f"Question: {args.question}")
    q_context = shlex.quote(args.context if args.context else args.question)
    r = _run(f'{bd} create {q_title} -t task -p 1 --deps {shlex.quote(args.bead_id)} -d {q_context} --json')
    if r.returncode != 0:
        _out({"ok": False, "error": f"bd create failed: {r.stderr.strip()[:100]}", "bead_blocked": True})
        return

    try:
        created = json.loads(r.stdout)
        q_id = created.get("id", "?")
    except json.JSONDecodeError:
        q_id = "?"

    try:
        reg, reg_path = _load_registry(rp)
        _update_heartbeat(reg, reg_path, f"blocked — {args.question[:50]}")
    except (OSError, json.JSONDecodeError, KeyError) as e:
        sys.stderr.write(f"tf.py warning: registry update in block: {e}\n")

    _out({"ok": True, "bead": args.bead_id, "status": "blocked", "question_bead": q_id})


def cmd_discover(args: argparse.Namespace) -> None:
    """Worker creates a discovered-work bead."""
    rp = _registry_path()
    bd = _bd(rp)
    d_title = shlex.quote(f"Found: {args.title}")
    d_desc = shlex.quote(args.description if args.description else args.title)
    r = _run(f'{bd} create {d_title} -t task -p 2 --deps {shlex.quote(f"discovered-from:{args.bead_id}")} -d {d_desc} --json')
    if r.returncode != 0:
        _out({"ok": False, "error": f"bd create failed: {r.stderr.strip()[:100]}"})
        return
    try:
        created = json.loads(r.stdout)
        new_id = created.get("id", "?")
    except json.JSONDecodeError:
        new_id = "?"

    try:
        reg, reg_path = _load_registry(rp)
        _update_heartbeat(reg, reg_path, "discovered follow-up")
    except (OSError, json.JSONDecodeError, KeyError) as e:
        sys.stderr.write(f"tf.py warning: registry update in discover: {e}\n")

    _out({"ok": True, "bead": new_id, "source": args.bead_id})


def cmd_heartbeat(args: argparse.Namespace) -> None:
    """Explicit heartbeat for long-running operations."""
    reg, rp = _load_registry()
    worker_name = os.environ.get("CLAUDE_AGENT_NAME", "")
    if not worker_name:
        _out({"ok": False, "error": "CLAUDE_AGENT_NAME not set"})
        return
    if worker_name not in reg.get("workers", {}):
        _out({"ok": False, "error": f"worker '{worker_name}' not in registry"})
        return
    note = args.note or f"heartbeat on {args.bead_id}"
    _update_heartbeat(reg, rp, note, worker_name)
    _out({"ok": True, "worker": worker_name, "note": note})


def cmd_stalled(args: argparse.Namespace) -> None:
    """Return list of stalled active workers."""
    reg, _ = _load_registry()
    threshold = args.threshold_mins
    if not threshold:
        threshold = reg.get("settings", {}).get("stall_threshold_mins", 20)
    stalled = []
    for wname, w in reg.get("workers", {}).items():
        if _is_stalled(w, threshold):
            info = _stalled_info(wname, w)
            info["skill"] = w.get("skill", "?")
            stalled.append(info)
    _out({"stalled": stalled})


def cmd_bd_path(args: argparse.Namespace) -> None:
    """Print resolved bd binary path for diagnostics."""
    rp = _registry_path()
    _out({"bd_path": _bd(rp)})


def cmd_notify(args: argparse.Namespace) -> None:
    """Orchestrator calls on task-notification. Updates registry atomically."""
    # Multi-bead shorthand: notify worker --beads id1,id2
    notify_beads = getattr(args, "notify_beads", "") or ""
    if notify_beads:
        global _CAPTURE
        bead_list = [b.strip() for b in notify_beads.split(",") if b.strip()]
        prev_capture, _CAPTURE = _CAPTURE, []
        try:
            for bid in bead_list:
                args.bead_id = bid
                args.notify_beads = ""
                cmd_notify(args)
        finally:
            captured, _CAPTURE = _CAPTURE, prev_capture
        _out({"ok": True, "worker": args.worker, "beads": bead_list, "results": captured})
        return

    reg, rp = _load_registry()
    now = _now()

    # --auto: infer parameters from registry + git
    if getattr(args, "auto", False):
        w_entry = reg["workers"].get(args.worker)
        if not w_entry:
            _out({"ok": False, "error": f"--auto: worker '{args.worker}' not in registry"})
            return
        # Infer bead_id from registry if not explicitly provided
        if not args.bead_id:
            bead_val = w_entry.get("bead", "")
            if isinstance(bead_val, list):
                args.notify_beads = ",".join(bead_val)
                args.auto = False
                cmd_notify(args)
                return
            args.bead_id = bead_val
        # Infer skill from registry if not explicitly provided
        if not args.skill:
            args.skill = w_entry.get("skill", "unknown")
        # Infer files from git diff since dispatch SHA
        if not getattr(args, "files", ""):
            dispatch_sha = w_entry.get("dispatch_sha", "")
            if dispatch_sha:
                r = _run(f"git diff --name-only {shlex.quote(dispatch_sha)} HEAD 2>/dev/null")
                if r.returncode == 0 and r.stdout.strip():
                    args.files = ",".join(f.strip() for f in r.stdout.strip().split("\n") if f.strip())

    # Resolve bead_id: use provided value, or look up from registry
    if not args.bead_id:
        w_entry = reg["workers"].get(args.worker)
        if not w_entry or not w_entry.get("bead"):
            _out({"ok": False, "error": f"no bead recorded for worker '{args.worker}'"})
            return
        args.bead_id = w_entry["bead"]

    worker = reg["workers"].get(args.worker)
    agent_id = getattr(args, "agent_id", "") or ""
    if not worker:
        # Worker not in registry — add it
        entry: dict = {
            "status": STATUS_IDLE,
            "skill": args.skill or "unknown",
            "context_pct": args.context_pct,
            "bead": args.bead_id,
            "notification": NOTIF_RECEIVED,
            "idle_since": now,
            "summary": (args.summary or "")[:200],
        }
        if agent_id:
            entry["agent_id"] = agent_id
        reg["workers"][args.worker] = entry
        _save_registry(reg, rp)
        _out({"ok": True, "worker": args.worker})
        return

    late = worker.get("notification") == NOTIF_RECEIVED

    # Auto-retire workers at 90%+ context — they can never be meaningfully reused
    auto_retired = args.context_pct >= CTX_HIGH
    worker["status"] = STATUS_RETIRED if auto_retired else STATUS_IDLE
    worker["context_pct"] = args.context_pct
    worker["notification"] = NOTIF_RECONCILED if late else NOTIF_RECEIVED
    if auto_retired:
        worker["retired_at"] = now
    else:
        worker["idle_since"] = now
    worker["bead"] = args.bead_id
    if agent_id:
        worker["agent_id"] = agent_id
    if args.summary:
        worker["summary"] = args.summary[:200]
    tokens = getattr(args, "tokens", 0) or 0
    duration = getattr(args, "duration_ms", 0) or 0
    if tokens:
        worker["tokens"] = tokens
    if duration:
        worker["duration_ms"] = duration

    _save_registry(reg, rp)
    result: dict = {"ok": True, "worker": args.worker, "ctx": args.context_pct}
    if late:
        result["late"] = True
    if auto_retired:
        result["auto_retired"] = True

    # Include bead status so orchestrator doesn't need a separate bd show call.
    # Distinguish a failed lookup from a genuinely-open bead: a bare "unknown"
    # reads like "still open" and tempts a redundant bd show. Retry once, then flag.
    bd = _bd(rp)
    bead = _fetch_bead(bd, args.bead_id)
    if bead is None:
        bead = _fetch_bead(bd, args.bead_id)
    if bead is None:
        result["bead_status"] = "unknown"
        result["bead_fetch_failed"] = True
        bead = {}
    else:
        result["bead_status"] = bead.get("status", "unknown")

    # Auto-generate summary from bead title if --summary was omitted
    if not args.summary and isinstance(bead, dict):
        title = bead.get("title", bead.get("name", ""))
        if title:
            args.summary = f"Completed: {title}"
            worker["summary"] = args.summary[:200]
            _save_registry(reg, rp)

    # Auto-close only if worker called worker-close (closed_self flag).
    # If worker finished without calling worker-close, mark needs_verification
    # and return ok:false so the orchestrator must inspect & explicitly verify.
    if result["bead_status"] == "in_progress":
        closed_self = worker.get("closed_self", False) if worker else False
        if closed_self:
            cr = _run(f'{bd} close {args.bead_id} --reason "auto-closed on worker notification" --force --json')
            if cr.returncode == 0:
                result["bead_status"] = "closed"
                result["auto_closed"] = True
        else:
            worker["status"] = STATUS_NEEDS_VERIFICATION
            _save_registry(reg, rp)
            result["ok"] = False
            result["auto_closed"] = False
            result["action"] = "verify_and_close"
            result["reason"] = "worker skipped worker-close"
    # Auto-close parent epic if all siblings are closed + auto-build verification
    if result["bead_status"] == "closed" and isinstance(bead, dict):
        parent_id = bead.get("parent", "")
        if parent_id:
            r_children = _run(f"{bd} list --parent {parent_id} --limit {BD_LIST_LIMIT} --json")
            try:
                children = json.loads(r_children.stdout)
                if isinstance(children, dict):
                    children = children.get("issues", [])
                all_closed = all(c.get("status") == "closed" for c in children) if children else False
                if all_closed:
                    _run(f'{bd} close {parent_id} --reason "all children closed" --json')
                    result["parent_auto_closed"] = parent_id
                    # Phase gate: auto-run build verification when all phase beads close
                    build_cmd = reg.get("build_cmd", "")
                    if build_cmd:
                        br = _run(build_cmd)
                        build_ok = br.returncode == 0
                        result["phase_build"] = "pass" if build_ok else "fail"
                        if not build_ok:
                            tail = br.stdout.strip().split("\n")[-20:]
                            result["phase_build_output"] = "\n".join(tail)
                        result["phase_complete_suggested"] = True
            except (json.JSONDecodeError, IndexError) as e:
                sys.stderr.write(f"tf.py warning: auto-close parent epic: {e}\n")

    # Inline context update when --files provided
    files_str = getattr(args, "files", "") or ""
    gotcha_str = getattr(args, "gotcha", "") or ""
    if files_str:
        _write_context_update(bd, _context_dir(), bead, args.bead_id, args.worker, files_str, (args.summary or "")[:200], gotcha_str)
        try:
            _update_shipped_apis(_context_dir(), [f.strip() for f in files_str.split(",") if f.strip()])
        except OSError:
            pass

    _out(result)


def cmd_batch_notify(args: argparse.Namespace) -> None:
    """Process multiple worker:bead completion notifications in one call."""
    reg, rp = _load_registry()
    now = _now()
    bd_bin = _bd(rp)
    pairs = [p.strip() for p in args.pairs.split(",") if p.strip()]
    ctx_pct = args.context_pct
    results = []

    for pair in pairs:
        if ":" not in pair:
            results.append({"pair": pair, "ok": False, "error": "expected worker:bead_id format"})
            continue
        worker_name, bead_id = pair.split(":", 1)
        worker = reg["workers"].get(worker_name)
        if not worker:
            reg["workers"][worker_name] = {
                "status": STATUS_IDLE,
                "skill": "unknown",
                "context_pct": ctx_pct,
                "bead": bead_id,
                "notification": NOTIF_RECEIVED,
                "idle_since": now,
            }
            results.append({"worker": worker_name, "bead": bead_id, "ok": True})
            continue

        auto_retired = ctx_pct >= CTX_HIGH
        worker["status"] = STATUS_RETIRED if auto_retired else STATUS_IDLE
        worker["context_pct"] = ctx_pct
        worker["notification"] = NOTIF_RECEIVED
        if auto_retired:
            worker["retired_at"] = now
        else:
            worker["idle_since"] = now
        worker["bead"] = bead_id
        entry: dict = {"worker": worker_name, "bead": bead_id, "ok": True, "ctx": ctx_pct}
        if auto_retired:
            entry["auto_retired"] = True
        results.append(entry)

    _save_registry(reg, rp)

    # Inline context update for last bead when --files provided
    files_str = getattr(args, "files", "") or ""
    gotcha_str = getattr(args, "gotcha", "") or ""
    if files_str and pairs:
        last_pair = pairs[-1]
        if ":" in last_pair:
            last_worker, last_bead = last_pair.split(":", 1)
            bead_obj = _fetch_bead(bd_bin, last_bead)
            summary_text = getattr(args, "summary", "") or ""
            _write_context_update(bd_bin, _context_dir(), bead_obj, last_bead, last_worker, files_str, summary_text, gotcha_str)

    _out({"ok": True, "results": results})


def cmd_phase_gate(args: argparse.Namespace) -> None:
    """Check if a phase/epic is fully complete: all beads closed + all notifications received."""
    reg, rp = _load_registry()
    bd = _bd(rp)
    blocking = []

    # Get all child beads of the epic
    r = _run(f"{bd} list --parent {args.epic_id} --limit {BD_LIST_LIMIT} --json")
    if r.returncode != 0:
        # Fallback: list all open
        r = _run(f"{bd} list --limit {BD_LIST_LIMIT} --json")

    stdout = r.stdout.strip()
    if not stdout:
        _out({"pass": False, "error": "bd list returned empty output"})
        return

    # Skip non-JSON prefix (bd may print status lines before JSON)
    json_start = next((i for i, ch in enumerate(stdout) if ch in ("[", "{")), -1)
    if json_start < 0:
        _out({"pass": False, "error": "no JSON found in bd list output"})
        return

    try:
        beads = json.loads(stdout[json_start:])
    except json.JSONDecodeError:
        _out({"pass": False, "error": "failed to parse bd list"})
        return

    if isinstance(beads, dict):
        beads = beads.get("issues", [])

    # Check each bead is closed
    for b in beads:
        bid = b.get("id", "")
        st = b.get("status", "")
        if st != "closed":
            blocking.append({"bead": bid, "reason": f"status={st}"})

    # Check workers assigned to this phase's beads have notification=received
    phase_bead_ids = {b.get("id", "") for b in beads}
    for wname, w in reg["workers"].items():
        notif = w.get("notification", "")
        if notif == NOTIF_PENDING and w.get("bead", "") in phase_bead_ids:
            blocking.append({"worker": wname, "bead": w.get("bead", "?"), "reason": "notification pending"})

    if blocking:
        _out({"pass": False, "blocking": blocking})
    else:
        _out({"pass": True})


def cmd_smoke_test(args: argparse.Namespace) -> None:
    """Run build + wiring verification for completed beads."""
    rp = _registry_path()
    bd = _bd(rp)
    result: dict = {"build": "skip", "wiring": []}

    # Build check
    if args.build_cmd:
        r = _run(args.build_cmd)
        lines = r.stdout.strip().split("\n")
        tail = lines[-20:] if len(lines) > 20 else lines
        result["build"] = "pass" if r.returncode == 0 else "fail"
        if r.returncode != 0:
            result["build_output"] = "\n".join(tail)

    # Wiring verification
    if args.beads:
        bead_ids = [b.strip() for b in args.beads.split(",")]
        for bid in bead_ids:
            bead = _fetch_bead(bd, bid)
            if bead is None:
                result["wiring"].append({"bead": bid, "error": "cannot read bead"})
                continue

            desc = bead.get("description", "")
            # Extract FILES: section from close reason or description
            close_reason = bead.get("close_reason", bead.get("reason", ""))
            files_section = ""
            for text in [close_reason, desc]:
                if "FILES:" in text:
                    start = text.index("FILES:") + 6
                    end = text.find(".", start)
                    if end == -1:
                        end = len(text)
                    files_section = text[start:end].strip()
                    break

            if files_section:
                files = [f.strip() for f in files_section.split(",")]
                for fp in files:
                    if not fp:
                        continue
                    exists = Path(fp).exists()
                    result["wiring"].append({"bead": bid, "file": fp, "exists": exists})

    _out(result)


_FILES_HEADER_RE = re.compile(
    r"^(?:\*\*)?"
    r"(?:"
    r"(?:Modified|Changed|Target)\s+files"          # "Modified files:", etc.
    r"|Files(?:\s+to\s+\S+(?:/\S+)?)?"              # "Files:", "Files to create/modify:", etc.
    r")"
    r"(?:\s*\(([^)]*)\))?"                           # optional "(new)" / "(modifies)" — group 1
    r":?\*?\*?\s*",                                  # trailing colon/bold
    re.IGNORECASE,
)


_SECTION_RE = re.compile(r"\[([^\]]+)\]")


def _parse_file_entry(entry: str) -> tuple[str, str]:
    """Parse a file entry like 'src/config.rs [StorageConfig]' into (path, section).

    Returns (path, section) where section is empty if no [section] annotation.
    """
    entry = entry.strip().strip("`")
    m = _SECTION_RE.search(entry)
    if m:
        section = m.group(1).strip()
        path = entry[:m.start()].strip().strip("`")
        return path, section
    return entry, ""


def _extract_files_from_description(desc: str) -> list[str]:
    """Extract file paths from a bead description's Files: line.

    Also recognizes 'Files (new):' and 'Files (modifies):' variants,
    'Files to create/modify:' patterns, and synonym headers like
    'Modified files:', 'Changed files:', 'Target files:'.
    Returns a flat list of all file paths regardless of category.
    """
    files: list[str] = []
    for line in desc.split("\n"):
        stripped = line.strip()
        m = _FILES_HEADER_RE.match(stripped)
        if m:
            after = stripped[m.end():]
            for f in after.split(","):
                path, _ = _parse_file_entry(f)
                if path:
                    files.append(path)
    return files


def _extract_files_with_sections(desc: str) -> list[tuple[str, str]]:
    """Extract file paths with section annotations from a bead description.

    Returns list of (path, section) tuples. Section is "" if not annotated.
    E.g., 'Files (modifies): src/config.rs [StorageConfig]' → [("src/config.rs", "StorageConfig")]
    """
    result: list[tuple[str, str]] = []
    for line in desc.split("\n"):
        stripped = line.strip()
        m = _FILES_HEADER_RE.match(stripped)
        if m:
            after = stripped[m.end():]
            for f in after.split(","):
                path, section = _parse_file_entry(f)
                if path:
                    result.append((path, section))
    return result


def _extract_files_detailed(desc: str) -> dict[str, list[str]]:
    """Extract file paths with category: new, modifies, or all.

    Returns {"new": [...], "modifies": [...], "all": [...]}.
    Plain 'Files:' entries go into 'all'.
    Also recognizes synonym headers (Modified/Changed/Target files)
    and 'Files to <verb>:' patterns.
    """
    result: dict[str, list[str]] = {"new": [], "modifies": [], "all": []}
    for line in desc.split("\n"):
        stripped = line.strip()
        m = _FILES_HEADER_RE.match(stripped)
        if not m:
            continue
        category = (m.group(1) or "").strip().lower()
        after = stripped[m.end():]
        paths = [f.strip().strip("`") for f in after.split(",") if f.strip().strip("`")]
        if category == "new":
            result["new"].extend(paths)
        elif category in ("modifies", "modify"):
            result["modifies"].extend(paths)
        else:
            result["all"].extend(paths)
    return result


def _infer_files_from_description(desc: str) -> list[str]:
    """Fallback: infer file paths from description text when no Files: line exists."""
    paths: list[str] = []
    # Match backtick-wrapped paths with extensions (e.g., `src/foo/bar.rs`)
    for m in re.finditer(r"`([a-zA-Z0-9_./-]+\.[a-zA-Z0-9]+)`", desc):
        p = m.group(1)
        if "/" in p and not p.startswith("http"):
            paths.append(p)
    # Match "in <filename>" references (e.g., "in listen.rs", "in store/mod.rs")
    for m in re.finditer(r"\bin\s+`?([a-zA-Z0-9_/-]+\.[a-zA-Z]{1,10})`?", desc):
        p = m.group(1)
        if not p.startswith("http"):
            paths.append(p)
    # Match bare paths with slashes and extensions
    if not paths:
        for m in re.finditer(r"(?<!\w)([a-zA-Z0-9_]+(?:/[a-zA-Z0-9_.]+)+\.[a-zA-Z]{1,10})(?!\w)", desc):
            paths.append(m.group(1))
    return list(dict.fromkeys(paths))


# Patterns for extracting exported interface signatures across languages
_SIGNATURE_PATTERNS = [
    # Go
    re.compile(r'^(func \w+\(.*?\).*?)(?:\s*\{|$)'),
    re.compile(r'^(func \(\w+ \*?\w+\) \w+\(.*?\).*?)(?:\s*\{|$)'),
    re.compile(r'^(type \w+ (?:struct|interface)\b.*)'),
    # Rust
    re.compile(r'^(pub fn \w+.*?)(?:\s*\{|$)'),
    re.compile(r'^(pub struct \w+.*)'),
    re.compile(r'^(pub enum \w+.*)'),
    re.compile(r'^(pub trait \w+.*)'),
    # TypeScript / JavaScript
    re.compile(r'^(export (?:function|class|interface|type|const|enum) \w+.*)'),
    # Python
    re.compile(r'^(def \w+\(.*?\).*)'),
    re.compile(r'^(class \w+.*)'),
]


def _extract_signatures_from_files(file_paths: list[str]) -> str:
    """Extract exported function/type signatures from source files.

    Returns a markdown-formatted string grouped by file, with only
    signature lines (no bodies). Used by phase-complete to build
    interface summaries for next-phase workers.
    """
    sections: list[str] = []
    for fpath in sorted(set(file_paths)):
        p = Path(fpath)
        if not p.exists():
            continue
        if p.suffix not in ('.go', '.rs', '.ts', '.tsx', '.js', '.jsx', '.py', '.ex', '.exs'):
            continue
        try:
            content = p.read_text(errors='replace')
        except OSError:
            continue
        sigs: list[str] = []
        for line in content.splitlines():
            stripped = line.rstrip()
            if not stripped or stripped.startswith((' ', '\t', '//', '#', '/*', '*')):
                continue
            for pat in _SIGNATURE_PATTERNS:
                m = pat.match(stripped)
                if m:
                    sig = m.group(1).rstrip(' {').strip()
                    sigs.append(sig)
                    break
        if sigs:
            sig_block = "\n".join(f"  {s}" for s in sigs)
            sections.append(f"### `{fpath}`\n```\n{sig_block}\n```")
    return "\n\n".join(sections)


_SPEC_REF_RE = re.compile(
    r"(?:^|\s)Spec:\s*`?([^\s`]+)`?\s*(?:§|#)\s*(.+)",
    re.MULTILINE,
)


def _extract_acceptance_criteria(desc: str) -> str:
    """Extract acceptance criteria from a bead description.

    Finds criteria from two sources:
    1. Content under a ### Acceptance Criteria heading
    2. Inline lines starting with 'AC:' or '- AC:' anywhere in the description
    Both are merged into a single result.
    """
    lines = desc.split("\n")
    capture = False
    heading_lines: list[str] = []
    inline_ac: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.lower().startswith("### acceptance criteria"):
            capture = True
            continue
        if capture:
            if stripped.startswith("### ") or stripped.startswith("## "):
                capture = False
            else:
                heading_lines.append(line)
                continue
        # Inline AC: lines (with or without leading bullet)
        m = re.match(r'^[\s-]*AC:\s*(.*)', line)
        if m and m.group(1).strip():
            inline_ac.append(f"- {m.group(1).strip()}")
    parts: list[str] = []
    heading_text = "\n".join(heading_lines).strip()
    if heading_text:
        parts.append(heading_text)
    if inline_ac:
        parts.append("\n".join(inline_ac))
    return "\n".join(parts)


def _extract_spec_sections(desc: str, project_root: Path) -> str:
    """Read spec file sections referenced in a bead description.

    Parses lines like 'Spec: spec.md §Section Name' and reads the
    matching heading section from the file. Returns combined content
    or empty string if nothing found.
    """
    refs = _SPEC_REF_RE.findall(desc)
    if not refs:
        return ""

    sections: list[str] = []
    seen_files: dict[str, str] = {}

    for filepath, section_name in refs:
        filepath = filepath.strip().strip("`")
        section_name = section_name.strip()

        if filepath not in seen_files:
            spec_path = project_root / filepath
            if not spec_path.exists():
                for candidate in [
                    project_root / "docs" / filepath,
                    project_root / ".beads" / filepath,
                ]:
                    if candidate.exists():
                        spec_path = candidate
                        break
            if spec_path.exists():
                try:
                    seen_files[filepath] = spec_path.read_text()
                except OSError:
                    continue
            else:
                continue

        content = seen_files[filepath]
        extracted = _read_heading_section(content, section_name)
        if extracted:
            sections.append(f"### From `{filepath}` — {section_name}\n\n{extracted}")

    return "\n\n".join(sections)


def _read_heading_section(content: str, heading: str) -> str:
    """Extract content under a heading (any level) from markdown text."""
    lines = content.split("\n")
    heading_norm = heading.strip().lower()
    capture = False
    capture_level = 0
    result: list[str] = []

    for line in lines:
        stripped = line.strip()
        h_match = re.match(r'^(#{1,6})\s+(.+)$', stripped)
        if h_match:
            level = len(h_match.group(1))
            title = h_match.group(2).strip().lower()
            if capture:
                if level <= capture_level:
                    break
                result.append(line)
            elif title == heading_norm or heading_norm in title:
                capture = True
                capture_level = level
        elif capture:
            result.append(line)

    return "\n".join(result).strip()


def cmd_conflict_check(args: argparse.Namespace) -> None:
    """Check file conflicts between ready beads for parallelism safety."""
    rp = _registry_path()
    bd = _bd(rp)
    bead_ids = [b.strip() for b in args.beads.split(",") if b.strip()]

    # Fetch descriptions and extract file lists + soft deps
    bead_files: dict[str, list[str]] = {}
    bead_modifies: dict[str, list[str]] = {}
    bead_sections: dict[str, dict[str, set[str]]] = {}  # bid → {file → {sections}}
    bead_soft_deps: dict[str, list[str]] = {}
    inferred: list[str] = []
    unparseable: list[str] = []
    bead_titles: dict[str, str] = {}
    bead_has_sig: set[str] = set()
    for bid in bead_ids:
        bead = _fetch_bead(bd, bid)
        if bead is None:
            continue
        desc = bead.get("description", "")
        title = bead.get("title", "") or ""
        bead_titles[bid] = title
        files = _extract_files_from_description(desc)
        if files:
            bead_files[bid] = files
            detailed = _extract_files_detailed(desc)
            if detailed["modifies"]:
                bead_modifies[bid] = detailed["modifies"]
            # Extract section annotations
            file_secs = _extract_files_with_sections(desc)
            sec_map: dict[str, set[str]] = {}
            for path, section in file_secs:
                if section:
                    sec_map.setdefault(path, set()).add(section)
            if sec_map:
                bead_sections[bid] = sec_map
        else:
            # Fall back to inference from title + description — titles frequently
            # carry the literal target path (e.g. "implement src/foo/jira.py").
            files = _infer_files_from_description(f"{title}\n{desc}")
            if files:
                bead_files[bid] = files
                inferred.append(bid)
            else:
                unparseable.append(bid)
        # Extract depends_on references
        deps = [m.group(1).strip() for m in re.finditer(r"depends_on:\s*(.+?)(?:,|$)", desc, re.IGNORECASE)]
        if deps:
            bead_soft_deps[bid] = deps
        # A shared-signature annotation suppresses the sibling-role warning —
        # the siblings have an agreed interface to conform to.
        if re.search(r"\b(Signature|Shared signature):", desc, re.IGNORECASE):
            bead_has_sig.add(bid)

    # Build file → [bead_ids] map
    file_map: dict[str, list[str]] = {}
    for bid, files in bead_files.items():
        for f in files:
            file_map.setdefault(f, []).append(bid)

    # Identify conflicts (file touched by 2+ beads)
    all_conflicts = {f: bids for f, bids in file_map.items() if len(bids) > 1}

    # Separate low_risk (same file, different sections) from hard conflicts
    hard_conflicts: dict[str, list[str]] = {}
    low_risk: dict[str, dict] = {}
    for f, bids in all_conflicts.items():
        # Check if ALL beads touching this file have section annotations with no overlap
        sections_per_bead = []
        all_have_sections = True
        for bid in bids:
            secs = bead_sections.get(bid, {}).get(f, set())
            if not secs:
                all_have_sections = False
                break
            sections_per_bead.append((bid, secs))

        if all_have_sections and len(sections_per_bead) >= 2:
            # Check for section overlap between any pair
            all_sections = [s for _, secs in sections_per_bead for s in secs]
            has_overlap = len(all_sections) != len(set(all_sections))
            if not has_overlap:
                low_risk[f] = {
                    "beads": bids,
                    "sections": {bid: sorted(secs) for bid, secs in sections_per_bead},
                }
                continue
        hard_conflicts[f] = bids

    # Flag modify-modify conflicts (higher severity)
    modify_conflicts: dict[str, list[str]] = {}
    for f, bids in hard_conflicts.items():
        modifiers = [bid for bid in bids if f in bead_modifies.get(bid, [])]
        if len(modifiers) > 1:
            modify_conflicts[f] = modifiers

    # Compute parallel groups: beads with no HARD file overlap can run together
    # low_risk conflicts are safe for parallel dispatch
    conflicting_beads = set()
    for bids in hard_conflicts.values():
        conflicting_beads.update(bids)
    safe = [bid for bid in bead_ids if bid not in conflicting_beads and bid in bead_files]

    result: dict = {
        "conflicts": hard_conflicts,
        "safe": safe,
    }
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
            group = sorted(set(bids) - seen)
            if group:
                serial_groups.append(sorted(set(bids)))
                seen.update(bids)
        result["serial"] = serial_groups

    # Sibling-implementation detection: N beads each owning a distinct file in a
    # common role directory (e.g. src/.../sources/*.py). File-level conflict analysis
    # reports these as "safe" because the files differ, but they silently diverge on
    # interface (the acs-weekly-report gather() signature break). Flag them so the
    # orchestrator lands an interface tracer or writes a shared signature first.
    dir_beads: dict[str, set[str]] = {}
    dir_files: dict[str, set[str]] = {}
    for bid, files in bead_files.items():
        for f in files:
            d = os.path.dirname(f) or "."
            dir_beads.setdefault(d, set()).add(bid)
            dir_files.setdefault(d, set()).add(f)
    sibling_roles = []
    for d in sorted(dir_beads):
        bids = dir_beads[d]
        if len(bids) >= 3 and len(dir_files[d]) >= 3 and not bids <= bead_has_sig:
            sibling_roles.append({
                "role_dir": d,
                "beads": sorted(bids),
                "hint": "N implementations of one role — land one as an interface tracer "
                        "first, or write the exact shared signature into worker-context.md "
                        "(and add a `Signature:` line to each bead to silence this).",
            })
    if sibling_roles:
        result["sibling_roles"] = sibling_roles
    _out(result)


def cmd_wave_plan(args: argparse.Namespace) -> None:
    """Compute dispatch waves from ready beads using file conflicts and active workers.

    Groups beads into waves where all beads in a wave can run in parallel.
    Considers file conflicts between beads AND files currently owned by active workers.
    """
    rp = _registry_path()
    bd = _bd(rp)
    reg, _ = _load_registry(rp)
    bead_ids = [b.strip() for b in args.beads.split(",") if b.strip()]

    # Collect files owned by active workers
    active_files: dict[str, str] = {}  # file → worker_name
    for wname, w in reg.get("workers", {}).items():
        if w.get("status") != STATUS_ACTIVE:
            continue
        wbead = w.get("bead", "")
        if not wbead:
            continue
        bead = _fetch_bead(bd, wbead)
        if bead is None:
            continue
        desc = bead.get("description", "")
        for f in _extract_files_from_description(desc) or _infer_files_from_description(desc):
            active_files[f] = wname

    # Fetch file lists for each bead (reuse conflict-check helpers)
    bead_files: dict[str, list[str]] = {}
    bead_sections: dict[str, dict[str, set[str]]] = {}
    for bid in bead_ids:
        bead = _fetch_bead(bd, bid)
        if bead is None:
            continue
        desc = bead.get("description", "")
        files = _extract_files_from_description(desc) or _infer_files_from_description(desc)
        if files:
            bead_files[bid] = files
        file_secs = _extract_files_with_sections(desc)
        sec_map: dict[str, set[str]] = {}
        for path, section in file_secs:
            if section:
                sec_map.setdefault(path, set()).add(section)
        if sec_map:
            bead_sections[bid] = sec_map

    def _has_hard_conflict(bid_a: str, bid_b: str) -> bool:
        """Check if two beads have a hard file conflict (same file, overlapping sections)."""
        files_a = set(bead_files.get(bid_a, []))
        files_b = set(bead_files.get(bid_b, []))
        shared = files_a & files_b
        for f in shared:
            secs_a = bead_sections.get(bid_a, {}).get(f, set())
            secs_b = bead_sections.get(bid_b, {}).get(f, set())
            if not secs_a or not secs_b or secs_a & secs_b:
                return True
        return False

    # In sequential mode, each bead gets its own wave (no parallelism)
    dispatch_mode = reg.get("settings", {}).get("dispatch_mode", "sequential")
    if dispatch_mode == "sequential":
        waves_seq: list[list[str]] = []
        assigned_seq: dict[str, int] = {}
        blocked_seq: list[dict] = []
        for bid in bead_ids:
            if bid not in bead_files and bid in [b for b in bead_ids]:
                pass  # still assign even without file info
            # Check active worker conflicts
            bid_file_set = set(bead_files.get(bid, []))
            active_conflict = None
            for f in bid_file_set:
                if f in active_files:
                    active_conflict = active_files[f]
                    break
            if active_conflict:
                blocked_seq.append({"bead": bid, "blocked_by_worker": active_conflict})
                continue
            waves_seq.append([bid])
            assigned_seq[bid] = len(waves_seq) - 1

        already_dispatched_seq = []
        for bid in bead_ids:
            for wname, w in reg.get("workers", {}).items():
                if w.get("status") == STATUS_ACTIVE and w.get("bead") == bid:
                    already_dispatched_seq.append({"bead": bid, "worker": wname})
                    break

        result_seq: dict = {
            "ok": True,
            "waves": [{"group": i + 1, "beads": w} for i, w in enumerate(waves_seq)],
            "total_waves": len(waves_seq),
            "total_beads": len(assigned_seq),
            "mode": "sequential",
        }
        if already_dispatched_seq:
            result_seq["already_dispatched"] = already_dispatched_seq
        if blocked_seq:
            result_seq["blocked_by_active"] = blocked_seq
        _out(result_seq)
        return

    # Graph coloring: assign each bead to the earliest wave where it has no conflicts
    waves: list[list[str]] = []
    assigned: dict[str, int] = {}  # bid → wave index
    blocked_by_active: list[dict] = []

    for bid in bead_ids:
        if bid not in bead_files:
            continue

        # Check conflict with active workers
        bid_files = set(bead_files[bid])
        active_conflict = None
        for f in bid_files:
            if f in active_files:
                # Check section-level — if both have sections and no overlap, it's safe
                bid_secs = bead_sections.get(bid, {}).get(f, set())
                if not bid_secs:
                    active_conflict = active_files[f]
                    break
        if active_conflict:
            blocked_by_active.append({"bead": bid, "blocked_by_worker": active_conflict})
            continue

        # Find earliest wave with no conflicts
        placed = False
        for wi, wave in enumerate(waves):
            has_conflict = False
            for existing_bid in wave:
                if _has_hard_conflict(bid, existing_bid):
                    has_conflict = True
                    break
            if not has_conflict:
                wave.append(bid)
                assigned[bid] = wi
                placed = True
                break
        if not placed:
            waves.append([bid])
            assigned[bid] = len(waves) - 1

    # Identify beads already dispatched to active workers
    already_dispatched = []
    for bid in bead_ids:
        for wname, w in reg.get("workers", {}).items():
            if w.get("status") == STATUS_ACTIVE and w.get("bead") == bid:
                already_dispatched.append({"bead": bid, "worker": wname})
                break

    result: dict = {
        "ok": True,
        "waves": [{"group": i + 1, "beads": w} for i, w in enumerate(waves)],
        "total_waves": len(waves),
        "total_beads": len(assigned),
    }
    if already_dispatched:
        result["already_dispatched"] = already_dispatched
    if blocked_by_active:
        result["blocked_by_active"] = blocked_by_active
    unplanned = [bid for bid in bead_ids if bid not in assigned and bid not in [b["bead"] for b in blocked_by_active]]
    if unplanned:
        result["unparseable"] = unplanned
    _out(result)


def cmd_dep(args: argparse.Namespace) -> None:
    """Add (or with --remove, delete) a dependency, always emitting JSON.

    ``bd dep remove`` prints no JSON, which breaks ``jq`` in orchestrator pipelines
    (FEEDBACK-2026-09-02 Issue 2); this wrapper normalizes both directions."""
    rp = _registry_path()
    bd = _bd(rp)
    if getattr(args, "remove", False):
        r = _run(f"{bd} dep remove {args.blocker} --blocks {args.blocked}")
        if r.returncode == 0:
            _out({"ok": True, "blocker": args.blocker, "blocked": args.blocked, "removed": True})
            return
        combined = (r.stderr + r.stdout).lower()
        if "not found" in combined or "no such" in combined or "does not exist" in combined:
            # Idempotent: removing an edge that isn't there is success.
            _out({"ok": True, "blocker": args.blocker, "blocked": args.blocked, "removed": False})
            return
        _out({"ok": False, "error": f"bd dep remove failed: {r.stderr.strip()[:200]}"})
        return
    r = _run(f"{bd} dep {args.blocker} --blocks {args.blocked}")
    if r.returncode == 0:
        _out({"ok": True, "blocker": args.blocker, "blocked": args.blocked, "already_existed": False})
        return
    combined = (r.stderr + r.stdout).lower()
    if "unique" in combined or "duplicate" in combined or "already exists" in combined:
        _out({"ok": True, "blocker": args.blocker, "blocked": args.blocked, "already_existed": True})
        return
    _out({"ok": False, "error": f"bd dep failed: {r.stderr.strip()[:200]}"})


def cmd_validate_graph(args: argparse.Namespace) -> None:
    """Detect suspected sculptor over-linearization: long serial chains in the bead
    graph that likely should run in parallel (FEEDBACK-2026-09-02 Issue 2, recurring).

    Heuristic and read-only — it flags chains of >=3 beads where each link has exactly
    one blocker and one dependent (the linearization signature) for the orchestrator to
    review. With --plan, cross-checks whether the plan declares [parallel] the graph
    doesn't reflect."""
    reg, rp = _load_registry()
    bd = _bd(rp)
    r = _run(f"{bd} list --limit {BD_LIST_LIMIT} --json 2>/dev/null")
    try:
        beads = json.loads(r.stdout)
        if isinstance(beads, dict):
            beads = beads.get("issues", [])
    except (json.JSONDecodeError, TypeError) as e:
        _out({"ok": False, "error": f"could not parse bd list JSON: {e}"})
        return

    by_id = {b.get("id"): b for b in beads if b.get("id")}
    blockers: dict = {}    # bead -> set of beads it depends on
    dependents: dict = {}  # bead -> set of beads that depend on it
    for b in beads:
        bid = b.get("id")
        for dep in b.get("dependencies", []) or []:
            if isinstance(dep, dict) and dep.get("dependency_type") == "blocks":
                dep_on = dep.get("depends_on")
                if dep_on:
                    blockers.setdefault(bid, set()).add(dep_on)
                    dependents.setdefault(dep_on, set()).add(bid)

    # Walk maximal serial chains starting at each chain head.
    chains: list = []
    visited: set = set()
    for b in beads:
        bid = b.get("id")
        if bid in visited:
            continue
        blk = blockers.get(bid, set())
        is_head = len(blk) != 1 or any(len(dependents.get(x, set())) > 1 for x in blk)
        if not is_head:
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

    # Under-linked test/integration beads (inverse of the over-linearization check):
    # a test/integration bead whose declared blockers omit producer beads for the
    # modules it names in its own description. Such a bead is "ready" per the graph but
    # would run against absent code (FEEDBACK-2026-10-02 #4).
    TEST_SIG = re.compile(r"\b(tests?|integration|e2e|end-to-end|composes?|verif\w*|wires?)\b", re.I)
    bead_stems: dict = {}   # producer bead -> {basename stems it owns}
    for b in beads:
        bid = b.get("id")
        if (b.get("type") or b.get("issue_type") or "").lower() == "epic":
            continue
        desc = b.get("description", "") or ""
        title = b.get("title", "") or ""
        files = _extract_files_from_description(desc) or _infer_files_from_description(f"{title}\n{desc}")
        stems = {Path(f).stem for f in files if len(Path(f).stem) >= 3}
        if stems:
            bead_stems[bid] = stems
    under_linked = []
    for b in beads:
        bid = b.get("id")
        title = b.get("title", "") or ""
        desc = b.get("description", "") or ""
        if (b.get("type") or b.get("issue_type") or "").lower() == "epic":
            continue
        if not TEST_SIG.search(title):
            continue
        text = f"{title}\n{desc}"
        referenced = set()
        for producer, stems in bead_stems.items():
            if producer == bid:
                continue
            if any(re.search(rf"\b{re.escape(s)}\b", text) for s in stems):
                referenced.add(producer)
        declared = blockers.get(bid, set())
        missing = sorted(referenced - declared)
        if missing:
            under_linked.append({
                "bead": bid,
                "title": title,
                "declared_blockers": sorted(declared),
                "suggested_blockers": missing,
                "hint": "test/integration bead may run before the modules it exercises — "
                        "add blocking edges with `tf.py dep <producer> " + bid + "`",
            })
    if under_linked:
        result["under_linked"] = under_linked

    plan_path = getattr(args, "plan", "") or ""
    if plan_path:
        p = Path(plan_path)
        if p.exists():
            plan_text = p.read_text()
            parallel_markers = plan_text.lower().count("[parallel]")
            result["plan_parallel_markers"] = parallel_markers
            if parallel_markers and suspects:
                result["mismatch"] = (
                    f"plan declares {parallel_markers} [parallel] marker(s) but the graph has "
                    f"{len(suspects)} serial chain(s) — the import likely linearized parallel work"
                )
        else:
            result["plan_warning"] = f"plan file not found: {plan_path}"

    # Warn if any phase (or flat bead set) declares more than max_files distinct source files
    max_files = getattr(args, "max_files", 15) or 15
    phase_files: dict[str, set[str]] = {}
    for b in beads:
        if (b.get("type") or b.get("issue_type") or "").lower() == "epic":
            continue
        bid = b.get("id", "")
        desc = b.get("description", "") or ""
        title = b.get("title", "") or ""
        bfiles = _extract_files_from_description(desc)
        if not bfiles:
            continue
        # Group by parent epic or phase prefix in title/key (e.g. "1.1" -> "phase-1")
        m_phase = re.match(r"^(?:Task\s+)?(\d+)\.", title)
        group_key = f"phase-{m_phase.group(1)}" if m_phase else (b.get("parent") or "all")
        phase_files.setdefault(group_key, set()).update(bfiles)
    oversized = [
        {"phase": ph, "file_count": len(flist), "max_files": max_files}
        for ph, flist in sorted(phase_files.items())
        if len(flist) > max_files
    ]
    if oversized:
        result["oversized_phases"] = oversized
    if suspects:
        result["hint"] = "review each chain; break false edges with `tf.py dep <blocker> <blocked> --remove`"
    _out(result)


def cmd_close(args: argparse.Namespace) -> None:
    """Close a bead via bd close, normalizing output to a simple JSON object."""
    rp = _registry_path()
    bd = _bd(rp)
    reason = args.reason or "completed"
    r = _run(f'{bd} close {args.bead_id} --reason {shlex.quote(reason)} --json')
    if r.returncode != 0:
        _out({"ok": False, "error": f"bd close failed: {r.stderr.strip()[:200]}"})
        return
    # Verify via bd show
    bead = _fetch_bead(bd, args.bead_id)
    status = bead.get("status", "unknown") if bead else "unknown"
    _out({"ok": True, "id": args.bead_id, "status": status})


def cmd_import_graph(args: argparse.Namespace) -> None:
    """Import a beads-graph.jsonl file via bd create --graph."""
    graph_path = Path(args.file)
    if not graph_path.exists():
        _out({"ok": False, "error": f"file not found: {args.file}"})
        return
    if graph_path.suffix == '.md':
        _out({"ok": False, "error": "Markdown plans must be converted first. Run: /sculptor export-beads <idea-dir>"})
        return

    rp = _registry_path()
    bd = _bd(rp)
    r = _run(f"{bd} create --graph {shlex.quote(str(graph_path))} --json")
    if r.returncode != 0:
        _out({"ok": False, "error": f"bd create --graph failed: {r.stderr.strip()[:300]}"})
        return

    stdout = r.stdout.strip()
    json_start = next((i for i, ch in enumerate(stdout) if ch in ("{", "[")), -1)
    if json_start < 0:
        _out({"ok": False, "error": "no JSON in bd create --graph output"})
        return
    try:
        result = json.loads(stdout[json_start:])
    except json.JSONDecodeError as e:
        _out({"ok": False, "error": f"JSON parse error: {e}"})
        return

    ids = result.get("ids", {})
    epic_id = ids.get("epic", "")

    try:
        ctx = _context_dir()
        created_path = ctx / "created.json"
        created = [{"id": v, "title": k} for k, v in ids.items()]
        created_path.write_text(json.dumps(created, indent=2))
    except (OSError, KeyError):
        pass

    _out({"ok": True, "epic_id": epic_id, "created": len(ids), "ids": ids})


def _parse_bd_json(stdout: str) -> list:
    """Parse JSON from bd output, skipping any non-JSON prefix."""
    stdout = stdout.strip()
    json_start = next((i for i, ch in enumerate(stdout) if ch in ("[", "{")), -1)
    if json_start < 0:
        return []
    try:
        data = json.loads(stdout[json_start:])
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        return data.get("issues", [])
    return data if isinstance(data, list) else []


def cmd_ready(args: argparse.Namespace) -> None:
    """Return dispatchable tasks: bd ready filtered (no epics) + supplemented from bd list."""
    rp = _registry_path()
    bd = _bd(rp)

    # Primary: bd ready
    r = _run(f"{bd} ready --json")
    ready_beads = _parse_bd_json(r.stdout)

    # Filter out epics
    ready_beads = [b for b in ready_beads if b.get("type", "").lower() != "epic"]
    ready_ids = {b.get("id", "") for b in ready_beads}

    # --fast: trust `bd ready` alone — skip the per-open-bead `bd show` supplement
    # scan (one subprocess per open bead, the source of the ~15s latency in a tight
    # dispatch loop). Faster but may miss beads `bd ready` silently caps
    # (FEEDBACK-2026-10-02 #9).
    fast = getattr(args, "fast", False)
    supplemented = 0
    if not fast:
        # Supplement: open beads with no blockers that bd ready missed.
        # bd list may not populate blocked_by reliably, so we fetch full
        # details via bd show and check actual dependencies for open blockers.
        r2 = _run(f"{bd} list --status=open --limit {BD_LIST_LIMIT} --json")
        all_open = _parse_bd_json(r2.stdout)
        for b in all_open:
            bid = b.get("id", "")
            if bid in ready_ids:
                continue
            if b.get("type", "").lower() == "epic":
                continue
            blocked_by = b.get("blocked_by") or b.get("blockedBy") or []
            if blocked_by:
                continue
            full = _fetch_bead(bd, bid)
            if full:
                deps = full.get("dependencies") or []
                has_open_blocker = any(
                    d.get("dependency_type") == "blocks" and d.get("status") != "closed"
                    for d in deps if isinstance(d, dict)
                )
                if has_open_blocker:
                    continue
            ready_beads.append(b)
            ready_ids.add(bid)
            supplemented += 1

    # Trim each bead to essential fields only (token efficiency)
    _READY_KEYS = ("id", "title", "type", "priority", "parent", "status")
    trimmed: list[dict] = []
    verbose = getattr(args, "verbose", False)

    # Pre-compute will_unblock map if verbose
    will_unblock_map: dict = {}
    if verbose:
        r_all = _run(f"{bd} list --status=open --limit {BD_LIST_LIMIT} --json")
        all_beads = _parse_bd_json(r_all.stdout)
        for ob in all_beads:
            ob_id = ob.get("id", "")
            if ob_id in ready_ids:
                continue
            full_ob = _fetch_bead(bd, ob_id)
            if not full_ob:
                continue
            for dep in full_ob.get("dependencies", []):
                if isinstance(dep, dict) and dep.get("dependency_type") == "blocks" and dep.get("status") != "closed":
                    blocker_id = dep.get("depends_on", "")
                    if blocker_id in ready_ids:
                        will_unblock_map.setdefault(blocker_id, []).append(ob_id)

    for b in ready_beads:
        t: dict = {}
        for k in _READY_KEYS:
            if k == "type":
                t[k] = b.get("type") or b.get("issue_type", "")
            elif k in b:
                t[k] = b[k]
        if verbose:
            bid = t.get("id", "")
            t["will_unblock"] = will_unblock_map.get(bid, [])
        trimmed.append(t)

    # --newly-ready: filter to beads not in the last known ready set
    newly_ready_flag = getattr(args, "newly_ready", False)
    reg, reg_path = _load_registry(rp)
    prev_ready = set(reg.get("last_ready_ids", []))
    current_ids = [t["id"] for t in trimmed if "id" in t]

    if newly_ready_flag and prev_ready:
        newly = [t for t in trimmed if t.get("id") not in prev_ready]
        reg["last_ready_ids"] = current_ids
        _save_registry(reg, reg_path)
        _out({"ok": True, "ready": newly, "newly_ready": len(newly), "total_ready": len(trimmed), "supplemented": supplemented})
    else:
        reg["last_ready_ids"] = current_ids
        _save_registry(reg, reg_path)
        _out({"ok": True, "ready": trimmed, "supplemented": supplemented})


def cmd_recover(args: argparse.Namespace) -> None:
    """Scan for orphaned beads (in_progress but no active worker) after context compaction."""
    reg, rp = _load_registry()
    bd = _bd(rp)

    # Get all in-progress beads
    r = _run(f"{bd} list --status=in_progress --limit {BD_LIST_LIMIT} --json")
    in_progress = _parse_bd_json(r.stdout)

    # Build worker bead mapping
    active_beads: set[str] = set()
    worker_history: dict[str, str] = {}  # bead_id -> last worker name
    for wname, w in reg.get("workers", {}).items():
        bead = w.get("bead", "")
        if w.get("status") == STATUS_ACTIVE:
            active_beads.add(bead)
        if bead:
            worker_history[bead] = wname

    orphaned = []
    for b in in_progress:
        bid = b.get("id", "")
        if bid not in active_beads:
            entry: dict = {"id": bid, "title": b.get("title", b.get("name", ""))}
            if bid in worker_history:
                entry["last_worker"] = worker_history[bid]
            orphaned.append(entry)

    _out({"ok": True, "orphaned": orphaned})


def cmd_dedup(args: argparse.Namespace) -> None:
    """Detect and optionally close duplicate bead titles."""
    rp = _registry_path()
    bd = _bd(rp)

    r = _run(f"{bd} list --limit {BD_LIST_LIMIT} --json")
    all_beads = _parse_bd_json(r.stdout)

    groups: dict[str, list[dict]] = {}
    for b in all_beads:
        title = b.get("title", b.get("name", ""))
        key = _norm(title)
        if key:
            groups.setdefault(key, []).append(b)

    duplicates = []
    closed = 0
    keep = getattr(args, "keep", "newest")
    apply_mode = getattr(args, "apply", False)

    for key, beads in groups.items():
        if len(beads) < 2:
            continue
        beads.sort(key=lambda b: b.get("id", ""))
        if keep == "oldest":
            keep_bead = beads[0]
            close_beads = beads[1:]
        else:
            keep_bead = beads[-1]
            close_beads = beads[:-1]

        entry: dict = {
            "title": beads[0].get("title", beads[0].get("name", "")),
            "count": len(beads),
            "keep": keep_bead.get("id", ""),
            "close": [b.get("id", "") for b in close_beads],
        }

        if apply_mode:
            for b in close_beads:
                bid = b.get("id", "")
                cr = _run(f"{bd} close {bid} --reason duplicate")
                if cr.returncode == 0:
                    closed += 1
                else:
                    entry.setdefault("errors", []).append(f"{bid}: {cr.stderr.strip()[:100]}")

        duplicates.append(entry)

    result: dict = {"ok": True, "duplicates": duplicates, "dry_run": not apply_mode}
    if apply_mode:
        result["closed"] = closed
    _out(result)


def cmd_ad_hoc(args: argparse.Namespace) -> None:
    """Register an informal task in the registry for stall detection without a bead."""
    reg, rp = _load_registry()
    now = _now()
    worker = args.worker
    reg["workers"][worker] = {
        "status": STATUS_ACTIVE,
        "skill": args.skill or "general",
        "context_pct": 0,
        "bead": f"ad-hoc:{args.name}",
        "notification": NOTIF_PENDING,
        "dispatched_at": now,
        "last_heartbeat": now,
        "last_heartbeat_note": f"ad-hoc task: {args.name}",
    }
    _save_registry(reg, rp)
    _out({"ok": True, "worker": worker, "bead": f"ad-hoc:{args.name}"})


def _norm(t: str) -> str:
    return re.sub(r'\s+', ' ', t.strip().lower())


def _slugify(text: str) -> str:
    """Convert text to a slug for filenames."""
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:50]


def _context_dir() -> Path:
    """Return the active context directory."""
    bd = _beads_dir()
    active_plan_file = bd / "active-plan"
    if active_plan_file.exists():
        plan_name = active_plan_file.read_text().strip()
        if plan_name:
            return bd / f"context-{plan_name}"
    return bd


def _append_to_section(filepath: Path, section_heading: str, content: str) -> None:
    """Append content under a markdown section heading, creating it if absent."""
    if filepath.exists():
        text = filepath.read_text()
    else:
        text = ""
    if section_heading in text:
        idx = text.index(section_heading) + len(section_heading)
        end_of_line = text.find("\n", idx)
        if end_of_line == -1:
            end_of_line = len(text)
        text = text[:end_of_line] + "\n\n" + content + text[end_of_line:]
    else:
        text = text.rstrip() + f"\n\n{section_heading}\n\n{content}\n"
    filepath.write_text(text)


# ── Context sizing (FEEDBACK-2026-09-02 Issue 1) ──────────────
# Context files accumulate one summary/gotcha block per completion and are
# read wholesale into later worker prompts. Left unbounded they balloon (byte
# size, not line count), so every late worker ingests the entire run history.
# These helpers cap what a prompt ingests and let the orchestrator archive.

CONTEXT_ARCHIVE_BYTES = 48000  # archive-context trigger; matches SKILL.md guidance
EPIC_CONTEXT_MAX_BYTES = 12000  # cap on epic history inlined into a worker prompt
GOTCHA_SECTION_MAX = 30  # max bullets kept in worker-context.md "## Known Gotchas"


def _truncate_epic_context(text: str, max_bytes: int = EPIC_CONTEXT_MAX_BYTES, max_blocks: int = 8) -> str:
    """Keep the epic preamble + the most-recent completed-task blocks so late workers
    don't ingest the entire accumulated epic history. Blocks are appended newest-first
    (see ``_append_to_section``), so the first N blocks are the most recent."""
    if len(text) <= max_bytes:
        return text
    marker = "## Completed Tasks"
    if marker in text:
        head, _, rest = text.partition(marker)
        blocks = rest.split("\n### ")
        preamble = blocks[0]
        entries = ["### " + b for b in blocks[1:]]
        kept = entries[:max_blocks]
        elided = len(entries) - len(kept)
        body = head + marker + preamble + "\n".join(kept)
        if elided > 0:
            body += f"\n\n_({elided} earlier task summaries elided — run `tf.py archive-context` to condense)_\n"
        if len(body) > max_bytes:
            body = body[:max_bytes] + "\n\n_(truncated)_\n"
        return body
    return text[:max_bytes] + "\n\n_(truncated)_\n"


def _condense_context(text: str, name: str, version: int,
                      max_lines: int = 70, max_bytes: int = EPIC_CONTEXT_MAX_BYTES) -> str:
    """Deterministic digest: keep the most-recent content (newest is prepended) up to both a
    line and a byte budget, plus a pointer to the archived full copy. The byte cap matters
    for files that are few-but-huge lines — the exact shape that balloons context."""
    lines = text.split("\n")
    truncated = len(lines) > max_lines
    kept = "\n".join(lines[:max_lines]) if truncated else text
    kept = kept.rstrip()
    if len(kept) > max_bytes:
        kept = kept[:max_bytes].rstrip()
        truncated = True
    if not truncated:
        return text
    return f"{kept}\n\n_(condensed: older content archived to archive/{Path(name).stem}-v{version}.md)_\n"


def _cap_section(filepath: Path, section_heading: str, max_bullets: int = GOTCHA_SECTION_MAX) -> None:
    """Trim a bulleted markdown section to its most-recent ``max_bullets`` entries
    (newest are prepended). Keeps ``worker-context.md`` gotchas from growing unbounded."""
    if not filepath.exists():
        return
    text = filepath.read_text()
    if section_heading not in text:
        return
    start = text.index(section_heading)
    after = text.find("\n## ", start + len(section_heading))
    end = after if after != -1 else len(text)
    section = text[start:end]
    seclines = section.split("\n")
    heading_line = seclines[0]
    bullets = [ln for ln in seclines[1:] if ln.strip().startswith("- ")]
    if len(bullets) <= max_bullets:
        return
    dropped = len(bullets) - max_bullets
    new_section = heading_line + "\n\n" + "\n".join(bullets[:max_bullets]) + f"\n\n_({dropped} older entries trimmed)_\n"
    filepath.write_text(text[:start] + new_section + text[end:])


def cmd_archive_context(args: argparse.Namespace) -> None:
    """Archive oversized context files (by BYTE size) and replace them with a digest.

    Triggers on byte size, not line count — completion summaries and gotchas are few
    but very long, so a line-count trigger never fires (FEEDBACK-2026-09-02 Issue 1)."""
    ctx = _context_dir()
    threshold = getattr(args, "max_bytes", 0) or CONTEXT_ARCHIVE_BYTES
    force = getattr(args, "force", False)
    single = getattr(args, "file", "") or ""
    if single:
        candidates = [ctx / single]
    else:
        candidates = sorted(ctx.glob("epic-*.md")) + [ctx / "task-summaries.md", ctx / "worker-context.md"]
    archive_dir = ctx / "archive"
    archived = []
    for f in candidates:
        if not f.exists():
            continue
        size = f.stat().st_size
        if size <= threshold and not force:
            continue
        text = f.read_text()
        archive_dir.mkdir(exist_ok=True)
        n = 1
        while (archive_dir / f"{f.stem}-v{n}.md").exists():
            n += 1
        (archive_dir / f"{f.stem}-v{n}.md").write_text(text)
        digest = _condense_context(text, f.name, n)
        f.write_text(digest)
        archived.append({
            "file": f.name,
            "was_bytes": size,
            "now_bytes": len(digest),
            "archive": f"archive/{f.stem}-v{n}.md",
        })
    _out({"ok": True, "threshold_bytes": threshold, "archived": archived})


def cmd_update_context(args: argparse.Namespace) -> None:
    """Append completion summary to epic context files and optional gotcha to worker-context."""
    rp = _registry_path()
    bd_bin = _bd(rp)
    ctx = _context_dir()
    updated = []

    # Get bead info for title and parent
    title = args.bead_id
    epic_slug = ""
    bead = _fetch_bead(bd_bin, args.bead_id)
    if bead:
        title = bead.get("title", bead.get("name", args.bead_id))
        parent_id = bead.get("parent", "")
        if parent_id:
            parent = _fetch_bead(bd_bin, parent_id)
            if parent:
                epic_slug = _slugify(parent.get("title", parent.get("name", parent_id)))
            else:
                epic_slug = _slugify(parent_id)

    # Format summary block
    files_str = args.files or ""
    summary_block = f"### BD-{args.bead_id}: {title}\n**Worker**: {args.worker} | **Files**: {files_str}\n{args.summary}"

    # Append to epic context file
    if epic_slug:
        epic_file = ctx / f"epic-{epic_slug}.md"
        _append_to_section(epic_file, "## Completed Tasks", summary_block)
        updated.append(f"epic-{epic_slug}.md")

    # Always write to task-summaries.md as a catch-all
    summaries_file = ctx / "task-summaries.md"
    _append_to_section(summaries_file, "## Completed Tasks", summary_block)
    updated.append("task-summaries.md")

    # Append gotcha if provided
    gotcha_added = False
    if args.gotcha:
        wc = ctx / "worker-context.md"
        _append_to_section(wc, "## Known Gotchas", f"- {args.gotcha}")
        _cap_section(wc, "## Known Gotchas")
        gotcha_added = True
        updated.append("worker-context.md")

    _out({"ok": True, "updated": updated, "gotcha_added": gotcha_added})


def cmd_phase_summary(args: argparse.Namespace) -> None:
    """Show bead status per epic/phase — lighter than phase-complete, no gate logic."""
    rp = _registry_path()
    bd = _bd(rp)
    epic_ids = [e.strip() for e in args.epics.split(",") if e.strip()]

    phases: list[dict] = []
    for epic_id in epic_ids:
        epic_title = epic_id
        epic = _fetch_bead(bd, epic_id)
        if epic:
            epic_title = epic.get("title", epic.get("name", epic_id))

        r = _run(f"{bd} list --parent {epic_id} --limit {BD_LIST_LIMIT} --json")
        children = []
        if r.returncode == 0 and r.stdout.strip():
            json_start = next((i for i, ch in enumerate(r.stdout.strip()) if ch in ("[", "{")), -1)
            if json_start >= 0:
                try:
                    children = json.loads(r.stdout.strip()[json_start:])
                    if isinstance(children, dict):
                        children = children.get("issues", [])
                except json.JSONDecodeError as e:
                    sys.stderr.write(f"tf.py warning: parsing bd list children in phase-summary: {e}\n")

        closed = sum(1 for c in children if c.get("status") == "closed")
        total = len(children)
        status = "done" if total > 0 and closed == total else "in_progress" if closed > 0 else "pending"

        phases.append({
            "epic": epic_id,
            "title": epic_title,
            "closed": closed,
            "total": total,
            "status": status,
        })

    _out({"ok": True, "phases": phases})


def _evaluate_contracts(contracts_path: Path, phase_num: str = "", extra_test_globs: Optional[list[str]] = None) -> dict:
    """Evaluate .beads/contracts.json against the working tree."""
    if not contracts_path.exists():
        return {"ok": True, "skipped": True, "reason": f"no contracts manifest at {contracts_path}"}
    try:
        manifest = json.loads(contracts_path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "checked": 0, "failures": [{"error": f"invalid contracts.json: {e}"}]}

    phases = manifest.get("phases", [])
    if not isinstance(phases, list):
        return {"ok": False, "checked": 0, "failures": [{"error": "contracts.json 'phases' must be a list"}]}

    target_phases = []
    if phase_num:
        want = {str(phase_num).lower(), f"phase-{str(phase_num).lower()}", f"phase {str(phase_num).lower()}", "all"}
        for ph in phases:
            pid = str(ph.get("id", "")).lower()
            if pid in want:
                target_phases.append(ph)
    else:
        target_phases = phases

    project_root = _beads_dir().parent
    all_files = _iter_project_files(project_root, extensions=_CODE_EXTENSIONS)
    file_cache: dict[str, str] = {}

    def _read_cached(fpath: Path, rel: str) -> str:
        if rel not in file_cache:
            try:
                file_cache[rel] = fpath.read_text(errors="replace")
            except OSError:
                file_cache[rel] = ""
        return file_cache[rel]

    def _matching_files(symbol: str, paths: Optional[list[str]] = None, non_test_only: bool = True, is_regex: bool = False) -> list[str]:
        scoped = _iter_project_files(project_root, scope_paths=paths, extensions=_CODE_EXTENSIONS) if paths else all_files
        pat = re.compile(symbol) if is_regex else None
        hits: list[str] = []
        for fpath, rel in scoped:
            if non_test_only and _is_test_file(rel, extra_test_globs):
                continue
            text = _read_cached(fpath, rel)
            if (pat.search(text) if pat else (symbol in text)):
                hits.append(rel)
        return hits

    checked = 0
    failures: list[dict] = []
    for ph in target_phases:
        pid = ph.get("id", "?")
        for req in ph.get("requirements", []):
            rid = req.get("id", "?")
            # must_define
            for sym in req.get("must_define", []):
                checked += 1
                hits = _matching_files(sym, non_test_only=True)
                if not hits:
                    failures.append({"phase": pid, "req": rid, "check": "must_define", "symbol": sym, "found_files": 0})
            # must_consume / must_consume_in_non_test
            consume_items = list(req.get("must_consume", [])) + list(req.get("must_consume_in_non_test", []))
            for item in consume_items:
                checked += 1
                if isinstance(item, str):
                    sym, min_f, paths = item, 2, None
                else:
                    sym = item.get("symbol", "")
                    min_f = int(item.get("min_prod_files", item.get("min_files", 2)))
                    paths = item.get("paths") or None
                if not sym:
                    continue
                hits = _matching_files(sym, paths=paths, non_test_only=True)
                if len(hits) < min_f:
                    failures.append({
                        "phase": pid, "req": rid, "check": "must_consume",
                        "symbol": sym, "required_prod_files": min_f, "found_prod_files": len(hits),
                        "files": hits[:5],
                    })
            # must_not_exist
            for item in req.get("must_not_exist", []):
                checked += 1
                if isinstance(item, str):
                    pattern, paths = item, None
                else:
                    pattern = item.get("pattern", "")
                    paths = item.get("paths") or None
                if not pattern:
                    continue
                try:
                    hits = _matching_files(pattern, paths=paths, non_test_only=True, is_regex=True)
                except re.error as e:
                    failures.append({"phase": pid, "req": rid, "check": "must_not_exist", "pattern": pattern, "error": str(e)})
                    continue
                if hits:
                    failures.append({
                        "phase": pid, "req": rid, "check": "must_not_exist",
                        "pattern": pattern, "files": hits[:5],
                    })

    return {"ok": len(failures) == 0, "checked": checked, "failures": failures}


def cmd_contract_check(args: argparse.Namespace) -> None:
    """Verify declarative code contracts in .beads/contracts.json."""
    contracts_arg = getattr(args, "contracts", "") or ""
    contracts_path = Path(contracts_arg) if contracts_arg else (_beads_dir() / "contracts.json")
    extra_globs = [g.strip() for g in (getattr(args, "test_glob", "") or "").split(",") if g.strip()]
    res = _evaluate_contracts(contracts_path, getattr(args, "phase_num", "") or "", extra_globs or None)
    _out(res)
    if not res.get("ok", False):
        sys.exit(1)


def cmd_review_gate(args: argparse.Namespace) -> None:
    """Validate structured JSON report from a fresh-context phase reviewer."""
    rp = _registry_path()
    reg, reg_path = _load_registry(rp)
    review_path = Path(args.review_json)
    if not review_path.exists():
        _out({"ok": False, "failures": [f"review JSON not found: {review_path}"]})
        sys.exit(1)
    try:
        report = json.loads(review_path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        _out({"ok": False, "failures": [f"invalid review JSON: {e}"]})
        sys.exit(1)

    if not isinstance(report, dict):
        _out({"ok": False, "failures": ["review JSON root must be an object"]})
        sys.exit(1)

    head_sha = _git_head_sha()
    reviewed_sha = str(report.get("reviewed_sha", "")).strip()
    failures: list[str] = []

    if head_sha:
        sha_matches = bool(reviewed_sha) and (
            reviewed_sha == head_sha
            or (len(reviewed_sha) >= 7 and head_sha.startswith(reviewed_sha))
        )
        if not sha_matches:
            failures.append(f"reviewed_sha ({reviewed_sha or 'missing'}) does not match HEAD ({head_sha[:12]})")

    traceability = report.get("traceability", [])
    if not isinstance(traceability, list):
        failures.append("'traceability' must be a list")
        traceability = []
    missing_reqs = []
    partial_reqs = []
    for t in traceability:
        if not isinstance(t, dict):
            continue
        st = str(t.get("status", "")).upper()
        rid = t.get("req_id", t.get("id", "?"))
        if st == "MISSING":
            missing_reqs.append(rid)
        elif st == "PARTIAL":
            partial_reqs.append(rid)
    if missing_reqs:
        failures.append(f"missing requirements: {', '.join(str(x) for x in missing_reqs)}")
    if partial_reqs:
        failures.append(f"partial requirements: {', '.join(str(x) for x in partial_reqs)}")

    findings = report.get("findings", [])
    if not isinstance(findings, list):
        failures.append("'findings' must be a list")
        findings = []
    sev_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for f in findings:
        if not isinstance(f, dict):
            continue
        sev = str(f.get("severity", "low")).lower()
        if sev in sev_counts:
            sev_counts[sev] += 1
        else:
            sev_counts["low"] += 1

    max_medium = getattr(args, "max_medium", 2)
    if sev_counts["critical"] > 0:
        failures.append(f"{sev_counts['critical']} critical finding(s)")
    if sev_counts["high"] > 0:
        failures.append(f"{sev_counts['high']} high finding(s)")
    if sev_counts["medium"] > max_medium:
        failures.append(f"{sev_counts['medium']} medium finding(s) exceeds max {max_medium}")

    passed = len(failures) == 0
    phase_key = str(args.phase_num)
    if passed:
        phases_map = reg.setdefault("phases", {})
        entry = phases_map.setdefault(phase_key, {})
        entry["review_passed_sha"] = head_sha or "__no_commits__"
        entry["review_json"] = str(review_path)
        entry["reviewed_at"] = _now()
        _save_registry(reg, reg_path)

    _out({
        "ok": passed,
        "phase": phase_key,
        "reviewed_sha": reviewed_sha,
        "head_sha": head_sha,
        "counts": {
            **sev_counts,
            "missing_reqs": len(missing_reqs),
            "partial_reqs": len(partial_reqs),
        },
        "failures": failures,
    })
    if not passed:
        sys.exit(1)


def cmd_sibling_sweep(args: argparse.Namespace) -> None:
    """Expand reviewer finding sibling_patterns across scope_paths into a fix checklist."""
    review_path = Path(args.review_json)
    if not review_path.exists():
        _out({"ok": False, "error": f"review JSON not found: {review_path}"})
        sys.exit(1)
    try:
        report = json.loads(review_path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        _out({"ok": False, "error": f"invalid review JSON: {e}"})
        sys.exit(1)

    findings = report.get("findings", []) if isinstance(report, dict) else []
    project_root = _beads_dir().parent
    max_per = getattr(args, "max_per_pattern", 50) or 50
    sweeps: list[dict] = []
    errors: list[str] = []
    total_matches = 0

    for idx, f in enumerate(findings):
        if not isinstance(f, dict):
            continue
        pat_str = f.get("sibling_pattern")
        if not pat_str or not isinstance(pat_str, str):
            continue
        try:
            pat = re.compile(pat_str)
        except re.error as e:
            errors.append(f"finding[{idx}] invalid sibling_pattern '{pat_str}': {e}")
            continue
        scope_paths = f.get("scope_paths") or []
        if isinstance(scope_paths, str):
            scope_paths = [scope_paths]
        files = _iter_project_files(project_root, scope_paths=scope_paths or None, extensions=_CODE_EXTENSIONS)
        matches: list[dict] = []
        truncated = False
        for fpath, rel in files:
            try:
                lines = fpath.read_text(errors="replace").splitlines()
            except OSError:
                continue
            for lno, line in enumerate(lines, 1):
                if pat.search(line):
                    matches.append({"file": rel, "line": lno, "text": line.strip()[:160]})
                    if len(matches) >= max_per:
                        truncated = True
                        break
            if truncated:
                break
        total_matches += len(matches)
        sweeps.append({
            "finding_index": idx,
            "severity": f.get("severity", ""),
            "issue": f.get("issue", ""),
            "pattern": pat_str,
            "scope_paths": scope_paths,
            "matches": matches,
            "truncated": truncated,
        })

    result: dict = {
        "ok": len(errors) == 0,
        "sweeps": sweeps,
        "total_matches": total_matches,
    }
    if errors:
        result["errors"] = errors

    if getattr(args, "write_file", False):
        ctx = _context_dir()
        md_lines = ["# Sibling Sweep Checklist", ""]
        for sw in sweeps:
            md_lines.append(f"## [{sw['severity']}] {sw['issue']}")
            md_lines.append(f"Pattern: `{sw['pattern']}` | Scope: {', '.join(sw['scope_paths']) or '(project root)'}")
            md_lines.append("")
            if sw["matches"]:
                for m in sw["matches"]:
                    md_lines.append(f"- [ ] `{m['file']}:{m['line']}` — `{m['text']}`")
            else:
                md_lines.append("- (no matches)")
            if sw["truncated"]:
                md_lines.append(f"- *(truncated at {max_per} matches)*")
            md_lines.append("")
        checklist_path = ctx / f"sibling-sweep-{review_path.stem}.md"
        checklist_path.write_text("\n".join(md_lines))
        result["checklist_file"] = str(checklist_path)

    _out(result)


def _earliest_phase_sha(phase_workers: list[dict]) -> str:
    """Pick dispatch_sha of the chronologically earliest worker (by dispatched_at)."""
    best_sha = ""
    best_ts: Optional[datetime] = None
    for pw in phase_workers:
        sha = pw.get("dispatch_sha", "")
        if not sha:
            continue
        ts_str = pw.get("dispatched_at", "")
        if ts_str:
            try:
                ts = _parse_ts(ts_str)
                if best_ts is None or ts < best_ts:
                    best_ts = ts
                    best_sha = sha
                continue
            except (ValueError, TypeError):
                pass
        if not best_sha:
            best_sha = sha
    return best_sha


def _write_phase_review_prompt(
    ctx: Path,
    phase_num: str,
    all_files: list[str],
    earliest_sha: str,
    head_sha: str,
    beads: list[dict],
) -> Path:
    """Write a fresh-context review prompt referencing reviewer/SKILL.md and full git range."""
    files_list = "\n".join(f"- `{f}`" for f in sorted(set(all_files))) if all_files else "- (none extracted)"
    if earliest_sha and head_sha:
        diff_range = f"{earliest_sha}..{head_sha}"
        r_stat = _run(f"git diff --stat {shlex.quote(earliest_sha)} {shlex.quote(head_sha)}")
    elif head_sha:
        diff_range = f"HEAD~10..{head_sha}"
        r_stat = _run("git diff --stat HEAD~10 HEAD 2>/dev/null || git show --stat HEAD")
    else:
        diff_range = "(no git commits)"
        r_stat = subprocess.CompletedProcess("", 1, "", "")
    diff_stat = r_stat.stdout.strip() if r_stat.returncode == 0 and r_stat.stdout.strip() else "(diff stat unavailable)"

    beads_dir = _beads_dir()
    spec_path = beads_dir / "spec.md"
    contracts_path = beads_dir / "contracts.json"
    review_out = ctx / f"review-phase-{phase_num}.json"

    bead_ac_lines = []
    for b in beads:
        title = b.get("title", b.get("id", "?"))
        ac = (b.get("acceptance_criteria") or "").strip() or _extract_acceptance_criteria(b.get("description", ""))
        if ac:
            bead_ac_lines.append(f"### {b.get('id', '?')}: {title}\n{ac}")
    ac_block = "\n\n".join(bead_ac_lines) if bead_ac_lines else "(no explicit AC lines extracted — inspect bead descriptions)"

    review_prompt = f"""# Fresh-Context Adversarial Code Review — Phase {phase_num}

You are an independent read-only code reviewer with zero worker history. Assume bugs and dropped requirements exist until proven otherwise by reading the real files.

## Diff Scope (Do NOT rely on summaries — read the actual files and `git diff {diff_range}`)
- **Base SHA:** `{earliest_sha or '(none)'}`
- **Head SHA:** `{head_sha or '(none)'}`
- **Spec:** `{spec_path if spec_path.exists() else '(none in .beads/spec.md — check repo for spec.md)'}`
- **Contracts:** `{contracts_path if contracts_path.exists() else '(none)'}`

### Diff Stat
```
{diff_stat}
```

### Files Modified
{files_list}

## Phase Bead Acceptance Criteria
{ac_block}

## Review Protocol (Follow `reviewer/SKILL.md`)
1. Read modified files and their direct callers/counterparts completely — do not stop at the first bug in a file.
2. Separate **Spec Deviations** (missing/partial requirements, wrong identifiers/schemas) from **Code Quality** findings.
3. Audit **two-sided seams** (parser↔serializer, token↔consumer, emitter↔listener, API↔client): verify real integration/seam tests exercise BOTH sides without mocking the counterpart.
4. Audit **guard/suppression/rollback fixes** for negative-boundary tests (proving valid paths are NOT suppressed/overwritten).
5. For every systemic/repeatable defect, emit a `sibling_pattern` regex and `scope_paths` so `tf.py sibling-sweep` finds every sibling site in one pass.

## Required Output
Write the structured report JSON to `{review_out}` with this exact schema:
```json
{{
  "reviewed_sha": "{head_sha}",
  "traceability": [
    {{"req_id": "SPEC-1", "status": "COVERED|PARTIAL|MISSING", "evidence": "file:line"}}
  ],
  "findings": [
    {{
      "file": "path",
      "line": 1,
      "severity": "critical|high|medium|low",
      "category": "spec_deviation|code_quality",
      "issue": "expected vs actual",
      "fix_suggestion": "how to fix",
      "sibling_pattern": "regex or null",
      "scope_paths": ["src/"]
    }}
  ],
  "summary": "concise assessment"
}}
```
After writing `{review_out}`, the orchestrator runs `python3 .beads/tf.py review-gate --phase {phase_num} --review-json {review_out}`.
"""
    review_file = ctx / f"review-prompt-phase-{phase_num}.md"
    review_file.write_text(review_prompt)
    return review_file


def cmd_phase_complete(args: argparse.Namespace) -> None:
    """Combined phase gate + contract check + review gate + smoke test + phase summary writer."""
    rp = _registry_path()
    bd_bin = _bd(rp)
    reg, _ = _load_registry(rp)
    ctx = _context_dir()

    # 1. Phase gate check
    blocking = []
    r = _run(f"{bd_bin} list --parent {args.epic_id} --limit {BD_LIST_LIMIT} --json")
    if r.returncode != 0:
        r = _run(f"{bd_bin} list --limit {BD_LIST_LIMIT} --json")
    stdout = r.stdout.strip()
    json_start = next((i for i, ch in enumerate(stdout) if ch in ("[", "{")), -1)
    beads = []
    if json_start >= 0:
        try:
            beads = json.loads(stdout[json_start:])
        except json.JSONDecodeError as e:
            sys.stderr.write(f"tf.py warning: parsing bd list JSON in phase-complete: {e}\n")
    if isinstance(beads, dict):
        beads = beads.get("issues", [])

    all_files = []
    for b in beads:
        bid = b.get("id", "")
        st = b.get("status", "")
        if st != "closed":
            blocking.append({"bead": bid, "reason": f"status={st}"})
        else:
            reason = b.get("close_reason", b.get("reason", ""))
            if "FILES:" in reason:
                start = reason.index("FILES:") + 6
                rest = reason[start:]
                m = re.search(r'\.\s*$|\.\s', rest)
                end = start + m.start() if m else len(reason)
                files = [f.strip() for f in reason[start:end].split(",") if f.strip()]
                all_files.extend(files)

    # Also aggregate files from task-summaries.md (written by update-context)
    summaries_path = ctx / "task-summaries.md"
    if summaries_path.exists():
        summaries_text = summaries_path.read_text()
        closed_ids = {b.get("id", "") for b in beads if b.get("status") == "closed"}
        for bid in closed_ids:
            pattern = rf"### BD-{re.escape(bid)}:.*?\n\*\*Worker\*\*.*?\*\*Files\*\*:\s*(.*?)(?:\n|$)"
            m = re.search(pattern, summaries_text)
            if m:
                files_from_summary = [f.strip() for f in m.group(1).split(",") if f.strip()]
                all_files.extend(files_from_summary)

    phase_bead_ids = {b.get("id", "") for b in beads}
    for wname, w in reg.get("workers", {}).items():
        if w.get("notification") == NOTIF_PENDING and w.get("bead", "") in phase_bead_ids:
            bead_title = next((b.get("title", "") for b in beads if b.get("id") == w.get("bead")), "")
            blocking.append({"worker": wname, "bead": w.get("bead", "?"), "bead_title": bead_title, "reason": "notification pending"})

    if blocking:
        _out({"pass": False, "blocking": blocking})
        return

    phase_num = args.phase_num or "1"

    # 1b. Contract check (automatic when .beads/contracts.json exists, unless --skip-contracts)
    if not getattr(args, "skip_contracts", False):
        contracts_path = _beads_dir() / "contracts.json"
        if contracts_path.exists():
            c_res = _evaluate_contracts(contracts_path, phase_num)
            if not c_res.get("ok", True):
                _out({
                    "pass": False,
                    "action": "fix_contracts",
                    "blocking": c_res.get("failures", []),
                })
                return

    # 1c. Mandatory fresh-context review gate (default on; opt out with --skip-review)
    head_sha = _git_head_sha()
    phase_workers = [
        w for w in reg.get("workers", {}).values()
        if w.get("bead", "") in phase_bead_ids or (isinstance(w.get("bead"), list) and set(w["bead"]) & phase_bead_ids)
    ]
    earliest_sha = _earliest_phase_sha(phase_workers)
    skip_review = getattr(args, "skip_review", False)
    review_prompt_file = ""
    if not skip_review:
        phase_meta = reg.get("phases", {}).get(str(phase_num), {})
        passed_sha = phase_meta.get("review_passed_sha", "")
        expected_sha = head_sha or "__no_commits__"
        if passed_sha != expected_sha:
            review_file = _write_phase_review_prompt(ctx, phase_num, all_files, earliest_sha, head_sha, beads)
            _out({
                "pass": False,
                "action": "run_review",
                "review_prompt_file": str(review_file),
                "base_sha": earliest_sha,
                "head_sha": head_sha,
                "reason": "fresh-context phase review required (run reviewer + tf.py review-gate, or pass --skip-review for non-code phases)",
            })
            return
    elif getattr(args, "review", False) and all_files:
        review_file = _write_phase_review_prompt(ctx, phase_num, all_files, earliest_sha, head_sha, beads)
        review_prompt_file = str(review_file)

    # 2. Smoke test (if build cmd provided or configured)
    build_status = "skip"
    build_output = ""
    build_cmd = args.build_cmd or reg.get("build_cmd", "")
    if build_cmd:
        r = _run(build_cmd)
        build_status = "pass" if r.returncode == 0 else "fail"
        if r.returncode != 0:
            lines = r.stdout.strip().split("\n")
            build_output = "\n".join(lines[-20:])

    # 3. Write phase summary
    phase_file = f"phase-{phase_num}.md"
    files_list = "\n".join(f"- `{f}`" for f in sorted(set(all_files))) if all_files else "- (none extracted)"
    # Collect worker summaries for phase beads
    worker_summaries = []
    for wname, w in reg.get("workers", {}).items():
        w_bead = w.get("bead", "")
        bead_match = w_bead in phase_bead_ids if isinstance(w_bead, str) else bool(set(w_bead) & phase_bead_ids)
        if bead_match and w.get("summary"):
            tokens_str = f" ({w['tokens']}tok)" if w.get("tokens") else ""
            worker_summaries.append(f"- **{wname}** [{w_bead}]: {w['summary']}{tokens_str}")
    summaries_block = "\n".join(worker_summaries) if worker_summaries else "- (no worker summaries recorded)"

    phase_content = f"""# Phase {phase_num} Summary

**Status:** Complete | **Build:** {build_status.title()}

## Beads Closed
{len([b for b in beads if b.get('status') == 'closed'])} beads

## Worker Summaries
{summaries_block}

## Files Created/Modified
{files_list}
"""
    if build_output:
        phase_content += f"\n## Build Output\n```\n{build_output}\n```\n"

    # 4. Parallelism analysis from worker timestamps
    closed_bead_ids = {b.get("id", "") for b in beads if b.get("status") == "closed"}
    intervals = []
    for wname, w in reg.get("workers", {}).items():
        dispatched = w.get("dispatched_at", "")
        idle_since = w.get("idle_since", w.get("retired_at", ""))
        if dispatched and idle_since:
            try:
                t0 = _parse_ts(dispatched)
                t1 = _parse_ts(idle_since)
                if t1 > t0:
                    intervals.append((t0, t1))
            except (ValueError, TypeError) as e:
                sys.stderr.write(f"tf.py warning: parsing timestamp in sync: {e}\n")

    parallelism: dict = {"total_beads": len(closed_bead_ids)}
    if len(intervals) >= 2:
        intervals.sort()
        overlap_seconds = 0
        for i in range(len(intervals)):
            for j in range(i + 1, len(intervals)):
                overlap_start = max(intervals[i][0], intervals[j][0])
                overlap_end = min(intervals[i][1], intervals[j][1])
                if overlap_end > overlap_start:
                    overlap_seconds += (overlap_end - overlap_start).total_seconds()
        total_seconds = sum((t1 - t0).total_seconds() for t0, t1 in intervals)
        parallelism["sequential_pct"] = round(100 * (1 - overlap_seconds / total_seconds)) if total_seconds > 0 else 100
    else:
        parallelism["sequential_pct"] = 100

    phase_content += f"\n## Parallelism\n- **Sequential:** {parallelism['sequential_pct']}%\n- **Beads:** {parallelism['total_beads']}\n"

    # 5. Extract interface signatures for next-phase workers
    if all_files:
        iface_text = _extract_signatures_from_files(all_files)
        if iface_text:
            phase_content += f"\n## Key Interfaces\n\n{iface_text}\n"

    (ctx / phase_file).write_text(phase_content)

    result: dict = {
        "pass": True,
        "build": build_status,
        "phase_file": phase_file,
        "beads_closed": len([b for b in beads if b.get("status") == "closed"]),
        "files": sorted(set(all_files)),
        "parallelism": parallelism,
    }
    if review_prompt_file:
        result["review_prompt_file"] = review_prompt_file
    _out(result)

def cmd_worker_prompt(args: argparse.Namespace) -> None:
    """Assemble a complete worker prompt from template + context files + bead data."""
    rp = _registry_path()
    bd_bin = _bd(rp)
    reg, _ = _load_registry(rp)
    ctx = _context_dir()
    bead_ids = [b.strip() for b in args.beads.split(",") if b.strip()]

    wc_path = ctx / "worker-context.md"
    wc_relative = f".beads/context-{ctx.name.removeprefix('context-')}/worker-context.md"
    inline_context = getattr(args, "inline_context", False)
    if wc_path.exists():
        if inline_context:
            project_context = f"## Project Context\n\n{wc_path.read_text().strip()}"
        else:
            project_context = f"**Read `{wc_relative}` for project conventions, tech stack, and known gotchas before starting work.**"
    else:
        project_context = ""

    # Fetch bead data
    bead_data = []
    for bid in bead_ids:
        bead = _fetch_bead(bd_bin, bid) or {"id": bid, "title": bid, "description": ""}
        bead.setdefault("id", bid)
        bead.setdefault("title", bead.get("name", bid))
        bead.setdefault("description", "")
        bead["target_files"] = _extract_files_from_description(bead["description"])
        bead_data.append(bead)

    # Build direct-dependency summaries instead of full phase file dump
    dep_ids = set()
    for bd_item in bead_data:
        for dep in bd_item.get("dependencies", []):
            if isinstance(dep, dict) and dep.get("dependency_type") == "blocks" and dep.get("status") == "closed":
                dep_ids.add(dep.get("depends_on", ""))
    dep_ids.discard("")
    if dep_ids:
        dep_lines = []
        for did in sorted(dep_ids):
            dep_bead = _fetch_bead(bd_bin, did)
            if dep_bead:
                title = dep_bead.get("title", dep_bead.get("name", did))
                summary = ""
                for w in (reg.get("workers") or {}).values():
                    if w.get("bead") == did and w.get("summary"):
                        summary = f" — {w['summary']}"
                        break
                dep_lines.append(f"- **{did}**: {title}{summary}")
        if dep_lines:
            project_context += "\n\n## Completed Dependencies\n" + "\n".join(dep_lines)

    # Include Key Interfaces from completed phase summaries
    for phase_file in sorted(ctx.glob("phase-*.md")):
        try:
            phase_text = phase_file.read_text()
        except OSError:
            continue
        iface_section = _read_heading_section(phase_text, "Key Interfaces")
        if iface_section:
            phase_label = phase_file.stem.replace("-", " ").title()
            project_context += f"\n\n## {phase_label} — Key Interfaces\n\n{iface_section}"

    # Include rolling shipped-apis.md from completed beads in current plan
    shipped_apis = ctx / "shipped-apis.md"
    if shipped_apis.exists():
        try:
            api_text = shipped_apis.read_text().strip()
            if api_text:
                if len(api_text) <= 4096 or inline_context:
                    project_context += f"\n\n## Shipped APIs (Reuse Verbatim)\n\n{api_text}"
                else:
                    api_rel = f".beads/context-{ctx.name.removeprefix('context-')}/shipped-apis.md"
                    project_context += f"\n\n## Shipped APIs (Reuse Verbatim)\n\n**Read `{api_rel}` before defining helpers or calling recently shipped symbols.**"
        except OSError:
            pass

    # Determine epic context — prefer file, fall back to parent bead description
    epic_context = "N/A"
    feature_context = "N/A"
    if bead_data:
        parent_id = bead_data[0].get("parent", "")
        if parent_id:
            parent = _fetch_bead(bd_bin, parent_id)
            slug = _slugify(parent.get("title", parent.get("name", parent_id))) if parent else _slugify(parent_id)
            epic_file = ctx / f"epic-{slug}.md"
            if epic_file.exists():
                # Truncate to recent history so late workers don't ingest the whole
                # accumulated epic (FEEDBACK-2026-09-02 Issue 1).
                epic_context = _truncate_epic_context(epic_file.read_text())
            elif parent:
                parent_desc = parent.get("description", "")
                parent_title = parent.get("title", parent.get("name", parent_id))
                parts = []
                if parent_title:
                    parts.append(f"**{parent_title}**")
                if parent_desc:
                    parts.append(parent_desc[:1000])
                parent_notes = parent.get("notes", "")
                if parent_notes:
                    parts.append(parent_notes[:500])
                if parts:
                    epic_context = "\n\n".join(parts)
            feat_file = ctx / f"feature-{slug}.md"
            if feat_file.exists():
                feature_context = feat_file.read_text()

    # Build prompt
    if args.reuse and args.prior_bead:
        # Reuse prompt (shorter)
        bd0 = bead_data[0]
        files_str = ", ".join(f"`{f}`" for f in bd0["target_files"]) or "See description"
        prompt = f"""## Prior Task — COMPLETE AND CLOSED
Bead {args.prior_bead} is ALREADY CLOSED. Do NOT re-close it, retry worker-close on it, or reference it.
Your new task begins below.

## New Task
**{bd0['title']}** (Bead ID: {bd0['id']})

{bd0['description']}

## Target Files
{files_str}

## Updated Context
{epic_context if epic_context != 'N/A' else '(no updates)'}

Same execution rules apply. Claim the NEW bead first, execute, commit, then run:
python3 .beads/tf.py claim {bd0['id']}
... do the work ...
python3 .beads/tf.py worker-close {bd0['id']} --context-pct <N> --files <file1>,<file2> --summary "<what you did>"
Fix any errors it reports. Done when it returns ok:true."""
    else:
        # Full prompt — read template
        template_path = Path(__file__).parent / "WORKER-PROMPT.md"
        template = ""
        if template_path.exists():
            content = template_path.read_text()
            # Extract the template section between first ``` and second ```
            blocks = content.split("```")
            if len(blocks) >= 3:
                template = blocks[1].strip()

        if len(bead_data) == 1:
            bd0 = bead_data[0]
            files_str = ", ".join(f"`{f}`" for f in bd0["target_files"]) or "See description"
            if template:
                prompt = template.replace("{bead_id}", bd0["id"])
                prompt = prompt.replace("{bead_title}", bd0["title"])
                prompt = prompt.replace("{bead_description}", bd0["description"])
                prompt = prompt.replace("{target_files}", files_str)
                prompt = prompt.replace("{project_context}", project_context)
                prompt = prompt.replace("{epic_context}", epic_context)
                prompt = prompt.replace("{feature_context}", feature_context)
            else:
                prompt = f"""You are a worker agent executing a specific task.

## Project Context
{project_context}

## Epic Context
{epic_context}

## Task
**{bd0['title']}** (Bead ID: {bd0['id']})

{bd0['description']}

## Target Files
{files_str}"""
        else:
            # Multi-bead: sequential sub-tasks
            sub_tasks = []
            for i, bd_item in enumerate(bead_data, 1):
                files_str = ", ".join(f"`{f}`" for f in bd_item["target_files"]) or "See description"
                sub_tasks.append(f"""## Sub-Task {i}
**{bd_item['title']}** (Bead ID: {bd_item['id']})

{bd_item['description']}

**Target Files**: {files_str}

Claim before starting: `python3 .beads/tf.py claim {bd_item['id']}`
Close when done: `python3 .beads/tf.py worker-close {bd_item['id']} --context-pct <N> --files <files> --summary "..."`""")

            all_ids = ", ".join(bd["id"] for bd in bead_data)
            if template:
                # Use template but replace Task section with sub-tasks
                task_section_marker = "## Task"
                if task_section_marker in template:
                    pre_task = template[:template.index(task_section_marker)]
                else:
                    pre_task = template
                pre_task = pre_task.replace("{bead_id}", bead_data[0]["id"])
                pre_task = pre_task.replace("{bead_title}", f"Batch: {len(bead_data)} tasks")
                pre_task = pre_task.replace("{bead_description}", f"Sequential batch of {len(bead_data)} tasks. Claim and close each one individually.")
                pre_task = pre_task.replace("{target_files}", all_ids)
                pre_task = pre_task.replace("{project_context}", project_context)
                pre_task = pre_task.replace("{epic_context}", epic_context)
                pre_task = pre_task.replace("{feature_context}", feature_context)
                prompt = pre_task + "\n\n## Batch Tasks\n\nYou have {n} sequential sub-tasks. Complete each in order — claim, implement, commit, close — before starting the next.\n\n".format(n=len(bead_data)) + "\n\n".join(sub_tasks)
            else:
                prompt = f"""You are a worker agent executing {len(bead_data)} sequential tasks.

## Project Context
{project_context}

## Epic Context
{epic_context}

## Batch Tasks

Complete each in order — claim, implement, commit, close — before starting the next.

""" + "\n\n".join(sub_tasks)

    # Auto-extract acceptance criteria and spec sections for worker context
    project_root = _beads_dir().parent
    for bd_item in bead_data:
        desc = bd_item.get("description", "")
        ac = _extract_acceptance_criteria(desc)
        if not ac:
            ac = bd_item.get("acceptance_criteria", "") or ""
        spec_content = _extract_spec_sections(desc, project_root)
        if ac or spec_content:
            prompt += f"\n\n## Acceptance Criteria — {bd_item.get('title', bd_item['id'])}\n"
            if ac:
                prompt += f"\n{ac}\n"
            if spec_content:
                prompt += f"\n### Spec Reference\n\n{spec_content}\n"

    # Append build verification step — from registry or worker-context.md
    build_cmd = reg.get("build_cmd", "")
    if not build_cmd and wc_path.exists():
        wc_text = wc_path.read_text()
        for heading in ("Build", "Build Commands", "Test", "Test Commands", "Verification"):
            section = _read_heading_section(wc_text, heading)
            if section:
                build_cmd = section.strip().split("\n")[0].strip("`").strip()
                break
    if build_cmd:
        prompt += f"\n\n## Build Verification\nAfter implementing, run `{build_cmd}` to verify. If it fails, fix compilation errors before closing."

    # Append integration task guidance if any bead is marked [integration]
    for bd_item in bead_data:
        if "[integration]" in bd_item.get("title", "").lower():
            prompt += ("\n\n## Integration Task — Extended Operations\n"
                       "This is an integration/E2E task. Long-running operations are expected.\n"
                       "- Claim with a time estimate: `python3 .beads/tf.py claim {id} --expected-mins N`\n"
                       "- Heartbeat BEFORE and AFTER every operation >2 minutes: "
                       "`tf.py heartbeat {id} --note \"downloading feed 2/5\"`\n"
                       "- If an external service times out, call `tf.py block` rather than retrying indefinitely\n"
                       "- When the pipeline succeeds and produces output, record results and close immediately "
                       "— do not run secondary verification loops")
            break

    # Append parallel worker warning if --parallel-with is provided
    parallel_with = getattr(args, "parallel_with", "") or ""
    if parallel_with:
        parallel_bead_ids = [b.strip() for b in parallel_with.split(",") if b.strip()]
        parallel_files = []
        for pbid in parallel_bead_ids:
            pbead = _fetch_bead(bd_bin, pbid) or {}
            desc = pbead.get("description", "")
            pfiles = _extract_files_from_description(desc)
            for pf in pfiles:
                parallel_files.append(f"- `{pf}` (bead {pbid})")
        if parallel_files:
            prompt += "\n\n## Parallel Worker Warning\n"
            prompt += "The following files are owned by parallel workers. Do NOT modify them.\n"
            prompt += "If you need any of these files, call `tf.py block` instead.\n\n"
            prompt += "\n".join(parallel_files)

    # Append "When done" section with pre-filled commands
    if not (args.reuse and args.prior_bead):
        all_bead_ids = [bd_item["id"] for bd_item in bead_data]
        if len(all_bead_ids) == 1:
            bid = all_bead_ids[0]
            prompt += f"""\n\n## When Done

1. Commit your changes: `git add <files> && git commit -m "feat: <description>"`
2. Close the bead:
```bash
python3 .beads/tf.py worker-close {bid} --ac-results '[{{"ac":"<criterion>","passed":true,"evidence":"<file:line or command output>"}}]' --context-pct <estimate 0-100> --files "<file1>,<file2>" --summary "<1-line summary of what you did>"
```
3. Fix any errors `worker-close` reports. Done when it returns `ok: true`."""

    if getattr(args, "prompt_only", False):
        print(prompt)
        return

    model = reg.get("worker_model", "")

    is_reuse = getattr(args, "reuse", False)
    if getattr(args, "write_file", False) and not is_reuse:
        import tempfile
        fd, path = tempfile.mkstemp(prefix="tf-prompt-", suffix=".md")
        with os.fdopen(fd, "w") as f:
            f.write(prompt)
        titles = [bd.get("title", bd.get("id", "?")) for bd in bead_data]
        summary = titles[0] if len(titles) == 1 else f"Batch: {', '.join(titles[:3])}"
        _out({"ok": True, "prompt_file": path, "model": model, "beads": bead_ids, "summary": summary[:120]})
        return

    _out({"ok": True, "prompt": prompt, "model": model, "beads": bead_ids})


def cmd_registry(args: argparse.Namespace) -> None:
    """Query worker registry. Compact output."""
    reg, _ = _load_registry()

    # If --worker-model flag, just print the configured model
    if getattr(args, "worker_model", False):
        print(reg.get("worker_model", ""))
        return

    workers = reg.get("workers", {})

    if args.status:
        workers = {k: v for k, v in workers.items() if v.get("status") == args.status}
    if args.skill:
        workers = {k: v for k, v in workers.items() if v.get("skill") == args.skill}

    # Compact: only essential fields
    out = {}
    for k, v in workers.items():
        out[k] = {
            "s": v.get("status", "?")[0],  # a/i/r/f
            "ctx": v.get("context_pct", 0),
            "bead": v.get("bead", ""),
            "skill": v.get("skill", ""),
        }
        if v.get("notification") == NOTIF_PENDING:
            out[k]["notif"] = NOTIF_PENDING
        if v.get("last_heartbeat"):
            out[k]["hb"] = v["last_heartbeat"]
        if v.get("last_heartbeat_note"):
            out[k]["hb_note"] = v["last_heartbeat_note"]
        if v.get("output_file"):
            out[k]["out"] = v["output_file"]

    _out(out)


def cmd_retire(args: argparse.Namespace) -> None:
    """Mark worker as retired."""
    reg, rp = _load_registry()
    w = reg["workers"].get(args.worker)
    if not w:
        _out({"ok": False, "error": f"worker '{args.worker}' not found"})
        return
    w["status"] = STATUS_RETIRED
    w["retired_at"] = _now()
    _save_registry(reg, rp)
    _out({"ok": True, "worker": args.worker})


def cmd_routing(args: argparse.Namespace) -> None:
    """Add or query skill routing entries."""
    reg, rp = _load_registry()

    if args.add:
        # --add "pattern:domain:prefix"
        parts = args.add.split(":")
        if len(parts) < 3:
            _out({"error": "format: pattern:domain:prefix"})
            return
        pattern, domain, prefix = parts[0], parts[1], parts[2]
        reg["routing"][pattern] = {"domain": domain, "prefix": prefix}
        _save_registry(reg, rp)
        _out({"ok": True})
    else:
        _out(reg.get("routing", {}))


def cmd_sync(args: argparse.Namespace) -> None:
    """Pre-dispatch sync: retire stale workers, return reusable idle workers by skill.

    Call this BEFORE every dispatch decision. It handles all housekeeping:
    1. Auto-retire workers at >=90% context (can't reuse meaningfully)
    2. Auto-retire workers at <40% context (not worth the reuse overhead)
    3. Return available workers grouped by skill domain for reuse matching
    """
    reg, rp = _load_registry()
    now = _now()
    retired = []
    stalled = []
    available = {}  # skill -> [{name, ctx, bead}]
    total_spawned = 0
    total_active = 0
    threshold = reg.get("settings", {}).get("stall_threshold_mins", 20)

    for wname, w in reg["workers"].items():
        total_spawned += 1
        s = w.get("status", "")

        if s == STATUS_ACTIVE:
            total_active += 1
            if _is_stalled(w, threshold):
                stalled.append(_stalled_info(wname, w))
            continue

        if s != STATUS_IDLE:
            continue

        ctx = w.get("context_pct", 0)

        # Auto-retire: too high or too low context
        if ctx >= CTX_HIGH or ctx < CTX_LOW:
            w["status"] = STATUS_RETIRED
            w["retired_at"] = now
            retired.append(wname)
            continue

        # Auto-retire cross-session workers — they're not addressable
        current_session = reg.get("session_id", "")
        if current_session and w.get("spawned_session") and w["spawned_session"] != current_session:
            w["status"] = STATUS_RETIRED
            w["retired_at"] = now
            retired.append(wname)
            continue

        # Skip workers that never called back — they're likely session-ended
        notif = w.get("notification", "")
        if notif == NOTIF_PENDING:
            w["status"] = STATUS_RETIRED
            w["retired_at"] = now
            retired.append(wname)
            continue

        # Skip workers that called worker-close — they've terminated
        if w.get("closed_self"):
            w["status"] = STATUS_RETIRED
            w["retired_at"] = now
            retired.append(wname)
            continue

        # Auto-retire workers idle too long — agent runtime likely ended
        idle_min = _idle_minutes(w)
        idle_timeout = reg.get("settings", {}).get("idle_timeout_mins", 8)
        if idle_min is not None and idle_min > idle_timeout:
            w["status"] = STATUS_RETIRED
            w["retired_at"] = now
            retired.append(wname)
            continue

        # Available for reuse
        skill = w.get("skill", "unknown")
        if skill not in available:
            available[skill] = []
        entry: dict = {"name": wname, "ctx": ctx, "bead": w.get("bead", "")}
        if w.get("agent_id"):
            entry["agent_id"] = w["agent_id"]
        if idle_min is not None:
            entry["idle_min"] = round(idle_min)
        available[skill].append(entry)

    if retired:
        _save_registry(reg, rp)

    idle_count = sum(len(v) for v in available.values())
    # Only workers idle <= 6 min are likely still addressable by the runtime
    fresh_count = sum(
        1 for workers in available.values()
        for w in workers if w.get("idle_min", 0) <= 6
    )
    result: dict = {
        "available": available,
        "retired_now": retired,
        "counts": {"total": total_spawned, STATUS_ACTIVE: total_active, STATUS_IDLE: idle_count, STATUS_RETIRED: len(retired)},
    }
    if stalled:
        result["stalled"] = stalled
    ready_count = getattr(args, "ready_count", 0)
    if ready_count and fresh_count > ready_count * 0.5:
        result["reuse_enforced"] = True
    _out(result)


def cmd_status(args: argparse.Namespace) -> None:
    """Status overview for orchestrator — designed as recovery surface after context compression."""
    reg, rp = _load_registry()
    bd = _bd(rp)
    workers = reg.get("workers", {})

    threshold = reg.get("settings", {}).get("stall_threshold_mins", 20)
    counts: dict = {STATUS_ACTIVE: 0, STATUS_IDLE: 0, STATUS_RETIRED: 0, "failed": 0}
    pending_from = []
    active_workers = []
    stalled_workers = []
    for wname, w in workers.items():
        s = w.get("status", "")
        counts[s] = counts.get(s, 0) + 1
        if w.get("notification") == NOTIF_PENDING:
            pending_from.append({"worker": wname, "bead": w.get("bead", "?")})
        if s == STATUS_ACTIVE:
            active_workers.append({
                "name": wname,
                "bead": w.get("bead", "?"),
                "skill": w.get("skill", "?"),
                "ctx": w.get("context_pct", 0),
            })
            if _is_stalled(w, threshold):
                stalled_workers.append(_stalled_info(wname, w))

    # Get bead counts. Prefer `bd stats --json` (authoritative) — `bd list` EXCLUDES
    # closed issues by default, so counting it silently reports closed=0
    # (FEEDBACK-2026-09-02 Issue 8, recurring). Fall back to counting `bd list --all`.
    open_beads = blocked = closed = 0
    counted = False
    r_stats = _run(f"{bd} stats --json 2>/dev/null")
    if r_stats.returncode == 0 and r_stats.stdout.strip():
        try:
            summary = json.loads(r_stats.stdout).get("summary", {})
            if summary:
                open_beads = summary.get("open_issues", 0) + summary.get("in_progress_issues", 0)
                blocked = summary.get("blocked_issues", 0)
                closed = summary.get("closed_issues", 0)
                counted = True
        except (json.JSONDecodeError, TypeError, AttributeError):
            counted = False
    if not counted:
        r = _run(f"{bd} list --all --limit {BD_LIST_LIMIT} --json 2>/dev/null")
        try:
            beads = json.loads(r.stdout)
            if isinstance(beads, dict):
                beads = beads.get("issues", [])
            for b in beads:
                st = b.get("status", "")
                if st == "closed":
                    closed += 1
                elif st == "blocked":
                    blocked += 1
                else:
                    open_beads += 1
        except (json.JSONDecodeError, TypeError) as e:
            sys.stderr.write(f"tf.py warning: parsing bd list JSON in status: {e}\n")

    # Aggregate token usage across all workers
    total_tokens = sum(w.get("tokens", 0) for w in workers.values())
    total_duration = sum(w.get("duration_ms", 0) for w in workers.values())

    # Remove zero counts for non-essential statuses
    w_counts = {k: v for k, v in counts.items() if v > 0 or k in (STATUS_ACTIVE, STATUS_IDLE)}
    result: dict = {
        "w": w_counts,
        "beads": {"open": open_beads, "blocked": blocked, "closed": closed},
    }
    if total_tokens:
        result["total_tokens"] = total_tokens
    if total_duration:
        result["total_duration_ms"] = total_duration
    if active_workers:
        result["active"] = active_workers
    if stalled_workers:
        result["stalled"] = stalled_workers
    if pending_from:
        result["pending_notif"] = pending_from
    _out(result)


def cmd_git_cleanup(args: argparse.Namespace) -> None:
    """List or commit uncommitted files attributed to a worker."""
    reg, rp = _load_registry()
    worker = reg["workers"].get(args.worker)
    if not worker:
        _out({"ok": False, "error": f"worker '{args.worker}' not in registry"})
        return
    dispatch_sha = worker.get("dispatch_sha", "")
    changed: list[str] = []
    if dispatch_sha:
        r = _run(f"git diff --name-only {shlex.quote(dispatch_sha)} HEAD 2>/dev/null")
        if r.returncode == 0 and r.stdout.strip():
            changed = [f.strip() for f in r.stdout.strip().split("\n") if f.strip()]
    r2 = _run("git status --porcelain 2>/dev/null")
    uncommitted = [line[3:].strip() for line in r2.stdout.strip().split("\n") if line.strip()] if r2.returncode == 0 and r2.stdout.strip() else []
    result: dict = {"ok": True, "worker": args.worker, "dispatch_sha": dispatch_sha, "changed_since_dispatch": changed, "uncommitted": uncommitted}
    if getattr(args, "commit", False) and uncommitted:
        file_args = " ".join(shlex.quote(f) for f in uncommitted)
        _run(f"git add {file_args}")
        _run(f'git commit -m "cleanup: uncommitted files from worker {args.worker}"')
        result["committed"] = True
    _out(result)


def cmd_verify(args: argparse.Namespace) -> None:
    """Run build/test commands and log results in registry.

    Build-only by default. ``--test-cmd`` is SKIPPED unless ``--live`` is passed,
    because cloud env vars (GOOGLE_CLOUD_PROJECT, etc.) can silently turn a test run
    into a slow, costly live suite (FEEDBACK-2026-09-02 Issue 5). Never chain this
    command's ``--test-cmd`` behind a fast state op (notify/ready) in one Bash call.
    """
    results: dict = {"ok": True}
    if args.build_cmd:
        r = _run(args.build_cmd)
        results["build"] = "pass" if r.returncode == 0 else "fail"
        if r.returncode != 0:
            results["build_output"] = "\n".join(r.stdout.strip().split("\n")[-20:])
    if args.test_cmd:
        if not getattr(args, "live", False):
            results["test"] = "skipped"
            results["test_note"] = "tests skipped (build-only default); re-run with --live to execute --test-cmd"
        else:
            cloud_vars = [
                v for v in ("GOOGLE_CLOUD_PROJECT", "GOOGLE_APPLICATION_CREDENTIALS",
                            "ANTHROPIC_VERTEX_PROJECT_ID", "AWS_PROFILE", "OPENAI_API_KEY")
                if os.environ.get(v)
            ]
            r = _run(args.test_cmd)
            results["test"] = "pass" if r.returncode == 0 else "fail"
            if cloud_vars:
                results["test_warning"] = f"cloud env set ({','.join(cloud_vars)}) — tests may have run live and incurred real cost"
            if r.returncode != 0:
                results["test_output"] = "\n".join(r.stdout.strip().split("\n")[-20:])
    reg, rp = _load_registry()
    verifications = reg.setdefault("verifications", [])
    verifications.append({"timestamp": _now(), "build": results.get("build", "skip"), "test": results.get("test", "skip")})
    _save_registry(reg, rp)
    _out(results)


# ── CLI ──────────────────────────────────────────────────────


def cmd_architect_checkpoint(args: argparse.Namespace) -> None:
    """Generate architect agent prompt for post-task verification and task refinement."""
    rp = _registry_path()
    bd_bin = _bd(rp)
    reg, reg_path = _load_registry(rp)
    ctx = _context_dir()

    # Get the completed bead info
    completed_bead = _fetch_bead(bd_bin, args.bead_id)
    if not completed_bead:
        _out({"ok": False, "error": f"bead {args.bead_id} not found"})
        return

    # Compute git diff since last checkpoint
    last_sha = reg.get("last_checkpoint_sha", "")
    diff_cmd = f"git diff {last_sha} HEAD --stat" if last_sha else "git diff HEAD~3 HEAD --stat"
    r_diff = _run(diff_cmd)
    diff_summary = r_diff.stdout.strip()[:2000] if r_diff.returncode == 0 else "(diff unavailable)"

    # Gather pending beads
    pending_beads_data: list[dict] = []
    if args.pending:
        for pid in [p.strip() for p in args.pending.split(",") if p.strip()]:
            pb = _fetch_bead(bd_bin, pid)
            if pb:
                pending_beads_data.append({
                    "id": pid,
                    "title": pb.get("title", ""),
                    "description": pb.get("description", "")[:500],
                    "acceptance_criteria": pb.get("acceptance_criteria", ""),
                })

    # Find spec/idea paths
    project_root = _beads_dir().parent
    spec_path = ""
    idea_path = ""
    for candidate in project_root.glob("**/spec.md"):
        spec_path = str(candidate)
        break
    for candidate in project_root.glob("**/idea.md"):
        idea_path = str(candidate)
        break

    prompt = f"""# Architect Checkpoint

You are the architect agent. Your job is to verify coherence between completed work and the spec/idea, and to refine pending tasks based on what was actually built.

## Completed Bead
- **ID:** {args.bead_id}
- **Title:** {completed_bead.get('title', '')}
- **Description:** {completed_bead.get('description', '')[:500]}

## Recent Changes (git diff --stat)
```
{diff_summary}
```

## Spec Path
{spec_path if spec_path else '(not found — search for it)'}

## Idea Path
{idea_path if idea_path else '(not found)'}

## Your Autonomous Investigation
You have full tool access. Decide what to inspect:
1. **Check interfaces and coherence** — read function signatures, module exports. Do pieces fit together?
2. **Run smoke tests** — execute basic commands/API calls for happy path
3. **Check contracts** — verify preconditions from bead descriptions are enforced in code
4. **Read git diff** — scan changes for platform-specific code, hardcoded values, missing error handling
5. **Verify spec alignment** — does what was built match the spec? If deviation, is it justified?
6. **Refine pending tasks** — update bead descriptions with actual function signatures, preconditions, anti-patterns

## Pending Beads to Potentially Refine
"""
    for pb in pending_beads_data:
        prompt += f"\n### {pb['id']}: {pb['title']}\n{pb['description']}\n"
        if pb.get("acceptance_criteria"):
            prompt += f"AC: {pb['acceptance_criteria']}\n"

    prompt += """
## How to Apply Updates
- Use `bd update <bead_id> --notes "..."` to add discovered context to pending beads
- Use `bd update <bead_id> --description "..."` to refine task descriptions
- Use `bd create --title="Fix: ..." --description="..." --type=bug --priority=1` for issues needing code fixes
- Use `bd dep add <new-fix-bead> <next-task-bead>` to block next task on fix

## Return Format
After completing your review, output this JSON:
```json
{
  "status": "pass" or "issues_found",
  "beads_refined": ["bead-id", ...],
  "issues_found": ["description of issue", ...],
  "fix_beads_created": ["bead-id", ...],
  "notes": "brief summary of what you found and changed"
}
```
"""

    # Update checkpoint SHA
    r_head = _run("git rev-parse HEAD")
    if r_head.returncode == 0:
        reg["last_checkpoint_sha"] = r_head.stdout.strip()
        _save_registry(reg, reg_path)

    if getattr(args, "write_file", False):
        prompt_file = ctx / f"architect-prompt-{args.bead_id}.md"
        prompt_file.write_text(prompt)
        _out({"ok": True, "prompt_file": str(prompt_file), "pending_count": len(pending_beads_data)})
    else:
        print(prompt)
        _out({"ok": True, "pending_count": len(pending_beads_data)})


def cmd_spec_trace(args: argparse.Namespace) -> None:
    """Trace spec identifiers in the codebase — separate production vs test consumers."""
    spec_path = Path(args.spec)
    if not spec_path.exists():
        # No spec of record (e.g. bead-as-spec plans where contracts are inlined in
        # each bead). spec-trace cannot run, but it is advisory — degrade to a
        # no-op-with-warning rather than a hard failure that blocks the gate
        # (FEEDBACK-2026-10-02 #3).
        _out({
            "ok": True,
            "skipped": True,
            "spec": args.spec,
            "warning": f"no spec file at {args.spec} — relying on bead contracts / "
                       "integration beads for coverage; spec-trace skipped",
        })
        return

    spec_text = spec_path.read_text()
    extra_globs = [g.strip() for g in (getattr(args, "test_glob", "") or "").split(",") if g.strip()]
    strict = getattr(args, "strict", False)

    # Extract greppable identifiers from spec
    identifiers: list[dict] = []

    # Flags & CSS custom properties (`--flag-name` or `--row-height-list`)
    for m in re.finditer(r'`(--[a-zA-Z0-9][\w-]+)`', spec_text):
        identifiers.append({"type": "flag_or_css_var", "value": m.group(1), "raw": m.group(0)})

    # Backticked PascalCase components/types/classes (`DensityProvider`, `UserStore`)
    for m in re.finditer(r'`([A-Z][A-Za-z0-9]{2,})`', spec_text):
        val = m.group(1)
        if val not in _PASCAL_IGNORE and any(c.islower() for c in val):
            identifiers.append({"type": "type_or_component", "value": val, "raw": m.group(0)})

    # Command names (multi-word like "store sub add")
    for m in re.finditer(r'`([\w-]+(?:\s+[\w-]+){1,3})`', spec_text):
        val = m.group(1)
        if not val.startswith("--") and not any(c in val for c in "(){}="):
            identifiers.append({"type": "command", "value": val, "raw": m.group(0)})

    # Field/key names ("field_name": or "field-name":)
    for m in re.finditer(r'"([\w_-]+)":\s', spec_text):
        identifiers.append({"type": "field", "value": m.group(1), "raw": m.group(0)})

    # Function signatures (fn_name( or def fn_name)
    for m in re.finditer(r'\b([\w_]+)\s*\(', spec_text):
        name = m.group(1)
        if len(name) > 3 and name[0].islower() and name not in ("the", "for", "and", "not", "this", "that", "with", "from", "when", "into", "note"):
            identifiers.append({"type": "function", "value": name, "raw": m.group(0)})

    # Deduplicate by value
    seen: set[str] = set()
    unique_ids: list[dict] = []
    for ident in identifiers:
        if ident["value"] not in seen:
            seen.add(ident["value"])
            unique_ids.append(ident)

    project_root = _beads_dir().parent
    code_files = _iter_project_files(project_root, extensions=_CODE_EXTENSIONS)
    file_contents: list[tuple[str, str, bool]] = []
    for fpath, rel in code_files:
        if rel.endswith("spec.md"):
            continue
        try:
            text = fpath.read_text(errors="replace")
        except OSError:
            continue
        file_contents.append((rel, text, _is_test_file(rel, extra_globs or None)))

    covered: list[dict] = []
    partial: list[dict] = []
    test_only: list[dict] = []
    missing: list[dict] = []

    for ident in unique_ids:
        value = ident["value"]
        prod_matches: list[str] = []
        test_matches: list[str] = []
        for rel, text, is_test in file_contents:
            if value in text:
                if is_test:
                    test_matches.append(rel)
                else:
                    prod_matches.append(rel)

        if len(prod_matches) >= 2:
            covered.append({**ident, "prod_files": prod_matches[:5], "test_files": test_matches[:3]})
        elif len(prod_matches) == 1:
            partial.append({**ident, "prod_files": prod_matches, "test_files": test_matches[:3]})
        elif len(test_matches) > 0:
            test_only.append({**ident, "test_files": test_matches[:3]})
        else:
            missing.append(ident)

    ok = not (strict and (len(missing) > 0 or len(test_only) > 0))
    result: dict = {
        "ok": ok,
        "strict": strict,
        "covered": [{"type": c["type"], "value": c["value"], "prod_files": c["prod_files"]} for c in covered],
        "partial": [{"type": p["type"], "value": p["value"], "prod_files": p["prod_files"], "test_files": p["test_files"]} for p in partial],
        "test_only": [{"type": t["type"], "value": t["value"], "test_files": t["test_files"]} for t in test_only],
        "missing": [{"type": m["type"], "value": m["value"]} for m in missing],
        "counts": {
            "covered": len(covered),
            "partial": len(partial),
            "test_only": len(test_only),
            "missing": len(missing),
        },
    }
    if getattr(args, "phase_num", ""):
        result["phase"] = args.phase_num
    _out(result)
    if not ok:
        sys.exit(1)


def main() -> None:
    p = argparse.ArgumentParser(prog="tf", description="TreeFlow state manager")
    sub = p.add_subparsers(dest="cmd")

    # init
    s = sub.add_parser("init")
    s.add_argument("plan_name")
    s.add_argument("--bd-path", default="", dest="bd_path")
    s.add_argument("--worker-model", default="", dest="worker_model")
    s.add_argument("--idle-timeout", type=int, default=0, dest="idle_timeout")
    s.add_argument("--build-cmd", default="", dest="build_cmd")
    s.add_argument("--mode", choices=["sequential", "parallel", "auto"], default="sequential", dest="dispatch_mode")
    s.add_argument("--context-cap", type=int, default=120000, dest="context_cap")

    # dispatch
    s = sub.add_parser("dispatch")
    s.add_argument("worker")
    s.add_argument("bead_id")
    s.add_argument("--skill", required=True)
    s.add_argument("--output-file", default="", dest="output_file")
    s.add_argument("--agent-id", default="", dest="agent_id")

    # worker-close
    s = sub.add_parser("worker-close")
    s.add_argument("bead_id", nargs="?", default="")
    s.add_argument("--beads", default="")
    s.add_argument("--context-pct", type=int, default=0, dest="context_pct")
    s.add_argument("--files", default="")
    s.add_argument("--summary", default="")
    s.add_argument("--force", action="store_true", default=False)
    s.add_argument("--ac-results", default="", dest="ac_results")
    s.add_argument("--worker", default="")
    s.add_argument("--no-ac", action="store_true", default=False, dest="no_ac")
    s.add_argument("--allow-markers", action="store_true", default=False, dest="allow_markers")

    # claim
    s = sub.add_parser("claim")
    s.add_argument("bead_id")
    s.add_argument("--expected-mins", type=int, default=0, dest="expected_mins")

    # block
    s = sub.add_parser("block")
    s.add_argument("bead_id")
    s.add_argument("--question", required=True)
    s.add_argument("--context", default="")

    # discover
    s = sub.add_parser("discover")
    s.add_argument("bead_id")
    s.add_argument("--title", required=True)
    s.add_argument("--description", default="")

    # heartbeat
    s = sub.add_parser("heartbeat")
    s.add_argument("bead_id")
    s.add_argument("--note", default="")

    # stalled
    s = sub.add_parser("stalled")
    s.add_argument("--threshold-mins", type=int, default=0, dest="threshold_mins")

    # bd-path
    sub.add_parser("bd-path")

    # notify
    s = sub.add_parser("notify")
    s.add_argument("worker")
    s.add_argument("bead_id", nargs="?", default=None)
    s.add_argument("--auto", action="store_true", default=False)
    s.add_argument("--beads", default="", dest="notify_beads")
    s.add_argument("--context-pct", type=int, default=0, dest="context_pct")
    s.add_argument("--summary", default="")
    s.add_argument("--skill", default="")
    s.add_argument("--agent-id", default="", dest="agent_id")
    s.add_argument("--files", default="")
    s.add_argument("--gotcha", default="")
    s.add_argument("--tokens", type=int, default=0)
    s.add_argument("--duration-ms", type=int, default=0, dest="duration_ms")

    # batch-notify
    s = sub.add_parser("batch-notify")
    s.add_argument("--pairs", required=True)
    s.add_argument("--context-pct", type=int, default=0, dest="context_pct")
    s.add_argument("--summary", default="")
    s.add_argument("--files", default="")
    s.add_argument("--gotcha", default="")

    # phase-gate
    s = sub.add_parser("phase-gate")
    s.add_argument("epic_id")

    # smoke-test
    s = sub.add_parser("smoke-test")
    s.add_argument("--build-cmd", default="", dest="build_cmd")
    s.add_argument("--beads", default="")

    # registry
    s = sub.add_parser("registry")
    s.add_argument("--status", default="")
    s.add_argument("--skill", default="")
    s.add_argument("--worker-model", action="store_true", dest="worker_model")

    # retire
    s = sub.add_parser("retire")
    s.add_argument("worker")

    # routing
    s = sub.add_parser("routing")
    s.add_argument("--add", default="")

    # conflict-check
    s = sub.add_parser("conflict-check")
    s.add_argument("--beads", required=True)

    # wave-plan
    s = sub.add_parser("wave-plan")
    s.add_argument("--beads", required=True)

    # sync
    s = sub.add_parser("sync")
    s.add_argument("--ready-count", type=int, default=0, dest="ready_count")

    # status
    sub.add_parser("status")

    # ready (filtered bd ready + supplement)
    s = sub.add_parser("ready")
    s.add_argument("--newly-ready", action="store_true", default=False, dest="newly_ready")
    s.add_argument("--verbose", action="store_true", default=False)
    s.add_argument("--fast", action="store_true", default=False)

    # recover (find orphaned in-progress beads)
    sub.add_parser("recover")

    # dedup (detect/close duplicate bead titles)
    s = sub.add_parser("dedup")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--keep", choices=["newest", "oldest"], default="newest")

    # ad-hoc (register informal task without bead)
    s = sub.add_parser("ad-hoc")
    s.add_argument("--name", required=True)
    s.add_argument("--worker", required=True)
    s.add_argument("--skill", default="general")

    # dep (idempotent bd dep wrapper; --remove deletes the edge, still emitting JSON)
    s = sub.add_parser("dep")
    s.add_argument("blocker")
    s.add_argument("blocked")
    s.add_argument("--remove", action="store_true", default=False)

    # validate-graph (detect suspected sculptor over-linearization)
    s = sub.add_parser("validate-graph")
    s.add_argument("--plan", default="")
    s.add_argument("--max-files", type=int, default=15, dest="max_files")

    # archive-context (byte-size-triggered context condensation)
    s = sub.add_parser("archive-context")
    s.add_argument("--file", default="", help="archive one named context file instead of all")
    s.add_argument("--max-bytes", type=int, default=0, dest="max_bytes")
    s.add_argument("--force", action="store_true", default=False, help="archive regardless of size")

    # close (normalized bd close wrapper)
    s = sub.add_parser("close")
    s.add_argument("bead_id")
    s.add_argument("--reason", default="completed")

    # import-graph
    s = sub.add_parser("import-graph")
    s.add_argument("file")

    # update-context
    s = sub.add_parser("update-context")
    s.add_argument("--bead", required=True, dest="bead_id")
    s.add_argument("--worker", required=True)
    s.add_argument("--summary", required=True)
    s.add_argument("--files", default="")
    s.add_argument("--gotcha", default="")

    # phase-summary
    s = sub.add_parser("phase-summary")
    s.add_argument("--epics", required=True)

    # phase-complete
    s = sub.add_parser("phase-complete")
    s.add_argument("--epic", required=True, dest="epic_id")
    s.add_argument("--build-cmd", default="", dest="build_cmd")
    s.add_argument("--phase-num", default="", dest="phase_num")
    s.add_argument("--review", action="store_true", default=False)
    s.add_argument("--skip-review", action="store_true", default=False, dest="skip_review")
    s.add_argument("--skip-contracts", action="store_true", default=False, dest="skip_contracts")

    # worker-prompt
    s = sub.add_parser("worker-prompt")
    s.add_argument("--beads", required=True)
    s.add_argument("--reuse", action="store_true")
    s.add_argument("--prior-bead", default="", dest="prior_bead")
    s.add_argument("--prompt-only", action="store_true", dest="prompt_only")
    s.add_argument("--write-file", action="store_true", dest="write_file")
    s.add_argument("--inline-context", action="store_true", dest="inline_context")
    s.add_argument("--parallel-with", default="", dest="parallel_with")

    # architect-checkpoint
    s = sub.add_parser("architect-checkpoint")
    s.add_argument("--bead", required=True, dest="bead_id")
    s.add_argument("--pending", default="")
    s.add_argument("--write-file", action="store_true", dest="write_file")

    # spec-trace
    s = sub.add_parser("spec-trace")
    s.add_argument("--spec", required=True)
    s.add_argument("--phase", default="", dest="phase_num")
    s.add_argument("--strict", action="store_true", default=False)
    s.add_argument("--test-glob", default="", dest="test_glob")

    # contract-check
    s = sub.add_parser("contract-check")
    s.add_argument("--phase", default="", dest="phase_num")
    s.add_argument("--contracts", default="")
    s.add_argument("--test-glob", default="", dest="test_glob")

    # review-gate
    s = sub.add_parser("review-gate")
    s.add_argument("--phase", required=True, dest="phase_num")
    s.add_argument("--review-json", required=True, dest="review_json")
    s.add_argument("--max-medium", type=int, default=2, dest="max_medium")

    # sibling-sweep
    s = sub.add_parser("sibling-sweep")
    s.add_argument("--review-json", required=True, dest="review_json")
    s.add_argument("--max-per-pattern", type=int, default=50, dest="max_per_pattern")
    s.add_argument("--write-file", action="store_true", default=False, dest="write_file")

    # git-cleanup
    s = sub.add_parser("git-cleanup")
    s.add_argument("worker")
    s.add_argument("--commit", action="store_true", default=False)

    # verify (build-only by default; --live runs --test-cmd)
    s = sub.add_parser("verify")
    s.add_argument("--build-cmd", default="", dest="build_cmd")
    s.add_argument("--test-cmd", default="", dest="test_cmd")
    s.add_argument("--live", action="store_true", default=False,
                   help="actually run --test-cmd (may trigger slow/costly live tests)")

    args = p.parse_args()
    if not args.cmd:
        p.print_help()
        sys.exit(1)

    cmds = {
        "init": cmd_init,
        "dispatch": cmd_dispatch,
        "worker-close": cmd_worker_close,
        "claim": cmd_claim,
        "block": cmd_block,
        "discover": cmd_discover,
        "heartbeat": cmd_heartbeat,
        "stalled": cmd_stalled,
        "bd-path": cmd_bd_path,
        "notify": cmd_notify,
        "batch-notify": cmd_batch_notify,
        "phase-gate": cmd_phase_gate,
        "smoke-test": cmd_smoke_test,
        "conflict-check": cmd_conflict_check,
        "wave-plan": cmd_wave_plan,
        "registry": cmd_registry,
        "retire": cmd_retire,
        "routing": cmd_routing,
        "sync": cmd_sync,
        "status": cmd_status,
        "ready": cmd_ready,
        "recover": cmd_recover,
        "dedup": cmd_dedup,
        "ad-hoc": cmd_ad_hoc,
        "dep": cmd_dep,
        "validate-graph": cmd_validate_graph,
        "archive-context": cmd_archive_context,
        "close": cmd_close,
        "import-graph": cmd_import_graph,
        "update-context": cmd_update_context,
        "phase-summary": cmd_phase_summary,
        "phase-complete": cmd_phase_complete,
        "worker-prompt": cmd_worker_prompt,
        "architect-checkpoint": cmd_architect_checkpoint,
        "spec-trace": cmd_spec_trace,
        "git-cleanup": cmd_git_cleanup,
        "verify": cmd_verify,
        "contract-check": cmd_contract_check,
        "review-gate": cmd_review_gate,
        "sibling-sweep": cmd_sibling_sweep,
    }
    cmds[args.cmd](args)


if __name__ == "__main__":
    main()
