# BeadFlow — Execution Loop

For rules, routing, import, and planning, see [SKILL.md](SKILL.md).

## Loop (Red → Green)

Run continuously until no ready issues remain or user input is needed: **CLAIM → RED → GREEN → TEST → VALIDATE-AC → CLOSE**.

### 1. Find Work

```bash
python3 .beads/bf.py ready          # Full scan (filters epics, supplements capped bd ready)
python3 .beads/bf.py ready --fast   # Fast path in tight loops (trusts bd ready directly)
```

If empty, assess state: `bd blocked --json | jq -c && bd list --status=open --limit 500 --json | jq -c`.

### 2. Claim

```bash
bd update <id> --claim --json | jq -c
```

### 3. Red → Green → Test

1. **RED:** Write a failing check (unit test, runnable script, or CLI check) for the bead's acceptance criterion and watch it fail. (If genuinely infeasible — pure config or external-only — write a skipped stub naming what to check.)
   - **Two-sided seams** (parser↔serializer, CSS token↔consumer, emitter↔listener): test both sides together rather than mocking one side.
   - **Guards / suppressions / rollbacks:** add a **negative-boundary** test proving what must *not* be suppressed or overwritten.
2. **GREEN:** Implement the bead until the check passes. Read actual source files for real signatures — task-description signatures are approximate. When fixing a bug or review finding, grep sibling handlers/files in the module and fix the entire class in one pass.
3. **TEST:** Run the build/test command. Use `python3 .beads/bf.py verify --files "f1,f2"` mid-task to preview close checks.
### 4. Commit

```bash
git add <specific-files> && git commit -m "feat: concise description"
```

Never commit `.beads/` files. Never prefix commit messages with `Task N:` or bead IDs.

### 5. Validate AC & Close

Verify every acceptance criterion with observable evidence, then close:

```bash
python3 .beads/bf.py close <id> --files "f1,f2" --summary "Implemented X." \
  --ac-results '[{"ac":"...","passed":true,"evidence":"pytest green"}]'
```

- **Blocking:** uncommitted/untracked files, newly added dead-code markers (`TODO`, `FIXME`, `HACK`, `@ts-ignore`, etc. in diff lines), `Task N:` in commit message, and in `--ac-results`: any `passed: false`, empty `evidence`, or non-zero `exit_code`.
- **Escape hatch:** `--force` skips validation.

### 6. Loop

Back to step 1.

## Handling Outcomes

- **Blocked** (need user decision or external dependency):
  ```bash
  bd update <id> --status blocked --json | jq -c && bd create "Unblock: <what>" -t task -p 1 --deps "<id>" -d "<context + options>" --json | jq -c
  ```
- **Discovered work** (stay on current bead; do NOT `--parent <in-flight-epic>` for out-of-scope follow-ups — open children block epic closure):
  ```bash
  bd create "Found: <thing>" -t task -p 2 --deps "discovered-from:<id>" -d "<what and why>" --json | jq -c
  ```
- **Issue too large:** decompose into subtasks under `--parent <id>`, then close the parent once subtasks cover it.

## Parallel Execution

Reserve sub-agent dispatch for **zero-shared-seam** tasks (or bulk mechanical edits backed by a compiler/linter oracle). Keep cross-cutting runtime/UI/state seams sequential in the main loop — disjoint files still break shared seams.

When `bf.py ready` returns eligible `[parallel]` tasks:
1. **Conflict-check:** `python3 .beads/bf.py conflict-check --beads id1,id2,id3`
   - `safe` — no hard file overlap (`low_risk` = same file, disjoint `[section]` annotations)
   - `conflicts` / `serial` — run sequentially
   - `sibling_roles` — ≥3 beads owning distinct files in one role dir (e.g. `sources/*.py`) without a pinned signature. Land **one interface tracer** first, or pin the exact shared signature before fanning out.
2. **Compiled shared-tree check:** in Go, Rust, C++, or TS project-ref repos sharing one working tree, concurrent edits break each other's builds even on disjoint files. Serialize them — or isolate each sub-agent in its own `git worktree`.
3. **Dispatch** all `safe` beads in a **single turn** (Claude Code: `Agent` with `run_in_background: true`; omp: `task`). Use this sub-agent contract:

```text
Task: {bead_title} ({bead_id})
{bead_description}

Scope: ONLY create/modify these files: {target_files}.
Context: Follow these invariants and glossary terms: {invariants + glossary excerpts}.
Workflow: Work Red -> Green (write failing check first, then implement, then run scoped tests).
Constraints: Do NOT run git commit or touch .beads/. Do NOT edit files outside Scope.
Return JSON/bullets: files changed, 1-line summary, AC results (passed + evidence), any discovered work.
```

4. **Commit & close centrally:** when sub-agents finish, inspect diffs, run the phase/test check, commit each bead's files cleanly (avoids `.git/index.lock` races), and close via `bf.py close`.
5. Execute `serial` beads yourself sequentially.

## Phase Transitions

Discover the project's **strictest gate** once (`.git/hooks/pre-push`, `Makefile` `ci`/`lint`, `.github/workflows/*.yml`) so push-time checks never surprise you at session end.

When all tasks in a phase close:

```bash
python3 .beads/bf.py smoke-test --build-cmd "<strict-gate>" --beads id1,id2 [--spec .beads/spec.md --strict-spec]
```

- `"build": "pass"`, all `wiring` entries `"exists": true`, and `spec_trace.ok` true (no `missing` identifiers or `dead_primitives` with 0 non-test consumers) → proceed.
- `"build": "fail"` or `--strict-spec` exits 1 → fix before starting the next phase.
- **Live-test skip-guard:** any bead hitting a real external service/LLM ("do not mock") must tag its test opt-in (`@pytest.mark.live` + probe-and-skip, Go `//go:build live`, Rust `#[ignore]`) so default offline gates (`-m "not live"`, `-short`) stay fast and spend nothing. Watch for `env_warning` in `smoke-test` when cloud env vars are set.
- **Phase checkpoint:** append the phase's **shipped exported symbols/APIs** and key decisions to `.beads/RESUME.md` so later work (or post-compaction recovery) reuses exact symbols without reimplementing them.
