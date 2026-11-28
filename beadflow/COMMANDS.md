# BeadFlow Command Reference

## `bf.py` — Quality Layer (Stateless)

All commands output compact single-line JSON.

```bash
python3 <skill-dir>/bf.py init [--bd-path PATH]             # Copy bf.py to .beads/, store bd path, update .gitignore, check bd_ok
python3 .beads/bf.py ready [--fast]                         # Filtered ready (no epics); --fast skips bd list supplement scan
python3 .beads/bf.py verify [--files "f1,f2"]               # Mid-task check (uncommitted/untracked, added dead-code markers, commit msg)
python3 .beads/bf.py close <id> --files "f1,f2" --summary "..." [--ac-results '<json>'] [--force]
python3 .beads/bf.py smoke-test [--build-cmd "cmd"] [--beads a,b] [--spec .beads/spec.md] [--strict-spec]
python3 .beads/bf.py conflict-check --beads a,b,c           # File overlap, [section] low_risk, sibling_roles, soft_deps
python3 .beads/bf.py dep <blocker> <blocked> [--remove]     # Idempotent blocking dep add/remove (always JSON)
python3 .beads/bf.py validate-graph [--plan plan.md]        # Flag over-linearized serial chains & under-linked test beads
python3 .beads/bf.py import-graph .beads/beads-graph.jsonl  # Atomic import via bd create --graph
```

## `bd` — Issue Tracker

Always pipe `bd --json` through `| jq -c`. Use `--limit 500` on `bd list` (default 50 silently truncates).

```bash
# Create
bd create -f .beads/plan.md --json | jq -c
bd create "Title" -t task -p 2 -d "..." [--deps "discovered-from:<id>"] --json | jq -c
bd q "Title" -t task -p 2                                   # Quick capture (ID only)

# Query
bd blocked --json | jq -c
bd list --status=in_progress --limit 500 --json | jq -c
bd show <id1> [<id2>] --json | jq -c
bd graph --all

# Update
bd update <id> --claim --json | jq -c                       # Atomic claim
bd update <id> --status blocked --json | jq -c
bd update <id> --append-notes "Progress" --json | jq -c

# Dependencies (NEVER use `bd dep add A B` for blocking — args are reversed)
python3 .beads/bf.py dep <blocker> <blocked>                # Preferred (idempotent)
bd dep add <child> <parent> -t parent-child --json | jq -c  # Hierarchy only
```

## Plan File Format (`bd create -f`)

Each `## Title` starts an issue; optional `###` sections set metadata (lines before the first `###` become the description):

| Section | Values | Default |
|---|---|---|
| `### Type` | `epic`, `feature`, `task`, `bug`, `chore` | `task` |
| `### Priority` | `0`–`4` or `P0`–`P4` | `2` |
| `### Description` | Multi-line body (`Files (new):`, `Files (modifies):`, `Spec:`, `Used by:`) | auto |
| `### Acceptance Criteria` | Observable, testable checks | — |
| `### Design` / `### Labels` / `### Dependencies` | Optional notes, labels, or `blocks:id, discovered-from:id, parent-child:id` | — |

```markdown
## Goal: Auth System
### Type
epic
### Priority
0

## Create User model
### Description
Files (new): models/user.py, tests/test_user.py
Used by: login endpoint (`routes/auth.py`). Spec: spec.md §2.
### Acceptance Criteria
- `User.create()` hashes passwords and rejects duplicate emails
```

Wire cross-issue deps after creation with `bf.py dep <blocker> <blocked>` and `bd dep add <child> <epic> -t parent-child`.
