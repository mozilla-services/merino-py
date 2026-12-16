# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the sports provider."""

import pytest
from pytest_mock import MockerFixture

from merino.configs import settings
from merino.providers.suggest.manager import _create_provider
from merino.providers.suggest.sports.provider import SportsDataProvider
from merino.providers.suggest.sports_v2.backends.leagues import NHL, UCL
from merino.providers.suggest.sports_v2.provider import Provider
from tests.unit.types import SuggestionRequestFixture


@pytest.mark.parametrize(
    ["enabled", "expected_class"],
    [(False, SportsDataProvider), (True, Provider)],
    ids=["flag_off_loads_current_provider", "flag_on_loads_sports_v2_provider"],
)
def test_flag_selects_provider(mocker: MockerFixture, enabled: bool, expected_class: type) -> None:
    """Test that `providers.sports_v2.enabled` decides which sports provider is loaded."""
    mocker.patch.dict(settings.providers.sports_v2, {"enabled": enabled})

    provider = _create_provider("sports", settings.providers.sports)

    assert isinstance(provider, expected_class)
    assert provider.name == "sports"


def test_provider_uses_sports_v2_settings(mocker: MockerFixture) -> None:
    """Test that the provider takes its timeout from the sports_v2 settings."""
    mocker.patch.dict(settings.providers.sports_v2, {"enabled": True, "query_timeout_sec": 0.75})

    provider = _create_provider("sports", settings.providers.sports)

    assert provider.query_timeout_sec == 0.75
    assert provider.enabled_by_default == settings.providers.sports.enabled_by_default


def test_provider_gets_leagues_from_config(mocker: MockerFixture) -> None:
    """Test that the provider gets the leagues listed in the sports_v2 settings."""
    mocker.patch.dict(settings.providers.sports_v2, {"enabled": True, "leagues": ["nhl", "ucl"]})

    provider = _create_provider("sports", settings.providers.sports)

    assert isinstance(provider, Provider)
    assert provider.leagues == [NHL, UCL]


def test_unknown_league_stops_startup(mocker: MockerFixture) -> None:
    """Test that an unknown league in the sports_v2 settings stops the provider loading."""
    mocker.patch.dict(settings.providers.sports_v2, {"enabled": True, "leagues": ["nhl", "nbaa"]})

    with pytest.raises(ValueError, match="nbaa"):
        _create_provider("sports", settings.providers.sports)


@pytest.mark.asyncio
async def test_query_returns_no_suggestions(srequest: SuggestionRequestFixture) -> None:
    """Test that the placeholder provider returns no suggestions."""
    provider = Provider(
        name="sports", enabled_by_default=True, query_timeout_sec=0.3, leagues=[NHL]
    )
    await provider.initialize()

    assert await provider.query(srequest("oilers game")) == []
