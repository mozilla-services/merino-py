"""Unit tests for the circuit breakers module."""

import pytest
from circuitbreaker import CircuitBreaker

from merino.exceptions import BackendError
from merino.governance.circuitbreakers import (
    FlightawareCircuitBreaker,
    WeatherCircuitBreaker,
)
from merino.providers.suggest.flightaware.backends.errors import (
    FlightawareError,
    FlightawareErrorMessages,
)
from merino.providers.suggest.weather.backends.accuweather.errors import (
    AccuweatherError,
    AccuweatherErrorMessages,
)


@pytest.mark.parametrize(
    ("breaker_class", "error"),
    [
        (
            WeatherCircuitBreaker,
            AccuweatherError(AccuweatherErrorMessages.HTTP_UNEXPECTED_HOURLY_FORECAST_RESPONSE),
        ),
        (
            FlightawareCircuitBreaker,
            FlightawareError(FlightawareErrorMessages.CACHE_READ_ERROR, flight_num="UA123"),
        ),
        (WeatherCircuitBreaker, BackendError("redis")),
        (FlightawareCircuitBreaker, BackendError("redis")),
    ],
    ids=[
        "weather-accuweather",
        "flightaware-flightaware",
        "weather-backend",
        "flightaware-backend",
    ],
)
def test_breakers_count_provider_errors_as_failures(
    breaker_class: type[CircuitBreaker], error: Exception
) -> None:
    """Provider-specific errors still trip their breakers via their `BackendError` base."""
    breaker = breaker_class(name=f"test_{breaker_class.__name__}")
    assert breaker.is_failure(type(error), error)
    assert not breaker.is_failure(ValueError, ValueError())
