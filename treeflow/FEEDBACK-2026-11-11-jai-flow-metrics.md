# TreeFlow Feedback — jai Flow-Metrics Epic (2026-11-11)

Firsthand feedback from orchestrating a 25-task epic to completion with the treeflow skill,
plus the follow-on cleanup (history rewrite) and a real-data acceptance run. Grounded in the
actual orchestration (this session's context), not reconstructed.

## Session Profile

- **Project:** `jai` — mature Go 1.25.5 CLI + local SQLite (CGO/fts5) + MCP + TUI for Jira.
  Added a portable flow-metrics suite (`internal/metrics`) with CLI/MCP/TUI/dashboard consumers.
- **Plan:** pre-existing beads graph — 1 epic (`jai-xoi`) + 25 child tasks **M00–M24** across
  4 phases (Correctness → Narrow pipeline → Generalize → Visualize/verify). Graph authored by a
  prior planning session; this run was **execution-only**.
- **Harness reality:** orchestrator ran in **omp**, not Claude Code. Workers were one-shot `task`
  subagents; "SendMessage" == `write agent://<id>`; "task-notification" == `wait` delivery;
  there was no native agent-team reuse.
- **Dispatch pattern:** **12 sequential worker batches** (not parallel) + 2 revived-worker
  follow-ups for cross-worker commits.
- **Outcome:** all 25 core beads closed; `make check` green at every bead and every phase gate;
  29 commits; branch pushed; epic force-closed; 3 discovered-work follow-ups filed. Real ROX
  dataset (37,762 issues) rebuilt in ~3s and all ~24 metrics produced sane numbers.

## What Worked Well (keep)

- **Phase-gated `make check` between waves** gave a clean, trustworthy signal. Every worker left
  the tree green, so each wave started from a known-good base. This is the backbone of the method.
- **Layered context via `worker-context.md` + per-wave "shipped APIs" appends.** After each wave I
  appended the *exact exported symbol names* (e.g. `NewStore`, `Service.Compute(Query)`,
  `ReplayScalar`, `IntervalIndex`) to the context file. Downstream workers consumed them verbatim
  and **never reimplemented** upstream logic. This single habit prevented the most expensive class
  of multi-agent failure (duplicate/forked implementations). Recommend the skill promote it to an
  explicit required step, not just "accumulate summaries".
- **Token discipline from `tf.py notify --summary`.** Extracting a one-line summary + context% and
  discarding the full `<task-result>` kept orchestrator context flat across 12 long workers.
- **Owner-routed commits for cross-worker fixes.** When worker B touched worker A's file (a gofmt
  nit), the rule "don't commit on its behalf — message the owner" worked: I revived the idle owner
  via `write agent://` and it committed. Clean ownership, correct attribution. Keep this rule.
- **`tf.py init` resetting `.beads/active-plan`** cleanly superseded a stale prior plan
  (`rit-gaps`) with zero confusion. Resume/sync story is solid.

## What Should Be Better (ranked by impact)

### 1. Shared working tree + compiled language defeats the parallel-wave model
This was the single biggest constraint and the skill does not address it. The whole "parallel
waves, up to 6 concurrent workers, `wave-plan`/`conflict-check`" apparatus assumes workers can run
concurrently against one checkout. For a compiled language (Go here; also Rust/C++/TS-with-project-
refs) that is **unsafe even when file sets are disjoint**:
- `conflict-check` prevents two workers *writing the same file*, but not **compile coupling**:
  package `cli` imports `sync` and `mcp`; while `sync` is mid-edit (uncompilable), any other
  worker's `make check`/`go build ./...` fails spuriously.
- Concurrent `git add`/`git commit` race on `index.lock`.

I ran the entire epic **sequentially** as a result. The skill should: (a) explicitly call out this
hazard; (b) recommend **git worktrees (one checkout per concurrent worker)** with an integration/
merge step as the real parallelism mechanism for compiled, shared-tree projects; and (c) default
compiled-language shared-tree runs to sequential batches unless worktrees are used. Right now the
skill oversells parallelism for a large class of real repos.

### 2. Gate command must match the pre-push / CI gate (include lint)
Workers and phase gates ran `make check` (gofmt + vet + test). The repo's **pre-push hook runs
`make ci` (= check **+ golangci-lint**)**. Everything was green through 29 commits, then the final
`git push` was rejected by one `staticcheck` finding no gate had run. The skill should instruct the
orchestrator to **discover and use the project's strictest gate (the pre-push/CI command) at phase
gates**, not a weaker subset. A late push-time failure after a "done" epic is avoidable.

### 3. `tf.py` CLI has drifted from SKILL.md
Documented commands didn't match the installed `tf.py`:
- `validate-graph` (in SKILL.md "Graph Import Format") → actual is `validate-plan`.
- `wave-plan --epic <id>` (implied) → actual requires `--beads <list>`.
These cost a couple of failed calls each. The skill's command surface and `tf.py --help` should be
regenerated together (a doctest or a `tf.py help`-vs-docs CI check would prevent drift).

### 4. "dispatch" (state) vs "spawn" (agent) is conflated
`tf.py dispatch` only *records* state; the actual worker spawn is harness-specific (I used the
`task` tool). A newcomer reading SKILL.md expects `dispatch` to launch the agent. Separate the two
concepts explicitly and give the omp mapping (`task` to spawn, `write agent://` for SendMessage,
`wait` for notifications) alongside the Claude Code mapping. The Entry Protocol's
"`ToolSearch: SendMessage`" is Claude-Code-specific and is a dead instruction in omp.

### 5. Discovered-work beads parented to the epic block epic closure
Following the skill's "`bd create` discovered work under the epic" guidance, my 3 follow-up beads
became open children of `jai-xoi`, so `bd close jai-xoi` refused without `--force`. The skill should
note this and recommend either parenting discovered-but-out-of-scope work **as siblings** (not
children) or documenting the `--force` close + rationale. Minor but surprising at the finish line.

### 6. `tf.py notify` bead_status often "unknown"
`notify` frequently returned `"bead_status":"unknown"` even when the worker had already
`worker-close`d the bead (confirmed separately via `bd list --status=closed`). Not harmful, but it
undermines the "notify is the source of truth for closure" story and tempts an extra verification
call. `notify` should reconcile against `bd` and report the real status.

### 7. Right-sizing guidance should be context-budget-based, not task-count-based
The "≥1.5 tasks/worker" heuristic is a poor proxy for large compiled tasks. My 2–3-bead Go workers
hit **130–190K context** (store+locking+two-process test; replay+membership). The real limiter is
per-worker context budget vs. bead size, not count. Recommend guidance like: "batch until estimated
worker context ≈ 60–70% of the model window; a single bead that writes a new subsystem + tests is
often a whole worker." A 4-bead batch would have overflowed.

## Net

The method is sound and the context-layering is genuinely excellent — it produced a coherent 25-task
subsystem with zero forked implementations and a green tree throughout. The gaps are about (a) being
honest that **parallelism needs isolated checkouts for compiled/shared-tree repos** (#1), and
(b) **matching the real CI gate** so "done" means pushable (#2). Fix those two and the skill
delivers on its promise for serious codebases, not just greenfield Python.
