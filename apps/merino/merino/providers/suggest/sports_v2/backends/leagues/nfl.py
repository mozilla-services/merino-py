"""National Football League."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from merino.providers.suggest.sports_v2.backends.protocol import (
    FieldNames,
    League,
    SeasonRule,
    SportCategory,
)
from merino.utils.logos import LogoCategory

NFL = League(
    key="nfl",
    base_url="https://api.sportsdata.io/v3/nfl/scores/json",
    teams_endpoint="Teams",
    schedules_endpoint="SchedulesBasic/{season}",
    scores_endpoint="ScoresByDate/{date}",
    season_endpoint="CurrentSeason",
    season_rule=SeasonRule.CurrentSeason,
    timezone=ZoneInfo("America/New_York"),
    window=timedelta(weeks=2),
    fields=FieldNames(home_score="HomeScore", away_score="AwayScore", updated="LastUpdated"),
    category=SportCategory.Football,
    logo_category=LogoCategory.NFL,
)
