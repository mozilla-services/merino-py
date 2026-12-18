"""Helper functions for the sports provider."""

import logging
from datetime import UTC, datetime, tzinfo
from typing import Any

from pydantic import BaseModel, ValidationError

from merino.providers.suggest.sports_v2.backends.protocol import (
    Game,
    GameRow,
    GameStatus,
    League,
    Team,
    TeamRow,
)

logger = logging.getLogger(__name__)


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
