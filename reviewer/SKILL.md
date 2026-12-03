---
name: reviewer
description: Conducts an adversarial review across a full codebase, PR/branch diff, design doc/RFC, or targeted module by selecting relevant technical, architectural, and management/executive checklist modules and producing a structured report with spec deviations and findings in separate sections. Use when asked to review a codebase, audit a PR/diff, check spec compliance, review a design/architecture doc, or prepare a management/executive readiness assessment.
---

# Reviewer

Adversarially explores a codebase (or diff), loads only relevant checklist modules, verifies seams and spec wiring, and produces a structured review report with Spec Deviations and Code Quality Findings strictly separated.

## Rules

1. **Adversarial mindset** — Assume bugs, dropped requirements, and fragile seams exist until proven otherwise by reading code and tests directly.
2. **Explore first** — Complete Step 1 discovery before evaluating checklist items. Never review code you haven't read.
3. **Read-only on source** — Never edit target codebase source files. You MAY run non-mutating inspection/verification commands (`git diff`, `git rev-parse HEAD`, linters, typecheckers, test runners with `-race`) and report observed results separately from static-only inferences. Only write the review report.
4. **Select, don't load all** — Always load `checklists/universal.md` plus ONLY the `checklists/*.md` modules matching the detected stack. Polyglot repos load all detected language modules.
5. **Keep sections separate & deduplicated** — Spec deviations go in Spec Deviations; code quality findings go in Code Quality Findings. Report each defect once under its most specific module ID.
6. **Verify before reporting** — Every finding requires a real `file:line`, Expected vs Actual, concrete failure mode, and caller/middleware verification (don't flag "missing auth" without checking router middleware, or "dead code" without checking exports/DI).

## Step 1: Scope & Discovery

### 1a. Determine Review Scope
- **Full codebase** (default): audit the repository; if >50 source files, prioritize entrypoints, core domain logic, trust boundaries, and high-risk/recent-churn areas, and report exact coverage (`reviewed/total`) plus unaudited directories in the report.
- **Targeted Diff Mode** (when given an explicit `git diff <base>..HEAD` + `counterpart_files` list — e.g., from a phase gate like SpecGate/TreeFlow or a focused PR): scope discovery, file reads, AND checklist module selection strictly to the touched files, their counterpart seams, and **1–2 untouched sibling source/test files in the same package/directory** (to anchor local conventions, existing helpers, and table/fixture test patterns) instead of auditing the entire repo. Skip full-repo 10–15 file sampling and untouched subsystems; read the full diff, every touched file, every declared counterpart/direct caller, 1–2 local sibling files, and the provided spec/invariants, and tag findings as `diff-introduced` vs `pre-existing`.
- **Design / Architecture or Management / Executive review**: when reviewing design docs/RFCs/ADRs or asked for delivery-health, due-diligence, or executive risk assessment, scope discovery to the design/spec docs plus supporting repo, manifest, CI, and git-history signals (e.g., churn/ownership if available).
- **Targeted / Spec-only**: focus on the requested directories or spec traceability, and record the narrowed scope in the report header.

Capture `git rev-parse --short HEAD`, current branch, and whether the working tree is dirty.

### 1b. Codebase Discovery
In **Full codebase** mode, read at least 10–15 representative files before proceeding. In **Targeted Diff Mode**, skip full-repo sampling and inspect only the diff, touched files, declared `counterpart_files`, 1–2 untouched neighbor source/test files in the same directory/module (when present, to verify `A6`, `E`, and `T10`), and provided spec/invariants. Determine:

- **Languages & Frameworks** — Check `go.mod`, `package.json`, `tsconfig.json`, `pyproject.toml`, `Cargo.toml`, `pom.xml`, `build.gradle`, `build.gradle.kts`, etc. Identify ALL languages in polyglot repos, plus web/ORM/testing/async/queue/CLI frameworks.
- **Project Structure** — Source directories, entry points (`main`, `index`, `app`, CLI commands), and test layout/framework.
- **Spec / Requirements** — Search for `.beads/spec.md`, `SPEC.md`, `PRD.md`, `docs/spec.md`, `docs/spec/`, `docs/specs/`, `openspec/`, `docs/plan.md`, `docs/design.md`, `docs/architecture.md`, `docs/adr/`, `rfcs/`, `README.md`, and referenced issues. **Exclude unit test files** (`*.spec.ts`, `*.spec.js`, `*.spec.rb`). If no formal spec exists, note *"no formal spec — code-quality review only"*.
- **Config & Deployment** — Config files, `Dockerfile`, `docker-compose*`, Helm/K8s, Terraform, CI workflows (`.github/workflows`, `.gitlab-ci.yml`, etc.), and linter/typechecker configs.
- **Architecture** — Style (service, monolith, microservices, event-driven/queues, CLI, library, frontend), patterns, external integrations, dependency direction.
- **Project Conventions** — Check `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, `.editorconfig`, and style guides.
- **Optional Verification Commands** — If a fast non-mutating test/lint/typecheck command is obvious from CI/manifest (and environment permits), you may run it once to ground dynamic checks (`T7`, `GO7`, `TS8`, `PY1`, `RS7`). **In Targeted Diff Mode when a phase gate (`check-phase`) already verified the full suite at `HEAD`, do NOT re-run full-package test suites** — scope any dynamic/race check strictly to changed + direct sibling tests (`go test -race -run '<ChangedOrSibling>'`, `pytest <file> -k '...'`, `vitest run <file>`). Record exact commands and outcomes, or explicitly mark `Static review only`.

## Step 2: Checklist Selection

Read [CHECKLIST-CATALOG.md](CHECKLIST-CATALOG.md) for severity definitions, deduplication/`N/A` rules, and the Module Selection Matrix. Then load ONLY:
- [checklists/universal.md](checklists/universal.md) (always; mark code/test checks `N/A` in design-only reviews)
- Every matching language module in `checklists/` (all languages present in polyglot repos; in Targeted Diff Mode, only languages/stacks touched by the diff and its counterpart seams)
- Every matching framework, infrastructure, and domain module (`temporal`, `react-frontend`, `database`, `api-http`, `containers-iac`, `messaging`, `cli`)
- On-demand non-code / leadership modules ONLY when triggered by design docs or user request (`design-architecture`, `engineering-management`, `executive-readiness`)

## Step 3: Spec Traceability

**If a spec was found:**
1. Read it completely and decompose it into **atomic behavioral requirements** (including `MUST NOT` constraints, error codes, defaults, limits, and invariants — not just high-level headings).
2. For each requirement, trace **both** the implementation AND a live non-test consumer/entrypoint (`producer file:line → consumer file:line`) to catch unwired dead code.
3. Classify each requirement as `PASS`, `PARTIAL`, `MISSING`, `DIVERGENT` (contradicts spec), or `SPEC GAP` (ambiguous/contradictory spec).

**If no spec was found:** skip this step, omit the Spec Deviations section, and redistribute the 25% Spec Compliance scorecard weight per `REPORT-TEMPLATE.md`.

## Step 4: Adversarial Code Review

Read in bottom-up order (dependencies before dependents), or modified files + counterparts in diff mode:
1. Domain models / schemas / data types
2. Business logic / services / workflows
3. Handlers / controllers / consumers / CLI commands
4. Tests

For each selected checklist module:
- Evaluate every applicable check; mark genuinely inapplicable checks `N/A (reason)` and passing checks as passed (for Appendix D).
- **Audit two-sided seams:** For every parser↔serializer, API↔client, schema↔migration, token↔consumer, emitter↔listener, or guard↔overlay pair, read BOTH sides and verify tests exercise them together without mocking away the counterpart.
- **Audit test realism & economy:** Check for "anti-island" mocked-out tests (`T3`), missing negative-boundary tests (`T4` — proving valid inputs/paths are NOT falsely suppressed, blocked, or clobbered), disproportionate test bloat (`T10` — e.g., hundreds of lines of bespoke setup/duplicate tests for a tiny behavioral change instead of extending an existing parameterized/table test or fixture), and tautological/zero-signal assertions (`T11`).
- **Run the subtraction, convention & idiom test (`E`, `A6`, `C8`, language idioms):** Ask *"Is this as simple, concise, and idiomatic as it can be without losing guarantees?"* Flag shallow single-caller wrappers or speculative interfaces (`E1`–`E2`), impossible-state defensive checks on trusted internal types (`E3`), drive-by churn (`E4`), second conventions or reinvented repo utilities (`A6`), hand-rolled loops/parsers where stdlib or language idioms exist (`GO11`/`TS10`/`PY10`/`RS9`/`JV8`), and $O(n^2)$/allocation hazards (`C8`).
- **Sibling sweep:** When you find any repeatable defect (missing guard, unvalidated input, unchecked error, unsafe query, stale closure), grep the surrounding module/codebase and record total occurrence count plus all affected `file:line` sites.
- **Project-specific anti-patterns** *(Full codebase mode — skip in Targeted Diff / JSON-only gate runs)*: Identify 5–15 concrete anti-patterns tied to this repo's stack and architecture; check every relevant file and record `FOUND (file:line)` or `NOT FOUND` for Appendix B.

## Step 5: Report & Consistency Check

Read [REPORT-TEMPLATE.md](REPORT-TEMPLATE.md) and produce the report following its structure, heading levels (`####` for findings), and scoring rules.

- **Spec Deviations**: populate from Step 3. Omit this section entirely if no spec was found.
- **Code Quality Findings**: group by module; include `Occurrences` and `Effort (S|M|L)` on every finding.
- **Management & Executive Brief**: include ONLY when `MGT` or `EXEC` modules were applied; translate top technical/delivery/business risks into plain-language impact, mitigations, and a 30/60/90-day horizon.
- **Scorecard**: map modules per `CHECKLIST-CATALOG.md`, apply project-type weight adjustments (and zero/renormalize any `N/A` category), and assign `Overall Assessment` from the template thresholds.
- **Pre-finalization self-check**: verify (1) Executive Summary counts equal actual findings in both sections, (2) Scorecard weights sum to 100% and weighted scores sum accurately, (3) every `{placeholder}` is replaced, (4) every `file:line` was verified by direct read.

Write the report to **`code-review.md`** in the project root unless the user specifies another path. If `code-review.md` already exists, include the **Delta vs Prior Review** section (Resolved / Still Open / Newly Introduced) before overwriting, or write to a user-specified path if they want to preserve the prior file.

## Structured Gate Output (Optional — Phase-Gate Integration)

When invoked as a fresh-context phase reviewer by an automated gate:
- **If the caller provides a review packet with an explicit JSON schema** (e.g., SpecGate's `review-packet` vs TreeFlow's `review-prompt`), follow the caller's exact schema and output path verbatim.
- **Otherwise (TreeFlow default)**, write the JSON report to the requested path using:

```json
{
  "reviewed_sha": "<exact git rev-parse HEAD>",
  "traceability": [
    {"req_id": "SPEC-1", "status": "COVERED|PARTIAL|MISSING", "evidence": "file:line"}
  ],
  "findings": [
    {
      "file": "path",
      "line": 1,
      "severity": "critical|high|medium|low",
      "category": "spec_deviation|code_quality",
      "issue": "expected vs actual",
      "fix_suggestion": "how to fix",
      "sibling_pattern": "regex or null",
      "scope_paths": ["src/"]
    }
  ],
  "summary": "concise assessment"
}
```

- Populate `sibling_pattern` (regex matching sibling occurrences of the same defect class) and `scope_paths` for every repeatable defect; set `sibling_pattern` to `null` for genuinely one-off issues.

## Anti-Patterns (DO NOT DO)

- **Treat test files (`*.spec.ts`, `*.spec.js`, `*.spec.rb`) as specifications** during Step 1 discovery
- **Double-count one defect** under both a Universal check (`U`/`S`) and a specific Language/Infra check (`GO`/`DB`/`API`)
- **Force Pass/Fail on inapplicable checks** (e.g., container checks on a library) — use `N/A (reason)`
- **File dogmatic or unverified findings** without a concrete failure mode or without checking callers/middleware/framework defaults
- **Stop at the first instance** of a repeatable bug instead of sweeping sibling sites
- **Claim dynamic verification (`-race`, linter/test pass)** without actually running the command — mark static-only inferences clearly
- **Present a partial read of a large repo as a full audit** — state exact coverage and unaudited directories
- **Write generic anti-patterns** without naming actual files inspected during exploration
- **Leave `{placeholders}`, wrong severity totals, or scorecard weights that don't sum to 100%**

## Reference Files

| File | Purpose | Load during |
|------|---------|-------------|
| [CHECKLIST-CATALOG.md](CHECKLIST-CATALOG.md) | Severity definitions, evaluation rules, Module Selection Matrix, Scorecard mapping | Step 2 |
| `checklists/universal.md` | Universal modules (`C`, `S`, `U`, `E`, `T`, `A`, `P`, `D`) — always load | Step 2 |
| `checklists/<module>.md` | Language, framework, infrastructure & domain modules — load only detected ones | Step 2 |
| [REPORT-TEMPLATE.md](REPORT-TEMPLATE.md) | Standard report structure, scorecard math, and appendices | Step 5 |
