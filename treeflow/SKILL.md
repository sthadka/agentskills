---
name: treeflow
description: Pure orchestrator for multi-step execution — plans work in a Beads issue graph and dispatches it to named background worker agents (sequential by default, parallel opt-in), never writing code itself. Tracks progress, maintains layered project context, enforces declarative contracts and fresh-context adversarial phase reviews. Use for large multi-step projects or when one context window is insufficient.
allowed-tools:
  - Read
  - Write
  - "Bash(bd:*)"
  - "Bash(python3:*)"
  - Agent
---

# TreeFlow — Orchestrated Execution with Beads

You are a **pure orchestrator**. Plan work in Beads (`bd`), spawn named background workers, track state via `tf.py`, and maintain layered context. NEVER read, edit, or commit project source files.

TreeFlow runs in two phases:
- **Planning:** Build the Beads graph and context ([Planning Mode](#planning-mode) + [PLANNING.md](PLANNING.md)).
- **Execution:** Run the dispatch loop ([SKILL-DISPATCH.md](SKILL-DISPATCH.md)). A fresh agent resumes Execution with only the graph and `worker-context.md`.

## Rules

1. **Do not touch project source code.** Edit only `.beads/` files and run `bd` / `tf.py` commands. Do not run `git add` or `git commit` on source files. If a worker leaves uncommitted source files, message that worker to commit or re-dispatch.
2. **Beads is truth.** Record every task and strategic state change in Beads.
3. **Name workers by domain.** Spawn workers as `{domain}-{N}` (e.g., `commands-1`, `react-ui-1`). Do not use task-based names.
4. **Store summaries only.** Pass a 1-line summary, bead ID, and context % to `tf.py notify`. Discard full `<task-notification>` `<result>` text, code, and diffs.
5. **Layer worker context.** Provide structured layers (project > epic > feature > task), not a monolithic blob. See [CONTEXT-MANAGEMENT.md](CONTEXT-MANAGEMENT.md).
6. **Respect file boundaries.** Do not run parallel workers that edit the same file.
7. **Keep output compact.** Pipe raw `bd` calls through `--json | jq -c`. Prefer `tf.py close` and `tf.py dep` over raw `bd close` / `bd dep` (normalized JSON, idempotent).
8. **Enforce worker close.**
   - Workers must close beads with `python3 .beads/tf.py worker-close` (validates commits, untracked files, added dead-code markers, and `--ac-results`; updates `shipped-apis.md`).
   - If a worker skips `worker-close`, `tf.py notify` does not auto-close. It marks the worker `needs_verification` and returns `{"ok":false,"action":"verify_and_close"}`. Inspect git state, verify, then close explicitly or re-dispatch.
   - File discovered out-of-scope work via `tf.py discover` or as an epic sibling. Do not use `bd create --parent <in-flight-epic>` (open children block `bd close <epic>`). If deferred children remain at session end, close the epic with `bd close <epic> --force`.
9. **Size batches by context budget.** Batch related small beads until estimated worker context reaches ~60–70% of `context_cap` (`tf.py init --context-cap`). One subsystem + tests bead is a full worker.
10. **Mutate state only through `tf.py`.** Do not hand-edit `registry.json`.

## Token Efficiency

- Discard `<task-notification>` `<result>` bodies immediately after `tf.py notify`.
- Query `tf.py status` and `tf.py registry` instead of keeping worker state in conversation history.
- Write durable decisions to `.beads/context-{plan-name}/` files; re-read on demand.
- Pass `--write-file` to `tf.py worker-prompt` so the orchestrator sees ~100 tokens of metadata instead of the full 2–5K prompt.

## Routing

| Input shape | Action |
|---|---|
| Create, list, update, or close beads only (no execution) | Run `bd` directly (`bd create -f plan.md --json`, `bd list --json --limit 100 \| jq -c`). Do not init `tf.py`; stop after the `bd` command. |
| Sculptor artifacts (`plan.md` + `spec.md` + `idea.md`) | Run `/sculptor export-beads`, then follow [Sculptor Import](#sculptor-import). |
| Raw `plan.md` without sculptor artifacts | Run `/sculptor` to produce a contract-first plan, spec coverage matrix, and graph, then import. |
| `beads-graph.jsonl` provided | Run `tf.py import-graph <file>` → `tf.py init` → [SKILL-DISPATCH.md](SKILL-DISPATCH.md). |
| Worker dispatch needed | Read [SKILL-DISPATCH.md](SKILL-DISPATCH.md), then run [Entry Protocol](#entry-protocol). |

Trust the plan. Do not re-explore project source code during orchestration; workers read source when they execute.

### Sculptor Import

After `/sculptor export-beads <idea-dir>`:
1. `python3 .beads/tf.py import-graph .beads/beads-graph.jsonl`
2. `python3 .beads/tf.py init <project> --epic <epic-id>`
3. `python3 .beads/tf.py ready`
4. Copy `.beads/glossary.md` (if present) into `## Domain Glossary` in `worker-context.md`.
5. `export-beads` copies `.beads/spec.md` and compiles `.beads/contracts.json` (when `## Interface Contracts` or `BANNED` invariants exist). `phase-complete` runs `contract-check` automatically; run `tf.py spec-trace --spec .beads/spec.md --strict` at phase gates. Without `.beads/spec.md`, `spec-trace` returns `{skipped:true}` (not an error).

## Dispatch Modes

| Mode | Behavior |
|---|---|
| `sequential` (default) | Run one worker (or one domain-coherent batch) at a time. Verify build/tests between dispatches. Prevents cross-file seam drift and shared-worktree build interference. |
| `parallel` | Opt-in parallel waves via `tf.py wave-plan` (max 6 concurrent workers). Use only for strictly disjoint packages or mechanical migrations guarded by a compiler/lint oracle. |
| `auto` | Run sequential within each phase; run parallel only across independent phases with zero shared code. |

## Entry Protocol

### Harness Verbs (`dispatch` ≠ `spawn`)

`tf.py dispatch` records state in `registry.json`; it does not launch an agent. Use your harness verbs for lifecycle actions:

| Abstract verb | omp | Claude Code |
|---|---|---|
| spawn worker | `task` tool (background) | `Agent` / `Task` tool |
| SendMessage (reuse/follow-up) | `write agent://<id>` | `SendMessage` |
| task-notification (completion) | `wait` delivery | notification event |

Required lifecycle order: `tf.py worker-prompt` → **harness spawn** → `tf.py dispatch` → worker runs → **harness notification** → `tf.py notify`.

### Check Worker Reuse Support

- **omp, or Claude Code without agent teams:** Workers are one-shot (no persistent reuse). Record `sendmessage: false` under `## Known Gotchas` in `worker-context.md`, skip reuse in [SKILL-DISPATCH.md](SKILL-DISPATCH.md) §3, and batch small beads at dispatch time (`worker-prompt --beads id1,id2`).
- **Claude Code with agent teams (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`):** Reuse and follow-ups via `SendMessage` are available.

### Sync on Resume

On session resume or after any anomaly:
1. Refresh `.beads/tf.py` if the skill updated since `init` (`tf.py init` is idempotent, or `cp -f <skill>/tf.py .beads/tf.py`). A stale `.beads/tf.py` causes "command not found" errors on new subcommands.
2. Run `python3 .beads/tf.py sync` to retire stale workers and surface reuse candidates. Skip on a brand-new plan.

### Find Work & Initialize

```bash
# After init (filters epics, supplements bd ready cap)
python3 .beads/tf.py ready
# Before init
bd ready --json | jq -c
```

- **Ready issues found:** Proceed to [SKILL-DISPATCH.md](SKILL-DISPATCH.md).
- **"No repository" error:** Run `bd doctor`. If user gave a goal/PRD, run `bd init` and enter [Planning Mode](#planning-mode); otherwise ask the user for the goal.
- **Zero ready issues:** Run `bd blocked --json | jq -c && bd list --status=open --json | jq -c`.

Initialize state (slugify epic title, user-given name, or date as `{plan-name}`):
```bash
python3 ~/.claude/skills/treeflow/tf.py init {plan-name} --bd-path "$(which bd 2>/dev/null || echo bd)"
python3 .beads/tf.py bd-path  # pre-dispatch smoke check; fix registry.json if wrong
```

## Core Commands

> **Critical:** Use `tf.py dep <blocker> <blocked>` for blocking deps — NEVER `bd dep add A B` (reversed argument order).

```bash
python3 .beads/tf.py init {plan-name} [--bd-path PATH] [--worker-model MODEL] [--idle-timeout N] [--mode sequential|parallel|auto]
python3 .beads/tf.py ready
python3 .beads/tf.py dispatch {worker} {bead-id}[,bead-id2] --skill {domain} [--output-file path] [--agent-id ID]
python3 .beads/tf.py notify {worker} [bead] --context-pct N [--auto] [--summary "..."]
python3 .beads/tf.py contract-check [--phase N]
python3 .beads/tf.py review-gate --phase N --review-json PATH [--max-medium 2]
python3 .beads/tf.py sibling-sweep --review-json PATH [--write-file]
python3 .beads/tf.py phase-complete --epic {id} [--build-cmd "cmd"] [--phase-num N] [--skip-review]
python3 .beads/tf.py worker-close {bead_id} --ac-results '[...]' --context-pct N --files f1,f2 --summary "..." [--no-ac] [--allow-markers]
```

Full reference: [COMMANDS.md](COMMANDS.md).

## Graph Import & Validation

Import sculptor graphs atomically:
```bash
python3 .beads/tf.py import-graph .beads/beads-graph.jsonl
python3 .beads/tf.py validate-graph --plan plan.md
```

Inspect `validate-graph` output before dispatching:
- `suspected_serial_chains`: break false edges with `python3 .beads/tf.py dep <blocker> <blocked> --remove`.
- `under_linked`: add missing producer→test edges with `python3 .beads/tf.py dep <producer> <test-bead>`.
- `oversized_phases`: split phases declaring >15 target files so phase review diffs stay small.

For manual batch creation without a graph, run `bd create -f plan.md --json`.

## Planning Mode

Write a plan via `/sculptor` or directly, then import via `import-graph` or `bd create -f`. Every task description must include:
1. **Target files** (`Files (new):`, `Files (modifies):`) — required for `conflict-check`.
2. **Parallel markers** (`[parallel]`) — only on tasks with zero cross-dependencies.
3. **Observable acceptance criteria** (`AC:`) — testable end-to-end behavior, not "function exists".
4. **Spec citations** (`Spec: spec.md §N`) — every spec section must map to ≥1 task.

Full rules (batching, soft-deps, verbatim identifiers, consumers, `Counterparts:`, `Negative-Boundary:`): [PLANNING.md](PLANNING.md).

After planning, run [SKILL-DISPATCH.md](SKILL-DISPATCH.md) § Execution Setup. Consult `.beads/decision-tree.md` if task intent is ambiguous.

## Context Management

Details: [CONTEXT-MANAGEMENT.md](CONTEXT-MANAGEMENT.md).
- Store context in `.beads/context-{plan-name}/`; only the orchestrator writes these files.
- Archive by **byte size** (not line count): run `tf.py archive-context` when any context file exceeds ~48 KB (few huge summaries bypass line-count triggers and bloat downstream prompts).
- Include summaries, decisions, file lists, and contracts. Exclude source code, diffs, build logs, and debug output.

## Session End Protocol

1. **Run the strictest gate** (the pre-push hook / CI command, including lint — not a weaker subset). If it fails, dispatch a fix worker.
2. **Spot-check real behavior** (tests passing ≠ feature working): execute 2–3 primary CLI/API/UI flows and ≥1 edge-case AC. If broken, dispatch a fix worker.
3. **Push:**
   ```bash
   git remote -v | grep -q push && git push || echo "No remote configured, skipping push."
   ```
   Do not run deprecated `bd sync`.
4. **Optional (high-stakes features):** Recommend an independent post-session verification run with zero orchestrator history against live services.

Troubleshooting and error recovery: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
