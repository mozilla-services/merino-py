# Tracing and OpenTelemetry Metrics

This page gives the rules for custom spans and OpenTelemetry (OTel) metrics in
Merino. Use these rules for all new instrumentation, so that traces and metrics
are the same across providers.

## What Merino has already

In Kubernetes, the OpenTelemetry operator auto-instruments Merino. The
auto-instrumentation makes spans for each FastAPI request, and for calls through
httpx, Redis and the Elasticsearch client. It also writes the trace ID into the
logs, so that you can find the logs of a trace.

A custom span or an OTel metric that you add in the code is a no-op when no
tracer provider or meter provider is configured. Thus the code is safe to run in
tests and in local development without a collector.

To see traces and metrics locally, follow
[Running with local otel collector](https://github.com/mozilla-services/merino-py/blob/main/docs/noob_guide.md#running-with-local-otel-collector).

## When to add a custom span

Add a custom span for a step that takes measurable time and that the
auto-instrumentation does not show. Examples:

- A provider's `query()` call, from start to the returned suggestions.
- CPU work with a real cost, such as query normalization or ranking.
- A decision that changes the path of a request, such as a cache hit or a
  cache miss followed by a backend call.

Do not add a custom span:

- Around an httpx, Redis or Elasticsearch call only. The auto-instrumentation
  makes that span already.
- In a loop, or once for each item of a list. Record a count as an attribute on
  the parent span.
- For a small function that has no I/O and usually takes less than about one
  millisecond.

Use one span for each logical step of the request. A trace with too many spans
is hard to read and costs more to store.

## Tracers and span names

Get one tracer for each module, with the module name:

```python
from opentelemetry import trace

tracer = trace.get_tracer(__name__)
```

Give each span a name with low cardinality, in the form
`<component>.<operation>`, for example `wikipedia.query` or `weather.cache_lookup`.
Never put an ID, a query or other variable data in a span name. Put variable data
in an attribute.

Use `start_as_current_span` as a context manager or as a decorator. The decorator
also works on `async` functions:

```python
@tracer.start_as_current_span("wikipedia.query")
async def query(self, srequest: SuggestionRequest) -> list[BaseSuggestion]:
    ...
```

## Span attributes

1. Use the [OpenTelemetry semantic conventions][semconv] when one fits, for
   example `error.type`.
2. For a Merino attribute, use the `merino.` prefix, for example
   `merino.provider` or `merino.suggestion.count`.
3. Give each attribute a small, fixed set of values, or a number. Do not use a
   free-text value.

**Privacy:** never put personal data in a span attribute, a span event or a span
name. This includes the query text, the IP address, the full User-Agent string
and the location of the user. The Sentry scrub in `merino_common` does not apply
to the traces that Merino sends through OTel.

[semconv]: https://opentelemetry.io/docs/specs/semconv/general/trace/

## Span events or attributes

- Use an **attribute** for a fact about the full span, such as the provider name
  or the number of suggestions.
- Use an **event** for a point in time inside the span, when the time is
  important, such as a retry or a fallback to a second backend.

Use attributes first. Most facts do not need a timestamp.

## Span status

- On success, do not set the status. Keep it `UNSET`. Do not set `OK`.
- When an exception goes out of `start_as_current_span`, OTel records the
  exception and sets the status to `ERROR`.
- A Merino provider without a circuit breaker catches `BackendError` and
  returns `[]`, so the exception does not go out of the span. In this case,
  record it yourself:

```python
from opentelemetry.trace import Status, StatusCode

with tracer.start_as_current_span("example.query") as span:
    try:
        suggestions = await self.backend.search(query)
    except BackendError as exc:
        span.record_exception(exc)
        span.set_status(Status(StatusCode.ERROR, "backend error"))
        logger.warning(...)
        return []
```

- A method behind a circuit breaker, such as the Wikipedia provider's `query`,
  must raise `BackendError` again. If it returns `[]`, the circuit breaker sees
  a success and does not open. Let the exception go out of the span, and OTel
  records it:

```python
with tracer.start_as_current_span("wikipedia.query"):
    try:
        suggestions = await self.backend.search(query)
    except BackendError:
        logger.warning(...)
        raise
```

**Timeouts:** `merino.utils.task_runner.gather` cancels the provider tasks that
do not finish in time. A cancelled span ends with the status `UNSET` and no
event, so it looks like a success. For a span that a timeout can cancel, set the
status and raise the error again:

```python
with tracer.start_as_current_span("wikipedia.query") as span:
    try:
        ...
    except asyncio.CancelledError:
        span.set_status(Status(StatusCode.ERROR, "cancelled"))
        raise
```

## OTel metrics

Use OTel metrics for all new metrics. StatsD metrics are legacy. Do not add new
StatsD metrics.

1. Get one meter for each module or component, for example
   `metrics.get_meter("merino.widgets.wrexham")`.
2. Create the instruments one time, at import time. They are no-ops until a
   meter provider is configured.
3. Name an instrument `merino.<component>.<measurement>`, for example
   `merino.wrexham.job.refresh.duration`.
4. Set a `unit` and a `description` on each instrument. Record durations in
   seconds with the unit `s`. For a count, use a unit such as `{request}`.
5. Give each attribute a small, fixed set of values. Do not use a URL path with
   an ID, a query or other free text. Each new attribute value makes a new time
   series, and each time series costs money.

See `apps/merino/merino/providers/widgets/wrexham/metrics.py` for an example.

## Tests

New spans and metrics need tests, the same as other code. Test the name, the
attributes and the status that your code sets.

**Spans:** OTel accepts only the first `set_tracer_provider()` call in a process.
Install the provider one time for the test session, and clear the exporter
before each test:

```python
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


@pytest.fixture(scope="session")
def span_exporter() -> InMemorySpanExporter:
    """Install a process-global TracerProvider one time and expose its exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return exporter


@pytest.fixture
def spans(span_exporter: InMemorySpanExporter) -> InMemorySpanExporter:
    """Clear the spans of earlier tests."""
    span_exporter.clear()
    return span_exporter
```

Then read `spans.get_finished_spans()` in the test. Put the fixtures in
`apps/merino/tests/unit/conftest.py` when the first custom span needs them.

**Metrics:** use one of these patterns:

- Patch the module-level instrument and check the calls. The instrument exists
  from import time, so a patch of `get_meter` does not replace it:

  ```python
  from merino.providers.widgets.wrexham import metrics

  redis_errors = mocker.patch.object(metrics, "api_redis_error_count")
  ...
  redis_errors.add.assert_called_once_with(1, {"endpoint": "matches"})
  ```

  See `apps/merino/tests/unit/providers/widgets/wrexham/test_provider.py`.
- Install an `InMemoryMetricReader` one time for the session, and check the
  change in value, as the `metric_reader` fixture in
  `apps/fleece/tests/unit/conftest.py` does.

## Documentation

- Add each new OTel metric to [`apps/merino/metrics.yaml`](https://github.com/mozilla-services/merino-py/blob/main/apps/merino/metrics.yaml),
  with its labels.
- List each custom span and its `merino.*` attributes in the
  [Traces](../data.md#traces) section of `docs/data.md`.
