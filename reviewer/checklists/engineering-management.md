# Engineering Management & Delivery Health Checklist Module

Apply when asked for a team/delivery health review, engineering-management assessment, pre-launch readiness audit, or maintainability due diligence. **Stay evidence-based**: ground every finding in repo files, git history (`git shortlog` / churn if available), CI configs, docs, or specs—never generic management platitudes. Mark org-internal items that cannot be verified from repo artifacts under *Assumptions & Unverified Areas*.

| ID | Check | Default Severity |
|----|-------|-----------------|
| MGT1 | Onboarding & cognitive load: a new engineer can build, run tests, and trace a primary flow from README/docs + repo layout without tribal knowledge | Medium |
| MGT2 | Bus factor & knowledge concentration: critical subsystems are not solely understood by one author (check git ownership concentration if history is available) or buried in undocumented custom abstractions | High |
| MGT3 | Delivery & CI/CD friction: automated build/test/deploy pipelines are fast and reliable; no manual release checklists, fragile scripts, or high-flakiness test suites blocking merges | High |
| MGT4 | Tech debt & change-amplification hotspots: high-churn files with low test coverage or high coupling (`git log` churn × complexity) identified so maintenance drag is visible before it stalls the roadmap | High |
| MGT5 | Scope, sequencing & critical-path risk: milestones are incrementally shippable behind flags/phases; external team dependencies and unvalidated technical assumptions are surfaced early | Medium |
| MGT6 | Operational toil & on-call sustainability: no recurring manual interventions, blind cron/batch jobs, missing runbooks, or noisy/missing alerts that create chronic on-call burnout | High |
| MGT7 | Execution alignment & Definition of Done: requirements have verifiable acceptance criteria and explicit ownership for testing, security review, migration, and post-launch monitoring | Medium |
| MGT8 | Cross-team boundaries & contract governance: clear ownership of shared APIs/schemas/libraries, explicit deprecation policy, and defined SLAs/SLOs with upstream/downstream teams | Medium |
