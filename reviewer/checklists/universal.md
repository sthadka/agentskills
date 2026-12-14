# Universal Checklist Modules

Always load this file. Mark checks `N/A (reason)` rather than failing when a check genuinely does not apply to the project type (e.g., `P1`/`P3` for a library or CLI). If a language, framework, or infrastructure module covers the same defect more specifically, report it once under that more specific ID.

## Contents
- [C: Correctness, State & Concurrency](#c-correctness-state--concurrency)
- [S: Security](#s-security)
- [U: Code Quality](#u-code-quality)
- [E: Economy, Simplicity & Proportionality](#e-economy-simplicity--proportionality)
- [T: Testing & Seams](#t-testing--seams)
- [A: Architecture](#a-architecture)
- [P: Production Readiness](#p-production-readiness)
- [D: Documentation & Understandability](#d-documentation--understandability)

---

## C: Correctness, State & Concurrency

| ID | Check | Default Severity |
|----|-------|-----------------|
| C1 | Boundary & edge cases handled: empty/null/zero inputs, off-by-one indices, integer/float overflow, Unicode/encoding, timezone/DST assumptions | High |
| C2 | Concurrency, ownership & async safety: no data races, TOCTOU bugs, stale closures, lost updates, overlapping async mutations clobbering newer state, or shared mutable nested pointer/map/slice aliasing introduced by removing/weakening defensive copies or locks across caches/callers | High |
| C3 | Partial failure & atomicity: multi-step state mutations roll back cleanly or are idempotent/recoverable if an intermediate step fails | High |
| C4 | Two-sided contract seams agree: parser↔serializer, API↔client, schema↔migration, emitter↔listener, and token↔consumer match on field names, types, ordering, and escaping — and parsers/filters/queries handle real persisted/legacy ID formats and rows missing newly added fields, not only synthetic test fixtures | High |
| C5 | Retries, timeouts, and backpressure bounded: external calls have explicit timeouts, non-idempotent writes are not blindly retried, and queues/buffers/caches have size bounds | High |
| C6 | Failure modes & fallbacks are honest: errors are not silently converted into misleading defaults, empty results, or fake success | High |
| C7 | Ordering & determinism: logic does not depend on unspecified iteration order, wall-clock monotonicity without guard, or racy initialization | Medium |
| C8 | Algorithmic & allocation hygiene: no accidental $O(n^2)$ lookups inside loops, per-call regex/schema compilation in hot paths, redundant deep copies/object spreads per iteration, or serialized I/O inside loops where batching/bounded concurrency applies (escalate to `High` on unbounded/user-controlled inputs; defer DB N+1 to `DB` and Rust `.clone()` to `RS6`) | Medium |

## S: Security

| ID | Check | Default Severity |
|----|-------|-----------------|
| S1 | No hardcoded secrets, credentials, API keys, private keys, or tokens in source or config committed to VCS | Critical |
| S2 | No injection vulnerabilities: SQL/NoSQL injection, command/shell injection, XSS, SSTI, header injection, or path traversal | Critical |
| S3 | Authentication & object-level authorization (IDOR): every sensitive action verifies both caller identity and resource ownership/permissions | Critical |
| S4 | Outbound URLs/requests validate destination against SSRF (no unchecked user-controlled URLs fetched server-side) | High |
| S5 | Safe deserialization & evaluation: no untrusted `eval`, `pickle`, unsafe `yaml.load`, or unguarded prototype/class pollution | Critical |
| S6 | Sensitive data excluded from logs, error messages, metrics labels, and crash dumps (no passwords, tokens, session IDs, or raw PII) | High |
| S7 | Sound cryptography & session hygiene: standard vetted algorithms, constant-time secret comparison, secure random tokens, CSRF/cookie flags where applicable | High |
| S8 | Input validation at trust boundaries: size limits, schema/type validation, and allowlists applied before processing untrusted data | High |

## U: Code Quality

| ID | Check | Default Severity |
|----|-------|-----------------|
| U1 | Error handling: errors are not swallowed silently and preserve actionable context/cause across boundaries | High |
| U2 | Resource cleanup: files, sockets, DB handles, locks, and timers are reliably closed/released on all exit paths (including errors) | High |
| U3 | No dead code: unused imports, unreachable branches, commented-out code blocks, or unreferenced internal symbols (verify before flagging exports/DI) | Low |
| U4 | Maintainable decomposition: functions/modules are cohesive; flag long or deeply nested functions when length obscures control flow or mixes responsibilities (not mechanical line-count policing on flat dispatch tables) | Medium |
| U5 | Meaningful constants/enums replace fragile magic numbers or repeated protocol strings | Medium |
| U6 | DRY where coupling is real: flag duplicated business logic/invariants prone to drift (>10 lines repeated 3+ times), not incidental similarity | Medium |
| U7 | Consistent naming conventions (casing, verb/noun forms, domain terminology) across the codebase | Low |
| U8 | Logging uses appropriate levels and structured fields for services/daemons (`N/A` for human-formatted interactive CLI output) | Medium |

## E: Economy, Simplicity & Proportionality

| ID | Check | Default Severity |
|----|-------|-----------------|
| E1 | Proportionality & conciseness ("could this be simpler?"): implementation size and ceremony match the behavioral change; flag verbose state tracking, multi-layer indirection, or 50-line imperative scaffolding where a direct expression, data table, or stdlib call achieves the same guarantees | Medium |
| E2 | No shallow abstractions or speculative generality (YAGNI): flag single-caller pass-through helpers, single-implementation interfaces/factories/builders, unrequested config flags/options, and backwards-compatibility shims/aliases for unshipped or internal-only changes | Medium |
| E3 | No impossible-state paranoia: flag redundant runtime type/null guards on trusted internal types, defensive catch-and-fallback blocks that mask invariants guaranteed upstream, or dead branches for states the type system/caller contract already forbids (validate at trust boundaries per `S8`/`TS3`, not at every internal hop) | Medium |
| E4 | Scope discipline & minimal churn *(diff mode; `N/A` in full-repo audit)*: flag unrequested drive-by refactors, unrelated symbol renames, gratuitous dependency additions, or formatting sweeps mixed into a focused bugfix or feature diff | Medium |

## T: Testing & Seams

| ID | Check | Default Severity |
|----|-------|-----------------|
| T1 | Non-trivial packages/modules have automated test coverage — list specific coverage gaps by module | High |
| T2 | Critical business logic and spec invariants cover both success paths AND error/boundary/edge cases | High |
| T3 | Anti-island seam tests: two-sided contracts (parser↔serializer, API↔client, middleware↔handler, DB query↔schema) are tested together without mocking away the counterpart that could drift | High |
| T4 | Negative-boundary & isolation tests: guards, filters, auth checks, and suppression/rollback logic prove valid inputs are NOT falsely blocked or overwritten; copy-elision/immutability claims assert nested pointer/map non-aliasing or post-call mutation under race detection (not top-level read-only `len`/equality checks alone) | Medium |
| T5 | Tests are isolated and deterministic: no shared mutable global state, test-order dependencies, unseeded randomness, or wall-clock flakiness | Medium |
| T6 | Mocks/stubs assert meaningful contracts (not overly permissive catch-alls that pass even when behavior breaks) | Medium |
| T7 | Race/concurrency/sanitizer detection enabled in test suite or CI where supported by the language (`N/A` if single-threaded/unsupported) | High |
| T8 | Test helpers use framework conventions for accurate failure locations (`t.Helper()`, pytest fixtures/assert rewrite, etc.) | Low |
| T9 | Unit vs integration/e2e tests are clearly separated (directories, markers, build tags, or scripts) | Low |
| T10 | Test economy & fixture/table reuse: test volume is proportional to the behavioral delta; flag spinning up hundreds of lines of bespoke harnesses or near-duplicate test functions for a small/one-line change when adding rows to an existing table-driven/parameterized test (`t.Run`, `pytest.mark.parametrize`, `it.each`) or shared fixture suffices | Medium |
| T11 | Signal-dense, non-tautological assertions: flag zero-signal tests that assert mock call wiring instead of observable outputs/state, grep source text, duplicate the implementation formula inside expected values, or test compiler/framework guarantees rather than unit behavior | Medium |

## A: Architecture

| ID | Check | Default Severity |
|----|-------|-----------------|
| A1 | Clear separation of concerns: transport/CLI/UI layer, domain/business logic, persistence, and external adapters are cleanly bounded | Medium |
| A2 | Acyclic, inward-flowing dependencies: no circular imports; core domain/models do not depend on outer transport or infrastructure details | High |
| A3 | External third-party/network integrations sit behind focused adapter/client boundaries rather than leaking SDK/wire details through business logic (do not wrap internal modules in 1:1 interfaces; see `E2`) | Medium |
| A4 | Configuration and secret loading are centralized at composition boundaries, not scattered via ad-hoc env reads or hardcoded URLs in domain code | Medium |
| A5 | Extensibility & blast radius: common changes (adding a handler, provider, or command) do not require invasive edits across unrelated modules | Low |
| A6 | Codebase conventions & helper reuse (no "second convention"): changes follow established repository patterns for error handling, validation, data access, state management, logging, and test layout, reusing existing internal utilities instead of inventing a parallel convention or duplicate helper (escalate to `High` when duplicating security/auth/transaction helpers) | Medium |

## P: Production Readiness

*Evaluate items applicable to the project's deployment model; mark non-applicable items `N/A`.*

| ID | Check | Default Severity |
|----|-------|-----------------|
| P1 | Health/readiness probes defined and reflect real dependency readiness *(services only; `N/A` for CLIs/libraries)* | Medium |
| P2 | Observability: key operations emit structured metrics/traces/logs (latency, error rate, saturation) *(services/daemons; `N/A` for simple CLIs/libraries)* | Medium |
| P3 | Graceful shutdown: handles termination signals, drains in-flight requests/jobs, and flushes buffers *(services/workers; `N/A` for libraries)* | Medium |
| P4 | CI pipeline enforces lint, typecheck (if applicable), tests, and build on every change | Medium |
| P5 | Dependencies are pinned via committed lockfile, and CI workflow permissions/actions follow least privilege | Medium |

## D: Documentation & Understandability

| ID | Check | Default Severity |
|----|-------|-----------------|
| D1 | Public/exported APIs, configuration options, and non-obvious contracts have accurate doc comments | Low |
| D2 | Non-obvious algorithms, invariants, concurrency rules, and "why" workarounds have brief explanatory comments | Medium |
| D3 | Comments and docs match current code (no stale/contradictory docstrings or redundant narration) | Info |
| D4 | `TODO` / `FIXME` / `HACK` markers inventoried with `file:line` and assessed for hidden risk | Info |
| D5 | README accurately documents purpose, prerequisites, build, run, and test commands | Low |
