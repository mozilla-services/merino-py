"""Elasticsearch storage for the sports provider's games."""

from datetime import datetime
from typing import Any

from elasticsearch import ApiError, TransportError

from merino.providers.suggest.sports_v2.backends.protocol import Game, SportsBackendError
from merino.search.async_elastic import AsyncElasticSearchAdapter

SETTINGS: dict[str, Any] = {
    "analysis": {
        "char_filter": {
            "word_break_helper": {
                "type": "mapping",
                "mappings": [
                    "_=>\\u0020",
                    "'=>\\u0020",
                    "\\u2019=>\\u0020",
                    "\\u02BC=>\\u0020",
                ],
            }
        },
        "filter": {
            "word_limit": {"type": "limit", "max_token_count": 20},
        },
        "analyzer": {
            "search_terms": {
                "type": "custom",
                "char_filter": ["word_break_helper"],
                "tokenizer": "standard",
                "filter": ["lowercase", "word_limit"],
            }
        },
    }
}

TEAM_MAPPING: dict[str, Any] = {
    "properties": {
        "id": {"type": "long"},
        "key": {"type": "keyword"},
        "name": {"type": "keyword", "index": False},
        "colors": {"type": "keyword", "index": False},
        "search_terms": {"type": "text", "analyzer": "search_terms"},
    }
}

MAPPINGS: dict[str, Any] = {
    "dynamic": "strict",
    "properties": {
        "id": {"type": "long"},
        "league": {"type": "keyword"},
        "kickoff": {"type": "date"},
        "status": {"type": "keyword"},
        "home_team": TEAM_MAPPING,
        "away_team": TEAM_MAPPING,
        "home_score": {"type": "integer"},
        "away_score": {"type": "integer"},
        "updated_at": {"type": "date"},
        "expires_at": {"type": "date"},
    },
}


class SportsStore:
    """Reads and writes sports games in Elasticsearch."""

    def __init__(self, es: AsyncElasticSearchAdapter, index: str) -> None:
        self.es = es
        self.index = index

    async def create_index(self) -> None:
        """Create the index if it doesn't exist."""
        try:
            if await self.es.index_exists(index=self.index):
                return
            created = await self.es.create_index(
                index=self.index, mappings=MAPPINGS, settings=SETTINGS
            )
        except (ApiError, TransportError) as ex:
            raise SportsBackendError(f"Failed to create sports index: {ex}") from ex
        if not created:
            raise SportsBackendError("Elasticsearch didn't acknowledge creating the sports index")

    async def write_games(self, games: list[Game], refresh: bool = False) -> None:
        """Save the games to the index or update if game alraedy exists."""
        if not games:
            return

        operations: list[dict[str, Any]] = []

        for game in games:
            document_id = f"{game.league}:{game.id}"
            operations.append({"index": {"_index": self.index, "_id": document_id}})
            operations.append(game.model_dump(mode="json"))

        try:
            response = await self.es.bulk(operations=operations, refresh=refresh)
        except (ApiError, TransportError) as ex:
            raise SportsBackendError(f"Failed to write sports games: {ex}") from ex

        if response.get("errors"):
            failed = sum(1 for item in response["items"] if item["index"].get("error"))
            raise SportsBackendError(f"Failed to write {failed} of {len(games)} sports games")

    async def remove_expired_games(self, league: str, now: datetime, refresh: bool = False) -> int:
        """Remove the league's games that have expired.

        Returns:
            The number of games removed.
        """
        query = {
            "bool": {
                "filter": [
                    {"term": {"league": league}},
                    {"range": {"expires_at": {"lt": now.isoformat()}}},
                ]
            }
        }
        try:
            response = await self.es.delete_by_query(
                index=self.index, query=query, refresh=refresh, conflicts="proceed"
            )
        except (ApiError, TransportError) as ex:
            raise SportsBackendError(f"Failed to remove expired sports games: {ex}") from ex
        removed: int = response.get("deleted", 0)
        return removed
