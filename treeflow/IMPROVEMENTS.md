# TreeFlow Quality & First-Pass Convergence Upgrade Plan

> **Context:** Post-mortem derived from multi-round code review audits (`2.86 → 3.59 → 4.13 → 4.59 → clean` across 4 rounds on a 63-file cross-cutting TypeScript/React + Go epic) and static audit of `treeflow/tf.py`, `SKILL.md`, `SKILL-DISPATCH.md`, and `PLANNING.md`.
> **Goal:** Raise Round-1 handoff quality from ~`3.0 / 5` to **`≥ 4.5 / 5`** in code — language-agnostically — reducing external code review cycles from 3–4 rounds to **0–1**.

---

## 1. Root-Cause Diagnosis: Why TreeFlow Produced `< 4.0 / 5` on Round 1

TreeFlow already solves state coordination (`registry.json`), file-conflict detection (`conflict-check`), and graph validation (`validate-graph`). The quality ceiling came from **six code-level loopholes** in `tf.py` and `SKILL.md`:

| # | Loophole | Exact Location | Observed Failure Mode |
|---|---|---|---|
| 1 | **Parallelism was the default** | `tf.py:289,1517,3320` (`default="parallel"`) | Parallel workers own disjoint files, so `conflict-check` reports `safe`, yet **cross-file seams break silently**: CSS density tokens defined with 0 consumers; theme generator overwriting `rem` with static `px`; parser & mutator disagreeing on `<details>` task indices; virtualizer hardcoding `36px` while density sets `42px`. |
| 2 | **`spec-trace` never fails and miscounts test files as consumers** | `tf.py:3293-3306` (`cmd_spec_trace`) | Always returns `{"ok": true}` even when `missing > 0` or `partial > 0`. Counts `len(matches) >= 2` across *all* files, so a dead primitive (`Text.tsx`) + its unit test (`Text.test.tsx`) falsely scores as `"covered"`. Also ignores CSS custom properties (`--token`) and PascalCase components (`<Text />`). |
| 3 | **`worker-close` AC validation is optional, self-attested, and bypassable via `notify --force`** | `tf.py:451-463`, `SKILL.md:27` | Workers can omit `--ac-results` or self-attest `"passed": true` without command output. If a worker exits without calling `worker-close`, `tf.py notify` silently auto-closes the bead with `--force`, skipping commit & AC checks. |
| 4 | **Blind orchestrator + 1-line summaries** | `SKILL.md` Rules 1 & 4 | Forbidding the orchestrator from inspecting diffs and discarding `<result>` bodies means **no agent holding the full spec ever inspects the real code** before closing beads. Subagents silently shed hard/grindy requirements while reporting "done". |
| 5 | **No mandatory fresh-context adversarial review inside phase gates** | `SKILL.md:242-248` | Independent verification is a post-session recommendation to the human user rather than a blocking step inside `phase-complete`. The user becomes the human `while (score < 4.5)` loop. |
| 6 | **Single-site fixes instead of class-wide sweeps** | `SKILL-DISPATCH.md` (no sibling-sweep step) | Fixing a race or missing guard at the 5 sites cited in a review leaves 12 identical sibling handlers in the same file unguarded — causing another review round. |

---

## 2. Immediate Change Applied: Default Dispatch Mode → `sequential`

`tf.py` (`cmd_init`, `cmd_wave_plan`, argparse `--mode`), `SKILL.md`, `SKILL-DISPATCH.md`, and `test_tf.py` have been updated so **`--mode sequential` is now the default**:

- **`sequential` (new default):** One worker (or one domain-coherent batch) at a time with build/test verification between dispatches. Eliminates cross-file seam drift, compiled-language shared-worktree build interference, and silent interface divergence.
- **`parallel` (explicit opt-in via `--mode parallel`):** Reserve strictly for:
  1. Embarrassingly parallel packages with zero shared runtime/UI seams (e.g., independent adapters behind a pre-landed interface tracer), OR
  2. Mechanical bulk migrations guarded by a **compiler or linter oracle** that fails until every file is migrated.
- **`auto`:** Sequential within each phase; parallel only across truly independent phases.

---

## 3. Code-Enforced Upgrade Roadmap for `treeflow` (`tf.py` v2)

To enforce `≥ 4.5 / 5` quality in code rather than prompt prose, implement the following 6 upgrades in `tf.py` (in priority order):

### Upgrade 1: Hard-Fail `spec-trace --strict` + Non-Test Consumer Verification
**Problem:** `cmd_spec_trace` (`tf.py:3226-3306`) is advisory-only (`"ok": True` unconditionally), misses CSS vars and PascalCase types/components, and counts test files as consumers.

**Concrete changes to `tf.py`:**
1. Add `--strict` flag (enabled by default inside `phase-complete` when a spec or contract manifest exists):
   - Return `"ok": False` and `sys.exit(1)` if `len(missing) > 0` or `len(dead_primitives) > 0`.
2. Separate **production files** from **test files** using language-agnostic exclusion globs (`*_test.*`, `*.test.*`, `*.spec.*`, `test_*.*`, `*/__tests__/*`, `*/tests/*`, configurable via `--test-glob`):
   - A symbol with `prod_files == 1` (defined only, never imported/consumed in another non-test file — even if it has 5 test files!) is classified as `dead_primitive` (hard fail under `--strict`), NOT `"covered"`.
3. Expand identifier extraction to cover:
   - CSS custom properties: `` `(--[a-z][a-z0-9-]+)` `` (must match in `*.css`, `*.scss`, `*.ts`, `*.tsx`, `*.html`)
   - PascalCase components/types/classes cited in backticks: `` `([A-Z][A-Za-z0-9]{2,})` ``
   - Explicit `.beads/contracts.json` manifest (see Upgrade 2) when present, superseding heuristic regex scraping.

### Upgrade 2: Declarative Contract Manifest (`.beads/contracts.json`)
**Problem:** `PLANNING.md` Rules 15–17 (producer→consumer wiring, verbatim identifiers, banned patterns, integration tests) are prose instructions that `tf.py` cannot verify.

**Concrete changes to `tf.py`:**
Support an optional `.beads/contracts.json` (generated by `/sculptor` or Planning Mode) checked by `tf.py contract-check --phase <N>`:
```json
{
  "phases": [
    {
      "id": "phase-1",
      "max_files": 15,
      "strict_gate_cmd": "pnpm typecheck && pnpm lint && pnpm build",
      "live_smoke_cmd": "",
      "requirements": [
        {
          "id": "REQ-1",
          "must_define": ["--row-height-list", "useDensityRowHeight"],
          "must_consume_in_non_test": [
            { "symbol": "--row-height-list", "min_files": 2 }
          ],
          "must_not_exist": [
            { "pattern": "INSERT OR REPLACE", "paths": ["internal/"] }
          ],
          "seam_test_pattern": "density.*rowHeight",
          "negative_test_pattern": "tooltip.*not.*suppress"
        }
      ]
    }
  ]
}
```
`contract-check` exits non-zero if ANY requirement fails `must_define`, `must_consume_in_non_test`, `must_not_exist`, `seam_test_pattern`, `negative_test_pattern`, or `strict_gate_cmd`.

### Upgrade 3: Remove Silent `--force` Auto-Close & Require Verifiable AC Evidence
**Problem:** `cmd_notify` auto-closes beads with `--force` if a worker skips `worker-close`, and `worker-close` treats `--ac-results` as optional free text.

**Concrete changes to `tf.py`:**
1. In `cmd_notify`: when a worker finishes without having closed its bead via `worker-close`, **do NOT auto-close with `--force`**. Instead:
   - Set worker status to `needs_verification` and bead label/status to `needs-verification`.
   - Return `{"ok": false, "action": "verify_and_close", "reason": "worker skipped worker-close"}` so the orchestrator must inspect git status, run the gate command, and explicitly close (or re-dispatch).
2. In `cmd_worker_close`:
   - Make `--ac-results` **required** unless `--no-ac` is explicitly passed for trivial chores.
   - Require each AC item to include `{"ac": "...", "passed": true, "cmd": "...", "exit_code": 0, "evidence": "file:line"}` — reject entries with missing `evidence` or `exit_code != 0`.
   - Escalate dead-code markers (`TODO`, `FIXME`, `@ts-ignore`, `#[allow(dead_code)]`, `noqa: F841`) in **newly added diff lines** (`git diff dispatch_sha..HEAD`) from warnings to **errors** unless `--allow-markers` is passed.

### Upgrade 4: Mandatory Fresh-Context Adversarial Review Inside `phase-complete`
**Problem:** Reviewing 63 files at the end of an epic is expensive and lets Phase-1 seam bugs contaminate Phases 2–5.

**Concrete changes to `tf.py` + `SKILL-DISPATCH.md`:**
1. Add `tf.py review-gate --phase <N> --review-json <path> [--min-score 4.5] [--max-medium 2]`:
   - Validates a structured JSON report produced by a **read-only reviewer subagent spawned with zero worker history** (given only: phase spec/contracts + `git diff <phase_start_sha>..HEAD` + project invariants).
   - Hard-fails (`exit 1`) if:
     - Any phase requirement is `PARTIAL` or `MISSING` in `traceability[]`
     - Any finding has severity `critical` or `high`
     - Count of `medium` findings exceeds `--max-medium`
     - `score < --min-score`
     - `reviewed_sha != current HEAD` (prevents closing on unreviewed post-review edits)
2. Wire `review-gate` as a required precondition of `phase-complete` (unless `--skip-review` is explicitly passed for non-code/docs-only phases).
3. Cap each phase at `≤ 15` modified source files (`max_files` check in `validate-graph` and `phase-complete`) so diffs stay small enough for near-100% reviewer recall.

### Upgrade 5: Automated Class-Wide Sibling Sweep (`tf.py sibling-sweep`)
**Problem:** Remediating a finding at the 1–5 cited locations leaves sibling occurrences in the same file/package broken (e.g., guarding 5 async handlers while leaving 12 others unguarded).

**Concrete changes to `tf.py`:**
1. Require every reviewer finding in `review-phase-N.json` to include a `sibling_pattern` regex (or `null` if genuinely unique) and `scope_paths`.
2. Add `tf.py sibling-sweep --review-json <path>`:
   - Runs `rg`/`grep -n` for every finding's `sibling_pattern` across `scope_paths`.
   - Emits a compact JSON checklist of every matching `file:line` across the subsystem.
   - The fix worker prompt embeds this checklist and requires every match to be marked `fixed` or `not-applicable: <reason>` before `worker-close` accepts the fix.

### Upgrade 6: Seam & Negative-Boundary Test Enforcement
**Problem:** Isolated helper unit tests and SSR-only `renderToStaticMarkup` tests passed while real DOM interactions, keyboard bubbling, and counterpart contracts broke.

**Concrete changes to `PLANNING.md`, `WORKER-PROMPT.md`, and `tf.py`:**
1. Add a `Counterparts:` field to bead descriptions whenever a bead touches a two-sided contract (parser↔serializer, CSS token↔consumer, event emitter↔listener, overlay selector↔sibling overlay).
2. `worker-close` checks that when `Counterparts:` is declared, at least one test file modified in the bead's diff references symbols from **both** sides (seam test), not mocks of one side.
3. Require every guard/suppression/rollback fix bead to declare a `Negative-Boundary:` test assertion (proving what must *not* be suppressed, rolled back, or overwritten).

---

## 4. Implemented Status

All targeted upgrades have been implemented across `treeflow/`, `sculptor/`, and `reviewer/` with refinements from codebase audit:

1. **Sequential dispatch default & doc/linter alignment:** `tf.py` defaults to `--mode sequential`; `SKILL.md` and `SKILL-DISPATCH.md` reconciled; `sculptor lint-plan` downgraded missing `[parallel]` markers from hard error to advisory note and added >15-file phase-size advisories (mirrored in `tf.py validate-graph --max-files`).
2. **Production-aware `spec-trace --strict`:** Separates production vs test files (`--test-glob`), extracts CSS custom properties and PascalCase types/components across broadened extensions, classifies `test_only` separately from `covered`, and hard-fails `--strict` on `missing` / `test_only` without false-failing single-file prod helpers.
3. **Declarative contracts compiled from Sculptor markdown:** `sculptor.py export-beads` compiles `## Interface Contracts` and `BANNED` invariants into `.beads/contracts.json` (single source of truth). `tf.py contract-check` enforces `must_define`, `must_consume`, and `must_not_exist` and runs automatically in `phase-complete`.
4. **Hardened `worker-close` + `notify` + rolling APIs:** `worker-close` resolves workers by bead ownership when `CLAUDE_AGENT_NAME` is unset (fixing `omp`), catches untracked files in fallback mode, rejects newly added dead-code markers in diff lines (unless `--allow-markers`), requires `--ac-results` with evidence on beads with ACs (unless `--no-ac`), and updates `shipped-apis.md` after every bead. `notify` marks workers `needs_verification` (`ok: false`, `action: "verify_and_close"`) when `worker-close` was skipped.
5. **Mandatory fresh-context adversarial phase review + `sibling-sweep`:** Fixed chronological `base_sha` selection (`dispatched_at` instead of hex string `<`) and removed 8 KB diff truncation. `tf.py review-gate` gates on `reviewed_sha == HEAD`, zero `critical`/`high` findings, `medium <= max-medium`, and zero `MISSING`/`PARTIAL` traceability items. `phase-complete` enforces `review-gate` by default (`--skip-review` opt-out) and `tf.py sibling-sweep` expands finding `sibling_pattern` regexes into class-wide fix checklists.
6. **Seam & negative-boundary coverage:** Added `Counterparts:` and `Negative-Boundary:` guidance in `PLANNING.md`, `WORKER-PROMPT.md`, `sculptor/PLAN-TEMPLATE.md`, and the fresh-context reviewer protocol in `reviewer/SKILL.md`.
