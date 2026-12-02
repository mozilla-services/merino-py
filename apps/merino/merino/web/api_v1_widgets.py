"""Merino V1 API for New Tab widgets."""

import logging

from typing import Annotated

from aiodogstatsd import Client
from fastapi import APIRouter, Depends, Query, Response, Header, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from starlette.requests import Request

from merino.configs import settings
from merino.middleware import ScopeKey
from merino.providers.games import get_particle_provider
from merino.providers.games.particle.backends.protocol import Particle
from merino.providers.games.particle.provider import Provider as ParticleProvider
from merino.providers.rss import get_wikimedia_potd_provider
from merino.providers.rss.wikimedia_potd.backends.protocol import PictureOfTheDay
from merino.providers.rss.wikimedia_potd.provider import WikimediaPictureOfTheDayProvider
from merino.providers.widgets import (
    get_framed_widgets_provider,
    get_travel_provider,
    get_wrexham_provider,
)
from merino.providers.widgets.iframed.backends.protocol import FramedWidgetsApiResponse
from merino.providers.widgets.iframed.provider import Provider as FramedWidgetProvider
from merino.providers.widgets.wrexham.protocol import (
    ErrorResponse,
    MatchesResponse,
    StandingsResponse,
)
from merino.providers.widgets.wrexham.provider import (
    WrexhamDataUnavailableError,
    WrexhamProvider,
)

from merino.providers.widgets.travel.kayak.backends.protocol import TravelListing, TravelVertical
from merino.providers.widgets.travel.kayak.provider import Provider as TravelProvider

from merino.utils.query_processing.geo_params import (
    get_accepted_languages,
)

logger = logging.getLogger(__name__)

router = APIRouter()

HEADER_CHARACTER_MAX = settings.web.api.v1.header_character_max
DEFAULT_MATCH_LIMIT = 5
MAX_MATCH_LIMIT = 5

_games_particle_ttl = settings.games_providers.particle.cache_ttl
_framed_cache_control_ttl = settings.widgets.providers.framed.cache_control_ttl_sec
_matches_cache_control_ttl = settings.widgets.providers.wrexham.matches_cache_control_ttl_sec
_potd_cache_control_ttl = settings.rss_providers.wikimedia_potd.cache_control_ttl_sec
_standings_cache_control_ttl = settings.widgets.providers.wrexham.standings_cache_control_ttl_sec

_WREXHAM_UNAVAILABLE_MESSAGE = "Wrexham data is temporarily unavailable. Please try again later."


def _cache_control(ttl: int) -> dict[str, str]:
    """Return a Cache-Control header letting Fastly and browsers cache a response for `ttl`
    seconds.
    """
    return {"Cache-Control": f"public, max-age={ttl}, s-maxage={ttl}"}


def _cache_control_unless_empty(content: object, ttl: int) -> dict[str, str]:
    """Return a public Cache-Control header for `content`, or `no-store` when it is None.

    Endpoints that degrade to a null body on failure use this so a transient error is not
    cached by Fastly and served to every client for the whole TTL.
    """
    return {"Cache-Control": "no-store"} if content is None else _cache_control(ttl)


def _wrexham_unavailable() -> JSONResponse:
    """Return the error response for Wrexham data that can't be served."""
    error = ErrorResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE, message=_WREXHAM_UNAVAILABLE_MESSAGE
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=error.model_dump(by_alias=True),
    )


@router.get(
    "/widgets/wrexham/matches",
    tags=["widgets"],
    summary="Wrexham AFC matches",
    response_model=MatchesResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "Wrexham data can't be read right now.",
        }
    },
)
async def get_wrexham_matches(
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=MAX_MATCH_LIMIT,
            description="Maximum number of previous and upcoming matches to return.",
        ),
    ] = DEFAULT_MATCH_LIMIT,
    provider: WrexhamProvider = Depends(get_wrexham_provider),
) -> Response:
    """Return Wrexham's EFL Championship and FA Cup matches, grouped into previous,
    current and upcoming.

    **Args**:
    - `limit`: [Optional] Maximum number of previous and upcoming matches. Defaults to 5.
    """
    try:
        matches = await provider.get_matches(limit)
    except WrexhamDataUnavailableError:
        return _wrexham_unavailable()

    return JSONResponse(
        content=jsonable_encoder(matches), headers=_cache_control(_matches_cache_control_ttl)
    )


@router.get(
    "/widgets/wrexham/standings",
    tags=["widgets"],
    summary="EFL Championship standings",
    response_model=StandingsResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "Wrexham data can't be read right now.",
        }
    },
)
async def get_wrexham_standings(
    provider: WrexhamProvider = Depends(get_wrexham_provider),
) -> Response:
    """Return the EFL Championship table, ordered by league position. The table is empty when
    none is available yet, e.g. before the season starts.
    """
    try:
        standings = await provider.get_standings()
    except WrexhamDataUnavailableError:
        return _wrexham_unavailable()

    return JSONResponse(
        content=jsonable_encoder(standings), headers=_cache_control(_standings_cache_control_ttl)
    )


@router.get(
    "/widgets/framed",
    tags=["widgets"],
    summary="All enabled widgets intended to be displayed in iframes",
    response_model=FramedWidgetsApiResponse,
)
async def get_iframed_widgets(
    request: Request,
    locale: Annotated[str, Query(max_length=16)] = "en-US",
    provider: FramedWidgetProvider = Depends(get_framed_widgets_provider),
) -> Response:
    """Query merino for framed widgets.

    **Args**:
    - locale: optionally provided by the caller, defaults to en-US (future-proofing design)
    - provider: Injected iframed widgets provider dependency used to build response.
    """
    metrics_client: Client = request.scope[ScopeKey.METRICS_CLIENT]

    with metrics_client.timeit("widgets.framed.request.timing"):
        widgets_response = await provider.get_widgets(locale=locale)

    # only cache the response if the provider's latest fetch call returned widgets.
    # once we stop injecting particle, we can use widgets_response.widgets.
    should_cache = True if provider.widgets_response else None

    return JSONResponse(
        content=jsonable_encoder(widgets_response),
        headers=_cache_control_unless_empty(should_cache, _framed_cache_control_ttl),
    )


@router.get(
    "/widgets/travel",
    tags=["widgets"],
    summary="Travel listings",
    response_model=list[TravelListing],
)
async def get_travel_listings(
    request: Request,
    vertical: TravelVertical,
    q: Annotated[str, Query(min_length=3, max_length=64)],
    market: Annotated[str, Query(min_length=2, max_length=2, pattern="^[A-Za-z]{2}$")] = "US",
    accept_language: Annotated[str | None, Header(max_length=HEADER_CHARACTER_MAX)] = None,
    provider: TravelProvider = Depends(get_travel_provider),
) -> Response:
    """Query merino for travel listings.

    **Args**:
    - `vertical`: Travel vertical, one of `hotels`, `flights` or `cars`.
    - `q`: The search query, between 3 and 64 characters.
    - `market`: [Optional] Two-letter market (country) code, e.g. `US`, `GB`. Defaults to `US`.
    - provider: Injected travel provider dependency used to fetch listings.

    **Headers**:
    - `Accept-Language` - The primary language subtag of the highest `q` (quality) value
      locale in this header is used to localize listings. If the header is not included,
      empty or cannot be parsed, Merino will default to `en`.
    """
    metrics_client: Client = request.scope[ScopeKey.METRICS_CLIENT]
    languages = get_accepted_languages(accept_language)

    with metrics_client.timeit("travel.request.timing", tags={"vertical": vertical}):
        listings = await provider.get_listings(q, languages[0], market, vertical)

    return JSONResponse(content=jsonable_encoder(listings))


@router.get(
    "/widgets/rss/picture-of-the-day",
    tags=["widgets"],
    summary="Get picture of the day",
    response_model=PictureOfTheDay,
)
async def get_picture_of_the_day(
    request: Request,
    accept_language: Annotated[str | None, Header(max_length=HEADER_CHARACTER_MAX)] = None,
    provider: WikimediaPictureOfTheDayProvider = Depends(get_wikimedia_potd_provider),
) -> Response:
    """Get the picture of the day, localized to the client's Accept-Language when available."""
    potd = None
    try:
        languages = get_accepted_languages(accept_language)
        potd = await provider.get_picture_of_the_day(languages)
    except Exception as ex:
        logger.info(f"Something went wrong when fetching potd: {ex.__class__.__name__}")

    # localized_descriptions is a server-side selection map used to swap `description` into
    # the client's language; it is not part of the client-facing contract, so exclude it here
    # (but keep it on the model and in the GCS manifest, which localization reads back from).
    # The nested previous day's picture carries the same map and is excluded the same way.
    return JSONResponse(
        content=jsonable_encoder(
            potd,
            exclude={
                "localized_descriptions": True,
                "previous": {"localized_descriptions": True},
            },
        ),
        headers={
            **_cache_control_unless_empty(potd, _potd_cache_control_ttl),
            # The description is localized per Accept-Language, so caches must key on it.
            "Vary": "Accept-Language",
        },
    )


@router.get(
    "/widgets/games/particle",
    tags=["widgets"],
    summary="Particle game for New Tab",
    response_model=Particle,
)
async def get_game_particle(
    request: Request, provider: ParticleProvider = Depends(get_particle_provider)
) -> Response:
    """Return a JSON object containing the public URL for the Particle game."""
    particle_data = None

    try:
        particle_data = await provider.get_game_url()
    except Exception as ex:
        logger.info(f"Error when fetching Particle game data: {ex.__class__.__name__}")

    return JSONResponse(
        content=jsonable_encoder(particle_data),
        headers=_cache_control_unless_empty(particle_data, _games_particle_ttl),
    )
