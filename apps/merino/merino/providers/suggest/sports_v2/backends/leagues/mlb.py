"""Major League Baseball."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from merino.providers.suggest.sports_v2.backends.protocol import (
    FieldNames,
    League,
    SeasonRule,
    SportCategory,
)
from merino.utils.logos import LogoCategory

MLB = League(
    key="mlb",
    base_url="https://api.sportsdata.io/v3/mlb/scores/json",
    teams_endpoint="teams",
    schedules_endpoint="SchedulesBasic/{season}",
    scores_endpoint="ScoresBasic/{date}",
    season_endpoint="CurrentSeason",
    season_rule=SeasonRule.CurrentSeason,
    timezone=ZoneInfo("America/New_York"),
    window=timedelta(hours=48),
    fields=FieldNames(
        game_id="GameID",
        home_team_id="HomeTeamID",
        away_team_id="AwayTeamID",
        team_id="TeamID",
        home_score="HomeTeamRuns",
        away_score="AwayTeamRuns",
    ),
    category=SportCategory.Baseball,
    logo_category=LogoCategory.MLB,
)
