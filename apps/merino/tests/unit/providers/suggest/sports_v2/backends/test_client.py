# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the SportsDataIO client."""

from datetime import date
from typing import Any

import httpx
import pytest

from merino.providers.suggest.sports_v2.backends.client import API_KEY_HEADER, SportsDataClient
from merino.providers.suggest.sports_v2.backends.leagues import MLB, NBA, NFL, NHL, UCL
from merino.providers.suggest.sports_v2.backends.protocol import (
    League,
    SportsBackendError,
)


def sports_client(response: httpx.Response, requests: list[httpx.Request]) -> SportsDataClient:
    """Return a client whose requests are recorded and answered with the given response."""

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    return SportsDataClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), "key")


@pytest.mark.asyncio
async def test_get_teams() -> None:
    """Test that teams are fetched from the league's teams endpoint with the API key."""
    requests: list[httpx.Request] = []
    rows = [{"TeamID": 12, "Key": "SF", "Name": "Giants", "City": "San Francisco"}]
    client = sports_client(httpx.Response(200, json=rows), requests)

    [team] = await client.get_teams(MLB)

    assert team.name == "San Francisco Giants"
    [request] = requests
    assert str(request.url) == "https://api.sportsdata.io/v3/mlb/scores/json/teams"
    assert request.headers[API_KEY_HEADER] == "key"


@pytest.mark.asyncio
async def test_get_schedule() -> None:
    """Test that the schedule is fetched for the given season."""
    requests: list[httpx.Request] = []
    rows = [{"GlobalGameID": 19663, "Status": "Scheduled", "DateTime": "2026-12-17T20:15:00"}]
    client = sports_client(httpx.Response(200, json=rows), requests)

    [game] = await client.get_schedule(NFL, "2026REG")

    assert game.id == 19663
    assert str(requests[0].url) == (
        "https://api.sportsdata.io/v3/nfl/scores/json/SchedulesBasic/2026REG"
    )


@pytest.mark.asyncio
async def test_get_scores() -> None:
    """Test that scores are fetched for the given day."""
    requests: list[httpx.Request] = []
    client = sports_client(httpx.Response(200, json=[]), requests)

    assert await client.get_scores(UCL, date(2026, 12, 9)) == []
    assert str(requests[0].url) == (
        "https://api.sportsdata.io/v4/soccer/scores/json/ScoresBasic/UCL/2026-12-09"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"Message": "Not found"}),
    ],
    ids=["error_status", "invalid_json", "object_instead_of_list"],
)
async def test_get_errors_raise_backend_error(response: httpx.Response) -> None:
    """Test that a failed request, invalid JSON or an unexpected shape raises SportsBackendError."""
    client = sports_client(response, [])

    with pytest.raises(SportsBackendError):
        await client.get_teams(NHL)


@pytest.mark.asyncio
async def test_shutdown_closes_http_client() -> None:
    """Test that shutting down closes the HTTP client."""
    client = sports_client(httpx.Response(200, json=[]), [])

    await client.shutdown()

    assert client.http_client.is_closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ["league", "response", "url", "expected"],
    [
        (
            NFL,
            2026,
            "https://api.sportsdata.io/v3/nfl/scores/json/CurrentSeason",
            ["2026REG", "2026POST"],
        ),
        (
            NBA,
            {"Season": 2027, "SeasonType": "REG", "ApiSeason": "2027REG"},
            "https://api.sportsdata.io/v3/nba/scores/json/CurrentSeason",
            ["2027REG", "2027POST"],
        ),
        (
            MLB,
            {"Season": 2026, "SeasonType": "OFF", "ApiSeason": "2026OFF"},
            "https://api.sportsdata.io/v3/mlb/scores/json/CurrentSeason",
            ["2026REG", "2026POST"],
        ),
        (
            UCL,
            {"Key": "UCL", "CurrentSeason": {"Season": 2027, "Name": "2026/2027"}},
            "https://api.sportsdata.io/v4/soccer/scores/json/CompetitionDetails/UCL",
            ["2027"],
        ),
    ],
    ids=["nfl_year_only", "season", "mlb_off_season", "soccer_competition"],
)
async def test_get_schedule_seasons(
    league: League, response: Any, url: str, expected: list[str]
) -> None:
    """Test that each league's current season is turned into the schedules to fetch."""
    requests: list[httpx.Request] = []
    client = sports_client(httpx.Response(200, json=response), requests)

    assert await client.get_schedule_seasons(league) == expected
    assert str(requests[0].url) == url


@pytest.mark.asyncio
async def test_get_schedule_seasons_between_seasons() -> None:
    """Test that a competition between seasons has no schedules to fetch."""
    response = {"Key": "UCL", "CurrentSeason": None}
    client = sports_client(httpx.Response(200, json=response), [])

    assert await client.get_schedule_seasons(UCL) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ["league", "response"],
    [
        (NHL, httpx.Response(500)),
        (NHL, httpx.Response(200, json={"Message": "no season here"})),
        (UCL, httpx.Response(200, json={"Message": "no competition here"})),
    ],
    ids=["error_status", "unexpected_season", "unexpected_competition"],
)
async def test_get_schedule_seasons_errors_raise_backend_error(
    league: League, response: httpx.Response
) -> None:
    """Test that a failed or unexpected season response raises SportsBackendError."""
    client = sports_client(response, [])

    with pytest.raises(SportsBackendError):
        await client.get_schedule_seasons(league)
