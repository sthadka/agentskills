# Java / Kotlin Checklist Module

Apply when `pom.xml`, `build.gradle`, `build.gradle.kts`, or `.java`/`.kt` source files are present. Supersedes overlapping generic `U` checks for JVM-specific defects.

| ID | Check | Default Severity |
|----|-------|-----------------|
| JV1 | Null safety: `Optional` / `@Nullable` / `@NonNull` enforced in Java; Kotlin avoids unsafe `!!` assertions and handles Java platform types defensively | High |
| JV2 | Resource cleanup: `try-with-resources` (Java) or `.use {}` (Kotlin) used consistently for streams, JDBC connections, and `AutoCloseable` handles | High |
| JV3 | Concurrency & thread safety: shared mutable state protected via immutable data, concurrent collections, locks, or structured coroutines (`CoroutineScope` lifecycle — no `GlobalScope` leaks) | High |
| JV4 | Exception discipline: no empty catch blocks, no losing original cause when wrapping, and checked exceptions not blindly converted to generic `RuntimeException` without context | Medium |
| JV5 | Dependency injection & lifecycle (Spring/Guice/Koin): constructor injection preferred over field injection; no request-scoped state stored in singleton beans; `@Transactional` proxy pitfalls avoided (self-invocation) | High |
| JV6 | Equality & hashing: `equals`/`hashCode` contracts consistent (watch JPA entities and mutable keys in maps/sets) | Medium |
| JV7 | Logging via SLF4J/Logback with parameterized messages (no `System.out.println` or string concatenation inside debug logs) | Low |
| JV8 | Modern Java / idiomatic Kotlin leverage: prefer Java records, sealed interfaces, pattern matching, and Stream/`Optional`/collection factories (when target JDK permits) or Kotlin data/sealed classes, scope/collection functions, and default arguments over verbose POJO/builder/overload ceremony and hand-rolled imperative loops | Medium |
