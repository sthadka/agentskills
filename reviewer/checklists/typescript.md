# TypeScript / JavaScript Checklist Module

Apply when `tsconfig.json`, `package.json`, or `.ts`/`.tsx`/`.js`/`.mjs`/`.cjs` source files are present. Mark TS-only checks (`TS1`, `TS2`, `TS3`) `N/A` in pure JavaScript projects without TypeScript.

| ID | Check | Default Severity |
|----|-------|-----------------|
| TS1 | Strict TypeScript enabled (`"strict": true` in `tsconfig.json`; note whether `noUncheckedIndexedAccess` is missing on heavy index access) *(TS only)* | High |
| TS2 | Type-safety escapes minimized: audit `any`, `as unknown as`, non-null `!`, `@ts-ignore`, and `@ts-expect-error` (count instances; flag unverified casts at boundaries) *(TS only)* | Medium |
| TS3 | Runtime boundary validation: external inputs (HTTP bodies, JSON, env vars, IPC/CLI args) are validated at runtime (e.g., Zod/Valibot/manual guards), not trusted via compile-time TS types alone | High |
| TS4 | Promise rejections handled: every `async` call, floating promise, `Promise.all`, and event handler catches or propagates rejections cleanly | High |
| TS5 | Async/await used consistently without mixing callbacks/promises or `async` callbacks passed to `forEach`/non-awaiting callers | Medium |
| TS6 | Nullability and falsy values handled cleanly (`??` instead of `\|\|` when `0`, `""`, or `false` are valid values; optional chaining where appropriate) | Medium |
| TS7 | Module & dependency hygiene: `dependencies` vs `devDependencies` separated accurately; no accidental ESM/CJS interop hazards or phantom transitive imports | Low |
| TS8 | Linter & typecheck enforced in CI (ESLint/Biome + `tsc --noEmit`) | Medium |
| TS9 | No stray `console.log`/debug output in production server/library code (`N/A` for CLI stdout output) | Low |
| TS10 | Idiomatic TypeScript/JS, discriminated unions & built-ins: model mutually exclusive states with discriminated unions rather than boolean-flag/nullable-field soup *(TS only)*; prefer platform/ES built-ins (`URL`/`URLSearchParams`, `Map`/`Set`, `Object.groupBy`, `structuredClone`, array combinators) over hand-rolled parsers, clone helpers, or class-heavy ceremony where plain functions/types fit | Medium |
