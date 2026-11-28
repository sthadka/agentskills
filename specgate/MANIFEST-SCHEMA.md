# SpecGate Contract Manifest Schema

Contracts enforce **deterministic code invariants** in `sg.py check-phase` and pass **human-readable seam & negative-boundary checklists** to the fresh `reviewer` skill in `sg.py review-packet`.

---

## Single Source of Truth: Compile from `plan.md`

Prefer compiling `.specgate/contracts.json` directly from your markdown plan so contracts never drift from prose:

```bash
python3 <skill-dir>/sg.py compile-manifest plan.md --out .specgate/contracts.json
```

### Option A: Structured Markdown Sections in `plan.md`
```markdown
# Design System & Review Convergence

## Phase phase-1-tokens: Typography & Density Tokens
- Mode: direct
- Gate: `pnpm --dir ui typecheck && pnpm --dir ui lint && pnpm --dir ui build`
- Live: `node scripts/check-computed-styles.mjs`
- Max-Files: 15

### REQ-DENSITY: Row density tokens dynamically resize virtualized list & rail rows
- Define: `--row-height-list`, `useDensityRowHeight`
- Consume: `var(--row-height-list)` (>=1 file, regex), `useDensityRowHeight` (>=2 files)
- Forbid: `fontSize.*\d+px` in `ui/src/theme/generate.ts`
- Counterparts: `ui/src/index.css`, `ui/src/views/list/VirtualList.tsx`
- Negative-Boundary: compact density must not overlap 2-line rows; changing density updates virtualizer height without reload
- Verify: `pnpm --dir ui exec vitest run src/theme/theme.test.ts`
```

### Option B: Embedded ```` ```specgate ```` JSON Block in `plan.md`
Embed a fenced ```` ```specgate ```` JSON block anywhere in `plan.md`; `compile-manifest` extracts and validates it directly.

---

## Compiled JSON Schema

### Top-Level Fields
| Field | Type | Required | Description |
|---|---|---|---|
| `name` | `string` | Optional | Human-readable plan title |
| `test_globs` | `string[]` | Optional | Test file globs excluded from `must_define` & `must_consume_in_non_test`. Defaults cover `*_test.*`, `*.test.*`, `*.spec.*`, `test_*.*`, `*/test/*`, `*/tests/*`, `*/__tests__/*`, `*/testdata/*`, `*/fixtures/*`. |
| `ignore_dirs` | `string[]` | Optional | Additional ignored directories merged with `.git`, `node_modules`, `dist`, `target`, `vendor`, `.venv`, etc. |
| `dead_code_marker_regex` | `string` | Optional | Regex checked against newly added diff lines in non-test files (`""` disables). |
| `phases` | `Phase[]` | **Yes** | Ordered sequential phases. |

### `Phase` Object
| Field | Type | Required | Description |
|---|---|---|---|
| `id` | `string` | **Yes** | Unique slug (e.g. `"phase-1-core"`). |
| `title` | `string` | Optional | Short human summary. |
| `execution_mode` | `"direct" \| "swarm"` | Optional | Default `"direct"`. `"swarm"` is **rejected** unless `mechanical_oracle_cmd` is set. |
| `max_files` | `integer` | Optional | Advisory blast-radius cap (default `15`). Exceeding it emits a **warning** (never a runtime hard block) surfaced in `review-packet`. |
| `strict_gate_cmd` | `string` | **Yes** | Full toolchain gate (strict typecheck + full linter + build + tests). Must exit `0`. |
| `mechanical_oracle_cmd` | `string` | Required if `swarm` | Compiler/linter oracle failing until every file is migrated. |
| `live_smoke_cmd` | `string` | Optional | Real-runtime smoke verification command (CLI / HTTP / headless browser). |
| `requirements` | `Requirement[]` | **Yes** | Non-empty requirement list; every `id` must appear as `PASS` in the reviewer's `traceability[]`. |

### `Requirement` Object
| Field | Type | Required | Description |
|---|---|---|---|
| `id` | `string` | **Yes** | Unique requirement ID across the manifest. |
| `summary` | `string` | **Yes** | Observable behavior required by the spec. |
| `must_define` | `string[]` | Optional | Exact symbols/tokens that MUST appear in ≥1 non-test production file. |
| `must_consume_in_non_test` | `ConsumerRule[]` | Optional | Anti-dead-code check on **non-test files only**. Supports `symbol` (literal) or `consume_pattern` (regex), `min_files` (default `2`), `min_occurrences` (defaults to `2` when `min_files: 1` without `consume_pattern`, or `1` with `consume_pattern`), `include_globs`, `exclude_globs`. Handles single-file CSS tokens cleanly (e.g. `{"consume_pattern": "var\\(--tok\\)", "min_files": 1}`). |
| `must_not_exist` | `BanRule[]` | Optional | Forbidden regexes (`pattern`, optional `paths`, `exclude_paths`, `include_tests`, `reason`). Must have `0` matches. |
| `counterpart_files` | `string[]` | Optional | Files on the other half of a contract seam handed to the fresh `reviewer`. |
| `counterparts` | `string[]` | Optional | Plain-text seam contracts the reviewer verifies against actual integration test assertions (no brittle test-name regexes). |
| `negative_boundaries` | `string[]` | Optional | Plain-text `Do not ...` boundary rules the reviewer verifies are asserted in tests. |
| `verify_cmd` | `string` | Optional | Targeted executable test/check command run by `sg.py check-phase`. |

---

## Writing Unambiguous Requirements (5 Contract Rules)

Apply these 5 rules to `summary`, `counterparts`, and `negative_boundaries` so implementers and reviewers cannot rationalize around vague prose:

1. **Condition first, then action:** `"If PR A's request settles after switching to PR B, discard the response."`
2. **One action per sentence (active voice):** Split compound behaviors into separate sentences or requirements.
3. **Verbatim terms (no synonyms):** Reuse exact identifiers (`prId`, `GfmReadOnly`, `--row-height-list`) and consistent glossary nouns.
4. **Ban vague adjectives/modals:** Never write `"cleanly"`, `"properly"`, `"appropriately"`, `"ideally"`, or `"robust"`. State the observable result.
5. **Explicit `Do not ...` boundaries:** State what must NOT be suppressed, overwritten, or rolled back.

| Weak (Ambiguous) | Strong (Unambiguous) |
|---|---|
| *"Support interactive `<details>` checkboxes cleanly."* | *"Render checkboxes inside `<details>` with the shared `taskCounter`. Toggle that exact Markdown line on click. Do not toggle checkboxes inside fenced code blocks."* |
| *"Handle concurrent project attach errors properly."* | *"If Project A fails while Project B is pending or attached, roll back only Project A's `tmpItemId`. Do not remove Project B."* |
