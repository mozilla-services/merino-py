"""National Basketball Association."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from merino.providers.suggest.sports_v2.backends.protocol import (
    League,
    SeasonRule,
    SportCategory,
)
from merino.utils.logos import LogoCategory

NBA = League(
    key="nba",
    base_url="https://api.sportsdata.io/v3/nba/scores/json",
    teams_endpoint="teams",
    schedules_endpoint="SchedulesBasic/{season}",
    scores_endpoint="ScoresBasic/{date}",
    season_endpoint="CurrentSeason",
    season_rule=SeasonRule.CurrentSeason,
    timezone=ZoneInfo("America/New_York"),
    window=timedelta(weeks=2),
    category=SportCategory.Basketball,
    logo_category=LogoCategory.NBA,
)
