"""Custom Details specific Models"""

from pydantic import BaseModel, Field

from merino.middleware.geolocation import Coordinates
from merino.providers.suggest.finance.backends.protocol import TickerMatch, TickerSummary
from merino.providers.suggest.flightaware.backends.protocol import FlightSummary
from merino.providers.suggest.yelp.backends.protocol import YelpBusinessDetails

from merino.providers.suggest.sports.backends.sportsdata.protocol import (
    SportEventDetails,
)
from merino.providers.suggest.sports_v2.backends.protocol import SportsResponse


class AmoDetails(BaseModel):
    """Addon specific fields."""

    rating: str
    number_of_ratings: int
    guid: str


class AmpDetails(BaseModel):
    """AMP specific fields."""

    header_text: str | None = None
    suggestion_id: str | None = None


class GeolocationDetails(BaseModel):
    """Geolocation specific fields."""

    country: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    region: str | None = None
    city: str | None = None
    location: Coordinates | None = None


class WeatherDetails(BaseModel):
    """Weather specific fields."""

    weather_report_ttl: int


class PolygonDetails(BaseModel):
    """Polygon specific fields."""

    values: list[TickerSummary]
    matches: list[TickerMatch] | None = Field(
        default=None,
        description="Candidates for the stocks widget's search pick-list. "
        "Only present on `request_type=ticker_search` responses.",
    )


class FlightAwareDetails(BaseModel):
    """FlightAware specific fields."""

    values: list[FlightSummary]


class YelpDetails(BaseModel):
    """Yelp specific fields."""

    values: list[YelpBusinessDetails]


class CustomDetails(BaseModel, arbitrary_types_allowed=False):
    """Contain references to custom fields for each provider.
    This object uses the provider name as the key, and references custom schema models.
    Please consult the custom details object for more information.
    """

    amo: AmoDetails | None = None
    amp: AmpDetails | None = None
    geolocation: GeolocationDetails | None = None
    weather: WeatherDetails | None = None
    polygon: PolygonDetails | None = None
    yelp: YelpDetails | None = None
    sports: SportEventDetails | SportsResponse | None = None
    flightaware: FlightAwareDetails | None = None
