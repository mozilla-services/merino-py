# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the search as you type indexer."""

import logging
from collections.abc import Iterator
from fnmatch import fnmatch
from typing import Any
from unittest.mock import MagicMock

import freezegun
import pytest
from pytest_mock import MockerFixture

from merino.configs import settings
from merino.jobs.wikipedia_indexer.search_as_you_type import (
    REINDEX_SCRIPT,
    SearchAsYouTypeIndexer,
)
from merino.search.elastic import ElasticSearchAdapter

SOURCE = "enwiki-20261227-v1-1798533920"
ALIAS = "sayt-enwiki-v1"
OLD_INDEX = "sayt-enwiki-20261220-v1-1797900000"
NEW_INDEX = "sayt-enwiki-20261227-v1-1798761600"
NOW = "2027-01-01"
FOLLOWED_PATTERNS = ["enwiki-*", "frwiki-*", "dewiki-*", "itwiki-*", "plwiki-*", "sports-*"]


def _task(completed: bool = True, **fields: Any) -> dict[str, Any]:
    """Return the state of a reindex task."""
    return {
        "completed": completed,
        "task": {"status": {"created": 1, "total": 2}},
        "response": {"failures": []},
        **fields,
    }


@pytest.fixture(name="aliases")
def fixture_aliases() -> dict[str, list[str]]:
    """Return the indices that each alias serves."""
    return {"enwiki-v1": [SOURCE], ALIAS: [OLD_INDEX]}


@pytest.fixture(name="adapter")
def fixture_adapter(mocker: MockerFixture, aliases: dict[str, list[str]]) -> MagicMock:
    """Return an adapter for a cluster where every step succeeds."""
    adapter: MagicMock = mocker.create_autospec(ElasticSearchAdapter, instance=True)
    adapter.alias_exists.side_effect = lambda alias: alias in aliases
    adapter.get_indices_for_alias.side_effect = lambda alias: aliases[alias]
    adapter.create_index.return_value = True
    adapter.start_reindex.return_value = "node:1"
    adapter.get_task.return_value = _task()
    adapter.count_documents.return_value = 2
    adapter.get_index_lifecycle_policies.return_value = {}

    def update_aliases(actions: list[dict[str, Any]]) -> None:
        aliases[ALIAS] = [action["add"]["index"] for action in actions if "add" in action]

    adapter.update_aliases.side_effect = update_aliases
    return adapter


@pytest.fixture(name="indexer")
def fixture_indexer(adapter: MagicMock) -> SearchAsYouTypeIndexer:
    """Return an indexer that doesn't wait between checks."""
    return SearchAsYouTypeIndexer(adapter, "en", "v1", reindex_timeout=60, reindex_poll_interval=0)


@pytest.fixture(autouse=True)
def fixture_frozen_time() -> Iterator[None]:
    """Fix the timestamp in the index name."""
    with freezegun.freeze_time(NOW):
        yield


def _build(indexer: SearchAsYouTypeIndexer) -> str:
    """Build the index with the configured aliases."""
    return indexer.index_from_alias("enwiki-{version}", "sayt-enwiki-{version}")


def test_index_from_alias_publishes_a_copy_of_the_source(
    indexer: SearchAsYouTypeIndexer, adapter: MagicMock
) -> None:
    """Verify the source is copied into a new index that replaces the previous one."""
    assert _build(indexer) == NEW_INDEX

    adapter.start_reindex.assert_called_once_with(
        source={"index": SOURCE, "_source": ["title", "suggest"]},
        dest=NEW_INDEX,
        script=REINDEX_SCRIPT,
    )
    adapter.update_aliases.assert_called_once_with(
        actions=[
            {"add": {"index": NEW_INDEX, "alias": ALIAS}},
            {"remove": {"index": OLD_INDEX, "alias": ALIAS}},
        ]
    )
    adapter.delete_index.assert_not_called()


def test_index_from_alias_finishes_the_index_before_the_alias_moves(
    indexer: SearchAsYouTypeIndexer, adapter: MagicMock
) -> None:
    """Verify the alias moves only when the index is merged, replicated and kept."""
    _build(indexer)

    steps = [name for name, _, _ in adapter.method_calls]
    order = [
        "create_index",
        "start_reindex",
        "refresh_index",
        "forcemerge",
        "update_index_settings",
        "wait_for_health",
        "set_index_lifecycle_policy",
        "update_aliases",
    ]
    assert [step for step in steps if step in order] == order
    adapter.set_index_lifecycle_policy.assert_called_once_with(
        index=NEW_INDEX, policy="enwiki_policy"
    )


def test_index_from_alias_creates_an_expiring_index_without_replicas(
    indexer: SearchAsYouTypeIndexer, adapter: MagicMock
) -> None:
    """Verify an interrupted build expires, and that the build uses one copy."""
    _build(indexer)

    created = adapter.create_index.call_args.kwargs
    assert created["settings"]["index.lifecycle.name"] == "enwiki_backup_policy"
    assert created["settings"]["index.auto_expand_replicas"] == "false"
    assert created["settings"]["index.sort.field"] == "weight"
    assert created["mappings"]["properties"]["title"]["type"] == "search_as_you_type"
    adapter.update_index_settings.assert_called_once_with(
        index=NEW_INDEX, settings={"index.auto_expand_replicas": "0-all"}
    )


def test_index_from_alias_expires_replaced_indices(
    indexer: SearchAsYouTypeIndexer, adapter: MagicMock
) -> None:
    """Verify the replaced index gets the expiring policy."""
    adapter.get_index_lifecycle_policies.return_value = {
        NEW_INDEX: "enwiki_policy",
        OLD_INDEX: "enwiki_policy",
    }

    _build(indexer)

    adapter.get_index_lifecycle_policies.assert_called_once_with(index="sayt-enwiki-*-v1-*")
    adapter.set_index_lifecycle_policy.assert_called_with(
        index=OLD_INDEX, policy="enwiki_backup_policy"
    )


def test_names_are_not_replicated(indexer: SearchAsYouTypeIndexer) -> None:
    """Verify auto-follow ignores the index and the configured alias."""
    alias = settings.jobs.wikipedia_indexer.en_search_as_you_type_es_alias
    names = [_build(indexer), alias.format(version="v1")]

    assert not [name for name in names for p in FOLLOWED_PATTERNS if fnmatch(name, p)]


@pytest.mark.parametrize("served", [None, [], [SOURCE, "enwiki-20261220-v1-1"]])
def test_index_from_alias_needs_one_source_index(
    indexer: SearchAsYouTypeIndexer,
    adapter: MagicMock,
    aliases: dict[str, list[str]],
    served: list[str] | None,
) -> None:
    """Verify nothing is created unless the source alias serves exactly one index."""
    del aliases["enwiki-v1"]
    if served is not None:
        aliases["enwiki-v1"] = served

    with pytest.raises(RuntimeError, match="enwiki-v1 must serve one index"):
        _build(indexer)

    adapter.create_index.assert_not_called()


def test_reindex_waits_until_the_task_completes(
    indexer: SearchAsYouTypeIndexer, adapter: MagicMock
) -> None:
    """Verify the task is checked again while it runs."""
    adapter.get_task.side_effect = [_task(completed=False), _task(completed=False), _task()]

    _build(indexer)

    assert adapter.get_task.call_count == 3


@pytest.mark.parametrize(
    ["task", "documents", "message"],
    [
        (_task(error={"type": "script_exception"}), [2, 2], "script_exception"),
        (_task(response={"failures": [{"id": "7"}]}), [2, 2], "had 1 failures.*'id': '7'"),
        (_task(), [2, 1], "has 1 documents, but .* has 2"),
    ],
    ids=["task_error", "document_failure", "missing_documents"],
)
def test_incomplete_reindex_discards_the_index(
    indexer: SearchAsYouTypeIndexer,
    adapter: MagicMock,
    task: dict[str, Any],
    documents: list[int],
    message: str,
) -> None:
    """Verify an incomplete copy is deleted and never published."""
    adapter.get_task.return_value = task
    adapter.count_documents.side_effect = documents

    with pytest.raises(RuntimeError, match=message):
        _build(indexer)

    adapter.update_aliases.assert_not_called()
    adapter.delete_index.assert_called_once_with(index=NEW_INDEX, ignore_missing=True)


@pytest.mark.parametrize(
    "step",
    ["refresh_index", "forcemerge", "wait_for_health", "set_index_lifecycle_policy"],
)
def test_failed_step_discards_the_index(
    indexer: SearchAsYouTypeIndexer, adapter: MagicMock, step: str
) -> None:
    """Verify a failure after the copy deletes the index and keeps the previous one live."""
    getattr(adapter, step).side_effect = TimeoutError(step)

    with pytest.raises(TimeoutError, match=step):
        _build(indexer)

    adapter.update_aliases.assert_not_called()
    adapter.delete_index.assert_called_once_with(index=NEW_INDEX, ignore_missing=True)


def test_rejected_index_creation_fails(
    indexer: SearchAsYouTypeIndexer, adapter: MagicMock
) -> None:
    """Verify the copy doesn't start when Elasticsearch doesn't confirm the new index."""
    adapter.create_index.return_value = False

    with pytest.raises(RuntimeError, match=f"Could not create {NEW_INDEX}"):
        _build(indexer)

    adapter.start_reindex.assert_not_called()


def test_reindex_that_may_still_run_keeps_the_index(
    adapter: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Verify the index is left to expire when the time limit ends before the copy."""
    adapter.get_task.return_value = _task(completed=False)
    indexer = SearchAsYouTypeIndexer(
        adapter, "en", "v1", reindex_timeout=0, reindex_poll_interval=0
    )

    with pytest.raises(TimeoutError, match="did not complete within 0s"):
        _build(indexer)

    adapter.delete_index.assert_not_called()
    adapter.update_aliases.assert_not_called()
    assert "Reindex may still be running" in caplog.text


def test_alias_update_that_succeeds_despite_an_error_keeps_the_index(
    indexer: SearchAsYouTypeIndexer,
    adapter: MagicMock,
    aliases: dict[str, list[str]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify an index that the alias serves is never deleted."""

    def update_then_fail(actions: list[dict[str, Any]]) -> None:
        aliases[ALIAS] = [NEW_INDEX]
        raise TimeoutError("read timeout")

    adapter.update_aliases.side_effect = update_then_fail

    with pytest.raises(TimeoutError, match="read timeout"):
        _build(indexer)

    adapter.delete_index.assert_not_called()
    assert "keeping index" in caplog.text


def test_failed_cleanup_keeps_the_original_error(
    indexer: SearchAsYouTypeIndexer, adapter: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Verify a cleanup failure is logged and doesn't hide the build failure."""
    adapter.forcemerge.side_effect = TimeoutError("merge")
    adapter.delete_index.side_effect = RuntimeError("delete")

    with caplog.at_level(logging.ERROR), pytest.raises(TimeoutError, match="merge"):
        _build(indexer)

    assert "Failed to discard unpublished index" in caplog.text
