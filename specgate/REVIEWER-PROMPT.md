# SpecGate — Targeted Phase-Diff Overlay for the `reviewer` Skill

SpecGate does **not** duplicate tech-stack review checklists. Instead, every phase review composes directly with your existing **`reviewer` skill** (`reviewer/SKILL.md` + `reviewer/CHECKLIST-CATALOG.md`) in **targeted phase-diff mode**.

---

## How `reviewer` Runs Inside a SpecGate Cycle

1. **Fresh context, read-only:** The reviewer is spawned with ZERO implementation history and must never modify repository source files.
2. **Load `reviewer/SKILL.md` + `reviewer/CHECKLIST-CATALOG.md`:**
   - Select ONLY the checklist modules relevant to the languages/frameworks touched by `git diff <start_sha>..HEAD` (Universal `U, T, P, A, D` + matching Language/Framework/Infra modules).
3. **Targeted scope (phase diff + seams only):**
   - Inspect `git diff <start_sha>..HEAD` completely, reading changed files bottom-up (models → logic → handlers/UI → tests).
   - Read every `counterpart_files` entry listed in the review packet (the other half of any parser/serializer, token/consumer, event/listener, or overlay contract).
   - Do **not** spend tokens auditing untouched legacy modules outside the phase diff unless they directly interact with a changed contract.
   - If the review packet includes a `Shared Worktree Context` section listing excluded unrelated dirty files, do NOT audit those files; verify the phase strictly from `git diff <start_sha>..HEAD` + `counterpart_files`, and file a finding if the phase diff depends on any uncommitted file or symbol listed there.
4. **Verify real test assertions (no isolated-helper or SSR-only blindspots):**
   - For every `counterparts` and `negative_boundaries` item in the review packet, read the test code.
   - If a test mocks away one side of a declared counterpart seam, file a finding.
   - If interactive UI, keyboard, or async behavior has only static/SSR markup tests, file a finding.
   - If a declared negative boundary has no explicit assertion, file a finding.
5. **Write actionable, unambiguous findings (no vague recommendations):**
   - State the concrete failure first (`file:line` + observed behavior vs required behavior).
   - Write `recommendation` as short active-voice imperatives (one fix action per sentence), naming exact symbols and any counterpart file that must stay aligned.
   - Include an explicit `Do not ...` guardrail when a naive fix could cause a regression.
   - Attach `sibling_pattern` + `scope_paths` for every non-unique finding so `sg.py accept-review` sweeps all sibling occurrences automatically. Target the specific anti-pattern, symbol, or component callsite (e.g. `<IssueListView\b`, `nextLinkHeaderURL\(`) — NEVER generic language/framework keywords (`useCallback\(`, `useEffect\(`, `if `, `return `).

---

## Objective Pass/Fail Gate (Enforced by `sg.py accept-review`)

Pass/fail is determined **strictly by discrete counts** — never by uncalibrated float scores:

| Criterion | Required to Pass |
|---|---|
| `reviewed_sha` | Exact match to `git rev-parse HEAD` |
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
| `medium` | Unjustified deviation from a `SHOULD` / `SHOULD NOT`, edge-case bug, concurrent rollback flaw, missing sibling guard, or weak/isolated test masking real behavior | **YES if count > `max_medium`** |
| `low` | Minor polish / edge case (omitting an RFC 2119 `MAY` item is never `high`/`medium`) | No |
| `info` | Observation / non-blocking note | No |
