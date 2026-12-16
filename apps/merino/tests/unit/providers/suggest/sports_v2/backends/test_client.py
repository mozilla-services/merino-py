# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the SportsDataIO client."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from merino.providers.suggest.sports_v2.backends.client import (
    API_KEY_HEADER,
    GameRow,
    SportsDataClient,
    TeamRow,
    parse_games,
    parse_teams,
    to_game,
    to_team,
)
from merino.providers.suggest.sports_v2.backends.leagues import MLB, NFL, NHL, UCL
from merino.providers.suggest.sports_v2.backends.protocol import (
    Game,
    GameStatus,
    League,
    SportsBackendError,
    Team,
)

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
HOME = Team(id=29, key="LAC", name="Los Angeles Chargers", colors=[], search_terms=[])
AWAY = Team(id=31, key="SF", name="San Francisco 49ers", colors=[], search_terms=[])
KICKOFF = datetime(2026, 12, 18, 1, 15, tzinfo=UTC)


@pytest.mark.parametrize(
    ["league", "row", "expected_id"],
    [
        (NHL, {"TeamID": 6, "GlobalTeamID": 30000006, "Key": "EDM", "Name": "Oilers"}, 30000006),
        (MLB, {"TeamID": 12, "GlobalTeamID": 10000012, "Key": "SF", "Name": "Giants"}, 12),
        (
            UCL,
            {"TeamId": 509, "GlobalTeamId": 90000509, "Key": "ARS", "Name": "Arsenal"},
            90000509,
        ),
    ],
    ids=["global_ids", "mlb_league_ids", "soccer_id_spelling"],
)
def test_parse_teams_reads_league_team_id(
    league: League, row: dict[str, Any], expected_id: int
) -> None:
    """Test that each team's ID is read from the league's team ID field."""
    assert parse_teams([row], league) == [
        TeamRow.model_validate({"id": expected_id, "Key": row["Key"], "Name": row["Name"]})
    ]


def test_parse_teams_reads_optional_fields() -> None:
    """Test that names and colors are read when present."""
    row = {
        "GlobalTeamID": 30000006,
        "Key": "EDM",
        "Name": "Oilers",
        "City": "Edmonton",
        "FullName": "Edmonton Oilers",
        "PrimaryColor": "041E42",
        "SecondaryColor": "FF4C00",
    }

    [team] = parse_teams([row], NHL)

    assert team.city == "Edmonton"
    assert team.full_name == "Edmonton Oilers"
    assert (team.primary_color, team.secondary_color) == ("041E42", "FF4C00")
    assert team.tertiary_color is None


def test_parse_games_reads_league_fields() -> None:
    """Test that a game's ID, teams and scores are read from the league's field names."""
    row = {
        "GameID": 19663,
        "GlobalGameID": 19663,
        "Status": "Final",
        "GlobalHomeTeamID": 29,
        "GlobalAwayTeamID": 31,
        "HomeScore": 24,
        "AwayScore": 17,
        "DateTime": "2026-12-17T20:15:00",
        "DateTimeUTC": "2026-12-18T01:15:00",
        "LastUpdated": "2026-12-14T13:51:01",
        "Deleted": False,
    }

    assert parse_games([row], NFL) == [
        GameRow.model_validate(
            {
                "id": 19663,
                "Status": "Final",
                "home_team_id": 29,
                "away_team_id": 31,
                "home_score": 24,
                "away_score": 17,
                "DateTime": datetime(2026, 12, 17, 20, 15),
                "updated": datetime(2026, 12, 14, 13, 51, 1),
            }
        )
    ]


def test_parse_games_reads_mlb_league_ids_and_runs() -> None:
    """Test that MLB games use league IDs and runs as scores."""
    row = {
        "GameID": 77282,
        "Status": "Final",
        "HomeTeamID": 12,
        "AwayTeamID": 15,
        "HomeTeamRuns": 5,
        "AwayTeamRuns": 3,
        "HomeTeamHits": 9,
        "DateTime": "2026-06-01T19:05:00",
    }

    [game] = parse_games([row], MLB)

    assert (game.id, game.home_team_id, game.away_team_id) == (77282, 12, 15)
    assert (game.home_score, game.away_score) == (5, 3)


@pytest.mark.parametrize(
    ["league", "row"],
    [
        (NHL, {"GlobalGameID": 1, "Updated": "2026-12-14T13:51:01"}),
        (NFL, {"GlobalGameID": 1, "LastUpdated": "2026-12-14T13:51:01"}),
        (
            UCL,
            {
                "GlobalGameId": 1,
                "Updated": "2026-12-14T08:51:01",
                "UpdatedUtc": "2026-12-14T13:51:01",
            },
        ),
    ],
    ids=["updated", "nfl_last_updated", "soccer_updated_utc"],
)
def test_parse_games_reads_league_update_field(league: League, row: dict[str, Any]) -> None:
    """Test that the update time is read from the league's update field."""
    row |= {"Status": "Scheduled", "DateTime": "2026-12-09T20:00:00"}

    [game] = parse_games([row], league)

    assert game.updated == datetime(2026, 12, 14, 13, 51, 1)


def test_parse_skips_invalid_rows(caplog: pytest.LogCaptureFixture) -> None:
    """Test that invalid rows are skipped with one error, and valid rows are kept."""
    kickoff = "2026-12-15T19:00:00"
    rows: list[dict[str, Any]] = [
        {"GlobalGameID": 1, "Status": "Scheduled", "DateTime": kickoff},
        {"GlobalGameID": 2, "DateTime": kickoff},
        {"GlobalGameID": "not a number", "Status": "Scheduled", "DateTime": kickoff},
    ]

    games = parse_games(rows, NHL)

    assert [game.id for game in games] == [1]
    [record] = caplog.records
    assert (record.levelname, record.message) == ("ERROR", "Skipped invalid SportsDataIO rows")
    assert (record.__dict__["league"], record.__dict__["skipped"]) == ("nhl", 2)


@pytest.mark.parametrize(
    "row",
    [
        {"GameID": 1, "Status": "Canceled", "DateTime": None, "Deleted": True},
        {"GameID": 2, "Status": "Postponed"},
    ],
    ids=["null_kickoff", "missing_kickoff"],
)
def test_parse_games_drops_games_without_kickoff(
    row: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """Test that games without a kickoff time are dropped."""
    assert parse_games([row], MLB) == []


def test_to_team_builds_search_terms_name_and_colors() -> None:
    """Test that a team's search words, display name and colors come from its row."""
    row = TeamRow.model_validate(
        {
            "id": 31,
            "Key": "SF",
            "Name": "49ers",
            "City": "San Francisco",
            "FullName": "San Francisco 49ers",
            "Nickname1": "Niners",
            "PrimaryColor": "AA0000",
            "SecondaryColor": "B3995D",
        }
    )

    team = to_team(row)

    assert (team.id, team.key, team.name) == (31, "SF", "San Francisco 49ers")
    assert team.colors == ["AA0000", "B3995D"]
    assert sorted(team.search_terms) == ["49ers", "niners", "san francisco"]


def test_to_team_without_full_name() -> None:
    """Test that the display name falls back to city and name, and colors can be empty."""
    row = TeamRow.model_validate({"id": 1, "Key": "WAS", "Name": "Wizards", "City": "Washington"})

    team = to_team(row)

    assert team.name == "Washington Wizards"
    assert team.colors == []


def game_row(**fields: Any) -> GameRow:
    """Return a scheduled game between HOME and AWAY."""
    defaults: dict[str, Any] = {
        "id": 19663,
        "Status": "Scheduled",
        "home_team_id": HOME.id,
        "away_team_id": AWAY.id,
        "DateTime": "2026-12-17T20:15:00",
    }
    return GameRow.model_validate(defaults | fields)


@pytest.mark.parametrize(
    ["league", "kickoff", "expected"],
    [
        (NFL, "2026-12-17T20:15:00", datetime(2026, 12, 18, 1, 15, tzinfo=UTC)),
        (UCL, "2026-12-09T20:00:00", datetime(2026, 12, 9, 20, 0, tzinfo=UTC)),
        (NFL, "2026-12-18T01:15:00Z", datetime(2026, 12, 18, 1, 15, tzinfo=UTC)),
    ],
    ids=["eastern", "utc", "already_has_timezone"],
)
def test_to_game_reads_kickoff_in_league_timezone(
    league: League, kickoff: str, expected: datetime
) -> None:
    """Test that the kickoff is read in the league's timezone and stored in UTC."""
    game = to_game(game_row(DateTime=kickoff), league, HOME, AWAY, NOW)

    assert game.kickoff == expected


def test_to_game_converts_row() -> None:
    """Test that a game row converts to a Game, reading local times in the league timezone."""
    row = game_row(
        Status="F/OT",
        home_score=24,
        away_score=17,
        updated=datetime(2026, 12, 14, 13, 51, 1),
    )

    assert to_game(row, NFL, HOME, AWAY, NOW) == Game(
        id=19663,
        league="nfl",
        kickoff=KICKOFF,
        status=GameStatus.FinalOvertime,
        home_team=HOME,
        away_team=AWAY,
        home_score=24,
        away_score=17,
        updated_at=datetime(2026, 12, 14, 18, 51, 1, tzinfo=UTC),
        expires_at=KICKOFF + timedelta(weeks=2),
    )


@pytest.mark.parametrize(
    ["fields", "expected"],
    [
        ({"updated": "2026-12-15T04:00:00"}, datetime(2026, 12, 15, 9, 0, tzinfo=UTC)),
        ({}, NOW),
    ],
    ids=["league_timezone", "falls_back_to_now"],
)
def test_to_game_updated_at(fields: dict[str, Any], expected: datetime) -> None:
    """Test that the update time is read in the league timezone, or is the fetch time."""
    assert to_game(game_row(**fields), NFL, HOME, AWAY, NOW).updated_at == expected


def test_to_game_keeps_unknown_status() -> None:
    """Test that a status we don't list is kept as Unknown."""
    game = to_game(game_row(Status="Awarded"), NFL, HOME, AWAY, NOW)

    assert game.status == GameStatus.Unknown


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
    ],
    ids=["error_status", "invalid_json"],
)
async def test_get_errors_raise_backend_error(response: httpx.Response) -> None:
    """Test that a failed request or invalid JSON raises SportsBackendError."""
    client = sports_client(response, [])

    with pytest.raises(SportsBackendError):
        await client.get_teams(NHL)


@pytest.mark.asyncio
async def test_shutdown_closes_http_client() -> None:
    """Test that shutting down closes the HTTP client."""
    client = sports_client(httpx.Response(200, json=[]), [])

    await client.shutdown()

    assert client.http_client.is_closed
