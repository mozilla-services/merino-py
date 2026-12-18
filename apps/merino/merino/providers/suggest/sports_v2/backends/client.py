"""SportsDataIO client for the sports ingester."""

from datetime import date
from typing import Any

from httpx import AsyncClient, HTTPError
from pydantic import ValidationError

from merino.configs import settings
from merino.providers.suggest.sports_v2.backends.protocol import (
    CompetitionDetailsRow,
    GameRow,
    League,
    SeasonRow,
    SeasonRule,
    SportsBackendError,
    Team,
)
from merino.providers.suggest.sports_v2.backends.utils import parse_games, parse_teams, to_team

API_KEY_HEADER: str = settings.providers.sports.sportsdata.api_auth_header


class SportsDataClient:
    """Fetches teams, schedules and scores from SportsDataIO."""

    def __init__(self, http_client: AsyncClient, api_key: str) -> None:
        self.http_client = http_client
        self.api_key = api_key

    async def get_teams(self, league: League) -> list[Team]:
        """Return the league's teams."""
        rows = await self._get_rows(league, league.teams_endpoint)
        team_rows = parse_teams(rows, league)
        teams = [to_team(row) for row in team_rows]
        return teams

    async def get_schedule(self, league: League, season: str) -> list[GameRow]:
        """Return the season's games."""
        path = league.schedules_endpoint.format(season=season)
        rows = await self._get_rows(league, path)
        games = parse_games(rows, league)
        return games

    async def get_scores(self, league: League, day: date) -> list[GameRow]:
        """Return the games on the given day, in the league's timezone."""
        path = league.scores_endpoint.format(date=day.isoformat())
        rows = await self._get_rows(league, path)
        games = parse_games(rows, league)
        return games

    async def get_schedule_seasons(self, league: League) -> list[str]:
        """Return the seasons to fetch schedules for, or [] if the league is between seasons."""
        match league.season_rule:
            case SeasonRule.CurrentSeason:
                year = await self._get_current_season(league)
                return [f"{year}REG", f"{year}POST"]

            case SeasonRule.CompetitionDetails:
                competition_year = await self._get_competition_season(league)
                return [] if competition_year is None else [str(competition_year)]

    async def _get_current_season(self, league: League) -> int:
        """Return the current season's year from CurrentSeason."""
        response = await self._get(league, league.season_endpoint)
        # NFL returns only the year. Other leagues return a season.
        if isinstance(response, int):
            return response
        try:
            season = SeasonRow.model_validate(response)
        except ValidationError as ex:
            raise SportsBackendError(f"Invalid SportsDataIO season for {league.key}") from ex
        return season.season

    async def _get_competition_season(self, league: League) -> int | None:
        """Return the current season's year from CompetitionDetails."""
        response = await self._get(league, league.season_endpoint)
        try:
            competition = CompetitionDetailsRow.model_validate(response)
        except ValidationError as ex:
            raise SportsBackendError(f"Invalid SportsDataIO competition for {league.key}") from ex
        if competition.current_season is None:
            return None
        return competition.current_season.season

    async def shutdown(self) -> None:
        """Close the HTTP client."""
        await self.http_client.aclose()

    async def _get(self, league: League, path: str) -> Any:
        """Fetch a SportsDataIO response"""
        try:
            response = await self.http_client.get(
                f"{league.base_url}/{path}", headers={API_KEY_HEADER: self.api_key}
            )
            response.raise_for_status()
            data = response.json()
        except (HTTPError, ValueError) as ex:
            raise SportsBackendError(f"SportsDataIO request failed: {ex}") from ex
        return data

    async def _get_rows(self, league: League, path: str) -> list[dict[str, Any]]:
        """Fetch a SportsDataIO response that should be a list of rows."""
        data = await self._get(league, path)
        if not isinstance(data, list):
            raise SportsBackendError(f"Unexpected SportsDataIO response for {league.key}: {path}")
        rows: list[dict[str, Any]] = data
        return rows
