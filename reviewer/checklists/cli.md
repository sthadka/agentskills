# CLI / Developer Tool Checklist Module

Apply when building command-line tools, build scripts, or developer utilities.

| ID | Check | Default Severity |
|----|-------|-----------------|
| CLI1 | Exit codes & stream discipline: machine-readable output goes to `stdout`, diagnostics/errors/progress go to `stderr`, and non-zero exit codes reflect failure (never exit 0 on error) | High |
| CLI2 | Non-interactive & automation safety: commands do not hang waiting for stdin/TTY prompts when run in scripts/CI; destructive actions require explicit flags or fail safely when non-interactive | High |
| CLI3 | Atomic file writes & crash safety: state/config files written via temp-file + atomic rename (`os.replace`) so crashes or Ctrl-C do not leave truncated/corrupted files | High |
| CLI4 | Path & argument validation: paths resolve cleanly regardless of cwd, handle spaces/special characters, and reject path traversal or invalid flags with actionable usage errors | Medium |
| CLI5 | Signal handling & cleanup: `SIGINT`/`SIGTERM` cleanly stops child processes and removes temporary files/locks | Medium |
| CLI6 | Usability & discoverability: `--help`, version/usage text, and error messages state what failed and how to fix it | Low |
