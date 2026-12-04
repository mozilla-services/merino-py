"""This module defines all the circuit breakers for Merino.


Circuit breakers can be used to monitor the "integration points" and react to
integration anomalies in Merino. External integrations (e.g. calling an external API endpoint)
and cloud dependencies (e.g. a database or a cache) are good candidates to be put
behind circuit breakers to guard Merino against integration interruptions.

To better manage circuit breakers for Merino, new breakers can be defined in this module.
Each breaker can be defined as follows:
  - Create a subclass of `CircuitBreaker` with the following class constants:
    - `FAILURE_THRESHOLD` {int}: A failure threshold for the breaker, when the failure count
      is greater or equal to it, the breaker state will transition from `closed` to `open`.
    - `RECOVERY_TIMEOUT` {int}: The recovery timeout in seconds for an opened breaker. During
      this window, all the subsequent calls to your integration point will be ignored and a
      `circuitbreaker.CircuitBreakerError` will be raised.
    - `EXPECTED_EXCEPTION` [{exception} | iter(exceptions)]: The expected exception(s) that
      the breaker cares about. Only these specific exception(s) will be listened and update
      the state of the breaker.
    - `FALLBACK_FUNCTION` {callable}: Optionally, a fallback function (or async function) can
      be called instead when the breaker is open. If this is specified, the
      `circuitbreaker.CircuitBreakerError` will no longer be raised as mentioned above.
  - You can create an instance of this circuit breaker class and attach it to a function
    or an async function, i.e. the integration point, as a new circuit breaker. Make sure
    you specify `name` in the constructor, this will be the ID of this breaker which can
    be used for monitoring later.
  - For an async integration point, attach the breaker with `guarded_by(breaker)` rather than
    `@breaker`, so the decorated function keeps its type.

Keep this module's imports to settings, exceptions and other leaf modules, so any feature can
import it first in any runtime mode. Don't import from `merino.providers.suggest` at runtime:
that package loads every suggest provider on import, and those providers import this module,
so the import becomes circular.
"""

from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar, cast

from circuitbreaker import CircuitBreaker

from merino.configs import settings
from merino.exceptions import BackendError, CacheAdapterError

if TYPE_CHECKING:
    from merino.providers.suggest.base import BaseSuggestion

P = ParamSpec("P")  # Parameters of the decorated function
R = TypeVar("R")  # Return type of the decorated function


def guarded_by(
    breaker: CircuitBreaker,
) -> Callable[[Callable[P, Coroutine[Any, Any, R]]], Callable[P, Coroutine[Any, Any, R]]]:
    """Return a decorator that puts an async function behind `breaker`.

    Use this instead of `@breaker` directly: `circuitbreaker` has no type hints, so editors
    can't tell the decorated function is still async. This keeps its signature and return type.
    """

    def decorate(
        function: Callable[P, Coroutine[Any, Any, R]],
    ) -> Callable[P, Coroutine[Any, Any, R]]:
        return cast(Callable[P, Coroutine[Any, Any, R]], breaker(function))

    return decorate


async def _suggest_provider_fallback_fn(*args, **kwargs) -> list[BaseSuggestion]:
    """Define a fallback function that returns an empty list when the circuit breaker is open."""
    return []


# This method is exported and used as the override for WeatherCircuitBreaker decorater for get_hourly_foreacasts.
# This is because we are sharing the WeatherCircuitBreaker but only one fall back function can be registered per circuit breaker definition.
async def hourly_forecasts_fallback(*args, **kwargs) -> None:
    """Define a fallback function that returns None when the circuit breaker is open for get_hourly_forecasts."""
    return None


class WeatherCircuitBreaker(CircuitBreaker):
    """Circuit Breaker for the weather provider."""

    FAILURE_THRESHOLD = settings.providers.accuweather.circuit_breaker_failure_threshold
    RECOVERY_TIMEOUT = settings.providers.accuweather.circuit_breaker_recover_timeout_sec
    # Covers both Redis errors and AccuWeather API errors (`AccuweatherError` subclasses
    # `BackendError`).
    EXPECTED_EXCEPTION = BackendError
    # When the breaker is open, use this to simply return an empty suggestion list to the caller.
    FALLBACK_FUNCTION = _suggest_provider_fallback_fn


class FlightawareCircuitBreaker(CircuitBreaker):
    """Circuit Breaker for the flightaware provider."""

    FAILURE_THRESHOLD = settings.providers.flightaware.circuit_breaker_failure_threshold
    RECOVERY_TIMEOUT = settings.providers.flightaware.circuit_breaker_recover_timeout_sec
    # Covers both Redis errors and AeroAPI errors (`FlightawareError` subclasses
    # `BackendError`).
    EXPECTED_EXCEPTION = BackendError
    # When the breaker is open, use this to simply return an empty suggestion list to the caller.
    FALLBACK_FUNCTION = _suggest_provider_fallback_fn


class PolygonCircuitBreaker(CircuitBreaker):
    """Circuit breaker for the polygon (finance) provider."""

    FAILURE_THRESHOLD = settings.providers.polygon.circuit_breaker_failure_threshold
    RECOVERY_TIMEOUT = settings.providers.polygon.circuit_breaker_recover_timeout_sec
    # Raised by the backend for Polygon API failures. Redis failures degrade to
    # cache misses inside the backend and deliberately do not trip it.
    EXPECTED_EXCEPTION = BackendError
    # When the breaker is open, stand in for the upstream response with an
    # empty result; the backend then serves whatever the cache still holds.
    FALLBACK_FUNCTION = _suggest_provider_fallback_fn


class WikipediaCircuitBreaker(CircuitBreaker):
    """Circuit breaker for the wikipedia provider."""

    FAILURE_THRESHOLD = settings.providers.wikipedia.circuit_breaker_failure_threshold
    RECOVERY_TIMEOUT = settings.providers.wikipedia.circuit_breaker_recover_timeout_sec
    # BackendError is raised by elasticsearch query errors
    EXPECTED_EXCEPTION = BackendError
    # When the breaker is open, use this to simply return an empty suggestion list to the caller.
    FALLBACK_FUNCTION = _suggest_provider_fallback_fn


class SportsCircuitBreaker(CircuitBreaker):
    """Circuit breaker for the sports provider."""

    FAILURE_THRESHOLD = settings.providers.sports.circuit_breaker_failure_threshold
    RECOVERY_TIMEOUT = settings.providers.sports.circuit_breaker_recover_timeout_sec
    # BackendError is raised by elasticsearch query errors
    EXPECTED_EXCEPTION = BackendError
    # When the breaker is open, use this to simply return an empty suggestion list to the caller.
    FALLBACK_FUNCTION = _suggest_provider_fallback_fn


class WrexhamCircuitBreaker(CircuitBreaker):
    """Circuit breaker for the Wrexham widget's Redis reads."""

    FAILURE_THRESHOLD = settings.widgets.providers.wrexham.circuit_breaker_failure_threshold
    RECOVERY_TIMEOUT = settings.widgets.providers.wrexham.circuit_breaker_recover_timeout_sec
    # Only Redis errors trip it. Missing data (e.g. the job hasn't written yet) doesn't.
    EXPECTED_EXCEPTION = CacheAdapterError
    # No fallback: while it's open, calls raise `CircuitBreakerError`, which the provider turns
    # into a 503.
