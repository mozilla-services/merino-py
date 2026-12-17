"""Soccer competitions, which share the SportsDataIO v4 soccer API."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from merino.providers.suggest.sports_v2.backends.protocol import (
    FieldNames,
    League,
    SeasonRule,
    SportCategory,
)


def soccer_v4_league(key: str, competition: str) -> League:
    """Return a league with the settings every soccer competition shares."""
    return League(
        key=key,
        base_url="https://api.sportsdata.io/v4/soccer/scores/json",
        teams_endpoint=f"Teams/{competition}",
        schedules_endpoint=f"SchedulesBasic/{competition}/{{season}}",
        scores_endpoint=f"ScoresBasic/{competition}/{{date}}",
        season_endpoint=f"CompetitionDetails/{competition}",
        season_rule=SeasonRule.CompetitionDetails,
        timezone=ZoneInfo("UTC"),
        window=timedelta(weeks=2),
        fields=FieldNames(
            game_id="GlobalGameId",
            home_team_id="GlobalHomeTeamId",
            away_team_id="GlobalAwayTeamId",
            team_id="GlobalTeamId",
            updated="UpdatedUtc",
        ),
        category=SportCategory.Soccer,
    )


UCL = soccer_v4_league(key="ucl", competition="UCL")
