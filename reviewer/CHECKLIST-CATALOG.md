# Checklist Catalog

Index, severity definitions, evaluation rules, and module selection matrix. Load only `checklists/universal.md` plus the domain/language files matching the detected codebase.

## Contents
- [Severity Definitions](#severity-definitions)
- [Evaluation Rules](#evaluation-rules)
- [Module Selection Matrix](#module-selection-matrix)
- [Module to Scorecard Mapping](#module-to-scorecard-mapping)

---

## Severity Definitions

Checklist severities are **defaults**. Adjust up or down when actual blast radius warrants it, and state why in the finding.

| Severity | Code Quality / Security / Operational Meaning | Spec Compliance Meaning |
|----------|-----------------------------------------------|-------------------------|
| **Critical** | Exploitable security vulnerability (auth bypass, injection, hardcoded prod secret, RCE), data loss/corruption, crash on primary path, or Temporal non-determinism | Core spec requirement completely missing or directly contradicted in a way that breaks the primary contract |
| **High** | Race condition, cross-entity state corruption, seam mismatch between producer & consumer, missing error handling/cleanup on key paths, SSRF/IDOR/DoS risk, or critical logic untested | Important requirement missing/partial, wrong wire schema/status/identifier, or unconsumed dead implementation |
| **Medium** | Edge-case bug, incomplete rollback/retry handling, weak/isolated or bloated/tautological tests (`T10`–`T11`), disproportionate code ceremony or speculative abstraction (`E1`–`E4`), second-convention drift or reinvented repo utilities (`A6`), unidiomatic hand-rolled stdlib logic, localized $O(n^2)$/allocation hazard (`C8`), missing validation on secondary path, architectural coupling, or incomplete sibling coverage | Minor spec deviation, missing edge-case behavior, or undocumented default differing from spec |
| **Low** | Minor ergonomics/a11y polish, localized duplication, naming/doc nits, small dead code | Cosmetic wording/formatting mismatch with no behavioral impact |
| **Info** | Non-blocking observation, tracked `TODO`/`FIXME` inventory, or architectural note | Spec ambiguity or gap (`SPEC GAP`) needing author clarification |

---

## Evaluation Rules

1. **Deduplicate across modules** — Report each defect **once**, under the most specific module ID (e.g., use `DB1` rather than both `S2` and `DB1`; use `GO5` rather than both `U2` and `GO5`). Never double-count the same bug in Executive Summary counts or Scorecard deductions.
2. **Use `N/A` honestly** — If a check genuinely does not apply to the project type (e.g., `P1`/`P3` for a library, `TS1` for plain JS without TypeScript, `U8` JSON logging for an interactive CLI), mark it `N/A (reason)` in Appendix D instead of forcing Pass or Fail.
3. **Signal over dogma** — Every finding must describe a concrete failure mode or maintenance hazard, not mechanical rule-policing. Trace callers, router middleware, and framework defaults before filing a defect.
4. **Record sibling scope** — When a check fails on a repeatable pattern, grep the codebase to report all affected sites (or total count + representative list) rather than stopping at the first occurrence.

---

## Module Selection Matrix

Always load **`checklists/universal.md`**. Then load **every** matching module below (polyglot repos load all detected language modules, not just one primary language).

### Universal (Always Load)
| File | Modules Included |
|------|-----------------|
| [checklists/universal.md](checklists/universal.md) | `C` Correctness & Concurrency, `S` Security, `U` Code Quality, `E` Economy & Simplicity, `T` Testing & Seams, `A` Architecture, `P` Production Readiness, `D` Documentation |

### Language Modules
| Detected Signal | Load File | ID Prefix |
|-----------------|-----------|-----------|
| `go.mod` or `.go` files | [checklists/go.md](checklists/go.md) | `GO` |
| `tsconfig.json`, `package.json`, or `.ts`/`.tsx`/`.js`/`.mjs`/`.cjs` files *(mark TS-only checks `N/A` in pure JS)* | [checklists/typescript.md](checklists/typescript.md) | `TS` |
| `pyproject.toml`, `setup.py`, `requirements*.txt`, or `.py` files | [checklists/python.md](checklists/python.md) | `PY` |
| `Cargo.toml` or `.rs` files | [checklists/rust.md](checklists/rust.md) | `RS` |
| `pom.xml`, `build.gradle`, `build.gradle.kts`, or `.java`/`.kt` files | [checklists/java-kotlin.md](checklists/java-kotlin.md) | `JV` |

**Unlisted languages** (C/C++, C#/.NET, Ruby, Swift, PHP, Elixir, Shell, etc.): use `checklists/universal.md` and derive 5–8 language-idiomatic checks from the project's compiler/linter config, key language hazards (memory/lifetime safety, null/option handling, concurrency model, error propagation), and stdlib/idiomatic expression conventions.

### Framework Modules
| Detected Signal | Load File | ID Prefix |
|-----------------|-----------|-----------|
| Temporal SDK imports in source | [checklists/temporal.md](checklists/temporal.md) | `TW` |
| React imports or `.jsx`/`.tsx` UI components *(adapt hook checks for Vue/Svelte/Solid)* | [checklists/react-frontend.md](checklists/react-frontend.md) | `FE` |

### Infrastructure & Domain Modules
| Detected Signal | Load File | ID Prefix |
|-----------------|-----------|-----------|
| SQL queries, ORM usage, or migration files | [checklists/database.md](checklists/database.md) | `DB` |
| HTTP handlers, routers, GraphQL, or REST/gRPC services/clients | [checklists/api-http.md](checklists/api-http.md) | `API` |
| `Dockerfile`, `docker-compose*`, Kubernetes/Helm, Terraform (`.tf`), deployment manifests | [checklists/containers-iac.md](checklists/containers-iac.md) | `OPS` |
| Message queues, pub/sub consumers, event brokers, or async job workers | [checklists/messaging.md](checklists/messaging.md) | `MSG` |
| CLI binary, subcommand parser, build script, or developer utility | [checklists/cli.md](checklists/cli.md) | `CLI` |

### Design, Architecture & Non-Technical Modules *(On-Demand)*
*Load only when reviewing design docs/RFCs/ADRs or when the user asks for an architecture, management/delivery, due-diligence, or executive assessment. Ground every finding in repo/doc/git evidence; record missing org context under Assumptions.*

| Detected Signal / Request | Load File | ID Prefix |
|---------------------------|-----------|-----------|
| Design doc, RFC, ADR, system proposal, or deep architecture audit | [checklists/design-architecture.md](checklists/design-architecture.md) | `ARC` |
| Engineering-management review, team/delivery health, onboarding/bus-factor/toil assessment | [checklists/engineering-management.md](checklists/engineering-management.md) | `MGT` |
| Executive brief, VP/CTO review, technical due diligence, cost/licensing/compliance/launch risk | [checklists/executive-readiness.md](checklists/executive-readiness.md) | `EXEC` |

---

## Module to Scorecard Mapping

| Scorecard Category | Primary Checklist Modules |
|--------------------|---------------------------|
| **Spec Compliance** | Traceability matrix & Spec Deviations section *(or problem/goal alignment in design-only reviews)* |
| **Correctness & Security** | `C` (`C1`–`C8`), `S`, `ARC7`, plus security/correctness checks in `DB`, `API`, `TW`, `FE`, `MSG`, `CLI` |
| **Code & Language Quality** | `U`, `E` (`E1`, `E3`, `E4`), `D`, Language modules (`GO`, `TS`, `PY`, `RS`, `JV` — including stdlib/idiom checks), framework idioms (`FE`, `TW`) |
| **Testing & Seam Coverage** | `T` (including anti-island seam, negative-boundary, and `T10`–`T11` test economy/signal density) |
| **Architecture & Design** | `A` (including `A6` codebase conventions/reuse), `E2` (shallow abstractions/speculative generality), `ARC` (`ARC1`–`ARC3`, `ARC5`–`ARC6`, `ARC9`–`ARC10`), plus wire/contract/UX design in `API`, `MSG`, `CLI`, `DB` |
| **Production Readiness** | `P`, `OPS`, `ARC4`, `ARC8`, plus operational timeouts/pooling/limits in `DB`, `API`, `MSG` |
| **Delivery & Business Readiness** *(optional — include only when `MGT` or `EXEC` loaded)* | `MGT`, `EXEC` (also summarized in the *Management & Executive Brief*) |
