# Executive, Business & Governance Risk Checklist Module

Apply when asked for an executive summary, VP/CTO review, technical due diligence, build-vs-buy review, or launch/investment risk assessment. **Stay concrete and evidence-backed**: tie every risk to actual code, dependencies, configs, architecture docs, or specs. Explicitly label business/org context absent from the repo under *Assumptions & Unverified Areas* rather than guessing.

| ID | Check | Default Severity |
|----|-------|-----------------|
| EXEC1 | Business & roadmap alignment: engineering effort maps clearly to stated user/business value rather than speculative complexity or gold-plating | Medium |
| EXEC2 | Cost & unit-economics risk: identify unbounded cloud, database, egress, third-party API, or LLM/token spend drivers (missing quotas/rate limits, polling loops, unindexed full scans, uncached hot paths) that scale worse than usage/revenue | High |
| EXEC3 | Licensing, IP & supply-chain exposure: audit OSS licenses in manifests/lockfiles for copyleft/commercial conflicts (e.g., GPL/AGPL in proprietary code), abandoned critical dependencies, or unvetted third-party SaaS data egress | Critical |
| EXEC4 | Compliance, privacy & regulatory posture: PII/regulated data flows (GDPR, SOC2, HIPAA, PCI) have explicit inventory, encryption at rest/in transit, audit trails, access controls, and retention/deletion support | Critical |
| EXEC5 | Vendor & platform lock-in: assess coupling to single-vendor clouds, proprietary databases, or AI/SaaS providers; quantify switching friction if pricing, terms, or reliability shift | Medium |
| EXEC6 | Build-vs-buy & strategic leverage: flag custom-built undifferentiated commodity infrastructure (auth, billing, queues, schedulers) inflating TCO, or core differentiators dangerously outsourced | Medium |
| EXEC7 | Launch blast radius & rollback readiness: quantify worst-case customer, financial, or reputational impact on day 1; verify phased rollout/canary controls and rapid abort/rollback capability | High |
| EXEC8 | 6–18 month sustainability & investment horizon: assess whether current architecture accelerates upcoming roadmap delivery or implies a forced stabilization sprint / rewrite within 2 quarters | High |
