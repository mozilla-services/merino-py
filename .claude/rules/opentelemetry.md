---
paths:
  - "apps/merino/merino/**"
---

# Tracing and OpenTelemetry Metrics

Before you add a custom span or a metric, read `docs/dev/tracing-and-otel-metrics.md`.
The rules that matter most:

- Use OTel metrics for new metrics. Do not add new StatsD metrics.
- Never put the query text, the IP address, the full User-Agent or the user location in a span
  or a metric attribute.
- Do not wrap a single httpx, Redis or Elasticsearch call in a span: auto-instrumentation
  covers it.
- When a provider catches `BackendError`, call `span.record_exception()` and set the status to
  `ERROR`. When a timeout can cancel the span, set `ERROR` on `asyncio.CancelledError` and raise.
- Test the span name, attributes and status, and document the span in `docs/data.md` and each
  metric in `apps/merino/metrics.yaml`.
