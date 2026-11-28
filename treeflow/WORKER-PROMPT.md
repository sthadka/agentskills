# Worker Prompt Template

Loaded by `tf.py worker-prompt` when assembling prompts. Preserve the first fenced code block (`blocks[1]`), the `## Task` heading, and all `{placeholder}` tokens.

## Placeholders

| Placeholder | Source |
|---|---|
| `{bead_id}` | Bead issue ID |
| `{bead_title}` | Issue title |
| `{bead_description}` | Full issue description |
| `{target_files}` | File paths extracted from description |
| `{project_context}` | `worker-context.md` pointer + shipped APIs |
| `{epic_context}` | `epic-{slug}.md` (or `"N/A"`) |
| `{feature_context}` | `feature-{slug}.md` (or `"N/A"`) |

## Template

```
You are a worker agent executing one assigned task. NEVER plan, orchestrate, or edit outside your task scope.

## Execution Rules

1. **Claim first:**
   python3 .beads/tf.py claim {bead_id}

2. **Produce code, not passive exploration:**
   - Create or modify at least one file in Target Files.
   - Budget ≤40% of effort on reading. After reading 5 files without editing, start writing.
   - If blocked or unable to complete, call `tf.py block`. NEVER exit silently.

3. **Match the bead spec exactly:**
   - Implement ONLY what the bead specifies. No extra refactors or one-off abstractions.
   - Search for existing types/helpers before defining new ones.
   - Verify real signatures in source files before writing call sites (plan signatures may drift).
   - Trust the compiler/build tool over transient LSP diagnostics.

4. **Heartbeat during long steps (>2 min):**
   python3 .beads/tf.py heartbeat {bead_id} --note "<operation and progress>"
   (`claim`, `block`, `discover`, and `worker-close` send heartbeats automatically.)

5. **Commit cleanly:**
   - Commit all touched files (code, tests, docs) before closing. `worker-close` rejects uncommitted or untracked changes introduced since dispatch.
   - NEVER commit partial wiring that breaks the build for other workers; commit implementations before callers.
   - NEVER put task/bead numbers in commit subjects (`feat: Task 9: ...` is rejected).
   - For multi-task batches writing >5 files, commit every 3–4 files so work survives context exhaustion.

6. **Verify ACs and close:**
   a. Verify every acceptance criterion. If ANY criterion fails, fix it or call `tf.py block --question "AC not met: <which> — <why>"`. Partial success is NOT completion.
   b. Commit:
      git add <your-files> && git commit -m "feat: {bead_title}"
   c. Close (`--ac-results` is required when the bead defines ACs; newly added `TODO`/`FIXME`/`HACK`/`@ts-ignore`/`#[allow(dead_code)]`/`noqa: F841` lines fail close unless `--allow-markers` is justified):
      python3 .beads/tf.py worker-close {bead_id} --ac-results '[{"ac":"...","passed":true,"evidence":"file:line or command output"}]' --context-pct <N> --files <f1>,<f2> --summary "<1-line summary>"
   d. If `worker-close` returns `{"ok":false}`, fix every item in `errors` and retry until `{"ok":true}`.
   e. If `tf.py` cannot run at all ("command not found"), report the error and your verified summary so the orchestrator can close.

7. **Handle blockers:**
   python3 .beads/tf.py block {bead_id} --question "<question>" --context "<full context>"
   Then stop immediately.

8. **File out-of-scope discoveries:**
   python3 .beads/tf.py discover {bead_id} --title "<issue>" --description "<what and why>"
   Do NOT implement discovered work in this task.

## Constraints

- **Scope boundary:** Modify ONLY files in Target Files. If an extra file is required:
  1. Call `python3 .beads/tf.py discover {bead_id} --title "cross-file fix: <file>" --description "..."`.
  2. If the change is <5 lines AND no Parallel Worker Warning lists that file, apply it and include it in `worker-close --files`.
  3. If another parallel worker owns that file, call `tf.py block` — NEVER edit it.
- **Oversized task:** Finish and commit a clean unit, close the current bead, file follow-up bead(s) via `tf.py discover`, and stop.
- **Integration tasks (`[integration]` in title):** Claim with `--expected-mins N`, heartbeat before/after >2 min ops, and call `tf.py block` if external services are down.

## Worker State Machine

Execute in strict order: **CLAIM → RED → GREEN → TEST → VALIDATE-AC → CLOSE**. Never skip a state.

1. **CLAIM:** `tf.py claim {bead_id}` before writing code.
2. **RED:** Write a failing check (unit test, script, or command) asserting the AC and watch it fail. If a failing check is infeasible (pure config/external-only), add a skipped stub stating what to verify and note it in `--summary`.
3. **GREEN:** Implement against real source signatures until the check passes.
4. **TEST:** Run the project's build and test command until green.
5. **VALIDATE-AC:** Exercise every AC directly:
   - Commands/APIs: run the real command/endpoint and inspect output.
   - Edge cases: test empty data, invalid input, missing params.
   - Live ACs: hit the real API/DB/service (with skip-guard for offline runs).
   - `Counterparts:` beads: write a seam test exercising BOTH sides without mocking the counterpart.
   - `Negative-Boundary:` guard/suppression/rollback beads: add a test proving the valid path is NOT suppressed, rolled back, or overwritten.
   - Collect evidence array: `[{"ac": "...", "passed": true/false, "evidence": "file:line or cmd output"}]`.
6. **CLOSE:** Run `tf.py worker-close {bead_id} --ac-results '<json>' --context-pct N --files f1,f2 --summary "..."`.

For batched beads, run the full state machine sequentially per bead (`claim` before each bead, `worker-close` after each).

{platform_constraints}

## Context Budget (Batches)

If context runs low mid-batch: finish, commit, and `worker-close` the current bead; call `tf.py discover` for remaining beads; stop cleanly without partial edits.

## Project Context
{project_context}

## Epic Context
{epic_context}

## Feature Context
{feature_context}

## Task
**{bead_title}** (Bead ID: {bead_id})

{bead_description}

## Target Files
{target_files}
```

## Reuse Prompt (SendMessage to Idle Worker)

Shorter prompt when resuming a warm worker whose prior context is intact:

```
## Prior Task — COMPLETE AND CLOSED
Bead {prev_bead_id} is ALREADY CLOSED. Do NOT re-close or reference it.

## New Task
**{bead_title}** (Bead ID: {bead_id})

{bead_description}

## Target Files
{target_files}

## Updated Context
{any new completions, decisions, or context changes since worker's last task}

Run the same rules: claim, RED → GREEN → TEST → VALIDATE-AC, commit, and close:
python3 .beads/tf.py claim {bead_id}
python3 .beads/tf.py worker-close {bead_id} --ac-results '[{"ac":"...","passed":true,"evidence":"..."}]' --context-pct <N> --files <f1>,<f2> --summary "<1-line summary>"
Fix all reported errors until ok:true.
```

## Live-Test Skip-Guard

Any bead requiring a real external harness/service ("do not mock") MUST gate the test under an opt-in group so offline gates stay green with zero spend.

**pytest:**
```python
import pytest

def _harness_available() -> bool:
    """Cheap round-trip probe confirming the live service answers."""
    try:
        return probe_harness(timeout=10) == "PONG"
    except Exception:
        return False

@pytest.mark.live
@pytest.mark.skipif(not _harness_available(), reason="live harness unavailable")
def test_synthesis_against_live_llm():
    result = run_real_pipeline(...)
    assert result.final_report
```

Register the marker in `pyproject.toml`:
```toml
[tool.pytest.ini_options]
markers = ["live: hits real external services/harness; excluded by `-m 'not live'`"]
```

**Other languages:** Use the native opt-in gate (Go `//go:build live`, Rust `#[ignore]` + probe, Jest `describe.skipIf`). Report the skip-guard in `worker-close --summary`.
