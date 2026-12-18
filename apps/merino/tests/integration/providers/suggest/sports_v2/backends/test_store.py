# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Integration tests for the sports store against a real Elasticsearch container."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from merino.providers.suggest.sports_v2.backends.protocol import Game, GameStatus, Team
from merino.providers.suggest.sports_v2.backends.store import SportsStore
from merino.search.async_elastic import AsyncElasticSearchAdapter

INDEX = "sports-games-test"
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
ARSENAL = Team(
    id=90000509,
    key="ARS",
    name="Arsenal Football Club",
    colors=[],
    search_terms=["arsenal fc", "the gunners"],
)
CHELSEA = Team(id=90000510, key="CHE", name="Chelsea FC", colors=[], search_terms=["chelsea fc"])


def game(
    game_id: int, league: str = "ucl", expires_at: datetime = NOW + timedelta(days=7)
) -> Game:
    """Return a scheduled game between Arsenal and Chelsea."""
    return Game(
        id=game_id,
        league=league,
        kickoff=NOW + timedelta(days=1),
        status=GameStatus.Scheduled,
        home_team=ARSENAL,
        away_team=CHELSEA,
        home_score=None,
        away_score=None,
        updated_at=NOW,
        expires_at=expires_at,
    )


@pytest_asyncio.fixture
async def es(es_url: str) -> AsyncIterator[AsyncElasticSearchAdapter]:
    """Return an adapter for the container, deleting the test index afterwards."""
    adapter = AsyncElasticSearchAdapter(url=es_url, api_key="unused")
    yield adapter
    await adapter.delete_index(index=INDEX)
    await adapter.shutdown()


@pytest_asyncio.fixture
async def store(es: AsyncElasticSearchAdapter) -> SportsStore:
    """Return a store with its index created."""
    store = SportsStore(es, INDEX)
    await store.create_index()
    return store


async def stored_ids(es: AsyncElasticSearchAdapter) -> list[str]:
    """Return the IDs of the stored game documents."""
    response = await es.search(index=INDEX, query={"match_all": {}})
    return sorted(hit["_id"] for hit in response["hits"]["hits"])


@pytest.mark.asyncio
async def test_create_index_can_run_again(es: AsyncElasticSearchAdapter) -> None:
    """Test that creating the index when it already exists leaves it as it is."""
    store = SportsStore(es, INDEX)

    await store.create_index()
    await store.write_games([game(1)], refresh=True)
    await store.create_index()

    assert await stored_ids(es) == ["ucl:1"]


@pytest.mark.asyncio
async def test_write_games_replaces_a_stored_game(
    store: SportsStore, es: AsyncElasticSearchAdapter
) -> None:
    """Test that writing a stored game again updates it instead of adding another."""
    await store.write_games([game(1)], refresh=True)
    final = game(1).model_copy(update={"status": GameStatus.Final, "home_score": 2})
    await store.write_games([final], refresh=True)

    response = await es.search(index=INDEX, query={"match_all": {}})
    [hit] = response["hits"]["hits"]
    assert hit["_id"] == "ucl:1"
    assert Game.model_validate(hit["_source"]) == final


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ["query", "matches"],
    [
        ("Arsenal FC game", True),
        ("gunners", True),
        ("arsenal-gunners!", True),
        ("the fc club", False),
    ],
    ids=["team_name", "nickname", "punctuation", "filler_words_only"],
)
async def test_search_terms_analyzer(
    store: SportsStore, es: AsyncElasticSearchAdapter, query: str, matches: bool
) -> None:
    """Test that team names match, and that filler words alone don't."""
    await store.write_games([game(1)], refresh=True)

    response = await es.search(index=INDEX, query={"match": {"home_team.search_terms": query}})

    assert (response["hits"]["total"]["value"] == 1) is matches


@pytest.mark.asyncio
async def test_remove_expired_games(store: SportsStore, es: AsyncElasticSearchAdapter) -> None:
    """Test that only the league's expired games are removed."""
    expired = NOW - timedelta(hours=1)
    await store.write_games(
        [game(1), game(2, expires_at=expired), game(2, league="nba", expires_at=expired)],
        refresh=True,
    )

    removed = await store.remove_expired_games("ucl", now=NOW, refresh=True)

    assert removed == 1
    assert await stored_ids(es) == ["nba:2", "ucl:1"]
