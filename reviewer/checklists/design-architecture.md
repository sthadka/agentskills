# Design & Architecture Checklist Module

Apply when reviewing design docs, RFCs, ADRs, system proposals, or conducting a deep architectural audit beyond basic code layering (`A1`–`A5`). Cite specific doc sections or `file:line` evidence for every finding.

| ID | Check | Default Severity |
|----|-------|-----------------|
| ARC1 | Problem framing & scope discipline: clear problem statement, measurable success criteria, explicit constraints, and non-goals; avoids speculative over-engineering for unproven scale | Medium |
| ARC2 | Domain boundaries & data ownership: bounded contexts and single source of truth per entity/store; independent services do not couple through shared mutable database tables | High |
| ARC3 | Data flow, consistency & lifecycle: explicit read/write paths, consistency guarantees (strong vs eventual), retention/archival, and deletion paths (including PII/right-to-erasure) | High |
| ARC4 | Failure modes, resilience & recovery: single points of failure (SPOFs) identified; timeouts, bulkheads, circuit breakers, graceful degradation, and backup/DR targets (RPO/RTO) defined for critical paths | High |
| ARC5 | Scalability & bottleneck analysis: growth dimensions quantified (RPS, data volume, cardinality, fan-out, payload size); hot keys, synchronous chains, and lock/queue bottlenecks addressed | High |
| ARC6 | Safe rollout & backward compatibility: zero-downtime deployment strategy (expand-and-contract schema migrations, API/event versioning, feature flags, mixed-version compatibility, clean rollback) | High |
| ARC7 | Security & trust-boundary design: trust boundaries, threat model/abuse cases, multi-tenant isolation, least-privilege network segmentation, and secret/key rotation designed upfront | Critical |
| ARC8 | Operability & observability by design: SLIs/SLOs, golden signals, correlation IDs, audit trails, actionable alerts, and runbook hooks included in the design | Medium |
| ARC9 | Tradeoffs & decision reversibility: alternatives considered and rejection rationale documented (ADR); irreversible ("one-way door") commitments (data model, public contracts, vendor APIs) justified thoroughly | Medium |
| ARC10 | UX / DX & "pit of success" ergonomics: end-to-end user/developer flows, sensible defaults, clear failure recovery, and low cognitive overhead for consumers | Low |
