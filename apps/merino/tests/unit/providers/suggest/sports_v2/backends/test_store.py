# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the sports store."""

from datetime import UTC, datetime
from typing import Any

import pytest
from elastic_transport import ConnectionError as ESConnectionError
from pytest_mock import MockerFixture

from merino.providers.suggest.sports_v2.backends.protocol import (
    Game,
    GameStatus,
    SportsBackendError,
    Team,
)
from merino.providers.suggest.sports_v2.backends.store import SportsStore
from merino.search.async_elastic import AsyncElasticSearchAdapter

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
TEAM = Team(id=1, key="ARS", name="Arsenal", colors=[], search_terms=["arsenal"])
GAME = Game(
    id=1,
    league="ucl",
    kickoff=NOW,
    status=GameStatus.Scheduled,
    home_team=TEAM,
    away_team=TEAM,
    home_score=None,
    away_score=None,
    updated_at=NOW,
    expires_at=NOW,
)


@pytest.fixture
def es(mocker: MockerFixture) -> Any:
    """Return a mocked Elasticsearch adapter."""
    return mocker.AsyncMock(spec=AsyncElasticSearchAdapter)


@pytest.mark.asyncio
async def test_create_index_skips_an_existing_index(es: Any) -> None:
    """Test that an existing index isn't created again."""
    es.index_exists.return_value = True

    await SportsStore(es, "sports").create_index()

    es.create_index.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_index_raises_when_not_acknowledged(es: Any) -> None:
    """Test that index creation Elasticsearch doesn't acknowledge raises SportsBackendError."""
    es.index_exists.return_value = False
    es.create_index.return_value = False

    with pytest.raises(SportsBackendError, match="didn't acknowledge"):
        await SportsStore(es, "sports").create_index()


@pytest.mark.asyncio
async def test_write_games_without_games_makes_no_request(es: Any) -> None:
    """Test that writing no games doesn't send an empty bulk request."""
    await SportsStore(es, "sports").write_games([])

    es.bulk.assert_not_awaited()


@pytest.mark.asyncio
async def test_write_games_raises_when_a_game_fails(es: Any) -> None:
    """Test that games Elasticsearch couldn't write raise SportsBackendError."""
    es.bulk.return_value = {
        "errors": True,
        "items": [{"index": {"status": 400, "error": {"type": "mapper_parsing_exception"}}}],
    }

    with pytest.raises(SportsBackendError, match="1 of 1"):
        await SportsStore(es, "sports").write_games([GAME])


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["create_index", "write_games", "remove_expired_games"])
async def test_elasticsearch_errors_raise_backend_error(es: Any, method: str) -> None:
    """Test that a failed Elasticsearch request raises SportsBackendError."""
    error = ESConnectionError("connection refused")
    es.index_exists.side_effect = error
    es.bulk.side_effect = error
    es.delete_by_query.side_effect = error
    store = SportsStore(es, "sports")

    with pytest.raises(SportsBackendError):
        match method:
            case "create_index":
                await store.create_index()
            case "write_games":
                await store.write_games([GAME])
            case "remove_expired_games":
                await store.remove_expired_games("ucl", now=NOW)
