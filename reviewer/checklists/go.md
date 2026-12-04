# Go Checklist Module

Apply when `go.mod` or `.go` source files are present. Supersedes overlapping generic `U` checks for Go-specific defects.

| ID | Check | Default Severity |
|----|-------|-----------------|
| GO1 | Error wrapping: wrap errors at package/domain boundaries with `fmt.Errorf("context: %w", err)` when adding context; preserve sentinel/typed error matching via `errors.Is`/`errors.As` (avoid string-matching errors or noisy wrapping at every trivial internal call) | Medium |
| GO2 | `context.Context` is the first parameter of I/O and cancellable functions, propagated down the call chain (not replaced with `context.Background()` mid-request), and never stored in structs | High |
| GO3 | Long-running loops, workers, and retry loops observe `ctx.Done()` / `ctx.Err()` for timely cancellation | Medium |
| GO4 | Interfaces are small and defined at the consumer side (not bloated implementer-side interfaces) | Medium |
| GO5 | `defer` used reliably for cleanup (file close, `rows.Close()`, `resp.Body.Close()`, mutex unlock); avoid `defer` inside unbounded loops that hold resources until function return | High |
| GO6 | No goroutine leaks: every spawned goroutine has a bounded lifetime, cancellation path, and unblocked channel send/receive on exit | High |
| GO7 | Concurrency safety: `sync.Mutex`/`sync.RWMutex`, atomics, and channels are used without data races, lock-copying, or lock-order deadlocks (prefer verifying with `go test -race` when permitted) | High |
| GO8 | Slice/map/aliasing gotchas avoided: no nil-map writes, no unintended backing-array or nested pointer/map/protobuf-struct aliasing after shallow copy or `Clone*` removal (risking concurrent `MapRange` fatal throws or lazy `MessageState` races), no loop-variable capture bugs (Go <1.22) | Medium |
| GO9 | `filepath.Join` / `filepath.Clean` used for filesystem paths (never raw string concatenation); validate cleaned paths stay under expected root when derived from input | Medium |
| GO10 | Exported symbols have idiomatic godoc comments starting with the symbol name; tests use table-driven `t.Run` subtests where appropriate | Low |
| GO11 | Idiomatic Go & stdlib leverage: prefer standard library packages (`slices`, `maps`, `cmp`, `errors`, `strings`, `net/url`, `time`) and plain structs/functions over hand-rolled collection loops, custom retry/set helpers, or Java-style getter/setter/builder hierarchies | Medium |
