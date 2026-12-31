"""Builds the search as you type index from the published suggest index"""

import logging
import time
from typing import Any

from merino.jobs.wikipedia_indexer.publish import (
    ACTIVE_ILM_POLICY,
    BACKUP_ILM_POLICY,
    apply_backup_lifecycle_policies,
    flip_alias,
)
from merino.jobs.wikipedia_indexer.settings.v1 import (
    get_search_as_you_type_mapping,
    get_search_as_you_type_settings,
)
from merino.search.elastic import ElasticSearchAdapter

logger = logging.getLogger(__name__)

INDEX_PREFIX = "sayt-"
INDEX_PATTERN = INDEX_PREFIX + "{language}wiki-*-{version}-*"
REINDEX_SCRIPT = "ctx._source.weight = ctx._source.suggest.weight; ctx._source.remove('suggest')"
FORCEMERGE_TIMEOUT_SEC = 7200
REPLICA_HEALTH_TIMEOUT_SEC = 1800


class SearchAsYouTypeIndexer:
    """Copy the published suggest index into an index with a `search_as_you_type` title.

    Cross-cluster replication doesn't follow the `sayt-` indices or their alias, so they
    exist only on the cluster that the job writes to.
    """

    def __init__(
        self,
        elasticsearch: ElasticSearchAdapter,
        language: str,
        index_version: str,
        reindex_timeout: float = 7200,
        reindex_poll_interval: float = 15,
    ) -> None:
        self.elasticsearch = elasticsearch
        self.language = language
        self.index_version = index_version
        self.reindex_timeout = reindex_timeout
        self.reindex_poll_interval = reindex_poll_interval
        self.reindex_running = False

    def index_from_alias(self, source_alias: str, alias: str) -> str:
        """Build an index from the one `source_alias` serves, then point `alias` at it.

        Returns the name of the new index. If the build fails, `alias` doesn't change.
        """
        source_alias = source_alias.format(version=self.index_version)
        alias = alias.format(version=self.index_version)
        source = self._get_source_index(source_alias)
        index = f"{INDEX_PREFIX}{source.rsplit('-', 1)[0]}-{int(time.time())}"

        try:
            self._create_index(index)
            self._reindex(source, index)
            self._optimize(index)
            self.elasticsearch.set_index_lifecycle_policy(
                index=index, policy=ACTIVE_ILM_POLICY.format(language=self.language)
            )
            flip_alias(self.elasticsearch, index=index, alias=alias)
        except Exception:
            self._discard_unless_in_use(index, alias)
            raise

        logger.info("Flipped alias to latest index", extra={"index": index, "alias": alias})
        apply_backup_lifecycle_policies(
            self.elasticsearch,
            alias=alias,
            pattern=INDEX_PATTERN.format(language=self.language, version=self.index_version),
            policy=BACKUP_ILM_POLICY.format(language=self.language),
        )
        return index

    def _get_source_index(self, source_alias: str) -> str:
        """Return the only index that `source_alias` serves."""
        indices = (
            self.elasticsearch.get_indices_for_alias(alias=source_alias)
            if self.elasticsearch.alias_exists(alias=source_alias)
            else []
        )
        if len(indices) != 1:
            raise RuntimeError(f"{source_alias} must serve one index, found {sorted(indices)}")
        return indices[0]

    def _create_index(self, index: str) -> None:
        """Create the empty index, without replicas."""
        created = self.elasticsearch.create_index(
            index=index,
            mappings=get_search_as_you_type_mapping(self.language),
            settings=get_search_as_you_type_settings(self.language),
        )
        if not created:
            raise RuntimeError(f"Could not create {index}")
        logger.info("Created index", extra={"index": index})

    def _reindex(self, source: str, index: str) -> None:
        """Copy every document of `source` into `index` and make them searchable."""
        self.reindex_running = True
        task_id = self.elasticsearch.start_reindex(
            source={"index": source, "_source": ["title", "suggest"]},
            dest=index,
            script=REINDEX_SCRIPT,
        )
        logger.info(
            "Started reindex", extra={"source": source, "index": index, "task_id": task_id}
        )
        task = self._wait_for_task(task_id)
        self.reindex_running = False

        if error := task.get("error"):
            raise RuntimeError(f"Reindex of {source} to {index} failed: {error}")
        if failures := task["response"]["failures"]:
            raise RuntimeError(
                f"Reindex of {source} to {index} had {len(failures)} failures. "
                f"First failure: {failures[0]}"
            )

        self.elasticsearch.refresh_index(index=index)
        expected = self.elasticsearch.count_documents(index=source)
        actual = self.elasticsearch.count_documents(index=index)
        if actual != expected:
            raise RuntimeError(f"{index} has {actual} documents, but {source} has {expected}")
        logger.info(
            "Completed reindex", extra={"source": source, "index": index, "documents": actual}
        )

    def _wait_for_task(self, task_id: str) -> dict[str, Any]:
        """Return the finished task, or raise TimeoutError after `reindex_timeout`."""
        deadline = time.monotonic() + self.reindex_timeout
        while not (task := self.elasticsearch.get_task(task_id=task_id))["completed"]:
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Reindex task {task_id} did not complete within {self.reindex_timeout}s"
                )
            status = task["task"].get("status", {})
            logger.info(
                "Waiting for reindex",
                extra={
                    "task_id": task_id,
                    "completed": status.get("created"),
                    "total": status.get("total"),
                },
            )
            time.sleep(self.reindex_poll_interval)
        return task

    def _optimize(self, index: str) -> None:
        """Merge to one segment, then copy the result to every node."""
        self.elasticsearch.forcemerge(
            index=index,
            max_num_segments=1,
            request_timeout=FORCEMERGE_TIMEOUT_SEC,
            wait_for_completion=True,
        )
        logger.info("Force merged index", extra={"index": index})
        self.elasticsearch.update_index_settings(
            index=index, settings={"index.auto_expand_replicas": "0-all"}
        )
        self.elasticsearch.wait_for_health(
            index=index, status="green", timeout=REPLICA_HEALTH_TIMEOUT_SEC
        )
        logger.info("Replicated index", extra={"index": index})

    def _discard_unless_in_use(self, index: str, alias: str) -> None:
        """Delete an index that a failed run built.

        The index is kept when the reindex can still write to it, because Elasticsearch
        would create it again without the mapping. The expiring policy deletes it later.
        It is also kept when `alias` serves it, because an alias update can succeed even
        if the request fails. Errors are logged, so the original failure still surfaces.
        """
        if self.reindex_running:
            logger.warning(
                "Reindex may still be running, leaving index to expire", extra={"index": index}
            )
            return
        try:
            if self.elasticsearch.alias_exists(
                alias=alias
            ) and index in self.elasticsearch.get_indices_for_alias(alias=alias):
                logger.warning(
                    "Alias points at the index despite the failure, keeping index",
                    extra={"index": index, "alias": alias},
                )
                return
            self.elasticsearch.delete_index(index=index, ignore_missing=True)
            logger.info("Discarded unpublished index", extra={"index": index})
        except Exception:
            logger.exception("Failed to discard unpublished index", extra={"index": index})
