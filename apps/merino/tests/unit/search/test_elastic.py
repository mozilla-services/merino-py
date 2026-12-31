"""Unit tests for the elastic search adapter module"""

from typing import Any
from unittest.mock import MagicMock
import pytest
from merino.search.elastic import ElasticSearchAdapter

REQUEST_TIMEOUT = 60.0
CREATE_INDEX_TIMEOUT = 120.0


@pytest.fixture
def adapter() -> ElasticSearchAdapter:
    """Return an ElasticSearchAdapter configured with dummy connection settings."""
    return ElasticSearchAdapter(
        url="https://example:9200",
        api_key="abc123",
        request_timeout=REQUEST_TIMEOUT,
        create_index_timeout=CREATE_INDEX_TIMEOUT,
    )


def _mock_client() -> MagicMock:
    """Return a mocked Elasticsearch client"""
    client = MagicMock(name="ElasticsearchClient")
    client.indices = MagicMock(name="IndicesClient")
    client.options.return_value = client
    return client


def test_get_client_is_lazy_and_cached(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that get_client lazily creates the Elasticsearch client and
    returns the same cached instance on subsequent calls.
    """
    client = _mock_client()
    create_client = MagicMock(return_value=client)
    monkeypatch.setattr(adapter, "create_client", create_client)

    c1 = adapter.get_client()
    c2 = adapter.get_client()

    assert c1 is client
    assert c2 is client
    create_client.assert_called_once_with()


def test_index_exists_calls_indices_exists(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that index_exists calls indices.exists and returns its
    boolean result.
    """
    client = _mock_client()
    client.indices.exists.return_value = True
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    assert adapter.index_exists(index="my-index") is True
    client.indices.exists.assert_called_once_with(index="my-index")


def test_create_index_returns_acknowledged_true(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that create_index returns True when Elasticsearch acknowledges
    index creation.
    """
    client = _mock_client()
    client.indices.create.return_value = {"acknowledged": True}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    ok = adapter.create_index(
        index="my-index",
        mappings={"properties": {"title": {"type": "keyword"}}},
        settings={"number_of_shards": 1},
        aliases={"my-alias": {}},
        wait_for_active_shards="all",
    )

    assert ok is True
    client.indices.create.assert_called_once_with(
        index="my-index",
        mappings={"properties": {"title": {"type": "keyword"}}},
        settings={"number_of_shards": 1},
        aliases={"my-alias": {}},
        wait_for_active_shards="all",
    )


def test_create_index_applies_a_longer_timeout(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that create_index overrides the client's default request timeout."""
    client = _mock_client()
    client.indices.create.return_value = {"acknowledged": True}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.create_index(index="my-index")

    client.options.assert_called_once_with(request_timeout=CREATE_INDEX_TIMEOUT)


def test_create_index_accepts_a_custom_timeout(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that callers can override the index creation timeout."""
    client = _mock_client()
    client.indices.create.return_value = {"acknowledged": True}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.create_index(index="my-index", request_timeout=5)

    client.options.assert_called_once_with(request_timeout=5)


def test_create_client_sets_a_default_request_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the client is built with the configured request timeout."""
    elasticsearch = MagicMock(name="Elasticsearch")
    monkeypatch.setattr("merino.search.elastic.Elasticsearch", elasticsearch)

    ElasticSearchAdapter(
        url="http://es:9200", api_key="key", request_timeout=7, create_index_timeout=9
    ).create_client()

    assert elasticsearch.call_args.kwargs["request_timeout"] == 7


def test_create_index_returns_acknowledged_false_when_missing(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that create_index returns False when the Elasticsearch response
    does not include an acknowledgement.
    """
    client = _mock_client()
    client.indices.create.return_value = {"acknowledged": False}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    ok = adapter.create_index(index="my-index")
    assert ok is False

    client.indices.create.assert_called_once_with(
        index="my-index",
        mappings=None,
        settings=None,
        aliases=None,
        wait_for_active_shards="1",
    )


def test_delete_index_calls_indices_delete(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that delete_index deletes the named index."""
    client = _mock_client()
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.delete_index(index="my-index")

    client.options.assert_called_once_with(ignore_status=[])
    client.indices.delete.assert_called_once_with(index="my-index")


def test_delete_index_can_ignore_a_missing_index(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that ignore_missing tells Elasticsearch not to fail on a 404."""
    client = _mock_client()
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.delete_index(index="my-index", ignore_missing=True)

    client.options.assert_called_once_with(ignore_status=[404])


def test_refresh_index_calls_indices_refresh(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ensure that refresh_index calls indices.refresh with the
    provided index name.
    """
    client = _mock_client()
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.refresh_index(index="my-index")
    client.indices.refresh.assert_called_once_with(index="my-index")


def test_bulk_success_returns_response(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that bulk returns the raw Elasticsearch response when there are
    no per-item errors.
    """
    client = _mock_client()
    resp = {"errors": False, "items": [{"index": {"status": 201}}]}
    client.bulk.return_value = resp
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    ops: list[dict[str, Any]] = [{"index": {"_index": "my-index", "_id": "1"}}, {"title": "hello"}]
    res = adapter.bulk(operations=ops, raise_on_error=True)

    assert res is resp
    client.bulk.assert_called_once_with(operations=ops)


def test_bulk_errors_raises_with_first_error(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that bulk raises a RuntimeError when raise_on_error is True and
    the response contains per-item failures, including details of the
    first failing item.
    """
    client = _mock_client()
    client.bulk.return_value = {
        "errors": True,
        "items": [
            {"index": {"status": 201}},
            {
                "index": {
                    "status": 400,
                    "_index": "my-index",
                    "_id": "2",
                    "error": {"type": "mapper_parsing_exception", "reason": "bad"},
                }
            },
        ],
    }
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    with pytest.raises(RuntimeError) as exc:
        adapter.bulk(
            operations=[{"index": {"_index": "my-index", "_id": "2"}}, {"title": 123}],
            raise_on_error=True,
        )

    msg = str(exc.value)
    assert "Bulk failed. First error:" in msg
    assert "'action': 'index'" in msg
    assert "'status': 400" in msg
    assert "'index': 'my-index'" in msg
    assert "'id': '2'" in msg


def test_bulk_errors_does_not_raise_when_raise_on_error_false(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that bulk returns the raw response and does not raise when
    raise_on_error is False, even if per-item errors are present.
    """
    client = _mock_client()
    resp = {
        "errors": True,
        "items": [
            {
                "index": {
                    "status": 400,
                    "_index": "my-index",
                    "_id": "1",
                    "error": {"type": "x"},
                }
            }
        ],
    }
    client.bulk.return_value = resp
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    res = adapter.bulk(
        operations=[{"index": {"_index": "my-index", "_id": "1"}}, {"t": "x"}],
        raise_on_error=False,
    )

    assert res is resp


def test_alias_exists_calls_exists_alias(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that alias_exists calls indices.exists_alias and returns
    its boolean result.
    """
    client = _mock_client()
    client.indices.exists_alias.return_value = True
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    assert adapter.alias_exists(alias="my-alias") is True
    client.indices.exists_alias.assert_called_once_with(name="my-alias")


def test_get_indices_for_alias_returns_keys(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that get_indices_for_alias returns a list of index names associated
    with the given alias.
    """
    client = _mock_client()
    client.indices.get_alias.return_value = {
        "index-a": {"aliases": {"my-alias": {}}},
        "index-b": {"aliases": {"my-alias": {}}},
    }
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    indices = adapter.get_indices_for_alias(alias="my-alias")
    assert indices == ["index-a", "index-b"]
    client.indices.get_alias.assert_called_once_with(name="my-alias")


def test_get_index_lifecycle_policies_extracts_policy_names(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that get_index_lifecycle_policies maps each matching index to its
    attached ILM policy, using None for indices that have none.
    """
    client = _mock_client()
    client.indices.get_settings.return_value = {
        "index-a": {"settings": {"index": {"lifecycle": {"name": "enwiki_policy"}}}},
        "index-b": {"settings": {"index": {"number_of_shards": "1"}}},
        "index-c": {"settings": {}},
    }
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    policies = adapter.get_index_lifecycle_policies(index="enwiki-*-v1-*")

    assert policies == {"index-a": "enwiki_policy", "index-b": None, "index-c": None}
    client.indices.get_settings.assert_called_once_with(
        index="enwiki-*-v1-*", ignore_unavailable=True
    )


def test_set_index_lifecycle_policy_calls_put_settings(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that set_index_lifecycle_policy writes the lifecycle name setting."""
    client = _mock_client()
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.set_index_lifecycle_policy(index="my-index", policy="enwiki_backup_policy")

    client.indices.put_settings.assert_called_once_with(
        index="my-index", settings={"index.lifecycle.name": "enwiki_backup_policy"}
    )


def test_update_index_settings_calls_put_settings(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that update_index_settings passes the settings through."""
    client = _mock_client()
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.update_index_settings(
        index="my-index", settings={"index.auto_expand_replicas": "0-all"}
    )

    client.indices.put_settings.assert_called_once_with(
        index="my-index", settings={"index.auto_expand_replicas": "0-all"}
    )


def test_count_documents_returns_the_count(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that count_documents returns the count from the response."""
    client = _mock_client()
    client.count.return_value = {"count": 7}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    assert adapter.count_documents(index="my-index") == 7
    client.count.assert_called_once_with(index="my-index")


def test_start_reindex_runs_in_the_background(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that start_reindex returns the task ID without waiting for the copy."""
    client = _mock_client()
    client.reindex.return_value = {"task": "node:1"}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    task_id = adapter.start_reindex(source={"index": "src"}, dest="dst", script="ctx.op = 'noop'")

    assert task_id == "node:1"
    client.reindex.assert_called_once_with(
        source={"index": "src"},
        dest={"index": "dst"},
        script={"source": "ctx.op = 'noop'"},
        wait_for_completion=False,
    )


def test_get_task_returns_the_task_state(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that get_task returns the body of the response."""
    client = _mock_client()
    client.tasks.get.return_value.body = {"completed": True}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    assert adapter.get_task(task_id="node:1") == {"completed": True}
    client.tasks.get.assert_called_once_with(task_id="node:1")


def test_forcemerge_calls_indices_forcemerge(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that forcemerge calls indices.forcemerge with the provided index and segment count."""
    client = _mock_client()
    scoped_client = _mock_client()
    client.options.return_value = scoped_client
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.forcemerge(index="my-index", max_num_segments=1, wait_for_completion=True)
    client.options.assert_called_once_with(request_timeout=None)
    scoped_client.indices.forcemerge.assert_called_once_with(
        index="my-index", max_num_segments=1, wait_for_completion=True
    )


def test_update_aliases_calls_indices_update_aliases(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that update_aliases calls indices.update_aliases with
    the provided actions.
    """
    client = _mock_client()
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    actions: list[dict[str, Any]] = [
        {"add": {"index": "index-new", "alias": "my-alias"}},
        {"remove": {"index": "index-old", "alias": "my-alias"}},
    ]

    adapter.update_aliases(actions=actions)
    client.indices.update_aliases.assert_called_once_with(actions=actions)


def test_wait_for_health_waits_server_side(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the wait is delegated to cluster health, with a request timeout that
    outlasts it and a 408 timeout response accepted rather than raised.
    """
    client = _mock_client()
    scoped_client = _mock_client()
    client.options.return_value = scoped_client
    scoped_client.cluster.health.return_value = {"timed_out": False, "status": "green"}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.wait_for_health(index="my-index", status="green", timeout=1.5)

    client.options.assert_called_once_with(
        request_timeout=1.5 + REQUEST_TIMEOUT, ignore_status=408
    )
    scoped_client.cluster.health.assert_called_once_with(
        index="my-index", wait_for_status="green", timeout="1500ms"
    )


def test_wait_for_health_raises_when_timed_out(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a wait that times out raises TimeoutError with the current status."""
    client = _mock_client()
    client.cluster.health.return_value = {"timed_out": True, "status": "yellow"}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    with pytest.raises(TimeoutError, match="my-index did not reach green .*yellow"):
        adapter.wait_for_health(index="my-index", status="green", timeout=1)


def test_clone_index_calls_indices_clone(
    adapter: ElasticSearchAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a fully acknowledged clone passes its arguments through and returns."""
    client = _mock_client()
    client.indices.clone.return_value = {"acknowledged": True, "shards_acknowledged": True}
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    adapter.clone_index(source="src", target="dst", settings={"index.blocks.write": None})

    client.options.assert_called_once_with(request_timeout=CREATE_INDEX_TIMEOUT)
    client.indices.clone.assert_called_once_with(
        index="src",
        target="dst",
        settings={"index.blocks.write": None},
        wait_for_active_shards="1",
        timeout=None,
    )


@pytest.mark.parametrize(
    ("response", "match"),
    [
        ({"acknowledged": False, "shards_acknowledged": False}, "was not acknowledged"),
        ({"acknowledged": True, "shards_acknowledged": False}, "did not start 1 active"),
        ({}, "was not acknowledged"),
    ],
    ids=["not-acknowledged", "shards-not-acknowledged", "empty-response"],
)
def test_clone_index_raises_unless_fully_acknowledged(
    adapter: ElasticSearchAdapter,
    monkeypatch: pytest.MonkeyPatch,
    response: dict,
    match: str,
) -> None:
    """Verify a clone that the master or the target's shards did not acknowledge in time
    raises rather than returning as if the clone were ready.
    """
    client = _mock_client()
    client.indices.clone.return_value = response
    monkeypatch.setattr(adapter, "get_client", MagicMock(return_value=client))

    with pytest.raises(RuntimeError, match=match):
        adapter.clone_index(source="src", target="dst")
