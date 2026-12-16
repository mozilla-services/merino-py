"""National Hockey League."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from merino.providers.suggest.sports_v2.backends.protocol import League, SportCategory
from merino.utils.logos import LogoCategory

NHL = League(
    key="nhl",
    base_url="https://api.sportsdata.io/v3/nhl/scores/json",
    teams_endpoint="teams",
    schedules_endpoint="SchedulesBasic/{season}",
    scores_endpoint="GamesByDate/{date}",
    timezone=ZoneInfo("America/New_York"),
    window=timedelta(hours=48),
    category=SportCategory.Hockey,
    logo_category=LogoCategory.NHL,
)
