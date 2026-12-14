# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the sports provider models."""

import pytest
from pydantic import HttpUrl

from merino.providers.suggest.custom_details import CustomDetails
from merino.providers.suggest.sports.backends.sportsdata.common import (
    SportCategory as OldSportCategory,
)
from merino.providers.suggest.sports.backends.sportsdata.protocol import (
    SportEventDetail,
    SportEventDetails,
    SportSummary,
    SportTeamDetail,
)
from merino.providers.suggest.sports_v2.backends.protocol import (
    GameResponse,
    SportCategory,
    SportsResponse,
    TeamResponse,
)

ICON = "https://prod-images.merino.prod.webservices.mozgcp.net/logos/nhl/nhl_edm.png"
GAME_FIELDS = {
    "sport": "NHL",
    "query": "NHL Edmonton Oilers vs Calgary Flames 01 December 2026",
    "date": "2026-12-02T02:00:00+00:00",
    "status": "Final - Over Time",
    "status_type": "past",
    "touched": "2026-12-02T04:41:05+00:00",
}
HOME_TEAM_FIELDS = {"key": "EDM", "name": "Edmonton Oilers", "colors": ["041E42", "FF4C00"]}
AWAY_TEAM_FIELDS = {"key": "CGY", "name": "Calgary Flames", "colors": ["C8102E", "F1BE48"]}


@pytest.mark.parametrize(
    ["home_score", "away_score", "icon"],
    [(3, 2, ICON), (None, None, None)],
    ids=["finished_game_with_logo", "scheduled_game_without_logo"],
)
def test_response_matches_current_json(
    home_score: int | None, away_score: int | None, icon: str | None
) -> None:
    """Test that the new response models give the same response as the current ones.

    TODO Remove this test when the old sports provider is removed.
    """
    icon_url = HttpUrl(icon) if icon else None
    old = SportEventDetails(
        SportSummary(
            sport="all",
            values=[
                SportEventDetail(
                    **GAME_FIELDS,
                    sport_category=OldSportCategory.Hockey,
                    home_team=SportTeamDetail(**HOME_TEAM_FIELDS, score=home_score, icon=icon_url),
                    away_team=SportTeamDetail(**AWAY_TEAM_FIELDS, score=away_score),
                )
            ],
        )
    )
    new = SportsResponse(
        values=[
            GameResponse(
                **GAME_FIELDS,
                sport_category=SportCategory.Hockey,
                home_team=TeamResponse(**HOME_TEAM_FIELDS, score=home_score, icon=icon_url),
                away_team=TeamResponse(**AWAY_TEAM_FIELDS, score=away_score),
            )
        ]
    )

    for exclude_none in (True, False):
        new_json = CustomDetails(sports=new).model_dump_json(exclude_none=exclude_none)
        old_json = CustomDetails(sports=old).model_dump_json(exclude_none=exclude_none)
        assert new_json == old_json
