"""Tests for the search as you type indexer against a real Elasticsearch container."""

import time
from collections.abc import Iterator
from itertools import count

import pytest
from elasticsearch import Elasticsearch
from pytest_mock import MockerFixture

from merino.jobs.wikipedia_indexer.search_as_you_type import SearchAsYouTypeIndexer
from merino.jobs.wikipedia_indexer.settings.v1 import get_suggest_mapping, get_suggest_settings
from merino.search.elastic import ElasticSearchAdapter

SOURCE = "enwiki-20260101-v1-100"
SOURCE_ALIAS = "enwiki-sayt-test-{version}"
ALIAS = "sayt-enwiki-{version}"
WEIGHTS = {"York": 10, "New York City": 30, "New York University": 20, "Paris": 5}

pytestmark = pytest.mark.filterwarnings(
    "ignore::elasticsearch.exceptions.GeneralAvailabilityWarning"
)


@pytest.fixture(name="client")
def fixture_client(es_url: str) -> Iterator[Elasticsearch]:
    """Return a client for a cluster with a published suggest index."""
    client = Elasticsearch(es_url)
    client.indices.create(
        index=SOURCE,
        mappings=get_suggest_mapping("en"),
        settings=get_suggest_settings("en"),
        aliases={SOURCE_ALIAS.format(version="v1"): {}},
    )
    client.bulk(
        operations=[
            line
            for title, weight in WEIGHTS.items()
            for line in (
                {"index": {"_index": SOURCE, "_id": title}},
                {"title": title, "suggest": {"input": [title], "weight": weight}},
            )
        ],
        refresh=True,
    )
    yield client
    for index in client.indices.get(index=f"{SOURCE},sayt-*"):
        client.indices.delete(index=index)
    client.close()


@pytest.fixture(name="indexer")
def fixture_indexer(es_url: str) -> SearchAsYouTypeIndexer:
    """Return an indexer for the container."""
    adapter = ElasticSearchAdapter(
        url=es_url, api_key="unused", request_timeout=30, create_index_timeout=60
    )
    return SearchAsYouTypeIndexer(
        adapter, "en", "v1", reindex_timeout=60, reindex_poll_interval=0.1
    )


@pytest.fixture(autouse=True)
def fixture_clock(mocker: MockerFixture) -> None:
    """Give each build a different timestamp, so that index names are unique."""
    clock = mocker.patch("merino.jobs.wikipedia_indexer.search_as_you_type.time", wraps=time)
    clock.time.side_effect = count(200)


def _search(client: Elasticsearch, query: str) -> list[str]:
    """Return the titles that match the query prefix, heaviest first."""
    result = client.search(
        index=ALIAS.format(version="v1"),
        query={"match_phrase_prefix": {"title": query}},
        sort=[{"weight": "desc"}],
        track_total_hits=False,
    )
    return [hit["_source"]["title"] for hit in result["hits"]["hits"]]


def test_published_index_matches_prefixes_by_weight(
    client: Elasticsearch, indexer: SearchAsYouTypeIndexer
) -> None:
    """Verify the alias serves a complete, merged index that finds words in a title."""
    index = indexer.index_from_alias(SOURCE_ALIAS, ALIAS)

    assert _search(client, "yor") == ["New York City", "New York University", "York"]
    assert _search(client, "new york u") == ["New York University"]
    assert client.count(index=index)["count"] == len(WEIGHTS)
    segments = client.indices.stats(index=index)["_all"]["primaries"]["segments"]["count"]
    assert segments == 1
    index_settings = client.indices.get_settings(index=index)[index]["settings"]["index"]
    assert index_settings["auto_expand_replicas"] == "0-all"
    assert index_settings["lifecycle"]["name"] == "enwiki_policy"


def test_second_run_moves_the_alias_and_expires_the_first_index(
    client: Elasticsearch, indexer: SearchAsYouTypeIndexer
) -> None:
    """Verify a new run replaces the live index and leaves the old one to expire."""
    first = indexer.index_from_alias(SOURCE_ALIAS, ALIAS)
    second = indexer.index_from_alias(SOURCE_ALIAS, ALIAS)

    assert list(client.indices.get_alias(name="sayt-enwiki-v1")) == [second]
    settings = client.indices.get_settings(index="sayt-*")
    assert settings[first]["settings"]["index"]["lifecycle"]["name"] == "enwiki_backup_policy"
    assert settings[second]["settings"]["index"]["lifecycle"]["name"] == "enwiki_policy"


def test_failed_document_keeps_the_live_index(
    client: Elasticsearch, indexer: SearchAsYouTypeIndexer
) -> None:
    """Verify a document that can't be copied fails the run without changing the alias."""
    live = indexer.index_from_alias(SOURCE_ALIAS, ALIAS)
    client.index(index=SOURCE, id="broken", document={"title": "No weight"}, refresh=True)

    with pytest.raises(RuntimeError, match="failed"):
        indexer.index_from_alias(SOURCE_ALIAS, ALIAS)

    assert list(client.indices.get(index="sayt-*")) == [live]
    assert list(client.indices.get_alias(name="sayt-enwiki-v1")) == [live]
