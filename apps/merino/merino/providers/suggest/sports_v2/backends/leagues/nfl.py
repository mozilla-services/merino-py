"""National Football League."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from merino.providers.suggest.sports_v2.backends.protocol import (
    FieldNames,
    League,
    SportCategory,
)
from merino.utils.logos import LogoCategory

NFL = League(
    key="nfl",
    base_url="https://api.sportsdata.io/v3/nfl/scores/json",
    teams_endpoint="Teams",
    # NFL has no schedule fetch. Games come from the scores for each week.
    scores_endpoint="ScoresBasic/{season}/{week}",
    timezone=ZoneInfo("America/New_York"),
    window=timedelta(weeks=2),
    fields=FieldNames(home_score="HomeScore", away_score="AwayScore"),
    category=SportCategory.Football,
    logo_category=LogoCategory.NFL,
)
