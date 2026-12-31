"""Publish a finished index under an alias and expire the indices it replaces"""

import logging
from typing import Any

from merino.search.elastic import ElasticSearchAdapter

logger = logging.getLogger(__name__)

# ILM policies are provisioned per language by terraform in webservices-infra
# (merino/tf/modules/elasticsearch). The active policy never deletes, so the index
# serving the alias survives however long it takes to build a replacement; the
# backup policy expires superseded indices after 7 days.
ACTIVE_ILM_POLICY = "{language}wiki_policy"
BACKUP_ILM_POLICY = "{language}wiki_backup_policy"


def flip_alias(elasticsearch: ElasticSearchAdapter, *, index: str, alias: str) -> None:
    """Point `alias` at `index` only."""
    # fetch previous index using alias so we know what to delete
    actions: list[dict[str, Any]] = [{"add": {"index": index, "alias": alias}}]

    if elasticsearch.alias_exists(alias=alias):
        indices = elasticsearch.get_indices_for_alias(alias=alias)
        for idx in indices:
            logger.info(
                "adding index to be removed from alias",
                extra={"index": idx, "alias": alias},
            )
            actions.append({"remove": {"index": idx, "alias": alias}})

    elasticsearch.update_aliases(actions=actions)


def apply_backup_lifecycle_policies(
    elasticsearch: ElasticSearchAdapter, *, alias: str, pattern: str, policy: str
) -> None:
    """Attach the expiring ILM `policy` to each index in `pattern` that `alias` doesn't serve.

    Indices that already carry the policy are skipped, so a rerun is a no-op for them.
    """
    active = set(elasticsearch.get_indices_for_alias(alias=alias))
    current = elasticsearch.get_index_lifecycle_policies(index=pattern)

    for index, current_policy in current.items():
        if index in active or current_policy == policy:
            continue
        elasticsearch.set_index_lifecycle_policy(index=index, policy=policy)
        logger.info(
            "Applied backup lifecycle policy",
            extra={
                "index": index,
                "policy": policy,
                "previous_policy": current_policy,
            },
        )
