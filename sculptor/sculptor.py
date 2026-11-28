#!/usr/bin/env python3
"""Sculptor validation tool — deterministic checks for sculptor sessions."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ANNOTATION_RE = re.compile(r'^[ \t]*(>>)\s*(.*)', re.MULTILINE)
ANNOTATION_PREFIX_RE = re.compile(r'^([?+\-*])?\s*(.*)')
LINE_ANNOTATION_RE = re.compile(r'^[ \t]*>>\s*(.*)')
# Span fences: `>>` + optional space + an opening delimiter ALONE on the line,
# closed by `>>` + optional space + the matching delimiter followed by the comment.
# Families: {}  []  ()  and symmetric //  — spaces after >> are optional throughout.
OPEN_FENCE_RE = re.compile(r'^[ \t]*>>[ \t]*(\{|\[|\(|//)[ \t]*$')
CLOSE_FENCE_RE = re.compile(r'^[ \t]*>>[ \t]*(\}|\]|\)|//)[ \t]*(.*?)[ \t]*$')
OPEN_TO_CLOSE = {'{': '}', '[': ']', '(': ')', '//': '//'}
# Inline span on the PRECEDING content line: either a leading quoted phrase
# (`>> "goes on and on" -> ...`) or a caret pointer aligned to the columns
# (`>>            ^^^^^^^^^ ...`). Carets use absolute column offsets.
CARET_ANNOTATION_RE = re.compile(r'^[ \t]*>>[ \t]*(\^+)[ \t]*(.*?)[ \t]*$')
INLINE_QUOTE_RE = re.compile(r'''^(["'`])(.+?)\1[ \t]*(.*)$''')
HEADING_RE = re.compile(r'^[ \t]*#{1,6}\s+(.*?)\s*$')

PHASE_FILES = {
    'research.md': 2,
    'idea.md': 3,
    'spec.md': 5,
    'plan.md': 5,
    'feedback.md': 7,
}

PHASE_NAMES = {
    1: 'INTAKE',
    2: 'RESEARCH',
    3: 'DRAFT',
    4: 'ANNOTATE',
    5: 'SPECS & PLAN',
    6: 'FINALIZE',
    7: 'FEEDBACK',
}

CODE_BLOCK_RE = re.compile(r'^```(\w*)\s*$', re.MULTILINE)


def _preceding_anchor(lines: list[str], idx: int) -> str | None:
    """Nearest non-blank, non-annotation content line above idx (0-based)."""
    j = idx - 1
    while j >= 0:
        if not lines[j].strip():
            j -= 1
            continue
        if re.match(r'^[ \t]*>>', lines[j]):
            j -= 1
            continue
        return lines[j].strip()
    return None


def _enclosing_heading(lines: list[str], idx: int) -> str | None:
    """Nearest markdown heading at or above idx (0-based)."""
    j = idx
    while j >= 0:
        m = HEADING_RE.match(lines[j])
        if m:
            return m.group(1).strip()
        j -= 1
    return None


def parse_annotations(filepath: Path) -> list[dict]:
    text = filepath.read_text()
    lines = text.splitlines()
    annotations: list[dict] = []

    in_code_block = False
    current: dict | None = None  # an open span fence awaiting its close

    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith('```'):
            in_code_block = not in_code_block
            if current is not None:
                current['block'].append(line)
            continue
        if in_code_block:
            if current is not None:
                current['block'].append(line)
            continue

        # Inside a span: only the matching close delimiter ends it; spans do not nest.
        if current is not None:
            mc = CLOSE_FENCE_RE.match(line)
            if mc and mc.group(1) == current['close']:
                block = current['block']
                nonblank = [b.strip() for b in block if b.strip()]
                pm = ANNOTATION_PREFIX_RE.match(mc.group(2))
                annotations.append({
                    'line': current['open_line'],
                    'end_line': i,
                    'kind': 'span',
                    'prefix': pm.group(1) or '',
                    'text': pm.group(2),
                    'raw': line,
                    'anchor': nonblank[0] if nonblank else '',
                    'target': None,
                    'heading': _enclosing_heading(lines, current['open_line'] - 1),
                    'block': block,
                })
                current = None
            else:
                current['block'].append(line)
            continue

        # A span opener (delimiter alone on the line)?
        mo = OPEN_FENCE_RE.match(line)
        if mo:
            current = {'close': OPEN_TO_CLOSE[mo.group(1)], 'open_line': i, 'block': []}
            continue

        # Caret pointer to an inline span on the preceding content line.
        mcaret = CARET_ANNOTATION_RE.match(line)
        if mcaret:
            anchor_line = _preceding_anchor(lines, i - 1)
            cs, ce = mcaret.start(1), mcaret.end(1)
            target = anchor_line[cs:ce].strip() if anchor_line and cs < len(anchor_line) else None
            pm = ANNOTATION_PREFIX_RE.match(mcaret.group(2))
            annotations.append({
                'line': i,
                'end_line': None,
                'kind': 'line',
                'prefix': pm.group(1) or '',
                'text': pm.group(2),
                'raw': line,
                'anchor': anchor_line,
                'target': target or None,
                'heading': _enclosing_heading(lines, i - 1),
                'block': None,
            })
            continue

        # Plain line annotation, optionally naming an inline span with a leading quote.
        m = LINE_ANNOTATION_RE.match(line)
        if m:
            pm = ANNOTATION_PREFIX_RE.match(m.group(1))
            prefix = pm.group(1) or ''
            body = pm.group(2)
            target = None
            qm = INLINE_QUOTE_RE.match(body)
            if qm:
                target = qm.group(2)
                body = qm.group(3)
            annotations.append({
                'line': i,
                'end_line': None,
                'kind': 'line',
                'prefix': prefix,
                'text': body,
                'raw': line,
                'anchor': _preceding_anchor(lines, i - 1),
                'target': target,
                'heading': _enclosing_heading(lines, i - 1),
                'block': None,
            })

    # Unterminated span: surface it so verify-clean stays honest.
    if current is not None:
        open_idx = current['open_line'] - 1
        annotations.append({
            'line': current['open_line'],
            'end_line': None,
            'kind': 'line',
            'prefix': '',
            'text': '(unterminated span fence)',
            'raw': lines[open_idx] if 0 <= open_idx < len(lines) else '>>',
            'anchor': None,
            'target': None,
            'heading': _enclosing_heading(lines, open_idx),
            'block': None,
        })

    return annotations


def _run_git(cwd: Path, *args: str) -> tuple[int, str, str]:
    try:
        r = subprocess.run(
            ['git', '-C', str(cwd), *args], capture_output=True, text=True
        )
        return r.returncode, r.stdout, r.stderr
    except FileNotFoundError:
        return 127, '', 'git not found'


def _git_annotatable(cwd: Path, ref: str, name: str) -> bool:
    """True when cwd is a work tree, ref resolves, and name is a tracked file."""
    if _run_git(cwd, 'rev-parse', '--is-inside-work-tree')[0] != 0:
        return False
    if _run_git(cwd, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}')[0] != 0:
        return False
    return _run_git(cwd, 'ls-files', '--error-unmatch', '--', name)[0] == 0


def _annotations_git(filepath: Path, ref: str, context: int = 3) -> int:
    """Primary mode: the user's changes since `ref` ARE the annotations.

    A word-diff shows direct prose edits AND any marker-wrapped phrase in
    surrounding context, so git — not an in-file convention — is the anchor.
    """
    cwd = filepath.parent
    name = filepath.name
    rc, out, err = _run_git(
        cwd, 'diff', f'-U{context}', '--word-diff=plain', ref, '--', name
    )
    if rc != 0:
        print(f'git diff failed: {err.strip() or rc}')
        return 1
    if not out.strip():
        print(f'No changes to {name} since {ref}.')
        print('  Annotate by editing the prose, or wrap a phrase with any marker,')
        print('  then re-run. To compare a different baseline: --since <ref>.')
        print('  For in-file >> markers instead of git: --no-git.')
        return 0
    print(f'Annotations = your changes to {name} since {ref} (git word-diff):')
    print('  {+added+} / [-removed-] are your marks; surrounding lines are context.')
    print('  Read these hunks (or the file) before editing — never act on the list alone.\n')
    print(out.rstrip())
    return 0


def _is_marker_line(line: str) -> bool:
    return re.match(r'^[ \t]*>>', line) is not None


def _preceding_anchor_index(lines: list[str], idx: int) -> int | None:
    """Index of the nearest non-blank, non-annotation line above idx (0-based)."""
    j = idx - 1
    while j >= 0:
        if not lines[j].strip() or _is_marker_line(lines[j]):
            j -= 1
            continue
        return j
    return None


def _block_bounds(lines: list[str], idx: int) -> tuple[int, int]:
    """Blank-line-bounded block containing idx, not crossing marker lines (0-based)."""
    if idx < 0 or idx >= len(lines) or not lines[idx].strip() or _is_marker_line(lines[idx]):
        return (idx, idx)
    s = idx
    while s - 1 >= 0 and lines[s - 1].strip() and not _is_marker_line(lines[s - 1]):
        s -= 1
    e = idx
    while e + 1 < len(lines) and lines[e + 1].strip() and not _is_marker_line(lines[e + 1]):
        e += 1
    return (s, e)


def _focus_range(lines: list[str], a: dict) -> tuple[int, int]:
    """1-based inclusive line range an annotation targets (the content, not the mark)."""
    if a.get('kind') == 'span' and a.get('end_line'):
        return (a['line'], a['end_line'])
    idx = _preceding_anchor_index(lines, a['line'] - 1)
    if idx is None:
        return (a['line'], a['line'])
    s, e = _block_bounds(lines, idx)
    return (s + 1, e + 1)


def _print_window(lines: list[str], focus: tuple[int, int],
                  ann_lines: set[int], context: int) -> None:
    fs, fe = focus
    ws = max(1, fs - context)
    we = min(len(lines), fe + context)
    for n in range(ws, we + 1):
        if n in ann_lines:
            mark = '#'   # the >> / fence marker line
        elif fs <= n <= fe:
            mark = '>'   # the content being commented on
        else:
            mark = ' '
        print(f'    {n:>4} {mark} {lines[n - 1]}')


PREFIX_LABELS = {
    '': 'correction/statement',
    '?': 'question',
    '+': 'addition',
    '-': 'remove',
    '*': 'strong opinion',
}


def _annotations_json(filepath: Path, context: int) -> int:
    lines = filepath.read_text().splitlines()
    payload = []
    for a in parse_annotations(filepath):
        fs, fe = _focus_range(lines, a)
        ws, we = max(1, fs - context), min(len(lines), fe + context)
        payload.append({
            **{k: a.get(k) for k in
               ('line', 'end_line', 'kind', 'prefix', 'text', 'heading', 'anchor', 'target')},
            'focus_start': fs,
            'focus_end': fe,
            'context': [{'n': n, 'text': lines[n - 1]} for n in range(ws, we + 1)],
        })
    print(json.dumps({'mode': 'infile', 'file': filepath.name, 'annotations': payload}, indent=2))
    return 0


def _annotations_infile(filepath: Path, context: int = 3) -> int:
    lines = filepath.read_text().splitlines()
    annotations = parse_annotations(filepath)
    if not annotations:
        print(f'No annotations found in {filepath.name}')
        return 0

    print(f'{len(annotations)} annotation(s) in {filepath.name} '
          f'(±{context} lines of context — read the file before editing):\n')

    for a in annotations:
        prefix_str = f' [{PREFIX_LABELS.get(a["prefix"], a["prefix"])}]' if a['prefix'] else ''
        if a.get('kind') == 'span' and a.get('end_line'):
            loc = f'L{a["line"]}-{a["end_line"]}'
        else:
            loc = f'L{a["line"]}'
        print(f'  {loc}{prefix_str}: {a["text"]}')
        if a.get('heading'):
            print(f'       under "{a["heading"]}"')
        if a.get('target'):
            print(f'       inline phrase: "{a["target"]}"')
        ann_lines = {a['line']}
        if a.get('end_line'):
            ann_lines.add(a['end_line'])
        _print_window(lines, _focus_range(lines, a), ann_lines, context)
        print()

    return 0


def cmd_annotations(args: list[str]) -> int:
    since = 'HEAD'
    since_explicit = False
    force_no_git = False
    force_git = False
    as_json = False
    context = 3
    positional: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == '--since' and i + 1 < len(args):
            since = args[i + 1]
            since_explicit = True
            i += 2
            continue
        if a == '--context' and i + 1 < len(args):
            try:
                context = max(0, int(args[i + 1]))
            except ValueError:
                pass
            i += 2
            continue
        if a == '--no-git':
            force_no_git = True
        elif a in ('--diff', '--git'):
            force_git = True
        elif a == '--json':
            as_json = True
        else:
            positional.append(a)
        i += 1

    if not positional:
        print('Usage: sculptor annotations <file.md> '
              '[--since <ref>] [--no-git] [--context N] [--json]')
        return 1

    filepath = Path(positional[0])
    if not filepath.exists():
        print(f'File not found: {filepath}')
        return 1

    cwd, name = filepath.parent, filepath.name
    if force_no_git:
        use_git = False
    elif force_git:
        use_git = _git_annotatable(cwd, since, name)
        if not use_git:
            print(f'No git baseline for {name} at {since} '
                  f'(untracked, or ref/repo missing). Use --no-git for in-file markers.')
            return 1
    else:
        use_git = _git_annotatable(cwd, since, name)

    # Baseline auto-pick: if the marks were committed (clean work tree), diff HEAD~1.
    if use_git and not since_explicit:
        clean = _run_git(cwd, 'diff', '--quiet', 'HEAD', '--', name)[0] == 0
        has_parent = _run_git(cwd, 'rev-parse', '--verify', '--quiet', 'HEAD~1^{commit}')[0] == 0
        if clean and has_parent:
            since = 'HEAD~1'

    if as_json:
        return _annotations_json(filepath, context)
    return _annotations_git(filepath, since, context) if use_git else _annotations_infile(filepath, context)


def cmd_verify_clean(args: list[str]) -> int:
    if not args:
        print('Usage: sculptor verify-clean <file.md>')
        return 1

    filepath = Path(args[0])
    if not filepath.exists():
        print(f'File not found: {filepath}')
        return 1

    annotations = parse_annotations(filepath)
    if not annotations:
        print(f'PASS — 0 annotations remaining in {filepath.name}')
        return 0

    print(f'FAIL — {len(annotations)} unaddressed annotation(s) in {filepath.name}:\n')
    for a in annotations:
        print(f'  L{a["line"]}: {a["raw"].strip()}')
    return 1


def cmd_phase(args: list[str]) -> int:
    if not args:
        print('Usage: sculptor phase <idea-dir>')
        return 1

    idea_dir = Path(args[0])
    if not idea_dir.is_dir():
        print(f'Directory not found: {idea_dir}')
        return 1

    existing = {}
    for filename, phase in PHASE_FILES.items():
        fpath = idea_dir / filename
        if fpath.exists():
            existing[filename] = phase

    if not existing:
        current_phase = 1
    else:
        current_phase = max(existing.values())

    print(f'Phase {current_phase}: {PHASE_NAMES.get(current_phase, "UNKNOWN")}')
    print()

    for filename in PHASE_FILES:
        fpath = idea_dir / filename
        if fpath.exists():
            anns = parse_annotations(fpath)
            ann_str = f'  ({len(anns)} pending annotations)' if anns else ''
            print(f'  {filename} ✓{ann_str}')
        else:
            print(f'  {filename} ✗')

    pending_files = [
        f for f in PHASE_FILES
        if (idea_dir / f).exists() and parse_annotations(idea_dir / f)
    ]
    if pending_files:
        print(f'\n⚠ Pending annotations in: {", ".join(pending_files)}')

    return 0


def extract_code_blocks(text: str, lang: str | None = None) -> list[str]:
    blocks = []
    lines = text.splitlines()
    in_block = False
    block_lang = ''
    current = []

    for line in lines:
        if line.strip().startswith('```') and not in_block:
            in_block = True
            block_lang = line.strip().removeprefix('```').strip()
            current = []
        elif line.strip() == '```' and in_block:
            if lang is None or block_lang == lang:
                blocks.append('\n'.join(current))
            in_block = False
            current = []
        elif in_block:
            current.append(line)

    return blocks


def extract_type_names(code: str) -> set[str]:
    names = set()
    for match in re.finditer(r'\b(?:interface|type|enum|class)\s+(\w+)', code):
        name = match.group(1)
        if re.match(r'^[A-Z]', name):  # PascalCase only — filters out lowercase noise
            names.add(name)
    return names


def extract_directory_tree_paths(text: str) -> set[str]:
    paths = set()
    tree_blocks = extract_code_blocks(text, '')
    for block in tree_blocks:
        if '├' in block or '└' in block or '│' in block:
            for line in block.splitlines():
                cleaned = re.sub(r'[├└│─\s]+', '', line)
                cleaned = cleaned.split('#')[0].strip()
                if cleaned and '.' in cleaned:
                    paths.add(cleaned)
    return paths


def extract_manifest_paths(text: str) -> set[str]:
    paths = set()
    json_blocks = extract_code_blocks(text, 'json')
    for block in json_blocks:
        if '"manifest_version"' in block:
            for match in re.finditer(r'"([^"]*\.\w+)"', block):
                val = match.group(1)
                if '/' in val or val.endswith(('.js', '.html', '.png', '.json', '.css')):
                    paths.add(val)
    return paths


VALE_CONFIG = Path(__file__).resolve().parent / 'vale.ini'


def run_vale_advisories(filepath: Path) -> list[str]:
    """Optional additive Vale STELite advisories (passive voice, ambiguous pronouns, >35w sentences)."""
    if not VALE_CONFIG.exists():
        return []
    vale_bin = shutil.which('vale')
    if not vale_bin:
        return ['vale not found on PATH — skipping optional grammar/passive-voice advisories']

    try:
        proc = subprocess.run(
            [
                vale_bin,
                '--no-global',
                f'--config={VALE_CONFIG}',
                '--output=JSON',
                str(filepath),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f'vale skipped ({exc})']

    stdout = proc.stdout.strip()
    if not stdout:
        err = (proc.stderr or '').strip().splitlines()
        if proc.returncode != 0 and err:
            return [f'vale skipped ({err[0][:100]})']
        return []

    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        err = (proc.stderr or stdout).strip().splitlines()
        msg = err[0][:100] if err else 'invalid JSON output'
        return [f'vale skipped ({msg})']

    alerts: list[tuple[int, str, str]] = []
    for file_alerts in payload.values():
        if not isinstance(file_alerts, list):
            continue
        for alert in file_alerts:
            line = int(alert.get('Line', 0))
            check = str(alert.get('Check', 'STELite'))
            message = str(alert.get('Message', '')).strip()
            alerts.append((line, check, message))

    alerts.sort(key=lambda a: (a[0], a[1]))
    return [f'L{line} [{check}]: {msg}' for line, check, msg in alerts]

def cmd_lint_spec(args: list[str]) -> int:
    if not args:
        print('Usage: sculptor lint-spec <spec.md>')
        return 1

    filepath = Path(args[0])
    if not filepath.exists():
        print(f'File not found: {filepath}')
        return 1

    text = filepath.read_text()
    issues = []

    # 1. Check for TODO/FIXME/HACK
    for i, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith('```'):
            continue
        for marker in ('TODO', 'FIXME', 'HACK', 'XXX'):
            if marker in line.upper() and not line.strip().startswith('```'):
                issues.append(f'L{i}: {marker} marker found: {line.strip()[:80]}')

    # 2. Dead types — defined in code blocks but never referenced elsewhere
    ts_blocks = extract_code_blocks(text, 'typescript') + extract_code_blocks(text, 'ts')
    all_code = '\n'.join(ts_blocks)
    defined_types = extract_type_names(all_code)

    prose_and_other_code = text
    for block in ts_blocks:
        prose_and_other_code = prose_and_other_code.replace(block, '', 1)

    for tname in defined_types:
        definition_pattern = re.compile(
            rf'\b(?:interface|type|enum|class)\s+{re.escape(tname)}\b'
        )
        all_occurrences = len(re.findall(rf'\b{re.escape(tname)}\b', text))
        definition_count = len(definition_pattern.findall(text))
        if all_occurrences <= definition_count:
            issues.append(f'Dead type: `{tname}` is defined but never referenced elsewhere')

    # 3. Path consistency — directory tree vs manifest
    #    Skip paths under build output dirs (dist/, build/, out/) — those are generated
    BUILD_DIRS = ('dist/', 'build/', 'out/', '.next/', 'target/')
    tree_paths = extract_directory_tree_paths(text)
    manifest_paths = extract_manifest_paths(text)

    if tree_paths and manifest_paths:
        for mpath in manifest_paths:
            if any(mpath.startswith(d) for d in BUILD_DIRS):
                continue
            basename = mpath.split('/')[-1]
            if not any(basename in tp for tp in tree_paths):
                if not mpath.startswith('http'):
                    issues.append(
                        f'Manifest references `{mpath}` but no matching file in directory tree'
                    )

    # 4. Code blocks without language tags
    #    Heuristic: look for lines with multiple code-like characters (not just ASCII art)
    all_lines = text.splitlines()
    in_block = False
    for i, line in enumerate(all_lines):
        stripped = line.strip()
        if stripped.startswith('```') and not in_block:
            if stripped == '```':
                look_ahead = all_lines[i + 1:i + 4]
                code_signals = sum(
                    1 for l in look_ahead
                    for c in ('{', '}', '=>', '()', ';', 'const ', 'function ', 'import ')
                    if c in l
                )
                if code_signals >= 2:
                    issues.append(
                        f'L{i + 1}: Code block without language tag '
                        f'— add ```typescript, ```json, etc.'
                    )
            in_block = True
        elif stripped == '```' and in_block:
            in_block = False

    # 5. Remaining annotations
    annotations = parse_annotations(filepath)
    if annotations:
        issues.append(f'{len(annotations)} unaddressed annotation(s) remaining')

    notes = run_vale_advisories(filepath)

    if not issues:
        print(f'PASS — {filepath.name} looks clean')
        if notes:
            print('\nAdvisory notes:')
            for note in notes:
                print(f'  ℹ {note}')
        return 0

    print(f'{len(issues)} issue(s) in {filepath.name}:\n')
    for issue in issues:
        print(f'  ✗ {issue}')
    if notes:
        print('\nAdvisory notes:')
        for note in notes:
            print(f'  ℹ {note}')
    return 1


def parse_spec_coverage_table(text: str) -> list[dict]:
    """Parse ## Spec Coverage markdown table into list of {spec_section, task_ref}."""
    rows: list[dict] = []
    in_section = False
    header_seen = False

    for line in text.splitlines():
        if line.strip().startswith('## Spec Coverage'):
            in_section = True
            header_seen = False
            continue
        if in_section and line.startswith('## '):
            break
        if not in_section:
            continue

        stripped = line.strip()
        if not stripped or not stripped.startswith('|'):
            if header_seen and not stripped:
                continue
            if not stripped.startswith('|'):
                continue
        if re.match(r'^\|[\s\-:|]+\|$', stripped):
            header_seen = True
            continue
        if not header_seen and '|' in stripped:
            header_seen = False
            continue

        cells = [c.strip() for c in stripped.strip('|').split('|')]
        if len(cells) >= 2 and cells[0] and cells[1]:
            rows.append({'spec_section': cells[0], 'task_ref': cells[1]})

    return rows

_FENCE_LINE_RE = re.compile(r'^[ \t]*(```|~~~)')
_INLINE_CODE_RE = re.compile(r'`[^`]+`')
_MD_LINK_TARGET_RE = re.compile(r'\]\([^)]*\)')
_GLOSSARY_TERM_RE = re.compile(r'^\s*\*\*([^*]+)\*\*:?\s*$')
_GLOSSARY_AVOID_RE = re.compile(
    r'^\s*(?:-\s*)?(?:[_*]{1,2})?Avoid(?:[_*]{1,2})?:\s*(.+)$',
    re.IGNORECASE,
)
_NORMATIVE_LINE_RE = re.compile(
    r'^\s*(?:-\s*)?(?:AC|Negative-Boundary|Contract|PRECONDITION|POSTCONDITION|ERROR):'
)
_STE_VAGUE_RE = re.compile(
    r'\b(?:should\s+ideally|ideally|appropriately|cleanly|properly|robust(?:ly)?|gracefully|as\s+needed)\b'
    r'|(?<![\w/])etc\.?(?![\w/])',
    re.IGNORECASE,
)
_STE_UNLESS_RE = re.compile(r'\bunless\b', re.IGNORECASE)


def _strip_inline_code_and_links(line: str) -> str:
    """Blank inline code spans and markdown link targets so identifiers/URLs aren't linted as prose."""
    cleaned = _INLINE_CODE_RE.sub(' ', line)
    return _MD_LINK_TARGET_RE.sub(']( )', cleaned)


def _iter_prose_lines(text: str):
    """Yield (1-based lineno, prose_line) skipping fenced code blocks and inline code."""
    in_fence = False
    fence_char = ''
    for lineno, line in enumerate(text.splitlines(), 1):
        m = _FENCE_LINE_RE.match(line)
        if m:
            marker = m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
            elif marker[0] == fence_char:
                in_fence = False
                fence_char = ''
            continue
        if not in_fence:
            yield lineno, _strip_inline_code_and_links(line)


def parse_glossary_avoid(text: str) -> list[tuple[str, str]]:
    """Extract (avoid_term, canonical_term) pairs from glossary.md `_Avoid_:` lines."""
    entries: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    current_term = ''
    in_fence = False
    fence_char = ''
    for line in text.splitlines():
        fm = _FENCE_LINE_RE.match(line)
        if fm:
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
            elif marker[0] == fence_char:
                in_fence = False
                fence_char = ''
            continue
        if in_fence:
            continue

        tm = _GLOSSARY_TERM_RE.match(line)
        if tm:
            current_term = tm.group(1).strip()
            continue

        am = _GLOSSARY_AVOID_RE.match(line)
        if am and current_term:
            raw_items = re.split(r'[,;]', am.group(1))
            for raw in raw_items:
                term = raw.strip().strip('`"\'').rstrip('.').strip()
                if len(term) < 2 or term.lower() in ('none', 'n/a', 'na'):
                    continue
                key = (term.lower(), current_term)
                if key not in seen:
                    seen.add(key)
                    entries.append((term, current_term))
    return entries


def lint_normative_prose(text: str) -> list[str]:
    """STE-lite advisory checks on plan.md normative lines (AC, Negative-Boundary, Contract, Invariants)."""
    findings: list[str] = []
    in_invariants = False
    for lineno, line in _iter_prose_lines(text):
        hm = re.match(r'^##\s+(.+?)\s*$', line)
        if hm:
            in_invariants = hm.group(1).strip().lower() == 'cross-worker invariants'
            continue

        is_normative = bool(_NORMATIVE_LINE_RE.match(line)) or (
            in_invariants and bool(re.match(r'^\s*-\s+', line))
        )
        if not is_normative:
            continue

        vague_hits: list[str] = []
        seen_vague: set[str] = set()
        for m in _STE_VAGUE_RE.finditer(line):
            tok = m.group(0).strip()
            low = tok.lower()
            if low not in seen_vague:
                seen_vague.add(low)
                vague_hits.append(tok)
        if vague_hits:
            findings.append(
                f'L{lineno}: vague normative wording ({", ".join(vague_hits)}) — '
                f'replace with observable pass/fail criteria'
            )

        if _STE_UNLESS_RE.search(line):
            findings.append(
                f'L{lineno}: normative line uses `unless` — '
                f'rewrite condition-first (`If <condition>, <action>`)'
            )
    return findings


def cmd_lint_plan(args: list[str]) -> int:
    if not args:
        print('Usage: sculptor lint-plan <plan.md> [--spec <spec.md>]')
        return 1

    filepath = Path(args[0])
    if not filepath.exists():
        print(f'File not found: {filepath}')
        return 1

    spec_path = None
    if '--spec' in args:
        idx = args.index('--spec')
        if idx + 1 < len(args):
            spec_path = Path(args[idx + 1])

    text = filepath.read_text()
    lines = text.splitlines()
    issues = []
    notes = []
    # 1. Every top-level task should have an AC line
    task_re = re.compile(r'^- \[ \] .+')
    ac_re = re.compile(r'^\s+- AC:')
    subtask_re = re.compile(r'^\s+- \[ \] .+')

    for i, line in enumerate(lines):
        if task_re.match(line):
            has_ac = False
            for j in range(i + 1, min(i + 20, len(lines))):
                if task_re.match(lines[j]):
                    break
                if lines[j].strip().startswith('- AC:') or lines[j].strip().startswith('AC:'):
                    has_ac = True
                    break
            if not has_ac:
                task_desc = line.strip()[:70]
                issues.append(f'L{i + 1}: Task missing AC: {task_desc}')

    # 2. Check for Cross-worker Invariants section
    if '## Cross-worker Invariants' not in text and '## Cross-Worker Invariants' not in text:
        issues.append('Missing `## Cross-worker Invariants` section')

    # 3. Check for Dependencies section
    if '## Dependencies' not in text:
        issues.append('Missing `## Dependencies` section')

    # 4. Check for Setup phase
    if '## Setup' not in text:
        issues.append('Missing `## Setup` phase')

    # 5. Check for Risks section
    if '## Risks' not in text:
        issues.append('Missing `## Risks` section')

    # 6. Spec coverage validation
    if spec_path and spec_path.exists():
        spec_text = spec_path.read_text()
        spec_sections = [s.strip() for s in re.findall(r'^#{2,6}\s+(.+)$', spec_text, re.MULTILINE)]

        coverage_table = parse_spec_coverage_table(text)
        if coverage_table:
            # Substring match: "Architecture" matches "§Architecture — Package Layout"
            for section in spec_sections:
                covered = any(section in row['spec_section'] for row in coverage_table)
                if not covered:
                    issues.append(f'Spec Coverage: section `{section}` not covered in table')

            plan_data = parse_plan(text)
            # Include both top-level tasks and subtasks for ref matching
            all_slugs = {
                make_task_slug(t['description'])
                for ph in plan_data['phases'] for t in ph['tasks']
            } | {
                make_task_slug(st['description'])
                for ph in plan_data['phases'] for t in ph['tasks']
                for st in t.get('subtasks', [])
            }
            _range_re = re.compile(r'[–—]\d')
            for row in coverage_table:
                for part in [p.strip() for p in row['task_ref'].split(',')]:
                    if _range_re.search(part):  # skip ranges like "2.1–2.12"
                        continue
                    if not re.match(r'^[A-Za-z0-9.]+$', part):  # skip phrases
                        continue
                    if not any(slug.startswith(f'{part}:') or slug == part
                               for slug in all_slugs):
                        issues.append(
                            f'Spec Coverage: task ref `{part}` does not match any plan task'
                        )
        else:
            plan_mentions_spec = (
                'spec.md' in text.lower() or 'Spec:' in text or 'spec §' in text
            )
            if spec_sections and not plan_mentions_spec:
                issues.append(
                    'Plan does not reference spec.md — consider adding '
                    'a `## Spec Coverage` table or `Spec: spec.md §N` citations'
                )

    # 7. Contract validation — producer tasks that cross task boundaries should have Contract: sections
    plan_data = None
    if 'Contract:' in text or 'Consumed by:' in text or 'consumed by' in text.lower():
        plan_data = parse_plan(text)
    if plan_data is None:
        plan_data = parse_plan(text)

    _consumer_re = re.compile(r'consumed\s+by|used\s+by\s+task|called\s+from\s+task', re.IGNORECASE)
    for phase in plan_data['phases']:
        for task in phase['tasks']:
            full_desc = '\n'.join([task['description']] + task.get('body_lines', []) + task.get('extra_lines', []))
            if _consumer_re.search(full_desc) and 'Contract:' not in full_desc and 'contract:' not in full_desc.lower():
                slug = make_task_slug(task['description'])[:60]
                issues.append(f'Task `{slug}` has consumer reference but no Contract: section')

    # 8. Cross-cutting requirement detection
    if spec_path and spec_path.exists():
        spec_text_for_cc = spec_path.read_text()
        _quantifier_re = re.compile(
            r'\b(all\s+(?:commands?|endpoints?|handlers?|modules?|queries|routes?))\s+'
            r'(?:must|should|shall|need\s+to|have\s+to)\s+(.{10,80})',
            re.IGNORECASE,
        )
        for m in _quantifier_re.finditer(spec_text_for_cc):
            requirement = m.group(0).strip()[:80]
            scope_word = m.group(1).strip().lower()  # e.g. "all commands"
            action_text = m.group(2).strip().lower()
            # Extract key terms (identifiers like --verbose, flag names, etc.)
            key_terms = re.findall(r'--[\w-]+|`[^`]+`|\b\w{4,}\b', action_text)
            key_terms = [t.strip('`').lower() for t in key_terms[:5]]

            has_dedicated = False
            for phase in plan_data['phases']:
                for task in phase['tasks']:
                    task_text = (task['description'] + ' ' + ' '.join(task.get('body_lines', []))).lower()
                    # Match if task references the scope ("all commands", "every") AND
                    # mentions at least one key term from the requirement
                    scope_match = any(w in task_text for w in ('all ', 'every ', 'cross-cutting', 'each '))
                    term_match = any(t in task_text for t in key_terms) if key_terms else False
                    if scope_match and term_match:
                        has_dedicated = True
                        break
                if has_dedicated:
                    break
            if not has_dedicated:
                issues.append(f'Cross-cutting requirement has no dedicated task: "{requirement}"')

    # 8b. Parallelism annotation note — advisory only (treeflow defaults to sequential
    #     dispatch; mark [parallel] only for genuinely disjoint tasks).
    for phase in plan_data['phases']:
        if phase.get('is_setup'):
            continue
        tasks = phase.get('tasks', [])
        if len(tasks) >= 3 and not phase.get('is_parallel') and not any(t.get('is_parallel') for t in tasks):
            name = phase.get('name', 'phase')
            notes.append(
                f'Phase "{name}" has {len(tasks)} tasks with no [parallel] markers — '
                f'export will serialize them (fine for sequential default; add [parallel] only for disjoint tasks)'
            )

    # 8c. Phase-size advisory — phases touching >15 files degrade fresh-context review recall
    for phase in plan_data['phases']:
        if phase.get('is_setup'):
            continue
        phase_files: set[str] = set()
        for task in phase.get('tasks', []):
            phase_files.update(_extract_file_paths_from_subtasks(task))
            task_blob = '\n'.join([task['description']] + task.get('body_lines', []) + task.get('extra_lines', []))
            for fm in _SUBTASK_FILE_RE.finditer(task_blob):
                p = fm.group(1)
                if not re.match(r'^[a-z0-9-]+\.[a-z]{2,}/', p) and p != 'spec.md':
                    phase_files.add(p)
        if len(phase_files) > 15:
            name = phase.get('name', 'phase')
            notes.append(
                f'Phase "{name}" declares {len(phase_files)} files (>15) — '
                f'consider splitting so phase diffs stay small for adversarial review'
            )

    # 8d. Normative STE-lite advisory — vague wording or trailing `unless` on ACs/contracts/invariants
    notes.extend(lint_normative_prose(text))

    # 9. Remaining annotations
    annotations = parse_annotations(filepath)
    if annotations:
        issues.append(f'{len(annotations)} unaddressed annotation(s) remaining')

    if not issues:
        print(f'PASS — {filepath.name} looks clean')
        if notes:
            print('\nAdvisory notes:')
            for note in notes:
                print(f'  ℹ {note}')
        return 0

    print(f'{len(issues)} issue(s) in {filepath.name}:\n')
    for issue in issues:
        print(f'  ✗ {issue}')
    if notes:
        print('\nAdvisory notes:')
        for note in notes:
            print(f'  ℹ {note}')
    return 1

def cmd_lint_cross(args: list[str]) -> int:
    if not args:
        print('Usage: sculptor lint-cross <idea-dir>')
        return 1

    idea_dir = Path(args[0])
    if not idea_dir.is_dir():
        print(f'Directory not found: {idea_dir}')
        return 1

    issues = []

    # Collect all markdown files
    md_files = list(idea_dir.glob('*.md'))

    # 1. Appendix link resolution
    appendix_link_re = re.compile(r'\[([^\]]*)\]\((appendix-[^)]+\.md)\)')
    for md_file in md_files:
        text = md_file.read_text()
        for match in appendix_link_re.finditer(text):
            target = match.group(2)
            target_path = idea_dir / target
            if not target_path.exists():
                issues.append(
                    f'{md_file.name}: broken appendix link `{target}`'
                )

    # 2. Spec type coverage in plan
    spec_path = idea_dir / 'spec.md'
    plan_path = idea_dir / 'plan.md'

    if spec_path.exists() and plan_path.exists():
        spec_text = spec_path.read_text()
        plan_text = plan_path.read_text()

        # Skip type coverage when plan has an explicit Spec Coverage table —
        # section-level coverage already accounts for all types within those sections.
        if '## Spec Coverage' not in plan_text:
            spec_types = extract_type_names(
                '\n'.join(extract_code_blocks(spec_text))
            )
            for tname in sorted(spec_types):
                if tname not in plan_text:
                    issues.append(
                        f'Spec type `{tname}` not referenced in plan.md'
                    )

        # 3. Cross-reference consistency — Spec: spec.md §X citations
        spec_sections = [
            s.strip() for s in re.findall(r'^#{2,6}\s+(.+)$', spec_text, re.MULTILINE)
        ]
        spec_refs = re.findall(r'[Ss]pec(?::\s*spec\.md)?\s*§\s*(.+?)(?:\s*[—\-–]|$)', plan_text)
        for ref in spec_refs:
            ref_clean = ref.strip()
            if not any(ref_clean in s or s in ref_clean for s in spec_sections):
                issues.append(
                    f'Plan references `Spec §{ref_clean}` but no matching '
                    f'section in spec.md'
                )

    # 4. Glossary _Avoid_ synonym enforcement across spec.md and plan.md prose
    glossary_path = idea_dir / 'glossary.md'
    if glossary_path.exists():
        avoid_entries = parse_glossary_avoid(glossary_path.read_text())
        for doc_name in ('spec.md', 'plan.md'):
            doc_path = idea_dir / doc_name
            if not doc_path.exists():
                continue
            prose_lines = list(_iter_prose_lines(doc_path.read_text()))
            for avoid_term, canonical in avoid_entries:
                pattern = re.compile(
                    rf'(?<![\w/-]){re.escape(avoid_term)}(?![\w/-])',
                    re.IGNORECASE,
                )
                hit_lines = [
                    f'L{ln}' for ln, line in prose_lines if pattern.search(line)
                ]
                if hit_lines:
                    shown = ', '.join(hit_lines[:5])
                    extra = f' (+{len(hit_lines) - 5} more)' if len(hit_lines) > 5 else ''
                    issues.append(
                        f'{doc_name} {shown}{extra}: glossary _Avoid_ term '
                        f'"{avoid_term}" — use "{canonical}"'
                    )

    if not issues:
        print(f'PASS — cross-document checks clean in {idea_dir.name}/')
        return 0

    print(f'{len(issues)} cross-document issue(s) in {idea_dir.name}/:\n')
    for issue in issues:
        print(f'  ✗ {issue}')
    return 1


## ── Plan parser (shared by lint-plan and export-beads) ──────────────────────


TASK_RE = re.compile(r'^- \[ \] (.+)')
SUBTASK_RE = re.compile(r'^  - \[ \] (.+)')
AC_RE = re.compile(r'^\s+- AC:\s*(.*)')
PHASE_RE = re.compile(r'^## (Phase \d+:\s*.+?|Setup)(\s+\[.*\])?$')


def parse_plan(text: str) -> dict:
    """Parse plan.md into structured phases, tasks, sub-tasks."""
    lines = text.splitlines()

    # Extract title
    title = ''
    for line in lines:
        m = re.match(r'^# (?:Implementation Plan:\s*)?(.*)', line)
        if m:
            title = m.group(1).strip()
            break

    phases: list[dict] = []
    current_phase: dict | None = None
    current_task: dict | None = None
    current_subtask: dict | None = None

    # Track non-phase sections
    in_invariants = False
    in_deps = False
    in_risks = False
    invariants_lines: list[str] = []
    deps_lines: list[str] = []
    risks_lines: list[str] = []

    for line in lines:
        # Detect section boundaries
        if line.startswith('## Cross-worker Invariants') or line.startswith('## Cross-Worker Invariants'):
            in_invariants = True
            in_deps = in_risks = False
            current_phase = None
            continue
        if line.startswith('## Dependencies'):
            in_deps = True
            in_invariants = in_risks = False
            current_phase = None
            continue
        if line.startswith('## Risks'):
            in_risks = True
            in_invariants = in_deps = False
            current_phase = None
            continue

        if in_invariants:
            if line.startswith('## ') and not line.startswith('## Cross'):
                in_invariants = False
            else:
                invariants_lines.append(line)
                continue
        if in_deps:
            if line.startswith('## '):
                in_deps = False
            else:
                deps_lines.append(line)
                continue
        if in_risks:
            if line.startswith('## '):
                in_risks = False
            else:
                risks_lines.append(line)
                continue

        # Phase headings
        phase_match = PHASE_RE.match(line)
        if phase_match:
            markers_str = phase_match.group(2) or ''
            is_parallel = '[parallel]' in markers_str.lower()
            is_setup = phase_match.group(1).strip() == 'Setup'
            phase_name = phase_match.group(1).strip()

            current_phase = {
                'name': phase_name,
                'is_setup': is_setup,
                'is_parallel': is_parallel,
                'tasks': [],
            }
            phases.append(current_phase)
            current_task = None
            current_subtask = None
            continue

        if current_phase is None:
            continue

        # Top-level tasks
        task_match = TASK_RE.match(line)
        if task_match:
            desc = task_match.group(1).strip()
            is_tdd = '[TDD]' in desc or '[tdd]' in desc
            current_task = {
                'description': desc,
                'ac': [],
                'subtasks': [],
                'is_tdd': is_tdd,
                'is_parallel': '[parallel]' in desc.lower(),
                'extra_lines': [],
                'body_lines': [],
            }
            current_phase['tasks'].append(current_task)
            current_subtask = None
            continue

        # Sub-tasks
        subtask_match = SUBTASK_RE.match(line)
        if subtask_match and current_task is not None:
            desc = subtask_match.group(1).strip()
            current_subtask = {
                'description': desc,
                'ac': [],
                'extra_lines': [],
                'body_lines': [],
            }
            current_task['subtasks'].append(current_subtask)
            continue

        # AC lines
        ac_match = AC_RE.match(line)
        if ac_match:
            ac_text = ac_match.group(1).strip()
            if current_subtask is not None:
                current_subtask['ac'].append(ac_text)
            elif current_task is not None:
                current_task['ac'].append(ac_text)
            continue

        # Extra description lines (indented bullet points under tasks/subtasks)
        if current_task is not None and line.startswith('    ') and line.strip():
            stripped = line.strip()
            if stripped.startswith('- ') and not stripped.startswith('- [ ]'):
                if current_subtask is not None:
                    current_subtask['extra_lines'].append(stripped)
                else:
                    current_task['extra_lines'].append(stripped)
                continue

        # Body text: any other non-blank line under the current task/subtask
        if current_task is not None and line.strip() and not line.startswith('## '):
            target = current_subtask if current_subtask else current_task
            target['body_lines'].append(line.rstrip())

    # Scan body_lines for "TDD recommended" (not just [TDD] in title)
    for phase in phases:
        for task in phase['tasks']:
            if not task['is_tdd'] and any('tdd recommended' in bl.lower() for bl in task.get('body_lines', [])):
                task['is_tdd'] = True

    return {
        'title': title,
        'phases': phases,
        'invariants': '\n'.join(invariants_lines).strip(),
        'dependencies': '\n'.join(deps_lines).strip(),
        'risks': '\n'.join(risks_lines).strip(),
    }


def make_task_slug(desc: str) -> str:
    """Readable slug from a task description, used as title in plan.md and graph nodes."""
    cleaned = re.sub(r'\*\*`?|`?\*\*|`', '', desc)
    cleaned = re.sub(r'^src/\S+\s*—?\s*', '', cleaned)
    cleaned = cleaned.replace('"', "'")
    cleaned = cleaned.strip()
    return cleaned if cleaned else desc.strip()[:80]


def read_idea_description(idea_dir: Path) -> str:
    """Extract problem + solution from idea.md for the epic description.
    Falls back to first paragraph of spec.md if idea.md is missing."""
    idea_path = idea_dir / 'idea.md'
    if idea_path.exists():
        text = idea_path.read_text()
        sections: list[str] = []
        capture = False

        for line in text.splitlines():
            if line.startswith('## Problem') or line.startswith('## Solution'):
                capture = True
                continue
            if line.startswith('## ') and capture:
                capture = False
                continue
            if capture:
                sections.append(line)

        result = '\n'.join(sections).strip()
        if result:
            return result

    spec_path = idea_dir / 'spec.md'
    if spec_path.exists():
        lines = spec_path.read_text().splitlines()
        para: list[str] = []
        started = False
        for line in lines:
            if not started and line.startswith('# '):
                continue
            if not started and not line.strip():
                continue
            if not started and line.strip():
                started = True
            if started:
                if not line.strip() and para:
                    break
                if line.strip():
                    para.append(line)
        result = '\n'.join(para).strip()
        if result:
            return result

    return ''


_SUBTASK_FILE_RE = re.compile(r'`([a-zA-Z0-9_/.=-]+\.[a-zA-Z0-9]{1,10})`')


def _extract_file_paths_from_subtasks(task: dict) -> list[str]:
    """Extract file paths from subtask descriptions for Files: annotation.

    Looks for backtick-wrapped paths like `config.go`, `engine.go`,
    `internal/config/config.go` in subtask description text.
    Also checks the task description for a directory prefix like
    `internal/config/` to qualify bare filenames.
    """
    dir_prefix = ''
    desc = task.get('description', '')
    m = re.search(r'`((?:[a-zA-Z0-9_-]+/)+)`', desc)
    if m:
        dir_prefix = m.group(1)

    paths: list[str] = []
    seen: set[str] = set()
    for st in task.get('subtasks', []):
        for fm in _SUBTASK_FILE_RE.finditer(st['description']):
            p = fm.group(1)
            if '/' in p:
                qualified = p
            elif dir_prefix:
                qualified = dir_prefix + p
            else:
                qualified = p
            if qualified in seen:
                continue
            if re.match(r'^[a-z0-9-]+\.[a-z]{2,}/', qualified):
                continue
            seen.add(qualified)
            paths.append(qualified)
    return paths


def _parse_contract_symbol(raw: str) -> str:
    """Normalize a backticked contract snippet into a greppable symbol name."""
    s = raw.strip()
    if s.startswith('--'):
        return s.split()[0]
    s = re.sub(r'^(?:fn|func|def|class|struct|type|interface|const|let|var|export)\s+', '', s)
    s = s.split('(', 1)[0].strip()
    # Take trailing identifier if qualified like pkg.Func or Type::method -> keep symbol
    m = re.match(r'^[A-Za-z_][\w.-]*$', s)
    return m.group(0) if m else ''


def extract_contracts(plan_text: str, plan: dict) -> dict:
    """Compile deterministic .beads/contracts.json from plan.md markdown sections.

    Reads:
      - `## Interface Contracts` table (| Producer Task | Consumer Task | Contract |)
        -> must_define + must_consume (min_prod_files: 2)
      - `## Cross-worker Invariants` lines matching `BANNED \`pattern\` [in \`path/\`]`
        -> must_not_exist under phase "all"
    """
    # Build task-ref -> phase-id lookup
    phase_map: dict[str, str] = {}
    non_setup = 0
    for phase in plan.get('phases', []):
        if phase.get('is_setup'):
            continue
        non_setup += 1
        pid = f'phase-{non_setup}'
        for ti, task in enumerate(phase.get('tasks', []), 1):
            slug = make_task_slug(task['description']).lower()
            phase_map[slug] = pid
            phase_map[f'task {ti}'] = pid
            phase_map[f'{non_setup}.{ti}'] = pid
            m_num = re.match(r'^(?:task\s+)?(\d+(?:\.\d+)?)', slug)
            if m_num:
                phase_map[f'task {m_num.group(1)}'] = pid
                phase_map[m_num.group(1)] = pid

    phase_reqs: dict[str, list[dict]] = {}

    # 1. Parse ## Interface Contracts markdown table
    lines = plan_text.splitlines()
    in_ic = False
    ic_idx = 0
    for line in lines:
        if re.match(r'^##\s+Interface Contracts\b', line, re.IGNORECASE):
            in_ic = True
            continue
        if in_ic and line.startswith('## '):
            in_ic = False
            continue
        if not in_ic or not line.strip().startswith('|'):
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) < 3:
            continue
        if cells[0].lower().startswith('producer') or all(set(c) <= set('-: ') for c in cells):
            continue
        producer_cell, _consumer_cell, contract_cell = cells[0], cells[1], cells[2]
        symbols: list[str] = []
        for bm in re.finditer(r'`([^`]+)`', contract_cell):
            sym = _parse_contract_symbol(bm.group(1))
            if sym and sym not in symbols:
                symbols.append(sym)
        if not symbols:
            continue
        # Resolve phase from producer cell
        p_lower = producer_cell.lower()
        target_phase = 'all'
        for key, pid in phase_map.items():
            if key in p_lower:
                target_phase = pid
                break
        ic_idx += 1
        phase_reqs.setdefault(target_phase, []).append({
            'id': f'IC-{ic_idx}',
            'must_define': symbols,
            'must_consume': [{'symbol': s, 'min_prod_files': 2} for s in symbols],
        })

    # 2. Parse BANNED patterns from ## Cross-worker Invariants
    invariants_text = plan.get('invariants', '') or ''
    inv_idx = 0
    _banned_re = re.compile(
        r'\bBANNED:?\s+`([^`]+)`(?:\s+in\s+`([^`]+)`)?',
        re.IGNORECASE,
    )
    for m in _banned_re.finditer(invariants_text):
        pattern = m.group(1).strip()
        path = (m.group(2) or '').strip()
        if not pattern:
            continue
        inv_idx += 1
        entry: dict = {'pattern': pattern}
        if path:
            entry['paths'] = [path]
        phase_reqs.setdefault('all', []).append({
            'id': f'INV-{inv_idx}',
            'must_not_exist': [entry],
        })

    phases_out = [
        {'id': pid, 'requirements': reqs}
        for pid, reqs in phase_reqs.items()
        if reqs
    ]
    return {'phases': phases_out}


_EDGE_CASE_ACS = [
    'Command/query returns valid output when the store/database is empty (no crash, no null where array expected)',
    'Returns appropriate error when required parameters are missing',
    'Returns empty collection (not null) when no data matches',
]

_COMMAND_INDICATORS = re.compile(
    r'\b(command|CLI|endpoint|handler|route|query|api)\b', re.IGNORECASE
)


def generate_graph_plan(
    plan: dict,
    epic_description: str,
    deps_txt: str | None = None,
    spec_coverage: list[dict] | None = None,
) -> dict:
    """Generate a bd create --graph JSON plan with symbolic keys and edges."""
    nodes: list[dict] = []
    edges: list[dict] = []

    epic_node: dict = {
        'key': 'epic',
        'title': f'Goal: {plan["title"]}',
        'type': 'epic',
        'priority': 0,
    }
    if epic_description:
        epic_node['description'] = epic_description
    if plan['risks']:
        epic_node['design'] = f'**Risks:**\n{plan["risks"]}'
    if spec_coverage:
        epic_node['notes'] = 'Spec Coverage:\n' + '\n'.join(
            f'- {row["spec_section"]} → {row["task_ref"]}' for row in spec_coverage
        )
    nodes.append(epic_node)

    slug_to_key: dict[str, str] = {}
    task_parallel: dict[str, bool] = {}
    all_tasks: list[tuple[int, int, str, dict]] = []

    # Map phase list index → user-facing phase number (non-setup phases count from 1)
    phase_num: dict[int, int] = {}
    non_setup_count = 0
    for pi, phase in enumerate(plan['phases']):
        if phase['is_setup']:
            phase_num[pi] = 0
        else:
            non_setup_count += 1
            phase_num[pi] = non_setup_count

    for pi, phase in enumerate(plan['phases']):
        for ti, task in enumerate(phase['tasks']):
            key = f'setup.{ti + 1}' if phase['is_setup'] else f'{phase_num[pi]}.{ti + 1}'
            slug = make_task_slug(task['description'])
            slug_to_key[slug] = key
            task_parallel[slug] = task.get('is_parallel', False)
            all_tasks.append((pi, ti, slug, phase))

            desc_parts = [task['description']]
            if task.get('body_lines'):
                desc_parts.append('')
                desc_parts.extend(task['body_lines'])
            if task['extra_lines']:
                desc_parts.append('')
                desc_parts.extend(task['extra_lines'])
            if task['subtasks']:
                desc_parts.append('')
                desc_parts.append('Sub-tasks:')
                for st in task['subtasks']:
                    desc_parts.append(f'- {st["description"]}')
                    for el in st.get('extra_lines', []):
                        desc_parts.append(f'  {el}')
                    for bl in st.get('body_lines', []):
                        desc_parts.append(f'  {bl.strip()}')

            # Synthesize Files: annotation from subtask paths
            file_paths = _extract_file_paths_from_subtasks(task)
            if file_paths:
                desc_parts.append('')
                desc_parts.append(f'Files (new): {", ".join(file_paths)}')

            ac_lines = list(task['ac'])
            for st in task['subtasks']:
                ac_lines.extend(st['ac'])

            # Edge-case AC injection for command/API/query tasks
            full_task_text = task['description'] + ' ' + ' '.join(task.get('body_lines', []))
            is_integration = 'integration test' in task['description'].lower() or '[integration]' in task['description'].lower()
            if _COMMAND_INDICATORS.search(full_task_text) and not is_integration:
                existing_ac_text = ' '.join(ac_lines).lower()
                for edge_ac in _EDGE_CASE_ACS:
                    if edge_ac.split('(')[0].lower().strip() not in existing_ac_text:
                        ac_lines.append(edge_ac)

            labels = []
            if phase['is_parallel']:
                labels.append('parallel')
            if task['is_tdd']:
                labels.append('tdd')
            if phase['is_setup']:
                labels.append('setup')

            node: dict = {
                'key': key,
                'title': slug,
                'type': 'task',
                'priority': 1 if phase['is_setup'] else 2,
                'parent_key': 'epic',
                'description': '\n'.join(desc_parts),
            }
            if ac_lines:
                node['acceptance_criteria'] = '\n'.join(f'- {ac}' for ac in ac_lines)
            if labels:
                node['labels'] = labels
            nodes.append(node)

    # Auto-generate integration test beads at phase boundaries
    phase_task_keys: dict[int, list[str]] = {}
    for pi, phase in enumerate(plan['phases']):
        if phase['is_setup']:
            continue
        keys_in_phase = []
        for ti, task in enumerate(phase['tasks']):
            key = f'{phase_num[pi]}.{ti + 1}'
            keys_in_phase.append(key)
        phase_task_keys[pi] = keys_in_phase

    for pi, phase in enumerate(plan['phases']):
        if phase['is_setup']:
            continue
        # Skip if phase already has an integration test task
        has_integration = any(
            'integration test' in t['description'].lower() or '[integration]' in t['description'].lower()
            for t in phase['tasks']
        )
        if has_integration:
            continue
        keys_in_phase = phase_task_keys.get(pi, [])
        if len(keys_in_phase) < 2:
            continue

        pnum = phase_num[pi]
        integ_key = f'{pnum}.integ'
        task_titles = [make_task_slug(t['description']) for t in phase['tasks']]
        integ_desc = (
            f'Integration test for {phase["name"]}.\n'
            f'Verify that tasks in this phase compose correctly:\n'
            + '\n'.join(f'- {t}' for t in task_titles)
        )
        integ_ac = (
            f'- Integration test exercises cross-task interactions from {phase["name"]}\n'
            f'- Test against live APIs/DBs/services — do not mock'
        )
        integ_node = {
            'key': integ_key,
            'title': f'Integration test — {phase["name"]}',
            'type': 'task',
            'priority': 2,
            'parent_key': 'epic',
            'description': integ_desc,
            'acceptance_criteria': integ_ac,
            'labels': ['integration', 'optional'],
        }
        nodes.append(integ_node)
        slug_to_key[f'Integration test — {phase["name"]}'] = integ_key
        # Integration test depends on all tasks in its phase
        for dep_key in keys_in_phase:
            edges.append({'from_key': integ_key, 'to_key': dep_key, 'type': 'blocks'})

    # Build edges — use deps_txt when available, otherwise fall back to phase-level inference
    if deps_txt is not None:
        edges = parse_deps_txt(deps_txt, slug_to_key)
    else:
        phase_task_map: dict[int, list[tuple[int, str]]] = {}
        for pi, phase in enumerate(plan['phases']):
            phase_task_map[pi] = []
            for ti, task in enumerate(phase['tasks']):
                phase_task_map[pi].append((ti, make_task_slug(task['description'])))

        explicit_deps = parse_dependency_section(plan.get('dependencies', ''), plan['phases'])

        setup_slugs = [slug for _, _, slug, ph in all_tasks if ph['is_setup']]
        first_non_setup = [(pi, ti, slug, ph) for pi, ti, slug, ph in all_tasks if not ph['is_setup']]
        if setup_slugs and first_non_setup:
            first_phase_idx = first_non_setup[0][0]
            setup_target_indices = {first_phase_idx}
            if explicit_deps is not None:
                for pi_key, dep_list in explicit_deps.items():
                    if dep_list == []:
                        setup_target_indices.add(pi_key)
            for ss in setup_slugs:
                for stt_slug in [s for p, _, s, ph in all_tasks if p in setup_target_indices and not ph['is_setup']]:
                    if ss in slug_to_key and stt_slug in slug_to_key:
                        edges.append({'from_key': slug_to_key[stt_slug], 'to_key': slug_to_key[ss], 'type': 'blocks'})

        prev_phase_idx = -1
        prev_phase_last_slugs: list[str] = []

        for pi, phase in enumerate(plan['phases']):
            if phase['is_setup']:
                continue
            phase_tasks = phase_task_map.get(pi, [])
            if not phase_tasks:
                continue

            def _add_cross_edges(from_slugs: list[str], to_slugs: list[str]) -> None:
                for fs in from_slugs:
                    for ts in to_slugs:
                        if fs in slug_to_key and ts in slug_to_key:
                            edges.append({'from_key': slug_to_key[ts], 'to_key': slug_to_key[fs], 'type': 'blocks'})

            def _first_slugs_for_phase(pt: list[tuple[int, str]], par: bool) -> list[str]:
                return [s for _, s in pt] if par else [pt[0][1]]

            if explicit_deps is not None:
                dep_phase_indices = explicit_deps.get(pi)
                if dep_phase_indices is None:
                    if prev_phase_last_slugs:
                        is_par = phase['is_parallel'] or plan['phases'][prev_phase_idx]['is_parallel']
                        _add_cross_edges(prev_phase_last_slugs, _first_slugs_for_phase(phase_tasks, is_par))
                elif dep_phase_indices:
                    for dep_pi in dep_phase_indices:
                        dep_tasks = phase_task_map.get(dep_pi, [])
                        if not dep_tasks:
                            continue
                        dep_phase = plan['phases'][dep_pi]
                        dep_last = [s for _, s in dep_tasks] if dep_phase['is_parallel'] else [dep_tasks[-1][1]]
                        _add_cross_edges(dep_last, _first_slugs_for_phase(phase_tasks, phase['is_parallel']))
            else:
                if prev_phase_last_slugs and phase_tasks:
                    is_par = phase['is_parallel'] or plan['phases'][prev_phase_idx]['is_parallel']
                    _add_cross_edges(prev_phase_last_slugs, _first_slugs_for_phase(phase_tasks, is_par))

            if not phase['is_parallel'] and len(phase_tasks) > 1:
                last_seq_slug = None
                pending_parallel: list[str] = []
                for i in range(len(phase_tasks)):
                    slug = phase_tasks[i][1]
                    if task_parallel.get(slug, False):
                        dep = last_seq_slug or (phase_tasks[0][1] if i > 0 else None)
                        if dep and dep in slug_to_key and slug in slug_to_key:
                            edges.append({'from_key': slug_to_key[slug], 'to_key': slug_to_key[dep], 'type': 'blocks'})
                        pending_parallel.append(slug)
                    else:
                        if pending_parallel:
                            for par_slug in pending_parallel:
                                if par_slug in slug_to_key and slug in slug_to_key:
                                    edges.append({'from_key': slug_to_key[slug], 'to_key': slug_to_key[par_slug], 'type': 'blocks'})
                            pending_parallel = []
                        elif last_seq_slug and last_seq_slug in slug_to_key and slug in slug_to_key:
                            edges.append({'from_key': slug_to_key[slug], 'to_key': slug_to_key[last_seq_slug], 'type': 'blocks'})
                        last_seq_slug = slug

            prev_phase_idx = pi
            if phase['is_parallel']:
                prev_phase_last_slugs = [s for _, s in phase_tasks]
            else:
                prev_phase_last_slugs = [phase_tasks[-1][1]] if phase_tasks else []

    return {'nodes': nodes, 'edges': edges}


def parse_dependency_section(deps_text: str, phases: list[dict]) -> dict[int, list[int]] | None:
    """Parse '## Dependencies' text into explicit phase dependency map.

    Returns {phase_idx: [depends_on_phase_idx, ...]} or None if unparseable
    (caller falls back to linear chain).
    """
    if not deps_text or deps_text.strip().lower() in ('none', ''):
        return None

    phase_idx_by_num: dict[int, int] = {}
    for i, phase in enumerate(phases):
        m = re.match(r'Phase\s+(\d+)', phase['name'])
        if m:
            phase_idx_by_num[int(m.group(1))] = i

    if not phase_idx_by_num:
        return None

    result: dict[int, list[int]] = {}
    found_any = False

    for line in deps_text.splitlines():
        line = line.strip().lstrip('- ')
        if not line:
            continue

        # "Phase N depends on Phase M" or "Phase N depends on Phases M, O, and P"
        m = re.match(r'Phase\s+(\d+)\b.*?depends on\s+(.*)', line, re.IGNORECASE)
        if m:
            src_num = int(m.group(1))
            if src_num not in phase_idx_by_num:
                continue
            src_idx = phase_idx_by_num[src_num]
            rest = m.group(2).strip()

            if 'all preceding' in rest.lower():
                result[src_idx] = [phase_idx_by_num[n] for n in sorted(phase_idx_by_num) if n < src_num]
                found_any = True
                continue

            dep_nums = [int(x) for x in re.findall(r'\d+', rest)]
            dep_indices = [phase_idx_by_num[n] for n in dep_nums if n in phase_idx_by_num]
            if dep_indices:
                result[src_idx] = dep_indices
                found_any = True
            continue

        # "Phase N has no (internal) dependencies"
        m = re.match(r'Phase\s+(\d+)\b.*?has no\s+(?:internal\s+)?dependenc', line, re.IGNORECASE)
        if m:
            src_num = int(m.group(1))
            if src_num in phase_idx_by_num:
                result[phase_idx_by_num[src_num]] = []
                found_any = True
            continue

    if not found_any:
        return None

    # Phases not mentioned: fall back to "blocked by previous phase"
    all_phase_nums = sorted(phase_idx_by_num.keys())
    for i, num in enumerate(all_phase_nums):
        idx = phase_idx_by_num[num]
        if idx not in result and i > 0:
            prev_idx = phase_idx_by_num[all_phase_nums[i - 1]]
            result[idx] = [prev_idx]

    return result


def parse_deps_txt(deps_text: str, slug_to_key: dict[str, str]) -> list[dict]:
    """Parse deps.txt into explicit edge list.

    Format: "blocker title" blocks "blocked title"
    Returns [{'from_key': ..., 'to_key': ..., 'type': 'blocks'}]
    """
    edges: list[dict] = []
    line_re = re.compile(r'"(.+?)"\s+blocks\s+"(.+?)"')

    def _resolve(title: str) -> str | None:
        slug = make_task_slug(title)
        if slug in slug_to_key:
            return slug_to_key[slug]
        for s, k in slug_to_key.items():
            if slug in s or s in slug:
                return k
        return None

    for line in deps_text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        m = line_re.match(line)
        if not m:
            continue
        from_title, to_title = m.group(1), m.group(2)
        from_key = _resolve(from_title)
        to_key = _resolve(to_title)
        if from_key and to_key:
            edges.append({'from_key': to_key, 'to_key': from_key, 'type': 'blocks'})
        else:
            parts = []
            if not from_key:
                parts.append(f'from="{from_title[:60]}"')
            if not to_key:
                parts.append(f'to="{to_title[:60]}"')
            print(f'  warning: unresolved dep — {", ".join(parts)}', file=sys.stderr)

    seen: set[tuple[str, str]] = set()
    deduped: list[dict] = []
    for e in edges:
        pair = (e['from_key'], e['to_key'])
        if pair not in seen:
            seen.add(pair)
            deduped.append(e)
    return deduped


def cmd_export_beads(args: list[str]) -> int:
    run_mode = '--run' in args
    dry_run = '--dry-run' in args
    filtered_args = [a for a in args if a not in ('--run', '--dry-run')]

    if not filtered_args:
        print('Usage: sculptor export-beads <idea-dir> [--run] [--dry-run]')
        return 1

    idea_dir = Path(filtered_args[0])
    plan_path = idea_dir / 'plan.md'

    if not plan_path.exists():
        print(f'plan.md not found in {idea_dir}')
        return 1

    plan = parse_plan(plan_path.read_text())
    if not plan['phases']:
        print('No phases found in plan.md — nothing to export')
        return 1

    epic_desc = read_idea_description(idea_dir)

    deps_txt = None
    for deps_candidate in [idea_dir / 'deps.txt', idea_dir / '.beads' / 'deps.txt']:
        if deps_candidate.exists():
            deps_txt = deps_candidate.read_text()
            print(f'Using deps from {deps_candidate.relative_to(idea_dir)}')
            break

    # Parse spec coverage matrix if spec.md exists
    spec_cov = None
    spec_path = idea_dir / 'spec.md'
    if spec_path.exists():
        plan_text = plan_path.read_text()
        spec_cov = parse_spec_coverage_table(plan_text) or None

    graph = generate_graph_plan(plan, epic_desc, deps_txt=deps_txt, spec_coverage=spec_cov)

    beads_dir = idea_dir / '.beads'
    beads_dir.mkdir(exist_ok=True)

    graph_out = beads_dir / 'beads-graph.jsonl'
    graph_out.write_text(json.dumps(graph, indent=2) + '\n')

    if plan['invariants']:
        inv_out = beads_dir / 'invariants.md'
        inv_out.write_text(f'# Cross-worker Invariants\n\n{plan["invariants"]}\n')

    contracts = extract_contracts(plan_path.read_text(), plan)
    contracts_out = None
    if contracts.get('phases'):
        contracts_out = beads_dir / 'contracts.json'
        contracts_out.write_text(json.dumps(contracts, indent=2) + '\n')

    travel_files = []
    # spec.md travels so `Spec: spec.md §…` citations in beads resolve in the
    # destination repo and treeflow's spec-trace has a spec of record.
    for name in ('spec.md', 'glossary.md', 'decision-tree.md'):
        src = idea_dir / name
        if src.exists():
            (beads_dir / name).write_text(src.read_text())
            travel_files.append(name)

    task_count = sum(len(ph['tasks']) for ph in plan['phases'])
    subtask_count = sum(
        len(t['subtasks']) for ph in plan['phases'] for t in ph['tasks']
    )
    phase_count = len(plan['phases'])
    edge_count = len(graph['edges'])

    print(f'Exported {task_count} tasks ({subtask_count} sub-tasks) '
          f'across {phase_count} phases, {edge_count} dependency edges:\n')
    print(f'  {graph_out.relative_to(idea_dir)}  — bd create --graph input')
    if plan['invariants']:
        print(f'  .beads/invariants.md — cross-worker invariants')
    if contracts_out:
        print(f'  .beads/contracts.json — machine-verifiable phase contracts')
    travel_labels = {'spec.md': 'technical spec (spec-trace reference)',
                     'glossary.md': 'shared domain glossary',
                     'decision-tree.md': 'design decisions and rationale'}
    for name in travel_files:
        print(f'  .beads/{name} — {travel_labels[name]}')

    if not run_mode:
        print(f'\nNext steps:')
        print(f'  bd create --graph {graph_out} --json')
        print(f'  # Or use treeflow:')
        print(f'  python3 .beads/tf.py import-graph {graph_out}')
        return 0

    if dry_run:
        print(f'\n--dry-run: validating graph...')
        result = subprocess.run(
            ['bd', 'create', '--graph', str(graph_out), '--dry-run', '--json'],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            print(f'  Validation failed: {result.stderr.strip()[:200]}')
            return 1
        print(f'  Graph is valid')
        return 0

    print(f'\nCreating beads via bd create --graph...')
    result = subprocess.run(
        ['bd', 'create', '--graph', str(graph_out), '--json'],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(f'  Failed: {result.stderr.strip()[:200]}')
        return 1

    try:
        created = json.loads(result.stdout)
        ids = created.get('ids', {})
    except (json.JSONDecodeError, AttributeError):
        ids = {}

    print(f'  Created {len(ids)} issues (epic + {len(ids) - 1} tasks)')

    mapping_out = beads_dir / 'id-map.json'
    mapping_out.write_text(json.dumps(ids, indent=2) + '\n')
    print(f'  ID mapping saved to {mapping_out.relative_to(idea_dir)}')

    epic_id = ids.get('epic', '')
    if epic_id:
        print(f'\n  Epic: {epic_id}')

    return 0


def cmd_report(args: list[str]) -> int:
    since = 'HEAD'
    round_no: int | None = None
    positional: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == '--since' and i + 1 < len(args):
            since = args[i + 1]
            i += 2
            continue
        if a == '--round' and i + 1 < len(args):
            try:
                round_no = int(args[i + 1])
            except ValueError:
                pass
            i += 2
            continue
        positional.append(a)
        i += 1

    if not positional:
        print('Usage: sculptor report <file.md> [--round N] [--since <ref>]')
        return 1

    filepath = Path(positional[0])
    if not filepath.exists():
        print(f'File not found: {filepath}')
        return 1

    cwd, name = filepath.parent, filepath.name
    if round_no is None:
        fb = cwd / 'feedback'
        existing = sorted(fb.glob('round-*.md')) if fb.exists() else []
        round_no = len(existing) + 1

    annotations = parse_annotations(filepath)
    print(f'# Round {round_no} resolutions — {name} (baseline {since})')
    print()
    print('_status: addressed / partial / declined / deferred (declined & deferred need a reason)_')
    print()

    if _git_annotatable(cwd, since, name):
        rc, out, _ = _run_git(cwd, 'diff', '--stat', since, '--', name)
        if rc == 0 and out.strip():
            print('Changed (git diff --stat):')
            print('```')
            print(out.rstrip())
            print('```')
            print()

    if not annotations:
        print('_No `>>` comment rows — direct-edit round; summarize the diff above._')
        return 0

    for n, a in enumerate(annotations, 1):
        loc = f'L{a["line"]}-{a["end_line"]}' if a.get('end_line') else f'L{a["line"]}'
        head = f' under "{a["heading"]}"' if a.get('heading') else ''
        print(f'{n}. [ ] {a["text"] or "(marker)"}  ({loc}{head})')

    return 0


COMMANDS = {
    'annotations': cmd_annotations,
    'verify-clean': cmd_verify_clean,
    'report': cmd_report,
    'phase': cmd_phase,
    'lint-spec': cmd_lint_spec,
    'lint-plan': cmd_lint_plan,
    'lint-cross': cmd_lint_cross,
    'export-beads': cmd_export_beads,
}

USAGE = """sculptor — validation tool for sculptor sessions

Usage: sculptor <command> [args]

Commands:
  annotations <file.md> [flags]      Show annotations. Git word-diff when the file is
                                     tracked (context-complete), else in-file >> markers.
                                     Flags: --since <ref>, --no-git, --context N, --json
  verify-clean <file.md>             Verify all in-file >> / fence markers were removed
  report <file.md> [--round N]       Scaffold a round resolution report (annotations + stat)
  phase <idea-dir>                   Detect current session phase
  lint-spec <spec.md>                Lint spec for dead types, path issues, TODOs
  lint-plan <plan.md> [--spec X]     Lint plan for missing AC, sections, spec refs
  lint-cross <idea-dir>              Cross-document lint (appendix links, types, refs)
  export-beads <idea-dir>            Generate .beads/ files (graph, invariants)
  export-beads <idea-dir> --run      Generate files AND run bd create --graph
  export-beads <idea-dir> --dry-run  Validate plan format without creating issues
"""


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help', 'help'):
        print(USAGE)
        return 0

    cmd = sys.argv[1]
    if cmd not in COMMANDS:
        print(f'Unknown command: {cmd}')
        print(USAGE)
        return 1

    return COMMANDS[cmd](sys.argv[2:])


if __name__ == '__main__':
    sys.exit(main())
