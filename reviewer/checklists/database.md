# Database / ORM Checklist Module

Apply when SQL queries, ORM models/repositories, or schema migrations are present. Supersedes generic `S2` for SQL injection.

| ID | Check | Default Severity |
|----|-------|-----------------|
| DB1 | Parameterized queries everywhere — never concatenate or interpolate untrusted input into SQL (including dynamic `ORDER BY`, `LIMIT`, table/column names, which require strict allowlists) | Critical |
| DB2 | Transactions & lock scope: multi-step mutations run inside explicit transactions with appropriate isolation; **never hold open DB transactions/locks across slow external HTTP/RPC calls** | High |
| DB3 | Connection pooling & query timeouts: pool sizes, idle lifetimes, and statement/context timeouts are explicitly configured | High |
| DB4 | Schema & migration safety: migrations are idempotent/reversible (or have safe forward-fix plans), avoid destructive lock-heavy alters on large tables without care, and stay in sync with ORM models/queries | Medium |
| DB5 | Indexes match query patterns: foreign keys and high-selectivity `WHERE`/`JOIN`/`ORDER BY` columns have supporting indexes | Medium |
| DB6 | N+1 query patterns avoided via eager loading, joins, or batched `IN` queries | Medium |
| DB7 | Bounded reads & pagination: list queries enforce limits; large/growing tables avoid high-offset `OFFSET` scans in favor of keyset/cursor pagination | Medium |
| DB8 | Concurrency & upsert invariants: concurrent updates guard against lost updates (optimistic locking/version checks, `SELECT ... FOR UPDATE`, or atomic `ON CONFLICT` upserts) | High |
