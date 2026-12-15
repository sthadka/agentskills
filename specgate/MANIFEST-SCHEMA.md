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
- Ignore-Dirty: `ui/pnpm-lock.yaml`
- Test-Harness: `ui/src/**/*.test.tsx` runs under a lightweight DOM stub (no full browser layout or `@types/node`)

## Phase phase-1-tokens: Typography & Density Tokens
- Mode: direct
- Gate: `pnpm --dir ui typecheck && pnpm --dir ui lint && pnpm --dir ui build`
- Live: `node scripts/check-computed-styles.mjs`
- Max-Files: 15

### REQ-DENSITY: Row density tokens dynamically resize virtualized list & rail rows
- Summary: `VirtualList` MUST compute row heights from `--row-height-list` via `useDensityRowHeight` without page reload.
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
| `asset_globs` | `string[]` | Optional | Additional static/binary/generated globs merged with defaults (fonts, images, `LICENSE*`, lockfiles) and excluded from `blast_radius` (`max_files`) and `dead_code_markers`, e.g. `["gen/**"]`. Compiled from top-level `Asset-Globs:` or `Generated-Globs:` in `plan.md`. |
| `adapter_globs` | `string[]` | Optional | Thin transport, codegen client, or dispatch-wrapper globs excluded from `must_consume_in_non_test` so wrappers alone never satisfy consumer wiring, e.g. `["gen/clients/**", "src/transport/**"]`. Compiled from top-level `Adapter-Globs:` or `Transport-Globs:` in `plan.md`. |
| `ignore_dirs` | `string[]` | Optional | Additional ignored directories merged with `.git`, `node_modules`, `dist`, `target`, `vendor`, `.venv`, etc. Compiled from top-level `Ignore-Dirs:` in `plan.md`. |
| `ignore_dirty_globs` | `string[]` | Optional | Repo-relative paths or globs for known unrelated shared-worktree dirty files (catch-all wildcards like `*`/`**` rejected; never overrides phase diff or `counterpart_files`). |
| `test_harness_notes` | `string[]` | Optional | Repo test-runner constraints (e.g. `happy-dom` vs `jsdom`, `@types/node` scope) rendered in `review-packet` under `Test Harness Constraints`. |
| `checks_dir` | `string \| string[]` | Optional | Additional repo-relative directory (or list) of executable project-specific check scripts run alongside `.specgate/checks/` (`exit 0` pass, `2` warn, non-zero fail). Compiled from top-level `Checks-Dir:` in `plan.md`. |
| `final_build_cmd` | `string` | Optional | Full production build/bundle gate run automatically once on the final active phase (keeps intermediate phase `Gate:` commands fast while catching full-bundle/SSR/release build failures). Compiled from top-level `Build-Gate:` in `plan.md`. |
| `source_spec` | `string` | Optional | Path to the full source design spec (fallback when `--spec` is not passed to `sg.py init`). Compiled from top-level `Source-Spec:` in `plan.md`. |
| `gate_coverage` | `"default" \| "targeted" \| "strict"` | Optional | Controls `uncovered_gate_packages` checks (`targeted` suppresses warnings when intentionally running targeted test files alongside full typecheck/lint; `strict` hard-fails). Compiled from top-level or per-phase `Gate-Coverage:` in `plan.md`. |
| `dead_code_marker_regex` | `string` | Optional | Regex checked against newly added diff lines in non-test files (`""` disables). |
| `isolation_relaxation_regex` | `string` | Optional | Regex checked against removed diff lines in non-test files to warn on copy/lock/isolation removals (`""` disables). |
| `phases` | `Phase[]` | **Yes** | Ordered sequential phases. |

### `Phase` Object
| Field | Type | Required | Description |
|---|---|---|---|
| `id` | `string` | **Yes** | Unique slug (e.g. `"phase-1-core"`). |
| `title` | `string` | Optional | Short human summary. |
| `fast_gate_cmd` | `string` | Optional | `Fast-Gate:` preliminary command with the same placeholders as `Gate:`. Run via `check-phase P --fast`. Never substitutes for `Gate:`. |
| `blind_review` | `boolean` | Optional | `Blind-Review: true` requires diff-only observations before contract comparison at each HEAD. |
| `execution_mode` | `"direct" \| "swarm"` | Optional | Default `"direct"`. `"swarm"` is **rejected** unless `mechanical_oracle_cmd` is set. |
| `max_files` | `integer` | Optional | Advisory blast-radius cap (default `15`; recommended `10–12` single-layer, `15–18` full-stack vertical slices; warns above `18`). Exceeding it emits a **warning** (never a hard block) surfaced in `review-packet`. |
| `strict_gate_cmd` | `string` | **Yes** | Full toolchain gate (strict typecheck + full linter + build + full modified package tests — avoid narrowed single-test filters like `-run`/`-k`/`-t` in `Gate:`). Must exit `0`. |
| `mechanical_oracle_cmd` | `string` | Required if `swarm` | Compiler/linter oracle failing until every file is migrated. |
| `live_smoke_cmd` | `string` | Optional | Real-runtime smoke verification command (CLI / HTTP / headless browser). |
| `spec_refs` | `string[]` | Optional | Section/line ranges in the source design spec (e.g. `["docs/spec.md:120-210"]`) handed to the fresh `reviewer` so details omitted from the condensed plan summary are still verified. Compiled from phase-level `Spec-Ref:` in `plan.md`. |
| `requirements` | `Requirement[]` | **Yes** | Non-empty requirement list; every `id` must appear as `PASS` in the reviewer's `traceability[]`. |

### `Requirement` Object
| Field | Type | Required | Description |
|---|---|---|---|
| `id` | `string` | **Yes** | Unique requirement ID across the manifest. |
| `summary` | `string` | **Yes** | Observable behavior required by the spec. |
| `must_define` | `string[]` | Optional | Exact symbols/tokens that MUST appear in ≥1 non-test production file. |
| `must_consume_in_non_test` | `ConsumerRule[]` | Optional | Anti-dead-code check on **non-test files only**. Supports `symbol` (literal) or `consume_pattern` (regex), `min_files` (default `2`), `min_occurrences` (defaults to `2` when `min_files: 1` without `consume_pattern`, or `1` with `consume_pattern`), `include_globs`, `exclude_globs`. Handles single-file CSS tokens cleanly (e.g. `{"consume_pattern": "var\\(--tok\\)", "min_files": 1}`). |
| `must_not_exist` | `BanRule[]` | Optional | Forbidden regexes (`pattern`, optional `paths`, `exclude_paths`, `include_tests`, `skip_comments`, `reason`). Must have `0` matches; non-empty `paths` matching `0` files hard-fails as vacuous. In `plan.md`, write ``Forbid: `pat` in `a.ts`, `b.ts` (code-only)`` (comma-separated paths inside backticks also split automatically). |
| `counterpart_files` | `string[]` | Optional | Files (or `file:start-end` line ranges to keep large views scoped) on the other half of a contract seam handed to the fresh `reviewer`; whole-file entries already in `git diff` are deduplicated automatically. |
| `counterparts` | `string[]` | Optional | Plain-text seam contracts the reviewer verifies against actual integration test assertions (no brittle test-name regexes). |
| `negative_boundaries` | `string[]` | Optional | Plain-text `Do not ...` boundary rules the reviewer verifies are asserted in tests. |
| `verify_cmd` | `string` | Optional | Targeted executable test/check command run by `sg.py check-phase`. Omit when `strict_gate_cmd` already runs the same test files (identical commands within a phase are deduplicated automatically). |

### Common Patterns
- **Multi-phase producer → consumer:** When Phase N builds a pure module (`tree.ts`) and Phase N+1 wires it into the app (`FeedView.tsx`), use `Consume: \`buildTree\` (>=1 file, min_occurrences: 2)` in Phase N and `(>=2 files)` in Phase N+1.
- **Inferred return types, internal helpers & facade wrappers in `Consume:`:** Scope `Define:`/`Consume:` to **cross-package, exported, or CLI contract boundaries** rather than inferred return-struct types (e.g. Go `res, err := RunScenario(...)`) or unexported internal helpers whose file placement may shift; use `regex` alternation (`Consume: \`Helper\|Facade\` (>=2 files, regex)`) when callers go through a wrapper.
- **UI `live_smoke_cmd`:** Point `Live:` at a fast headless/HTTP check (e.g. `node scripts/smoke-ui.mjs` navigating changed routes and asserting 0 `pageerror` / 0 `console.error`, or `curl -sf http://localhost:5173/health`) so `check-phase` verifies the real rendered surface.
- **Read-only toolchain gates (fast-first & legacy repos):** Order `Gate:` fast-checks-first (`typecheck && lint && unit tests && build`) and prefer read-only lockfile flags (e.g. `pnpm --frozen-lockfile`). In legacy repos with pre-existing lint/format debt, use built-in `{base_sha}` / `{start_sha}` placeholders in `Gate:` (e.g. `golangci-lint run --new-from-rev={start_sha}` or `git diff --name-only {start_sha}..HEAD | xargs ...`).
- **Pre-existing unrelated typecheck errors on `main`:** Never drop `typecheck` from `Gate:` — filter compiler diagnostics to phase-touched paths (e.g. `tsc --noEmit | grep -E '^(src/touched/|src/other\.ts)' && exit 1 || true`) so touched files keep static typechecking.
- **Union-extension / runtime-filter invariants:** Use `- Forbid:` (alias `- Forbid-Pattern:`) with a path scope (e.g. `- Forbid: \`ALL_COLUMN_IDS\.filter\` in \`ui/src/state/viewPrefs.ts\``) to catch stale allowlists deterministically before review.
- **Ownership, copy-elision & concurrency phases:** State explicit RFC 2119 aliasing/immutability contracts in `Summary:` / `Negative-Boundary:` (e.g. *"Returned `Image` MUST NOT alias caller's nested pointers/slices/maps"* or *"All `Counterparts` MUST treat cached instances as immutable"*), list upstream caches and in-place mutators in `Counterparts:`, and include the language's race detector (`go test -race`, TSAN/ASAN) in `Gate:` / `Verify:`.
---

## Writing Unambiguous Requirements (STE-lite + RFC 2119)

Apply these rules to `summary`, `counterparts`, and `negative_boundaries` (and run `sg.py lint-plan plan.md` when `vale` is on `PATH`):

1. **RFC 2119 normative scale:**
   - **`MUST` / `MUST NOT`**: Hard contract invariant — any violation is a `high` or `critical` review blocker.
   - **`SHOULD` / `SHOULD NOT`**: Strong default — deviate only with an explicit documented rationale.
   - **`MAY`**: Truly optional — never blocks review if omitted.
2. **Condition first, then action:** `"If PR A's request settles after switching to PR B, discard the response."`
3. **One action per sentence (active voice, `<= 50` words):** Split compound behaviors into separate sentences or requirements.
4. **Verbatim terms (no synonyms):** Reuse exact identifiers (`prId`, `GfmReadOnly`, `--row-height-list`) and consistent glossary nouns.
5. **Ban vague adjectives/modals:** Never write `"cleanly"`, `"properly"`, `"appropriately"`, `"ideally"`, `"seamlessly"`, `"gracefully"`, `"robust"`, `"TBD"`, or `"TODO"`. State the observable result.

| Weak (Ambiguous) | Strong (STE-lite + RFC 2119) |
|---|---|
| *"Support interactive `<details>` checkboxes cleanly."* | *"GfmReadOnly MUST render checkboxes inside `<details>` with the shared `taskCounter`. Clicking any checkbox MUST toggle that exact Markdown line. `toggleMarkdownTaskAtIndex` MUST NOT modify checkboxes inside fenced code blocks."* |
| *"Handle concurrent project attach errors properly."* | *"If Project A fails while Project B is pending or attached, `handleAttachProject` MUST roll back only Project A's `tmpItemId` and MUST NOT remove Project B."* |
