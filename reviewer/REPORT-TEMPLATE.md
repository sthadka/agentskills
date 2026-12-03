# Report Template

**Writing Style**: Write findings in concise, active-voice technical prose — one defect per finding, exact symbols/actors, concrete failure mode, imperative `Recommendation` (e.g., *"Validate `userID` ownership in `handler.go:42`"*, not *"Ownership validation should be considered"*), and no hedging or filler. Keep the *Management & Executive Brief* jargon-free and focused on business/delivery impact.

## Contents
- [Report Header](#report-header)
- [Delta vs Prior Review](#delta-vs-prior-review) *(optional — include only on re-review)*
- [Executive Summary](#executive-summary)
- [Management & Executive Brief](#management--executive-brief) *(optional — include only when `MGT` or `EXEC` applied)*
- [Spec Deviations](#spec-deviations) *(omit entirely if no spec)*
- [Code Quality Findings](#code-quality-findings)
- [Test Coverage & Seam Map](#test-coverage--seam-map)
- [Assumptions & Unverified Areas](#assumptions--unverified-areas)
- [Summary Scorecard](#summary-scorecard)
- [Appendices](#appendices)

---

## Report Header

```markdown
# {Project Name} — Code Review Report

**Generated**: {YYYY-MM-DD}
**Commit / Branch**: `{short_sha}` on `{branch}` *(note if working tree has uncommitted changes)*
**Scope & Coverage**: {Full codebase | Diff `<base>..HEAD` | Targeted `<paths>`} — reviewed {reviewed_files}/{total_source_files} source files ({pct}%)
**Codebase**: {total_source_files} source files, ~{loc} LOC, {test_count} test files
**Spec**: {path(s) to spec, or "None — code-quality review only"}
**Modules applied**: {comma-separated list of checklist module IDs used}
**Verification**: {commands executed and pass/fail summary, or "Static review only (no commands executed)"}
```

---

## Delta vs Prior Review

*Include only when a previous `code-review.md` existed for this repo; omit otherwise.*

```markdown
## Delta vs Prior Review ({prior_date} / `{prior_sha}`)
- **Resolved**: {count} — {brief list of closed findings}
- **Still Open**: {count} — {brief list of remaining findings}
- **Newly Introduced**: {count} — {brief list of regressions}
```

---

## Executive Summary

```markdown
## Executive Summary

**Overall Assessment**: {PASS | PASS WITH CONCERNS | NEEDS WORK | FAIL}

| Severity | Spec Deviations | Code Quality | Total |
|----------|-----------------|--------------|-------|
| Critical | {n}             | {n}          | {n}   |
| High     | {n}             | {n}          | {n}   |
| Medium   | {n}             | {n}          | {n}   |
| Low      | {n}             | {n}          | {n}   |
| Info     | {n}             | {n}          | {n}   |

### Top Findings (by impact)
1. {Most critical finding — one sentence with `file:line`}
2. {Second most critical}
3. {Third most critical}

### Strengths / What Works Well
- {Concrete positive pattern worth preserving, anchored to `file:line`}
- {2–4 more grounded bullets}
```

---

## Management & Executive Brief

*Include ONLY when `MGT` (Engineering Management) or `EXEC` (Executive Readiness) modules were selected. Omit for standard technical code reviews.*

```markdown
## Management & Executive Brief

**Ship / Invest Verdict**: {GO | GO WITH MITIGATIONS | HOLD} — {1–2 sentence plain-language summary for non-code stakeholders}

### Top Business & Delivery Risks
| Risk | Domain (Cost / Compliance / Delivery / Lock-in / Launch) | Likelihood | Impact | Mitigation & Suggested Owner |
|------|----------------------------------------------------------|------------|--------|------------------------------|
| {risk} | {domain} | High/Med/Low | High/Med/Low | {action + owner role} |

### Cost, Licensing, Compliance & Lock-In Snapshot
- **Cost / Unit Economics**: {evidence-backed finding or "No unbounded spend drivers observed in repo"}
- **Licensing / IP / Supply Chain**: {evidence-backed finding or "Unverified — no license audit data"}
- **Privacy / Compliance**: {evidence-backed finding or "No PII/regulated data paths observed"}
- **Vendor Lock-In & Bus Factor**: {evidence-backed finding}

### 30 / 60 / 90-Day Horizon
- **Immediate (Pre-Launch / 0–30d)**: {blocking mitigations}
- **Near-Term (30–60d)**: {stabilization, CI/testing, toil reduction}
- **Strategic (60–90d+)**: {architectural investments, debt paydown, build-vs-buy}
```

---

## Spec Deviations

*Omit this entire section if no spec was found. Do not leave it empty.*

```markdown
## Spec Deviations

### Traceability Matrix

| Req ID / Spec Section | Status | Producer → Consumer (`file:line`) | Notes |
|-----------------------|--------|-----------------------------------|-------|
| {req_id / section}    | PASS / PARTIAL / MISSING / DIVERGENT / SPEC GAP | {impl file:line → non-test caller file:line} | {notes} |

### Deviations

For each deviation:

#### [{SEVERITY}] {Req ID / Spec Section}: {Title}
- **Spec ref**: {section or requirement ID}
- **File**: `{path:line}`
- **Occurrences**: {1 site | N sites across M files — list siblings}
- **Effort**: {S | M | L}
- **Origin**: {diff-introduced | pre-existing} *(include in diff mode)*
- **Expected**: {what the spec requires}
- **Actual**: {what the code does and concrete impact}
- **Recommendation**: {specific fix}

### Missing Features

{Spec requirements with no identifiable or wired implementation — list each with spec ref and severity, or "None."}

### Spec Gaps / Ambiguities

{Omit if none. List spec contradictions, missing invariants, or undefined edge cases where code had to guess.}
```

---

## Code Quality Findings

```markdown
## Code Quality Findings

{Organize findings under the checklist module that surfaced them, e.g. "### Correctness & Concurrency (C)", "### Security (S)", "### Go (GO)". Report each defect once under its most specific ID.}

For each finding:

#### [{SEVERITY}] {ID}: {Title}
- **File**: `{path:line}`
- **Occurrences**: {1 site | N sites across M files — list sibling `file:line` references}
- **Effort**: {S | M | L}
- **Origin**: {diff-introduced | pre-existing} *(include in diff mode)*
- **Issue**: {concrete failure mode or maintenance hazard}
- **Expected**: {correct pattern}
- **Actual**: {what the code does}
- **Recommendation**: {specific fix}
```

---

## Test Coverage & Seam Map

```markdown
## Test Coverage & Seam Map

| Package / Module | Source Files | Test Files | Untested Areas, Seam & Negative-Boundary Gaps | Gap Severity |
|------------------|--------------|------------|-----------------------------------------------|--------------|
| {package}        | {n}          | {n}        | {description}                                 | High/Med/Low |
```

---

## Assumptions & Unverified Areas

```markdown
## Assumptions & Unverified Areas
- {Explicitly list directories/modules not audited in large-repo sampling}
- {Runtime configs, external services, or checks verified statically only}
```

---

## Summary Scorecard

```markdown
## Summary Scorecard

| Category                | Score (1–5) | Weight   | Weighted Score |
|-------------------------|-------------|----------|----------------|
| Spec Compliance         | {score}     | 25%      | {weighted}     |
| Correctness & Security  | {score}     | 20%      | {weighted}     |
| Code & Language Quality | {score}     | 15%      | {weighted}     |
| Testing & Seam Coverage | {score}     | 15%      | {weighted}     |
| Architecture & Design   | {score}     | 15%      | {weighted}     |
| Production Readiness    | {score}     | 10%      | {weighted}     |
| **Overall**             |             | **100%** | **{total}/5.00** |

### Scoring Rubric (per category)
- **5 — Exemplary**: No issues, or Info-level notes only
- **4 — Good**: Low issues only, or 1–2 isolated non-systemic Medium issues
- **3 — Adequate**: Multiple Medium issues, OR 1 isolated High issue in a non-critical path with solid fundamentals elsewhere
- **2 — Needs Work**: Multiple High issues, systemic High/Medium flaws, or a High issue on a core/security/spec path
- **1 — Critical Gaps**: Any Critical issue, major/multiple spec contradictions, or pervasive structural/security failure

### Overall Assessment Thresholds
- **PASS**: `0` Critical, `0` High, `100%` core spec requirements `PASS`, overall score `≥ 4.25`
- **PASS WITH CONCERNS**: `0` Critical, `≤ 1` isolated non-security High (or Medium-only findings), overall score `3.50–4.24`
- **NEEDS WORK**: `0` Critical with multiple High findings or partial spec coverage, overall score `2.50–3.49`
- **FAIL**: Any Critical finding, major missing/divergent core spec requirement, or overall score `< 2.50`

### Category Weights
Default weights above (see CHECKLIST-CATALOG.md for module → category mapping). Adjust for project type and always verify weights sum to **100%**:
- **No spec**: remove Spec Compliance (0%) → `Correctness & Security 25%`, `Code & Language Quality 20%`, `Testing & Seam Coverage 20%`, `Architecture & Design 20%`, `Production Readiness 15%`
- **Library / SDK**: `Architecture & Design` +5% (public API design), `Code & Language Quality` +5%, `Production Readiness` −10% *(or set Production Readiness to N/A and renormalize)*
- **CLI / Tool**: `Correctness & Security` +5%, `Production Readiness` −5% *(when not deployed as a service)*
- **Design / RFC review (no code yet)**: set `Code & Language Quality` and `Testing & Seam Coverage` to `N/A` (0%) and renormalize across `Spec/Goal Alignment 25%`, `Architecture & Design 35%`, `Correctness & Security 20%`, `Production Readiness 20%`
- **Management / Executive review (`MGT` / `EXEC` loaded)**: add `Delivery & Business Readiness` at `15%`–`20%` and scale other active categories down proportionally to sum to `100%`
- **Service**: keep defaults
- **Any N/A category**: set weight to `0%` and renormalize remaining weights to `100%` — never assign a placeholder `5/5` for N/A
```

---

## Appendices

```markdown
## Appendix A: Files Reviewed
{Complete list of reviewed files with line counts}

## Appendix B: Anti-Patterns Checked
{Each project-specific anti-pattern identified in Step 4, with FOUND / NOT FOUND status and all affected `file:line` sites if found}

## Appendix C: Prioritized Recommendations
{All findings ordered by: (1) Critical, (2) High, (3) Quick Wins (`Effort: S` Medium/Low), (4) Remaining Medium/Low}

## Appendix D: Checklist Summary
| Module | Passed | Failed | N/A (reason) |
|--------|--------|--------|--------------|
| {C, S, U, E, T, A, P, D, GO, ...} | {comma-separated IDs} | {comma-separated IDs} | {ID (reason), or "—"} |
```
