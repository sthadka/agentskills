# TreeFlow Feedback — acs-weekly-report Autonomous Build (2026-10-02)

Firsthand feedback from orchestrating a full greenfield build with the treeflow skill, plus a
follow-on doc/cleanup task. Grounded in the actual run (orchestrator context) and cross-checked
against the Claude Code harness sessions via the session-viewer skill.

## Session Profile

- **Project:** `acs-weekly-report` — greenfield Python 3.14 / `uv` CLI tool (24 modules, 9
  sub-commands, Slack/Jira/GitHub/GDocs/Workday/hp-status/manager-text adapters, compounding
  KB + continuity ledger, LLM synthesis, approval-gated delivery).
- **Plan:** 35 beads (34 tasks + 1 epic), imported from a sculptor graph, organized by me into
  **8 phases** (Setup → Foundation → Sources → Gather/Collate → KB/Ledger/Maintain →
  Synthesize/Feedback → Deliver/Status/Doctor/CLI → Skill/E2E).
- **Harness reality:** orchestrator ran in **omp**, not Claude Code; workers were **one-shot
  `task` subagents** (no persistent agent teams, no `SendMessage` reuse).
- **Spans a pause:** user said "pause for today" after Phase 3, then "continue" twice — exercised
  the resume path (RESUME.md + `tf.py sync` + `tf.py ready`).
- **Outcome:** all 35 beads closed; 236 hermetic tests + 4 `@pytest.mark.live`; full live pipeline
  verified (live `claude` harness) producing collated + final + valid unpushed delivery plan.

## Session Statistics

- **~28 worker dispatches for 34 task-beads** → ~1.2 tasks/worker (below the skill's ≥1.5 target;
  see Improvement #8 — a sequential pipeline structurally resists batching).
- **Batched workers:** `setup-1` (4 beads), `foundation-data-1` (2), `sources-misc-1` (3);
  `contract-1` refactored 5 adapters under one bead. Largest parallel wave: **6 workers** (Phase 2
  source adapters).
- **Test growth across gates:** 37 → 105 → 141 → 155 → 170 → 190 → 236 (non-live), +4 live.
- **Live-harness footprint:** session-viewer shows **16 Claude Code sessions created on 2026-10-02**
  — alternating `PONG` skip-guard probes and ~800-token synthesis passes (Phases 5 & 7). Each live
  synthesis/e2e run cost ~57–65s.
- **One cross-worker integration defect** surfaced and was reconciled before it reached a gate
  (adapter signature divergence — see #1).

## What Worked Well (keep)

- **`worker-prompt --write-file`** was the single biggest context saver — orchestrator saw ~100
  tokens of JSON per dispatch instead of 2–5k of prompt. Kept my context lean across 28 dispatches.
- **`ready → dispatch → notify --auto → worker-close` loop** was smooth; `--auto` correctly
  inferred bead/files/skill from the git diff every time.
- **Per-phase build gates** (`uv run pytest -q -m "not live"`) gave a clean, fast signal between
  waves; the `-m "not live"` default kept gates ~0.3s while live tests stayed opt-in.
- **`tf.py sync` on resume** cleanly retired all 15 stale idle workers from the pre-pause session —
  resume "just worked."
- **Dolt-backed bd** handled 35 beads + concurrent worker claims without lock contention.
- **Discarding worker `<result>` after extracting a 1-line summary** kept accumulation bounded;
  I never needed to re-read a completed worker.

## What Needs Improvement

### 1. Sibling-implementation waves need an enforced shared interface (highest leverage)
The Phase 2 wave dispatched 6 adapters in parallel. They wrote to **distinct files** (so
`conflict-check` reported no conflict) yet each invented a **different `gather()` signature** —
`gather(scope: Scope, *, week, cache, config)` (jira/github) vs the scaffold
`gather(config: dict, scope: str)` (slack/workday) vs other variants (gdocs/hp_status/manager_text).
This is invisible to file-level conflict analysis but is a real integration break: the downstream
`gather` command couldn't consume them uniformly. It cost an extra normalization pass (I expanded
the `n29` contract-test bead to refactor 5 adapters first).

- **Recommendation:** add explicit guidance (and a `conflict-check` signal) for *N implementations
  of one role*. Before such a wave, the orchestrator MUST either (a) land **one reference
  implementation as a tracer** and let the rest follow it, or (b) write the **exact shared
  signature into `worker-context.md`** so every sibling conforms. The skill already has
  "tracer-bullet first wave" for architecture; extend it to "**interface tracer** for sibling
  implementations." `conflict-check` could flag "≥3 beads whose titles match a common role
  (`sources/*.py`) with no shared-signature annotation."

### 2. `conflict-check`/`wave-plan` over-rely on `Files:` annotations the plan lacked
Sculptor beads had no `Files:` lines, so `conflict-check` returned `unparseable`/`inferred` for
most beads and I planned waves by reading the dependency graph manually. The machinery degraded to
"no help."
- **Recommendation:** infer target files from bead titles more aggressively (titles here literally
  contained `src/weekly_reports/sources/jira.py`), and have `ready` emit a coarse parallel-safety
  hint even without `Files:`.

### 3. `spec-trace` is "mandatory" at gates but there was no `spec.md`
Beads cited `Spec: spec.md §…`, but the repo had no `spec.md` — contracts were inlined in each bead
(`Contract:`/`Consumed by:`/`POSTCONDITION:`). SKILL-DISPATCH makes `spec-trace` mandatory at every
phase gate; that is impossible here, so I skipped it and relied on integration-test beads instead.
- **Recommendation:** detect a missing spec and **downgrade gracefully** — either treat bead
  descriptions as the spec of record, or make `spec-trace` a no-op-with-warning rather than a
  mandatory step that can't run. The "you still owe spec-trace" admonition should be conditional.

### 4. `validate-graph` should catch under-linked integration/test beads
Several test/integration beads were "ready" per the graph but logically had to wait for the things
they test. E.g. `bsr` ("foundation composes") listed only the **setup** tasks as blockers, not the
foundation modules (`models`/`config`/`harness`/`cache`) it actually exercises. Same for `ecj`,
`stw`, `k9y`. I serialized them by hand. If I had trusted "ready," tests would have run against
absent code.
- **Recommendation:** `validate-graph` should flag "a test/integration bead whose declared blockers
  are a strict subset of the modules named in its own description" as **likely under-linked**, and
  suggest the missing edges. This is the inverse of the over-linearization check it already does.

### 5. Pipelines resist the batching ratio — say so
The skill targets ≥1.5 tasks/worker and warns "if worker count exceeds task count you're
over-spawning." But a linear pipeline (gather → collate → maintain → synthesize → deliver) is a
chain of **single-task phases**; each is one worker by necessity. I hit ~1.2 and it was correct.
- **Recommendation:** note that sequential-pipeline plans legitimately fall below the batching
  ratio; don't treat <1.5 as a smell when the dependency graph is a chain.

### 6. Harness-agnostic framing: demote the reuse machinery when `SendMessage` is absent
Roughly half of SKILL-DISPATCH (reuse decision tree, idle timeouts, `available` workers, "prefer
reuse of freshest idle worker") was dead weight here because omp workers are one-shot. The Entry
Protocol's `SendMessage` check handled the gate, but reuse is written as the default narrative.
- **Recommendation:** lead with a short "**if your harness has no persistent agents: batch at
  dispatch, always spawn fresh, ignore the reuse sections**" callout, and move the reuse tree
  behind that branch. Right now the skill reads as Claude-Code-first.

### 7. Ship a canonical live-test skip-guard recipe
Two beads (`k9y`, `4qn`) required live-harness/live-service tests ("do not mock"). I had to spell
out the `@pytest.mark.live` + probe-and-skip pattern in each worker prompt. Workers implemented it
well (a `PONG` harness probe that `pytest.skip`s when unavailable — visible in session-viewer), but
the pattern should be provided, not re-derived.
- **Recommendation:** add a copy-paste live-test skip-guard snippet to WORKER-PROMPT.md and a line
  in the gate guidance: "live beads → require `@pytest.mark.live` + skip-guard so `-m 'not live'`
  stays green."

### 8. `worker-close` "AC:" warning is pure noise
Nearly every worker reported a cosmetic `worker-close` warning that the summary "lacked an 'AC:'
prefix," while still returning `ok:true`. ~20 occurrences.
- **Recommendation:** either enforce the convention (reject/rewrite) or drop the warning. As-is it
  trains the operator to ignore `worker-close` output.

### 9. `tf.py ready` latency in a tight loop
`ready` took ~15s on several calls (it supplements `bd ready` with a `bd list` scan). Across a
28-dispatch loop that is minutes of pure wait.
- **Recommendation:** cache the open-set within a wave, or expose a `--fast` that trusts `bd ready`.

### 10. Duplicate/late `notify` events
The first `notify` for `setup-1` emitted `closed` then `late:true` twice in one call. Handled per
the "treat late as silent no-op" rule, but the same command double-printing was briefly confusing.

## Context & Token Management

- `--write-file` + result-discarding kept orchestrator context healthy through an 8-phase build.
- The pause/resume path worked because I wrote a `RESUME.md` checkpoint (next-phase, invariants,
  key decisions) into the context dir. This isn't in the skill's happy path but should be —
  **"before a planned pause, write RESUME.md"** deserves a one-liner in the Session End section.
- The decided **adapter contract** went into `worker-context.md` mid-run (after #1 surfaced); every
  subsequent worker picked it up. Writing cross-cutting decisions to worker-context as they're made
  is the right reflex and worked well.

## Worker Management

- One-shot workers meant all parallelism came from **dispatch-time batching**, not reuse. Batching
  trivial related beads into one worker (`setup-1` = 4 beads) was the main efficiency lever.
- The max-6 concurrent cap was never binding except the Phase 2 adapter wave (6).
- Cross-worker coordination via `write agent://<id>` worked once (jira-1 flagged the signature
  divergence to me mid-run) — a genuinely useful escape hatch that the skill under-advertises.

## Top Recommendations (ranked by leverage)

1. **Interface-tracer guidance for sibling-implementation waves** (#1) — would have prevented the
   only real integration defect of the build.
2. **Graceful `spec-trace` when no `spec.md`** (#3) — current "mandatory" guidance is unsatisfiable
   for bead-as-spec plans.
3. **`validate-graph` under-linked-test detection** (#4) — inverse of the existing
   over-linearization check; prevents tests running against absent code.
4. **Harness-agnostic framing; branch the reuse machinery** (#6) — half the dispatch doc is inert
   outside Claude Code.
5. **Ship a live-test skip-guard recipe** (#7) and **drop the "AC:" warning** (#8).
6. **Better `Files:` inference + a `ready` fast path** (#2, #9).

## Recurrence Summary (vs 2026-09-02 feedback)

New this run (harness/plan-shape specific): sibling-interface divergence (#1), missing-spec
`spec-trace` (#3), under-linked test beads (#4), one-shot-worker reuse mismatch (#6). The
`--write-file` context win and the per-phase gate discipline continue to be the skill's strongest
features.
