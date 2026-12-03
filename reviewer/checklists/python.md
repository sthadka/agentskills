# Python Checklist Module

Apply when `pyproject.toml`, `setup.py`, `requirements*.txt`, or `.py` source files are present. Supersedes overlapping generic `U` checks for Python-specific defects.

| ID | Check | Default Severity |
|----|-------|-----------------|
| PY1 | Type annotations present on public/complex functions and checked by `mypy`/`pyright` in CI (note if untyped dynamic code hides contract bugs) | Medium |
| PY2 | Context managers (`with` / `async with`) used for files, locks, sessions, and connections | High |
| PY3 | Specific exceptions caught (no bare `except:` or broad `except Exception:` that swallows `KeyboardInterrupt`/`SystemExit` or hides real failures without logging/re-raising) | High |
| PY4 | No mutable default arguments (`def f(x=[])`) or unintended mutable class attributes shared across instances | High |
| PY5 | Subprocess & serialization safety: no `shell=True` with untrusted input, check return codes (`check=True` or explicit inspection), set `timeout` on subprocess/network calls, and never use `pickle`/`yaml.load` on untrusted data | Critical |
| PY6 | Async discipline: no blocking I/O (`requests`, `time.sleep`, blocking DB/file calls) on the asyncio event loop; CPU-bound work offloaded (`asyncio.to_thread`/executor); background tasks referenced and cancelled cleanly | High |
| PY7 | Timezone-aware UTC datetimes used (`datetime.now(timezone.utc)`) rather than naive `datetime.now()` / deprecated `datetime.utcnow()` | Medium |
| PY8 | Dependency & tooling hygiene: reproducible lockfile/pinning (`uv`, `poetry`, `pip-tools`, etc.) and linter/formatter (`ruff`, etc.) configured in CI (`N/A` for stdlib-only scripts with zero external deps) | Medium |
| PY9 | Tests follow project conventions (`pytest` with fixtures, or stdlib `unittest` in zero-dependency projects — do not penalize stdlib `unittest` when intentionally dependency-free) | Low |
| PY10 | Pythonic idioms & stdlib leverage: prefer `pathlib`, `collections` (`Counter`, `defaultdict`, `deque`), `itertools`, `functools`, `dataclasses`/`Enum`, and comprehensions over hand-rolled loops, manual index tracking (`range(len(x))`), or Java-style getter/setter boilerplate | Medium |
