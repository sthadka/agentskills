# TreeFlow — Dispatch & Orchestration Loop

Covers execution setup, dispatch, completion handling, phase gates, stall detection, and recovery. Core rules and entry protocol: [SKILL.md](SKILL.md).

## Execution Setup

Run once after planning. A fresh post-planning agent starts here.

1. **Choose worker model:** Ask the user only if they want a different model tier. Valid `--worker-model` values are aliases (`sonnet`, `opus`, `haiku`); full model IDs fail. Best default: omit `--worker-model` so workers inherit the orchestrator's model.
2. **Discover the strictest gate:** Inspect `.git/hooks/pre-push`, `Makefile` (`ci`, `lint`, `check`), and `.github/workflows/*.yml`. Capture the exact command `git push` / CI enforces (including linters like `golangci-lint`, `staticcheck`, `eslint`, `ruff`). A weaker gate causes late push-time rejections.
   - If the full gate is slow, run fast build between workers and the full gate at phase gates and session end. Do not make a phase gate weaker than the push gate.
3. **Initialize state:**
   ```bash
   python3 ~/.claude/skills/treeflow/tf.py init {plan-name} --bd-path "$(which bd 2>/dev/null || echo bd)" [--worker-model MODEL] [--build-cmd "CMD"]
   ```
4. **Populate `worker-context.md`:** Read the generated file first, then fill all sections from [WORKER-CONTEXT-TEMPLATE.md](WORKER-CONTEXT-TEMPLATE.md) (skip items already in `CLAUDE.md`). **Conventions** and **Security** are mandatory to prevent cross-worker drift.
5. **Copy invariants & glossary:** Copy `## Cross-worker Invariants` from `plan.md` into `worker-context.md` and `CLAUDE.md`, and `.beads/glossary.md` (if present) into `## Domain Glossary`. If `plan.md` has no invariants, ask the user for cross-cutting rules.
6. **Optional (>10 beads across domains):** Add routing rules via `python3 .beads/tf.py routing --add "pattern:domain:prefix"`.

## Orchestration Loop

Loop until all beads close or user input is required.

### Sequential Mode (Default) — Quick Loop

```
ready → pick highest priority → worker-prompt → spawn → dispatch → wait → notify → verify → repeat
```

- Run **one worker** (or one domain-coherent batch) at a time. Skip `wave-plan` and `conflict-check`.
- After every completion, run `tf.py verify --build-cmd "..."` (build-only by default; see [Gate Discipline](#gate-discipline)).
- `worker-close` and `notify --files` automatically update `shipped-apis.md`, which `worker-prompt` injects into the next worker.
- Close trivial checks (e.g., version/tool verification) directly via `tf.py close` — do not spawn workers for them.
- At phase boundaries, run `phase-complete` (contracts + fresh-context review + summary).

### Gate Discipline

- **Default wave/step gates to build-only (`tf.py verify --build-cmd "..."`).** Bare test commands (`go test ./...`, `pytest`) trigger slow, costly live runs when cloud env vars (`GOOGLE_CLOUD_PROJECT`, `ANTHROPIC_VERTEX_PROJECT_ID`, `AWS_PROFILE`, `OPENAI_API_KEY`) are set. Pass `--test-cmd "..." --live` only when you intentionally want tests (prefer `-short`).
- **Do not chain state updates with slow test commands** (e.g., do not run `notify ... && verify --test-cmd ... && ready`). A test timeout aborts the chain after `notify` already mutated state.
- **Live/"do not mock" beads must ship a skip-guard** (`@pytest.mark.live` + probe-and-skip, Go `//go:build live`, Rust `#[ignore]`) so offline gates stay green with zero spend. See [WORKER-PROMPT.md](WORKER-PROMPT.md) § Live-Test Skip-Guard.
- **Flat-task mode (no epic hierarchy):** Skip `phase-gate` and `phase-complete`; run `tf.py verify --build-cmd "..."` after Wave 1 and every 2–3 waves.
- **Integration-bead phase gates (epic exists, no `phase-complete`):** Still run `tf.py spec-trace --spec .beads/spec.md --phase {N} --strict` (when a spec exists) and emit `phase-{N}.md` with `## Key Interfaces` (via `tf.py phase-summary`) so downstream prompts stay lean.

## Finding & Parallelizing Work

### 1. Find Ready Work

```bash
python3 .beads/tf.py ready
```

- Always use `tf.py ready` (filters epics and catches beads missed by `bd ready` cap; `capped: true` flags when `bd ready` truncated).
- If empty, run `bd blocked --json | jq -c && bd list --status=open --json | jq -c`:
  - Blocked beads exist → resolve blockers or surface to user.
  - Zero open beads → run [Session End Protocol](SKILL.md#session-end-protocol) and report to user.

### 2. Assess Parallelism (Opt-In `--mode parallel` Only)

Run conflict analysis or wave grouping before spawning parallel workers:
```bash
python3 .beads/tf.py conflict-check --beads bead1,bead2,bead3
python3 .beads/tf.py wave-plan --beads bead1,bead2,bead3
```

Key output fields:
- `safe`: no file overlap; safe to parallelize.
- `conflicts` / `modify_conflicts` / `serial`: hard file overlaps; must serialize.
- `low_risk`: same file with distinct `[section]` annotations (e.g., `Files (modifies): src/config.rs [StorageConfig]`); safe to parallelize.
- `soft_deps`: `depends_on:` hints; serialize without blocking readiness.
- `sibling_roles`: ≥3 beads owning distinct files in one role dir (e.g., `sources/*.py`). File-safe, interface-risky.

Parallelism rules:
1. **Tracer-bullet Wave 1:** Land one vertical slice first and run build + tests before fanning out.
2. **Pin sibling interfaces first:** Before fanning out `sibling_roles`, either (a) land one reference implementation as Wave 1, or (b) write the shared signature in `worker-context.md` plus a `Signature:` line on each bead.
3. **Cap concurrency at 6 workers.** Never exceed the count of independent ready beads.
4. **Serialize same-package name collisions and accumulator files** (CLI entry points, route tables, registries) even if file sets look disjoint.
5. **Batch small same-domain tasks** (3+ small tasks) into one worker until estimated context hits ~60–70%.

## Worker Selection & Dispatch

### 3. Select or Reuse Workers

- **No persistent agents (`sendmessage: false` — omp or Claude Code without agent teams):** Always spawn fresh. Batch small related beads at dispatch time (`worker-prompt --beads id1,id2`). Skip the reuse block below.
- **Fresh plan:** Skip `tf.py sync`. On resume or after anomalies, run `python3 .beads/tf.py sync --ready-count {N}` to retire stale workers.
- **Size by context budget (`context_cap`), not task count:** Batch beads up to ~60–70% estimated worker context. A single subsystem + tests bead is one full worker. Linear dependency chains legitimately average ~1.0 bead/worker (confirm with `tf.py validate-graph`).

<details>
<summary><strong>Optional: Worker Reuse via SendMessage (Claude Code agent teams only)</strong></summary>

`tf.py sync` auto-retires workers at ≥90% or <40% context and past `--idle-timeout` (default 8 min; raise to 12–15 min if prompt cache reuse pays off).

Reuse decision order:
1. `reuse_enforced: true` → reuse freshest idle worker (lowest `idle_min`) via `SendMessage`.
2. Matching skill domain in `available` with `idle_min <= 6` → reuse via `SendMessage`.
3. `idle_min > 8` or no match → spawn fresh.
4. If `SendMessage` fails → retire worker (`tf.py retire <worker>`) and spawn fresh. Do not retry.

</details>

### 4. Construct Worker Prompt

Use `--write-file` so the orchestrator ingests ~100 tokens of JSON instead of the full prompt:
```bash
# Single bead
python3 .beads/tf.py worker-prompt --beads {bead-id} --write-file
# Serial batch
python3 .beads/tf.py worker-prompt --beads {id1},{id2},{id3} --write-file
# Reuse (inline only)
python3 .beads/tf.py worker-prompt --beads {bead-id} --reuse --prior-bead {prev-id}
```

Use `--prompt-only` only for debugging.

### 5. Spawn & Record Dispatch

**Fresh worker:**
```
Agent / task tool:
  name: "{worker-name}"
  description: "{worker-name}: {summary}"
  prompt: "Read {prompt_file} — it contains your complete task instructions, execution rules, project context, and acceptance criteria. Your FIRST action must be to read that file. Then execute every instruction in it."
  run_in_background: true
  model: "{model}"  # omit if empty; aliases only (sonnet, opus, haiku)
```

**Reused worker:**
```
SendMessage:
  to: "{agent-id or worker-name}"
  message: <reuse prompt from tf.py worker-prompt --reuse>
```

- In parallel mode, spawn every worker in a wave in **one response** (maximizes prompt cache hits).
- Record every spawn immediately:
  ```bash
  python3 .beads/tf.py dispatch {worker-name} {bead-id} --skill {domain} [--output-file {path}] [--agent-id {agent-id}]
  ```
- For `[integration]` beads, check `tf.py stalled` every ~10 min.

### Waiting for Workers

- Do not poll `git log`, `git status`, or `wc -l`. Wait for harness notifications.
- Safety net: run `tf.py stalled --threshold-mins 20` every 5–10 min during long runs.
- If `tf.py notify` returns `late: true` (duplicate delivery after compaction/re-render): treat as a **silent no-op** — emit zero narration and take zero action.

## Completions & Phase Gates

### 6. Process Completions

On `<task-notification>`:

1. Extract worker name, context %, and agent ID.
2. Record completion (`--auto` infers bead, skill, and git-diff files):
   ```bash
   python3 .beads/tf.py notify {worker-name} --auto --context-pct {N} --agent-id {agent-id}
   # Explicit override:
   python3 .beads/tf.py notify {worker-name} {bead-id} --context-pct {N} --summary "{1-line}" --agent-id {agent-id} --files "{f1},{f2}" [--gotcha "{issue}"]
   # Batched beads (auto handles list; explicit form):
   python3 .beads/tf.py notify {worker-name} --beads "{bead1},{bead2}" --context-pct {N} --files "{files}" --summary "{summary}"
   ```
   (`batch-notify --pairs` remains available for cross-worker batches; `update-context` is for manual notes outside `notify`.)
3. Act on response fields:
   - `late: true` → silent no-op.
   - `bead_status: "closed"` → normal flow.
   - `bead_status: "blocked"` → surface question to user, then resume worker with answer.
   - `ok: false` + `action: "verify_and_close"` (`auto_closed: false`) → worker skipped `worker-close` and is marked `needs_verification`. Follow [§8 Worker Failure Recovery](#8-worker-failure-recovery).
4. Discard full `<result>` text. Ignore transient LSP diagnostics while sibling workers are mid-edit.
5. Check newly ready work: `python3 .beads/tf.py ready`.
6. **Verify & rolling APIs (sequential mode):** `worker-close` and `notify --files` update `.beads/context-{plan}/shipped-apis.md` automatically. Run `tf.py verify --build-cmd "..."` between dispatches. Optional: run `tf.py architect-checkpoint` after major architectural beads to refine downstream bead descriptions.
7. **Phase transition (all phase beads closed):**
   ```bash
   python3 .beads/tf.py phase-complete --epic {epic-id} [--build-cmd "{build}"] [--phase-num {N}]
   ```
   - `action: "fix_contracts"` → `.beads/contracts.json` failed (`must_define`, `must_consume`, or `must_not_exist`). Dispatch a fix worker before closing the phase.
   - `action: "run_review"` → spawn a **fresh read-only reviewer** (zero worker history) using `review_prompt_file` (includes `base_sha..HEAD`, diff stat, spec/contracts paths, bead ACs, and `reviewer/SKILL.md` protocol). The reviewer writes `review-phase-{N}.json`.
   - Gate the review:
     ```bash
     python3 .beads/tf.py review-gate --phase {N} --review-json .beads/context-{plan}/review-phase-{N}.json
     ```
   - If `review-gate` fails (`critical`/`high` findings, `medium > max-medium`, `MISSING`/`PARTIAL` requirements, or `reviewed_sha != HEAD`):
     1. Run `python3 .beads/tf.py sibling-sweep --review-json .beads/context-{plan}/review-phase-{N}.json --write-file` to expand every `sibling_pattern` across `scope_paths`.
     2. Dispatch fix worker(s) with findings + sweep checklist.
     3. Re-run fresh reviewer and `review-gate` against the new `HEAD`.
   - Once `review-gate` passes, re-run `phase-complete` (use `--skip-review` only for non-code/docs phases):
     - Run `python3 .beads/tf.py spec-trace --spec .beads/spec.md --phase {N} --strict` when a spec exists.
     - If `build: "fail"`, dispatch a fix worker before starting the next phase.
     - When clean, `phase-{N}.md` is written; proceed to the next phase.
8. Repeat from Step 1.

### `close` vs `notify`

| Scenario | Command |
|---|---|
| Worker finished a bead | `tf.py notify {worker} --auto --context-pct {N}` |
| Orchestrator closed directly (trivial task, no worker) | `tf.py close {bead} --reason "verified directly"` |
| Orchestrator verified a `needs_verification` bead | `tf.py close {bead} --reason "verified after worker exit"` |

Rule: worker touched the bead → `notify`; no worker dispatched → `close`.

### Proactive Compaction Checkpoints

Every 2–3 waves, write a checkpoint with `python3 .beads/tf.py phase-summary --epics {epic-ids}` (or save `tf.py status` in flat-task mode) so post-compaction recovery reads a compact digest.

## Stall & Failure Recovery

### 7. Detect and Recover Stalled Workers

Workers emit heartbeats on `claim`, `block`, `discover`, `worker-close`, and explicit `tf.py heartbeat`. >20 min silence triggers a stall flag (`tf.py stalled`, `tf.py sync`, `tf.py status`).

When stalled:
1. If `SendMessage` is available and `idle_min <= 6`, send a status check.
2. If no reply after ~5 min (or no `SendMessage`): `tf.py retire <worker>`, `bd update <id> --status open`, spawn fresh.
3. If a bead stalls twice: stop retrying and escalate to the user.
4. **Do not kill workers** — let them exit or retire them in registry.
5. **Mandatory post-SendMessage claim check:** Verify `bd show <bead_id> --json | jq -c '.[0].status'` flips from `"open"` to `"in_progress"` within ~5 min; if still `"open"`, retire and spawn fresh.

### 8. Worker Failure Recovery

When `tf.py notify` returns `ok: false` and `action: "verify_and_close"` (`needs_verification`):

1. Inspect git status and target file sizes (`git status --short`, `wc -l`).
2. **Stubs or missing output:** `bd update <id> --status open`, `tf.py retire <worker>`, spawn a fresh worker with tighter instructions.
3. **Code written but uncommitted:** Message the owning worker to verify and commit (if addressable), or spawn a fresh worker to verify, commit, and run `worker-close`. NEVER commit project source files as the orchestrator.
4. **Tests or gate fail:** Message the worker to fix (if addressable), else retire and dispatch a fix worker.
5. **Already committed and gate green:** Close explicitly via `tf.py close <id> --reason "verified green"`.

## Worker-to-User Communication

Workers cannot message the orchestrator directly:
1. Worker calls `tf.py block <id> --question "..." --context "..."` and stops.
2. Orchestrator runs `tf.py notify`, sees `bead_status: "blocked"`, and surfaces the question to the user.
3. User answers → orchestrator resumes the worker via `SendMessage` (or spawns fresh with the answer if `sendmessage: false`).

## Context Compression Recovery

After context compaction, reorient in order before dispatching:
1. `python3 .beads/tf.py status` — active workers, pending notifications, counts.
2. `python3 .beads/tf.py registry` — worker states, beads, context %.
3. `python3 .beads/tf.py recover` — orphaned `in_progress` beads with no active worker.
4. `python3 .beads/tf.py ready` — dispatchable tasks.
5. Process queued notifications via `tf.py notify` before spawning new workers.
6. If conventions or prior phase contracts are missing after compaction, read `.beads/context-*/worker-context.md` and the latest `phase-*.md`.

Trust `registry.json` over compaction summaries. Retire pre-compaction workers and spawn fresh.
