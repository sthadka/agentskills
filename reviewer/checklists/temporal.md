# Temporal Workflow Checklist Module

Apply when Temporal SDK imports are present in source code.

| ID | Check | Default Severity |
|----|-------|-----------------|
| TW1 | **No `time.Now()` / `Date.now()` / system clock in workflow code** — must use `workflow.Now(ctx)` or SDK equivalent. Trace ALL code paths reachable from workflow functions, including shared helpers | Critical |
| TW2 | **No raw goroutines/threads in workflow code** — use `workflow.Go()` / SDK async primitives | Critical |
| TW3 | **No `time.Sleep()` / `Thread.sleep()` in workflow code** — use `workflow.Sleep(ctx, duration)` | Critical |
| TW4 | **No non-deterministic map/dict iteration or unseeded RNG in workflow code** — use sorted/ordered collections and SDK deterministic side effects/UUIDs | Critical |
| TW5 | **No direct I/O in workflow code** — all file, network, and database operations must execute inside activities | Critical |
| TW6 | **ContinueAsNew for long-running/infinite loops** — workflows that loop over signals or timers call ContinueAsNew before approaching history limits (~50K events / payload size) | Critical |
| TW7 | Activity timeouts always set: every `ExecuteActivity` specifies `StartToCloseTimeout` or `ScheduleToCloseTimeout` | Critical |
| TW8 | `ScheduleToCloseTimeout >= StartToCloseTimeout` when both are configured | High |
| TW9 | Heartbeat timeout set on long-running activities; activities invoke `RecordHeartbeat` periodically and handle cancellation | High |
| TW10 | Retry policy matches idempotency: non-idempotent mutations set `MaxAttempts = 1` (or carry idempotency keys); safe reads/idempotent ops allow bounded retries | High |
| TW11 | Child workflow IDs are deterministic and collision-free across retries/ContinueAsNew | Medium |
| TW12 | Query and update handlers registered at workflow start, before any blocking calls | High |
| TW13 | Workflow serialized state is bounded (no unbounded slice/map/event-log growth in workflow state) | High |
| TW14 | Non-retryable domain/validation errors marked with `temporal.NewNonRetryableApplicationError` (or SDK equivalent) | High |
| TW15 | Workflow versioning (`GetVersion` / `Patched`) used when altering execution paths of in-flight workflows | Medium |
