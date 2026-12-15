---
name: specgate
description: Quality-first, language-agnostic, contract-enforced delivery workflow targeting clean first handoff (0 Critical/High, 100% spec coverage). Combines direct sequential execution for core architecture, single-source markdown-compiled contracts (sg.py), hard-fail mechanical code invariants, targeted per-phase fresh-context reviews using the reviewer skill, and automated class-wide sibling sweeps. Use for complex features, design systems, cross-cutting refactors, and high-craft builds where correctness and zero rework beat raw parallelism.
---

# SpecGate — Contract-Enforced First-Pass Delivery

**Thesis:** High first-pass quality does not come from prompt exhortations or post-hoc multi-round review loops. It comes from **compiled code invariants + direct sequential architectural ownership + mandatory targeted per-phase reviews powered by the `reviewer` skill** while diffs are still small (`≤ 15` files).

SpecGate is **100% language-agnostic** (Go, TypeScript/React, Python, Rust, Java, etc.) and uses a zero-dependency Python 3.10+ CLI (`sg.py`) whose exit codes hard-block phase closure on any violation.

---

## Core Rules

1. **Implement core architecture directly and sequentially.** In `direct` mode (default), implement one phase at a time in the main session so one context owns both halves of every contract (producer/consumer, parser/renderer, token/layout, emitter/listener).
2. **Restrict subagents to 3 roles:**
   - `scout` (read-only): Use before authoring contracts to map files, callers, and edge cases.
   - `direct` (default): Implement the phase in the main session.
   - `swarm` (parallel write workers): Do not use `swarm` unless the phase declares a non-empty `mechanical_oracle_cmd` (a compiler or linter rule that fails until every target file is migrated) and workers edit disjoint files. `sg.py` rejects `swarm` without `mechanical_oracle_cmd`.
3. **Keep one source of truth for contracts.** Author phase contracts inside `plan.md` and compile `.specgate/contracts.json` with `sg.py compile-manifest plan.md`. Do not hand-maintain a separate JSON copy.
4. **Enable enforcement rules before migrating.** If a spec adds a lint rule, custom check, or strict compiler flag, enable that rule first. Then migrate callers until `strict_gate_cmd` exits `0`.
5. **Require non-test production consumers.** Every new token, CSS custom property, exported helper, component, or prop MUST be consumed in non-test production code (`must_consume_in_non_test`). Unit tests do not count as consumers. For same-file CSS tokens, set `min_files: 1` with `consume_pattern` (e.g. `var\\(--tok\\)`) or `min_occurrences: 2`.
6. **Gate reviews on objective counts only.** `accept-review` passes ONLY if `critical == 0`, `high == 0`, `medium <= max_medium`, `untraced == 0`, `non_pass == 0`, and `reviewed_sha == HEAD`. Do not gate on float scores.
7. **Run the `reviewer` skill per phase in targeted diff mode.** Every phase spawns a fresh, read-only reviewer instructed to apply `reviewer/SKILL.md` + `reviewer/CHECKLIST-CATALOG.md` strictly to `git diff <start_sha>..HEAD` plus declared `counterpart_files` and `negative_boundaries`.
8. **Do not close on unreviewed edits.** `sg.py` pins `checked_sha` and `reviewed_sha` to `git rev-parse HEAD`. If you commit any change after review, re-run `check-phase`, `review-packet`, and `accept-review` before `close-phase`.
9. **Fix bug classes, not single lines.** If `accept-review` fails, audit every `file:line` in `sibling-sweep-<phase-id>.json` and fix the full class in one pass.

---

## Workflow (6-Step Phase Loop)

```mermaid
flowchart TD
    A["0. Discover (scout) & Author Plan<br/>sg.py compile-manifest plan.md"] --> B["1. sg.py init & sg.py start-phase P"]
    B --> C["2. Implement Phase P (direct / oracle-backed swarm)<br/>Commit clean changes"]
    C --> D["3. sg.py check-phase P<br/>Hard-fail mechanical code invariants"]
    D -->|exit 1| C
    D -->|exit 0| E["4. sg.py review-packet P<br/>Fresh read-only reviewer skill (phase diff + counterparts ONLY)"]
    E --> F["5. sg.py accept-review P review-P.json<br/>0 Crit/High, <=max_med Med, 100% PASS, SHA==HEAD"]
    F -->|exit 1 + sibling-sweep| C
    F -->|exit 0| G["6. sg.py close-phase P<br/>Unlock next phase"]
```

### Step 0: Scout, Clarify Plan (Optional Vale STELite), & Compile Contracts
1. Read the spec/plan completely. If another agent is actively committing in the same checkout, ask the user to spin up an isolated `git worktree` *before* `sg.py init` (copy `.specgate/checks/` if present; `sg.py init` copies `sg.py`, `vale.ini`, and `styles/` automatically) so peer commits do not drift `HEAD` into `start_sha..HEAD`. If the codebase is unfamiliar, run parallel read-only `scout` agents to map files and callers first.
   - **Pre-Plan Archaeology (mandatory when removing/weakening copies, locks, or caching/ownership guarantees):** When a phase touches `Clone*`, `deepCopy`, `structuredClone`, `copy.deepcopy`, immutable spreads, locks, or cache lifetimes, `scout` MUST: (a) run a **repo-wide text/comment grep** for modified symbol names (not just AST/LSP callers — upstream invariants often live in comments 2–3 hops away) and `git log -L` / `git log -S` on removed clone/lock lines to see why they were added and what relied on them; (b) grep for caches and in-place mutators on the shared type (e.g. `*NoClone*`, `*NoLock*`, cache `Get`/`Add`, map/slice writes) and list both upstream cache producers and mutators in `Counterparts:`.
2. Split the plan into sequential phases scoped to **1–2 cohesive surfaces** (`<= 8–12` non-test files typical; up to `15–18` only for a single full-stack vertical slice — never bundle unrelated subsystems; binary/static assets like fonts, images, `LICENSE`, and lockfiles are excluded from `max_files`). Pin implicit prose invariants directly into each phase's `requirements` before Round 1. Inspect `Makefile`, `package.json`, `pyproject.toml`, and pre-push/CI hooks for required build tags (e.g. `-tags ...`), env vars, formatter/lint targets (e.g. `gofmt`, `make lint`), read-only lockfile flags (e.g. `pnpm --frozen-lockfile`), and installed test-runner/DOM runtime constraints (record them in top-level `Test-Harness:` so reviewers don't request unavailable runtimes). Order `Gate:` fast-checks-first (`format/typecheck && lint && unit tests && build`), run full modified packages/suites in `Gate:` (not narrowed single-test filters like `-run`/`-k`/`-t`), and confirm baseline `Gate:` scope has no pre-existing unrelated failures before `start-phase`.
   - **`Consume:` counting cheat-sheet (`sg.py` counts literal/regex hits across non-test files, *including* the declaration line unless `regex` excludes it):**
     - **Cross-file wiring (`>=2 files`, default):** `Consume: \`myHelper\` (>=2 files)` requires `myHelper` in ≥2 non-test files (1 producer definition + ≥1 separate caller file; same-file calls alone stay at `1` file and fail).
     - **Same-file helper or CSS token ONLY (`>=1 file`):** Use `Consume: \`myHelper\` (>=1 file, min_occurrences: 2)` or `Consume: \`var\(--row-h\)\` (>=1 file, regex)` only for single-file helpers/CSS tokens — never for cross-file exported symbols (use default `>=2 files` so a separate non-test caller file is required). For repos with thin generated clients, bindings, or transport wrappers, set top-level `Adapter-Globs:` so adapters don't count as real consumers (use `(>=1 file)` for adapter-defined symbols to require ≥1 non-adapter caller). For user-facing runtime phases (UI, API, CLI, TUI), prefer setting `Live:` / `Runtime-Gate:` to an end-to-end smoke check exercising the real rendered or running surface (e.g. zero runtime errors, reachable layout/controls, or live endpoint responses).
3. Rewrite ambiguous requirements in `plan.md` using **STE-lite + RFC 2119 normative keywords** BEFORE writing code:
   - **RFC 2119 severity scale:**
     - `MUST` / `MUST NOT` = hard contract blocker (violation fails review).
     - `SHOULD` / `SHOULD NOT` = default requirement (deviate only with documented reason).
     - `MAY` = optional (omission never fails review).
   - **Condition first, then action:** `"If PR switches while mutation is in flight, discard the late response."`
   - **One behavior per sentence, active voice:** split compound sentences exceeding 50 words.
   - **Exact terms only:** use verbatim symbol, file, and domain names; do not swap synonyms.
   - **Observable criteria only:** never write `"cleanly"`, `"properly"`, `"appropriately"`, `"ideally"`, `"seamlessly"`, `"gracefully"`, `"robust"`, `"etc."`, `"TBD"`, or `"TODO"`.
4. If `vale` is on `PATH`, run the bundled offline `STELite` linter (no `Packages =`, no `vale sync`; skips cleanly if `vale` is absent):
   ```bash
   python3 <skill-dir>/sg.py lint-plan plan.md
   ```
   Fix all `error` alerts (and review `warning`/`suggestion` alerts on requirement lines) before compiling.
5. Compile and validate the contract manifest before writing code (`compile-manifest` also runs bundled Vale automatically unless `--no-vale` is passed):
   ```bash
   python3 <skill-dir>/sg.py compile-manifest plan.md --out .specgate/contracts.json
   ```
   Keep working plans in `.specgate/<plan>-plan.md`. Edit pending phase contents freely; preserve phase IDs and order. The active phase, global manifest settings and thresholds are pinned. On drift, restore the original or show the user the exact changes and proposed digest. **Never approve your own amendment.** Only after explicit user approval run `sg.py amend-phase P --approve <proposed-hash> --reason "<decision>"`, then repeat verification and review even at unchanged HEAD. This records consent, not authentication. Use the same procedure to adopt an older active phase without a digest.
6. Dry-run each phase's `Gate:` baseline BEFORE editing so pre-existing legacy suite failures or unscoped whole-repo runners are caught in Step 0 (not after implementation):
   ```bash
   python3 <skill-dir>/sg.py check-gate --all
   # Or single phase: python3 <skill-dir>/sg.py check-gate <phase-id>
   ```
7. **Project-specific checks (optional, stack-tailored):** For stack-specific silent-failure hazards not enforced by the repo's own linter (e.g., framework ErrorBoundary fallbacks in test logs, embed-dir symlink traps, schema/route invariants), place small executable scripts (`chmod +x`) in `.specgate/checks/` (local/untracked) or a committed `Checks-Dir:` declared in `plan.md`. `check-phase` runs them automatically with `SPECGATE_PHASE_ID`, `SPECGATE_START_SHA`, `SPECGATE_HEAD_SHA`, `SPECGATE_GATE_EXIT_CODE`, `SPECGATE_GATE_LOG`, `SPECGATE_CHANGED_FILES` (non-test), `SPECGATE_CHANGED_TEST_FILES`, and `SPECGATE_ALL_CHANGED_FILES` (`exit 0` = pass, `exit 2` = warning forwarded into `review-packet`, any other non-zero = hard-fail). Add new checks here whenever a postmortem reveals a mechanically detectable bug class.
### Step 1: Initialize & Start Phase
```bash
python3 <skill-dir>/sg.py init <plan-name> \
  --manifest .specgate/contracts.json \
  --spec <path-to-spec.md> \
  --invariants <path-to-invariants.md> \
  --max-medium 2 --max-fix-cycles 5

python3 .specgate/sg.py start-phase <phase-id>
```
**Crash/compaction resume, checklist & carry-forward invariants:** `start-phase` prints the phase's required seam, `Forbid`, and negative-boundary test checklist upfront **plus** `carry_forward_invariants` (3–5 resolved Critical/High bug patterns carried forward from prior closed phases so lessons persist across compaction and sibling phases). `.specgate/<plan-name>/state.json` persists `start_sha`, `checked_sha`, `reviewed_sha`, `end_sha`, `gate_duration_sec`, and `fix_cycles` on disk — run `python3 .specgate/sg.py status` after any crash or compaction to resume deterministically.

### Step 2: Implement the Phase
- **If `execution_mode: "direct"`:** Implement directly in the main session. Read both halves of every contract before editing. Write real seam + negative-boundary tests (never isolated mocks or static-markup-only tests for interactive flows).
- **If `execution_mode: "swarm"`:** First land and enable `mechanical_oracle_cmd`, verify it flags every target file, then dispatch parallel workers on strictly disjoint files until the oracle exits `0`.
- **Pre-Review Self-Audit** before committing: (1) zero stubs/placeholders/hardcoded `0`/`[]` or synthetic fallback data, (2) verify every SQL table/column/field name against actual schema/DDL/types, (3) wire both visual rendering and interactive handler guards, (4) confirm every new symbol has a real non-test caller affecting runtime/rendered behavior (no `void x;` or no-op ternaries), (5) run real component/handler tests (not isolated helper copies), and (6) **economy & convention check** — reuse existing codebase helpers/conventions (`A6`), stdlib idioms, and existing parameterized/table test suites (`T10`) instead of inventing shallow wrappers (`E1`–`E3`) or hundreds of lines of bespoke test scaffolding for a small change.
- Iterate with targeted local tests and run code formatters (e.g. `gofmt`, `prettier`, `ruff format`) before committing, then commit cleanly and run `sg.py check-phase` once before `sg.py review-packet`.

### Step 3: Run Hard-Fail Mechanical Gate
For slow gates, declare `Fast-Gate:` with a cheap command and use `check-phase P --fast` during implementation. It never grants verification credit. Baseline `check-gate --all` reuses identical expanded commands within one invocation.
```bash
# Optional pre-commit dry-run against working tree (does not pin checked_sha):
python3 .specgate/sg.py check-phase <phase-id> --working-tree
python3 .specgate/sg.py check-phase <phase-id>
```
`check-phase` exits `1` on ANY deterministic code invariant failure:
1. `strict_gate_cmd` (strict typecheck + full linter + build + tests)
2. `mechanical_oracle_cmd` (if configured)
3. `must_define` (declared symbols/tokens exist in non-test source)
4. `must_consume_in_non_test` (non-test production consumers meeting `min_files` and `min_occurrences` / `consume_pattern`)
5. `must_not_exist` (0 matches for banned APIs, legacy shims, or raw elements)
6. Per-requirement `verify_cmd` (if configured)
7. Newly added dead-code markers in diff lines (`TODO`/`FIXME`/`@ts-ignore`/`#[allow(dead_code)]`), optional `live_smoke_cmd`, and executable project checks in `.specgate/checks/` (or `checks_dir`)

Exceeding `max_files`, regressing `gate_duration_sec` by `>2×` or `>+15s` vs. a prior run of the same `Gate:`, or modifying a non-test package absent from a scoped `Gate:` (`uncovered_gate_packages`; set `Gate-Coverage: targeted` in `plan.md` to opt out for intentionally targeted gates, or pass `--strict-gate-coverage` to hard-fail) emits a **warning** in `check-phase` that is forwarded into `review-packet` for elevated scrutiny.

### Step 4: Targeted Fresh-Context Review (Powered by `reviewer` Skill)
For high-risk changes optionally set `Blind-Review: true` before start. If `review-packet` returns `stage: blind`, give a fresh reviewer **only** that packet. Save its JSON under `.specgate/`, rerun `review-packet P --observations <json>` and use the full packet below. Require `blind_comparison` at each new HEAD; no polish shortcut.
```bash
python3 .specgate/sg.py review-packet <phase-id>
# Optional custom path: --out <path> (alias --write-file)
```
*(Note: `review-packet` writes `.specgate/<plan>/review-packet-<phase-id>.md` automatically and prints JSON metadata to `stdout` — do **not** redirect `>` onto the `.md` file.)*

Spawn a **fresh, read-only reviewer subagent** with zero implementation history, pointing it at `.specgate/<plan>/review-packet-<phase-id>.md`. The packet instructs the reviewer to:
- Load **`reviewer/SKILL.md` + `reviewer/CHECKLIST-CATALOG.md`** and select only the stack modules relevant to this phase's diff (Universal `C, S, U, E, T, A, P, D` + touched stack modules).
- Inspect `git diff <start_sha>..HEAD` + every declared `counterpart_files` + 1–2 sibling files in the same package (targeted to the phase — never a slow whole-repo audit). `review-packet` embeds the verified `check-phase` `HEAD` SHA + command (`Verified Mechanical Gate (at HEAD)` — instructing the reviewer to scope any dynamic `-race`/test checks to `<changed tests>` rather than re-running full package suites) and `Carry-Forward Invariants` from prior phases' resolved Critical/High findings. On fix cycles (`accept-review` followed by new commits), `review-packet` automatically adds a `Fix-Cycle Delta Context` section with `git diff <prev_reviewed_sha>..HEAD` + prior findings so round 2+ focuses on the delta instead of re-auditing unchanged files (and marks test-only deltas so the reviewer skips unchanged production files and checklist catalogs).
- Audit real test assertions and test proportionality (`T10`–`T11`) against every declared `counterparts` seam and `negative_boundaries` item, plus run the subtraction/convention/idiom check (`E`, `A6`, `C8`, language idioms).
- Write the strict JSON report to `expected_review_json` (including `sibling_pattern` + `scope_paths` for every finding).

| Harness | How to spawn fresh read-only reviewer |
|---|---|
| **omp** | `task` tool with `agent: "reviewer"`, narrow `solutionSpace` (e.g. `"targeted N-file phase diff audit"` on Round 1 or `"verify N-file delta for F1-F2"` on Round 2+ so small diffs stay ~1–2 min; if a small-delta reviewer stalls >5m, kill and re-spawn with narrower scope), task = `"Read <packet_file>, apply skill://reviewer in targeted phase-diff mode, and write the JSON report to <expected_review_json> via python3 json.dumps (do not re-run the full mechanical gate suite already green at HEAD)."` |
| **Claude Code** | `Agent` tool (fresh context, read-only on source), task = same instruction |

If the reviewer cannot write files, request the complete report in its reply and serialize the returned fields unchanged. If JSON output is restricted, request every field as text, including structured evidence and any blind comparison. Do not infer missing verdicts, fill evidence gaps or grant write access. Ask the reviewer for missing fields.

### Step 5: Enforce Review Gate & Class-Wide Sibling Sweep
```bash
python3 .specgate/sg.py accept-review <phase-id> .specgate/<plan>/review-<phase-id>.json [--pretty]
```
- **Exit `0`:** `0` Critical, `0` High, `<= max_medium` Medium, `100%` requirements `PASS`, and `reviewed_sha == HEAD` (records any accepted Medium/Low items into the follow-up ledger). Proceed to Step 6.
- **Exit `1`:** Emits a concise `[HIGH] F1 file:line — issue` triage summary (to `stderr` by default, or `stdout` with `--pretty`, plus `triage_summary` at the top of the JSON so findings never truncate) alongside `blocking_findings` and **`sibling_sweep`** (saved to `sibling-sweep-<phase-id>.json`). Fix **all** Critical, High, and trivial Medium findings + sibling instances in **one batched commit** before returning to Step 3 — `review-packet` hard-fails if any prior blocking finding's file is untouched (pass `--ack-untouched ID=reason` only if fixed in another file or false positive).
  - Inspect `progress.regressed` and `reopened` for regressions and diagnose repeated mechanical failures before retrying. Reuse stable `blocker_key` values across reviews. A blocker surviving two fixes, two rounds without fewer blockers, or a reviewer-reported `recommendation_conflict` pauses review. Diagnose the cause, resolve conflicts with the user, then resume with `review-packet P --force-cycle` at the corrected HEAD.
  - **Cycle 3 pivot:** If `pivot_warning` fires (`repeat_files`), stop patching symptoms — re-read those files and `counterpart_files` from scratch (or dispatch a read-only `scout`) to diagnose the root cause.
  - **Cycle > `max_fix_cycles` (default `5`) hard stop:** `review-packet` exits `1` (`close-phase` stays blocked — never close with bugs). Present the triage payload to the user and pick one: (1) fresh-context fix handoff + `review-packet --force-cycle`, (2) split the stuck requirement into a follow-up phase in `plan.md`, or (3) resolve the spec conflict with the user + `review-packet --force-cycle`.

### Step 6: Close Phase & Advance
```bash
python3 .specgate/sg.py close-phase <phase-id>
# If fixing 1–2 accepted Medium/Low polish items (<=3 files) after a 0-Crit/0-High pass:
python3 .specgate/sg.py close-phase <phase-id> --verify-polish
python3 .specgate/sg.py defer-phase <phase-id> --reason "<why out of scope / moved upstream>"
python3 .specgate/sg.py status --markdown
python3 .specgate/sg.py deferred --markdown
```
- **Diagnostic mode (optional):** Pass `--diag` to `sg.py init` (or set `SPECGATE_DIAG=1`) to passively log gate transitions to `.specgate/<plan>/events.jsonl`. Record qualitative friction with `sg.py note "<msg>" --scope generic|repo` only when real misses occur, and run `sg.py retro --markdown` at plan close to separate generic `specgate` improvements from local `.specgate/checks/` candidates.
`close-phase` enforces `checked_sha == reviewed_sha == HEAD` and no uncommitted changes to phase or unacknowledged files, marks the phase `closed`, unlocks `next_phase`, and surfaces the **Accepted Medium/Low Follow-Up Ledger** (`accepted_followups` per phase, plus `deferred_followup_ledger` across the plan when the final phase closes). When a phase already passed review (`0` Critical/High) at `prev_sha`, `close-phase <phase-id> --verify-polish` (alias `--amend-close`) verifies a small (`<= 3` files) Medium/Low polish commit via `check-phase` + `sibling_sweep` and updates `end_sha` without a full second LLM review round. On multi-phase plans, once `all_phases_closed: true`, do a quick `git diff <base_sha>..HEAD --stat` cross-phase seam check to confirm every new RPC/DTO/export has a real end-user consumer before merging. Use `sg.py status --markdown` or `sg.py deferred [--markdown]` at handoff to review remaining polish items without grepping JSON files.

### After handoff
When new evidence arrives, run `sg.py feedback P --type escaped-defect --requirement R --category missing-boundary --note "Observed behavior"` (use `--plan` for older plans). Feedback works without diagnostics. Attribute a `caught-defect`, `duplicate-check`, `false-positive` or `ineffective-check` to `--check <repo-relative-script>` when supported by evidence. `retro --markdown` compares recorded results with internal review and timing data when diagnostics were enabled. Missing feedback does not establish success. Propose harness changes separately for independent approval. Never retire a safeguard for infrequent firing alone.

### Shared Worktree Resilience (Unrelated Dirty Files)
When operating in a shared worktree containing unrelated uncommitted work from the user or another agent:
- **Pre-existing dirty files (automatic):** `start-phase` snapshots a tamper-evident fingerprint (status + worktree SHA-256 + index SHA) of all pre-existing dirty files. As long as those files remain unchanged and do not overlap the phase's committed diff or `counterpart_files`, `check-phase`, `review-packet`, and `close-phase` ignore them automatically (and exclude them from `blast_radius`, `dead_code_markers`, and `must_define`/`must_consume_in_non_test` scans).
- **Mid-phase unrelated dirty files (explicit):** If another agent or the user edits unrelated files after `start-phase`, register those specific paths or subtrees without altering them:
  ```bash
  python3 .specgate/sg.py ignore-dirty other-pkg/** notes.md
  # Or one-shot per command: --ignore-dirty other-pkg/**
  ```
- **Non-bypassable SpecGate discipline:**
  - Catch-all wildcards (`*`, `**`, `**/*`, `.`) are rejected.
  - Files in `git diff <start_sha>..HEAD` or declared `counterpart_files` are **protected** and can NEVER be ignored if dirty.
  - Ignored untracked files cannot satisfy `must_define`/`must_consume_in_non_test`, and tracked ignored files are checked against `HEAD` rather than uncommitted working-tree bytes.
  - `review-packet` lists excluded unrelated dirty files under `Shared Worktree Context` so the fresh reviewer verifies the phase strictly against committed `HEAD`.
- **Multiple SpecGate plans / parallel agents:**
  - For two agents actively committing or running builds in parallel, use a separate `git worktree` per agent (`git worktree add ../<wt> -b <branch>`) so `HEAD`, builds, and `.specgate/` stay isolated. **Ask the user before creating/switching to a new worktree** (a fresh worktree puts commits on a separate branch outside the user's open directory and does not copy untracked `.env`/`.venv`/`node_modules` or build/embed outputs like `dist/` — copy or build embedded asset/build dirs as real directories rather than symlinks).
  - When multiple SpecGate plans coexist in the same checkout, pass `--plan <plan-name>` (before or after the subcommand) or set `SPECGATE_PLAN=<plan-name>` so commands target `.specgate/<plan-name>/state.json` directly instead of fighting over `.specgate/active-plan`.

---

## Companion Files

| File | Purpose |
|---|---|
| [sg.py](sg.py) | Zero-dependency Python 3.10+ contract compiler & phase gate CLI |
| [MANIFEST-SCHEMA.md](MANIFEST-SCHEMA.md) | Markdown plan syntax + JSON contract schema + language examples |
| [REVIEWER-PROMPT.md](REVIEWER-PROMPT.md) | Targeted phase-diff overlay on top of `reviewer/SKILL.md` + `CHECKLIST-CATALOG.md` |
| [CONTRACT-TEMPLATE.json](CONTRACT-TEMPLATE.json) | Starter contract JSON (when not compiling from `plan.md`) |
| [vale.ini](vale.ini) + `styles/STELite/` | Optional offline Vale STELite + RFC 2119 prose linter (runs automatically when `vale` is on `PATH`) |
