---
name: router
description: Ask which skill or flow fits your situation. A router over the skills in this collection.
disable-model-invocation: true
---

# Router

You don't remember every skill, so ask. A **flow** is a path through the skills. Most work runs along one **main flow**; a few skills stand alone.

```mermaid
flowchart LR
  idea([vague idea]) --> sculptor[/sculptor/]
  sculptor -->|beads graph + glossary| exec{shape?}
  exec -->|high-craft / tight seams| specgate[/specgate/]
  exec -->|fits 1-2 windows| beadflow[/beadflow/]
  exec -->|too big / many phases| treeflow[/treeflow/]
  specgate --> ship([ship])
  beadflow --> reviewer[/reviewer/]
  treeflow --> reviewer
  reviewer --> ship
```

## The main flow: idea → ship

1. **`/sculptor`** — turn a vague idea into an implementation-ready **spec + plan + beads graph**. Runs a structured interview (design tree, frontier, rounds, recommended answers) and leaves a paper trail (a domain **glossary** and hard-to-reverse decisions), then exports `.beads/beads-graph.jsonl` for the executors. Start here for any non-trivial build. Writes only markdown, never code.

2. **Execute the plan.** Pick the executor by quality-vs-scale shape:
   - **`/specgate`** — **quality-first, contract-enforced**: direct sequential execution in the main session for architecture & seams (parallel write swarms code-blocked unless backed by a compiler/lint oracle), single-source markdown-compiled contracts (`sg.py`), hard-fail mechanical gates, targeted per-phase fresh-context review via `/reviewer` (gated on objective counts: 0 Critical/High, 100% spec PASS), and automated class-wide sibling sweeps. Best for design systems, cross-cutting refactors, and high-craft builds where 0–1 review rounds beat raw parallelism.
   - **`/beadflow`** — you are the single executor, working the graph **bead by bead** yourself (sub-agents only for small `[parallel]` groups). Low overhead. For projects that fit in one or two context windows (~5-15 tasks).
   - **`/treeflow`** — **pure orchestrator**: you never touch code, you dispatch the graph to named background **workers** (sequential by default; opt-in parallel waves for disjoint packages), keeping the orchestrator lean. For work too big for one window, 15-50+ tasks, or repeating-domain phases.

   A beadflow session can be promoted to treeflow when context fills before you're halfway. Full tradeoffs and the decision flowchart: [beadflow-vs-treeflow.md](../ref/beadflow-vs-treeflow.md).

3. **`/reviewer`** — verify: tech-stack checklists and a structured report. Run it adversarially after implementation — assume the implementation is wrong until proven otherwise (`specgate` runs this per phase automatically).

## Standalone

- **`/session-viewer`** — parse and inspect Claude Code session JSONL (view, analyze, or debug a session). Off every flow; reach for it when the session itself is the subject.

## Deprecated

- **stateflow** — an earlier orchestration variant (the `awty` workflow engine on top of `tf.py`). Superseded by **`/treeflow`**. Don't start new work with it.

## Invocation model

- **Model-invoked** — the agent can auto-reach these, and you can also type them: `sculptor`, `specgate`, `treeflow`, `beadflow`, `reviewer`, `session-viewer`.
- **User-invoked** — only you type it: `router` (this skill).

Keep this map honest: when a skill is added, removed, renamed, or deprecated, update this file **and** the README in the same change. A router that lies is worse than none.
