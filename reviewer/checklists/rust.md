# Rust Checklist Module

Apply when `Cargo.toml` or `.rs` source files are present. Supersedes overlapping generic `U` checks for Rust-specific defects.

| ID | Check | Default Severity |
|----|-------|-----------------|
| RS1 | `unwrap()` / `expect()` / indexing panics avoided in non-test production code unless mathematically infallible (documented invariant); use `?`, `match`, or fallible accessors | High |
| RS2 | `unsafe` blocks minimized, tightly scoped, and backed by explicit `// SAFETY:` comments verifying every invariant | Critical |
| RS3 | Async correctness (tokio/async-std): no blocking syscalls/std I/O on async worker threads, and **no `std::sync::MutexGuard` (or non-Send guard) held across `.await` points** | High |
| RS4 | Error design: error types implement `std::error::Error` with proper `source()` chaining (`thiserror` for libraries, `anyhow`/context at app edges); no silent `let _ = ...` discarding fallible results | Medium |
| RS5 | Numeric & slice safety: checked/saturating arithmetic where untrusted input could overflow (release builds wrap!) and bounds-checked slicing/indexing | High |
| RS6 | Ownership & performance: `.clone()` / heap allocations not abused in hot paths merely to appease the borrow checker when borrows or `Cow` suffice | Medium |
| RS7 | `clippy` (ideally `-D warnings`) and `rustfmt --check` enforced in CI; audit `#[allow(...)]` suppressions for hidden issues | Medium |
| RS8 | `Cargo.toml` hygiene: minimal feature flags, optional deps gated cleanly, `Cargo.lock` committed for binaries/services | Low |
| RS9 | Idiomatic Rust, ADTs & combinators: encode invariants in enums/newtypes rather than invalid boolean/`Option` combinations, and prefer `Option`/`Result`/`Iterator` combinators, pattern matching, `From`/`Into`, and standard traits (`Default`, `Display`, `AsRef`) over verbose C-style index/mutation loops | Medium |
