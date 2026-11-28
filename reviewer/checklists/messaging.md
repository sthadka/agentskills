# Messaging / Event-Driven Checklist Module

Apply when message queues, brokers, pub/sub consumers, or async job workers are present (Kafka, RabbitMQ, SQS, NATS, Redis Streams, Celery, BullMQ, etc.).

| ID | Check | Default Severity |
|----|-------|-----------------|
| MSG1 | Idempotent consumers: duplicate delivery (at-least-once semantics) does not corrupt state, double-charge, or emit duplicate side effects | Critical |
| MSG2 | Poison-pill & DLQ handling: unparseable or permanently failing messages do not block partition/queue progress indefinitely; bounded retries route to a dead-letter queue with alerting | High |
| MSG3 | Ack/commit ordering: offsets/messages are acknowledged ONLY after durable processing succeeds (not auto-acked before work completes) | High |
| MSG4 | Dual-write / outbox consistency: DB state update + event publish handles crash between the two steps (transactional outbox, CDC, or idempotent reconciliation) | High |
| MSG5 | Backpressure & concurrency limits: consumer prefetch, worker concurrency, and batch sizes are bounded to prevent OOM and downstream overload | Medium |
| MSG6 | Event schema evolution: payloads include schema versioning or tolerant readers (unknown fields ignored, additive changes preserve backward compatibility) | Medium |
