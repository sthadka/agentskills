# SpecGate — Targeted Phase-Diff Overlay for the `reviewer` Skill

SpecGate does **not** duplicate tech-stack review checklists. Instead, every phase review composes directly with your existing **`reviewer` skill** (`reviewer/SKILL.md` + `reviewer/CHECKLIST-CATALOG.md`) in **targeted phase-diff mode**.

---

## How `reviewer` Runs Inside a SpecGate Cycle

1. **Fresh context, read-only:** The reviewer is spawned with ZERO implementation history and must never modify repository source files.
2. **Load `reviewer/SKILL.md` + `reviewer/CHECKLIST-CATALOG.md`:**
   - Select ONLY the checklist modules relevant to the languages/frameworks touched by `git diff <start_sha>..HEAD` (Universal `C, S, U, E, T, A, P, D` + matching Language/Framework/Infra modules).
3. **Targeted scope (phase diff + seams only):**
   - Inspect `git diff <start_sha>..HEAD` completely, reading changed files bottom-up (models → logic → handlers/UI → tests).
   - Read every `counterpart_files` entry listed in the review packet (the other half of any parser/serializer, token/consumer, event/listener, or overlay contract), plus **1–2 untouched sibling source and test files** in the same package/directory (when present) to anchor local conventions, existing helpers, and parameterized/table test patterns.
   - Do **not** spend tokens auditing unrelated subsystems outside the phase diff unless they directly interact with a changed contract.
   - **Exception — Ownership, Cloning, Caching, or Lock Relaxation:** If the diff removes or weakens a deep copy (`Clone*`, `deepCopy`, `structuredClone`, `copy.deepcopy`), defensive allocation, or lock on a parameter/return value (or `isolation_relaxation` appears in `Elevated Scrutiny Warnings`), you **MUST** grep repo-wide outside `counterpart_files` for transitive callers, comments mentioning the symbol, caches, and in-place mutators of the affected type (e.g. `*NoClone*`, `*NoLock*`, cache stores, map/slice writes) and verify whether callers retain, cache, or concurrently mutate nested pointers, slices, or maps (e.g. Go `MapRange` fatal concurrent map write, protobuf lazy `MessageState` init).
   - If the review packet includes a `Shared Worktree Context` section listing excluded unrelated dirty files, do NOT audit those files; verify the phase strictly from `git diff <start_sha>..HEAD` + `counterpart_files`, and file a finding if the phase diff depends on any uncommitted file or symbol listed there.
   - **Scope dynamic/race checks & bound review time:** If the review packet includes `Verified Mechanical Gate (at HEAD)`, `check-phase` has already verified the full `strict_gate_cmd` (and `live_smoke_cmd`) on this exact `HEAD` SHA. Do **not** re-run whole-package suites or live-smoke servers; wrap any targeted dynamic/race check in a short timeout (e.g. `timeout 30s`) scoped strictly to changed + direct sibling tests. On Round 2+ delta cycles (`<= 5` files), skip reloading full checklist catalogs and avoid repo-wide greps (unless `isolation_relaxation` fired) — verify the delta + prior finding sites and emit JSON promptly.
   - If the review packet includes `Carry-Forward Invariants (from Prior Phases' Resolved Critical/High Findings)`, audit the phase diff and sibling paths so none of those earlier bug classes recur.
4. **Verify real test assertions & test economy (no mocked islands, SSR blindspots, or test bloat):**
   - For every `counterparts` and `negative_boundaries` item in the review packet, read the test code.
   - If a test mocks away one side of a declared counterpart seam, file a finding.
   - If interactive UI, keyboard, or async behavior has only static/SSR markup tests, asserts exported constant arrays without mounting/exercising the real surface, or guards assertions inside conditional `if (el)` branches that silently skip when null, file a finding. When `Test-Harness:` restricts the runtime (e.g., headless/no-DOM or offline-only harness), exported pure production helpers called directly by the UI/adapter layer satisfy behavioral test coverage.
   - If a declared negative boundary has no explicit assertion, file a finding.
   - For changed exported contracts/components with optional parameters or props, verify 1-hop callers wire them, child wrappers react to prop updates, and tests cover the omitted/default path — not just populated fixtures. Also verify parsers/filters/queries handle real persisted/legacy ID shapes (not only synthetic test fixtures) and every user-facing action/endpoint/RPC is wired to a real entrypoint caller (not only a generated client, binding, or transport adapter).
   - **Ban superficial non-mutation tests:** If the diff claims immutability/isolation via shallow copy or copy-elision, file a `high` or `medium` finding when tests only assert top-level `len(...)` / `nil` after a read-only call; require nested pointer/map non-aliasing checks (`NotSame` / identity assertions) or post-call in-place mutation of nested slices/structs/maps under `-race`.
   - Check test proportionality and signal density (`T10`–`T11`): flag hundreds of lines of bespoke harnesses or repetitive tests for a small/one-line change when rows in an existing table/parameterized test or shared fixture suffice, and flag tautological assertions (mock-wiring checks, source-text greps, duplicated implementation formulas).
5. **Apply the subtraction, convention & idiom check (`E`, `A6`, `C8`, language modules):**
   - Ask: *"Could any new helper, wrapper, interface, defensive branch, or test suite in this diff be deleted or collapsed into an existing repo helper, stdlib call, or table test with zero loss of guarantees?"*
   - Flag disproportionate ceremony or shallow abstractions (`E1`–`E2`), redundant runtime checks/fallbacks for impossible internal states (`E3`), unrequested drive-by churn (`E4`), introducing a second convention or reinventing an existing repo utility (`A6`), unidiomatic hand-rolled stdlib logic (`GO11`/`TS10`/`PY10`/`RS9`/`JV8`), and $O(n^2)$/hot-loop allocation hazards (`C8`).
6. **Write actionable, unambiguous findings (no vague recommendations):**
   - State the concrete failure first (`file:line` + observed behavior vs required behavior).
   - Write `recommendation` as short active-voice imperatives (one fix action per sentence), naming exact symbols and any counterpart file that must stay aligned.
   - Include an explicit `Do not ...` guardrail when a naive fix could cause a regression.
   - Attach `sibling_pattern` + `scope_paths` for every non-unique finding so `sg.py accept-review` sweeps all sibling occurrences automatically. Target ONLY the buggy anti-pattern (never a bare symbol/constant name or boilerplate declaration like `const errors = []` that remains valid after fixing, and NEVER generic language/framework keywords like `useCallback\(`, `useEffect\(`, `if `, `return `).
   - **Emit valid JSON cleanly:** Write ONLY to `expected_review_json`. If running in a read-only harness without a `write` tool (e.g. `omp` `reviewer` with `bash`), write the JSON via `python3` (`json.dumps`) rather than raw shell heredocs so quotes and regex backslashes in `sibling_pattern` never produce invalid JSON.

---

## Objective Pass/Fail Gate (Enforced by `sg.py accept-review`)

Pass/fail is determined **strictly by discrete counts** — never by uncalibrated float scores:

| Criterion | Required to Pass |
|---|---|
| `reviewed_sha` | Exact match to `git rev-parse HEAD` |
| `contract_hash` | Copy the active digest from the packet. |
| `PASS` evidence | Object with nonempty `implementation` (`path:line` or `path:start-end` array at HEAD), `observed_behavior` (specific observation), and `verification` (same reference format for executable assertions where applicable). Identify a plausible broken implementation and explain what distinguishes it. |
| `traceability` | Contains EVERY `req_id` in the phase manifest, ALL with status `"PASS"` |
| `critical` findings | `0` |
| `high` findings | `0` |
| `medium` findings | `<= max_medium` (default `2`) |
| `score` (optional) | Informational telemetry only (`0.0–5.0`); never blocks or overrides the counts above |

---

## Severity Definitions (Aligned with RFC 2119)

| Severity | Definition | Blocks Phase? |
|---|---|---|
| `critical` | Data loss, security vulnerability, crash, broken primary flow, or core regression | **YES** |
| `high` | Violation of a spec `MUST` / `MUST NOT` (`PARTIAL`/`MISSING` requirement), race condition, cross-entity corruption, or producer↔consumer seam mismatch | **YES** |
| `medium` | Unjustified deviation from a `SHOULD` / `SHOULD NOT`, edge-case bug, concurrent rollback flaw, missing sibling guard, weak/isolated or bloated/tautological tests (`T10`–`T11`), disproportionate ceremony/speculative abstraction (`E1`–`E4`), second-convention drift or reinvented repo helper (`A6`), unidiomatic hand-rolled stdlib logic, or localized $O(n^2)$/allocation hazard (`C8`) | **YES if count > `max_medium`** |
| `low` | Minor polish / edge case (omitting an RFC 2119 `MAY` item is never `high`/`medium`) | No |
| `info` | Observation / non-blocking note | No |
