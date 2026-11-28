---
name: beadflow
description: Single-agent executor that plans and implements work directly with Beads (bd) — low overhead, stateless, no worker registry. Use for 5–15 task builds fitting in 1–2 context windows, breaking down PRDs/specs, or executing sculptor beads graphs.
allowed-tools:
  - Read
  - Write
  - Edit
  - "Bash(bd:*)"
  - "Bash(python3:*)"
  - "Bash(git:*)"
  - Agent
---

# BeadFlow — Single-Agent Planning & Execution with Beads

You plan AND implement work directly using **Beads** (`bd`) as the system of record. Dispatch sub-agents only for small `[parallel]` bursts; do everything else yourself.

**When to reach for another executor instead:**
- **15+ tasks / multi-window / repeating domains** → [`/treeflow`](../treeflow/SKILL.md) ([tradeoffs](../ref/beadflow-vs-treeflow.md)).
- **Tight cross-cutting seams (design systems, UI/state refactors)** needing hard contract manifests & per-phase adversarial reviews → [`/specgate`](../specgate/SKILL.md).

## Rules

1. **Beads is the state** — `bf.py ready` + `bd list --status=in_progress` recovers everything after compaction or restart.
2. **Quality at close** — close via `python3 .beads/bf.py close` (blocks uncommitted/untracked files, newly added dead-code markers, `Task N:` commits, and failed/evidenceless `--ac-results`).
3. **Batch-first, JSON-compact** — `bd create -f` or `import-graph` for multiple issues; chain with `&&`; pipe `bd --json` through `| jq -c`.
4. **Strict phase gates** — run `python3 .beads/bf.py smoke-test` between phases using the project's strictest gate (check `.git/hooks/pre-push`, `Makefile` `ci`/`lint`, `.github/workflows/*.yml`).

## Routing

| Input shape | Path |
|---|---|
| Only creating/listing/updating/closing beads (no implementation) | Use `bd` directly. Skip `bf.py` and the loop. STOP. |
| Sculptor dir (`plan.md` + `spec.md` + `idea.md`), no graph yet | Run `/sculptor export-beads <dir>`, then Sculptor Import below. |
| `.beads/beads-graph.jsonl` exists | Entry Protocol → Sculptor Import below. |
| Existing beads with ready work | Entry Protocol → [SKILL-EXECUTION.md](SKILL-EXECUTION.md). |
| No `.beads/` repository | `bd init` → Entry Protocol → Planning Mode. |

## Entry Protocol

Run `bf.py init` from `.beads/bf.py` if present, otherwise the `bf.py` alongside this skill (e.g. `~/.omp/agent/skills/beadflow/bf.py` or `~/.claude/skills/beadflow/bf.py`):

```bash
python3 <skill-dir>/bf.py init --bd-path "$(which bd 2>/dev/null || echo bd)"
python3 .beads/bf.py ready
```

Confirm `"bd_ok": true` in `init` output (also copies `bf.py` to `.beads/` and ensures `.beads/` is in `.gitignore`). If no ready tasks return, inspect state:
```bash
bd blocked --json | jq -c && bd list --status=open --limit 500 --json | jq -c
```

## Sculptor Import

```bash
python3 .beads/bf.py import-graph .beads/beads-graph.jsonl
python3 .beads/bf.py validate-graph --plan <plan.md>
```

1. **Repair graph edges** if `validate-graph` flags over-linearized serial chains or under-linked test beads:
   - Break false serial edge: `python3 .beads/bf.py dep <blocker> <blocked> --remove`
   - Add missing edge: `python3 .beads/bf.py dep <blocker> <blocked>`
2. **Load handoff context:** read `.beads/glossary.md` (ubiquitous language) and `.beads/invariants.md` (cross-cutting contracts) if present. Consult `.beads/decision-tree.md` if task intent is ambiguous.
3. Verify ready tasks: `python3 .beads/bf.py ready`, then enter [SKILL-EXECUTION.md](SKILL-EXECUTION.md).

## Planning Mode (Goal / PRD)

1. Identify epic, phases, and tasks. Write `.beads/plan.md` (format in [COMMANDS.md](COMMANDS.md)).
2. Create issues: `bd create -f .beads/plan.md --json | jq -c`
3. Wire deps: `python3 .beads/bf.py dep <blocker> <blocked>` (idempotent). Hierarchy: `bd dep add <child> <parent> -t parent-child`.
4. Validate: `python3 .beads/bf.py validate-graph --plan .beads/plan.md && python3 .beads/bf.py ready`

**Task-authoring rules:**
- **1 focused session max**; start with a Setup task; mark `[parallel]` / `[TDD]` where applicable.
- **Explicit file scope**: `Files (new):` / `Files (modifies):` — powers `bf.py conflict-check`.
- **Observable ACs + verbatim spec refs**: cite `Spec: spec.md §N` and copy CLI flags, field names, and symbols verbatim.
- **Producer names its consumer**: state which task/caller uses each new module so nothing lands as dead code.
- **One task per command/module** for cross-command features; reference symbol names, never line numbers.

## Execution

Follow [SKILL-EXECUTION.md](SKILL-EXECUTION.md): `ready → claim → red → green → test → commit → bf.py close → loop`, with `bf.py smoke-test` at phase boundaries.

## Compaction, Pause & Promotion

**Recover after compaction or restart:**
```bash
python3 .beads/bf.py ready && bd list --status=in_progress --json | jq -c
```
Read `.beads/RESUME.md` if present. Before a planned pause or between phases, update `.beads/RESUME.md` with: **shipped exported symbols/APIs**, key decisions, active invariants, and the next phase.

**Promote to `/treeflow` mid-flight** (if context fills before you're halfway):
1. Commit and `bf.py close` any in-progress bead.
2. Run `tf.py init <plan-name> --epic <epic-id> --build-cmd "<strict-gate>"`.
3. Seed `worker-context.md` from `.beads/glossary.md`, `.beads/invariants.md`, and `.beads/RESUME.md`.
4. Continue in `/treeflow` Execution Setup.

## Session End

1. **Final gate:** `python3 .beads/bf.py smoke-test --build-cmd "<strict-gate>" --spec .beads/spec.md` (omit `--spec` if no spec file; missing spec gracefully skips).
2. **Acceptance verification:** spot-check 2–3 real behaviors (run primary CLI/API/UI flow + one edge case) — tests passing ≠ feature working. For high-stakes builds, recommend an independent adversarial `/reviewer` pass.
3. **Push:**
   ```bash
   git remote -v | grep -q push && git pull --rebase && git push || echo "No remote configured, skipping push."
   ```

## Do This Instead

- Close every bead via `bf.py close` (not raw `bd close`) and claim with `bd update <id> --claim` before coding.
- Use `bf.py dep <blocker> <blocked>` (never `bd dep add A B`, whose args are reversed).
- Keep discovered out-of-scope follow-ups as standalone beads (`--deps "discovered-from:<id>"`), not `--parent <epic>` (open children block epic closure).
- Serialize `[parallel]` tasks (or isolate with `git worktree`) in compiled shared-tree repos where concurrent builds/commits race.

**Reference:** [SKILL-EXECUTION.md](SKILL-EXECUTION.md) | [COMMANDS.md](COMMANDS.md)
