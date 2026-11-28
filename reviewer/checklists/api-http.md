# API / HTTP / RPC Checklist Module

Apply when HTTP handlers, routers, GraphQL resolvers, or gRPC/RPC services/clients are present. Supersedes generic `S3`/`S4`/`S8` for API boundary findings.

| ID | Check | Default Severity |
|----|-------|-----------------|
| API1 | Authentication & authorization on every non-public route — verify both middleware attachment AND object-level authorization (IDOR protection) inside handlers | Critical |
| API2 | Request validation & size limits: body size limits (`MaxBytesReader`, payload caps), strict schema/type validation, and explicit required fields before domain logic | High |
| API3 | Timeouts on BOTH servers and outbound HTTP/RPC clients (connect, read/write, idle, and per-request context deadlines) | High |
| API4 | Safe error responses: map internal errors to appropriate status codes without leaking stack traces, SQL errors, internal hostnames, or secrets | High |
| API5 | Rate limiting / abuse protection on public, auth, and expensive endpoints | High |
| API6 | CORS & transport headers: restrictive origin allowlist (never `*` with credentials), secure cookies, and no open redirects | Medium |
| API7 | Pagination & bounded responses: list endpoints enforce a maximum page size and deterministic sort order | Medium |
| API8 | Idempotency & HTTP semantics: state-changing operations use appropriate methods (`POST`/`PUT`/`PATCH`/`DELETE`), support idempotency keys where retried, and never mutate state on `GET` | High |
| API9 | Contract & schema compatibility: request/response DTOs decouple wire contracts from internal DB models; breaking changes are versioned | Medium |
