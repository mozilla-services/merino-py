"""SportsDataIO client for the sports ingester, and the SportsDataIO rows it reads."""

import logging
from datetime import UTC, date, datetime, tzinfo
from typing import Any

from httpx import AsyncClient, HTTPError
from pydantic import BaseModel, Field, ValidationError

from merino.configs import settings
from merino.providers.suggest.sports_v2.backends.protocol import (
    Game,
    GameStatus,
    League,
    SportsBackendError,
    Team,
)

logger = logging.getLogger(__name__)

API_KEY_HEADER: str = settings.providers.sports.sportsdata.api_auth_header


class TeamRow(BaseModel):
    """The SportsDataIO team fields we use."""

    id: int
    key: str = Field(validation_alias="Key")
    name: str = Field(validation_alias="Name")
    full_name: str | None = Field(default=None, validation_alias="FullName")
    city: str | None = Field(default=None, validation_alias="City")
    nickname1: str | None = Field(default=None, validation_alias="Nickname1")
    nickname2: str | None = Field(default=None, validation_alias="Nickname2")
    nickname3: str | None = Field(default=None, validation_alias="Nickname3")
    primary_color: str | None = Field(default=None, validation_alias="PrimaryColor")
    secondary_color: str | None = Field(default=None, validation_alias="SecondaryColor")
    tertiary_color: str | None = Field(default=None, validation_alias="TertiaryColor")
    quaternary_color: str | None = Field(default=None, validation_alias="QuaternaryColor")


class GameRow(BaseModel):
    """The SportsDataIO game fields we use, from a schedule or scores response."""

    id: int
    status: str = Field(validation_alias="Status")
    home_team_id: int | None = None
    away_team_id: int | None = None
    home_score: int | None = None
    away_score: int | None = None
    kickoff: datetime = Field(validation_alias="DateTime")
    updated: datetime | None = None
    deleted: bool = Field(default=False, validation_alias="Deleted")


def _parse_rows[T: BaseModel](
    model: type[T], rows: list[dict[str, Any]], field_map: dict[str, str], league: League
) -> list[T]:
    """Map each row's league-specific field names to ours and validate it."""
    parsed = []
    skipped = 0
    for row in rows:
        mapped = {field_map.get(name, name): value for name, value in row.items()}
        try:
            parsed.append(model.model_validate(mapped))
        except ValidationError:
            skipped += 1
    if skipped:
        logger.error(
            "Skipped invalid SportsDataIO rows",
            extra={"league": league.key, "model": model.__name__, "skipped": skipped},
        )
    return parsed


def parse_teams(rows: list[dict[str, Any]], league: League) -> list[TeamRow]:
    """Return the valid team rows from a teams response."""
    teams = _parse_rows(TeamRow, rows, {league.fields.team_id: "id"}, league)
    return teams


def parse_games(rows: list[dict[str, Any]], league: League) -> list[GameRow]:
    """Return the valid game rows from a schedule or scores response."""
    scheduled_rows = [row for row in rows if row.get("DateTime") is not None]

    fields = league.fields
    field_map = {
        fields.game_id: "id",
        fields.home_team_id: "home_team_id",
        fields.away_team_id: "away_team_id",
        fields.home_score: "home_score",
        fields.away_score: "away_score",
        fields.updated: "updated",
    }
    games = _parse_rows(GameRow, scheduled_rows, field_map, league)
    return games


def to_team(row: TeamRow) -> Team:
    """Convert a team row to a Team."""
    searchable_names = [row.name, row.city, row.nickname1, row.nickname2, row.nickname3]

    search_terms = list({name.strip().lower() for name in searchable_names if name})
    colors = [
        color
        for color in (
            row.primary_color,
            row.secondary_color,
            row.tertiary_color,
            row.quaternary_color,
        )
        if color
    ]
    return Team(
        id=row.id,
        key=row.key,
        name=row.full_name or f"{row.city or ''} {row.name}".strip(),
        colors=colors,
        search_terms=search_terms,
    )


def _as_utc(value: datetime, timezone: tzinfo) -> datetime:
    """Return the time in UTC, reading it in the given timezone if it has none."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone)
    return value.astimezone(UTC)


def _status(value: str) -> GameStatus:
    """Return the game status, or Unknown for a status we don't list."""
    try:
        return GameStatus(value)
    except ValueError:
        return GameStatus.Unknown


def to_game(row: GameRow, league: League, home_team: Team, away_team: Team, now: datetime) -> Game:
    """Convert a game row to a Game."""
    updated_at = _as_utc(row.updated, league.timezone) if row.updated is not None else now

    kickoff = _as_utc(row.kickoff, league.timezone)
    return Game(
        id=row.id,
        league=league.key,
        kickoff=kickoff,
        status=_status(row.status),
        home_team=home_team,
        away_team=away_team,
        home_score=row.home_score,
        away_score=row.away_score,
        updated_at=updated_at,
        expires_at=kickoff + league.window,
    )


class SportsDataClient:
    """Fetches teams, schedules and scores from SportsDataIO."""

    def __init__(self, http_client: AsyncClient, api_key: str) -> None:
        self.http_client = http_client
        self.api_key = api_key

    async def get_teams(self, league: League) -> list[Team]:
        """Return the league's teams."""
        rows = await self._get(league, league.teams_endpoint)
        team_rows = parse_teams(rows, league)
        teams = [to_team(row) for row in team_rows]
        return teams

    async def get_schedule(self, league: League, season: str) -> list[GameRow]:
        """Return the season's games."""
        path = league.schedules_endpoint.format(season=season)
        rows = await self._get(league, path)
        games = parse_games(rows, league)
        return games

    async def get_scores(self, league: League, day: date) -> list[GameRow]:
        """Return the games on the given day, in the league's timezone."""
        path = league.scores_endpoint.format(date=day.isoformat())
        rows = await self._get(league, path)
        games = parse_games(rows, league)
        return games

    async def shutdown(self) -> None:
        """Close the HTTP client."""
        await self.http_client.aclose()

    async def _get(self, league: League, path: str) -> list[dict[str, Any]]:
        """Fetch a SportsDataIO response"""
        try:
            response = await self.http_client.get(
                f"{league.base_url}/{path}", headers={API_KEY_HEADER: self.api_key}
            )
            response.raise_for_status()
            rows: list[dict[str, Any]] = response.json()
        except (HTTPError, ValueError) as ex:
            raise SportsBackendError(f"SportsDataIO request failed: {ex}") from ex
        return rows
