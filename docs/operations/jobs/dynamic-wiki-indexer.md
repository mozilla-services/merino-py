# Merino Jobs Operations

## Dynamic Wikipedia Indexer Job

Merino currently builds the Elasticsearch indexing job that runs in Airflow.
Airflow takes the `latest` image built as the base image.
The reasons to keep the job code close to the application code are:

1. Data models can be shared between the indexing job and application more easily.
   This means that data migrations will be simpler.
2. All the logic regarding Merino functionality can be found in one place.
3. Eliminates unintended differences in functionality due to dependency mismatch.

If your reason for re-running the job is needing to update the blocklist to avoid certain suggestions from being displayed,
please see the [wikipedia blocklist runbook][wiki_blocklist_runbook].

## Commands

The job is made of four `merino-jobs` commands. Each one depends what the previous one produces, so they must run in order:

| Command                                                                  | What it does                                                                                                                                                                                                                     |
| ------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `wikipedia-indexer copy-export --language <lang>`                        | Copies the newest complete CirrusSearch export for `<lang>` from Wikimedia to GCS. See [Where the exports come from](#where-the-exports-come-from).                                                                              |
| `wikipedia-article-blocklist generate`                                   | Reads the English export from GCS and writes the title and Wikidata QID of every article in a blocked category to `{gcs_storage_bucket}/{destination_prefix}/latest.csv`. It needs the English export from step 1.              |
| `wikipedia-indexer index --language <lang> --mode <mode>`                | Reads the export and the article blocklist from GCS (english export needed), then builds and publishes the index, uploads the titles it blocked, or both. See [Run modes](#run-modes).                                                                   |
| `wikipedia-indexer index-search-as-you-type --language <lang>`           | Copies the index that `index` published into an index for prefix searches. See [Search as you type index](#search-as-you-type-index).                                                                                          |

The article blocklist is only built from the English export. Articles are matched by QID rather than title, so the same blocklist applies to every language.


### Languages and modes

- `copy-export`, and `index --mode blocklist-only` jobs, accept any language in `jobs.wikipedia_indexer.supported_languages`. That's currently 21 languages, the same set the [offline uploader](./wikipedia-offline-uploader.md) uploads.
- `index` in the `index-only` and `both` modes only accepts the languages in `suggest_supported_languages`, which are the languages Online Wiki suggest supports. Only these have an Elasticsearch alias setting (`<lang>_es_alias`).

### Run modes

| Mode              | Builds and publishes the index | Uploads blocked titles | Use it for                                                                                  |
| ----------------- | ------------------------------ | ---------------------- | ------------------------------------------------------------------------------------------- |
| `both` (default)  | Yes                            | Yes                    | Languages  online wiki  supports                                                      |
| `index-only`      | Yes                            | No                     | Rebuilding an index without touching the blocked titles.                                    |
| `blocklist-only`  | No                             | Yes                    | Languages that are only served offline, which need blocked titles for the offline uploader. |

Note: In `both` mode, a failed blocked titles upload is logged as `Failed to upload blocked titles` and the run still succeeds, as the index is already published. 


### Blocked titles

Each `both` or `blocklist-only` run uploads the titles of the articles it matched in the article blocklist, so the [offline uploader](./wikipedia-offline-uploader.md) can exclude the same articles. It writes two objects to the article blocklist bucket:

```
<destination>/<lang>-<YYYYMMDDHHMMSS>.csv
<destination>/<lang>-latest.csv
```

`<destination>` is `blocked_titles_destination` when set, and otherwise `<article blocklist prefix>/blocked_titles`. The `-latest.csv` object is a copy of the newest timestamped one, so each language has its own latest copy.

The file uses the same format as the shared `dynamic_wikipedia_blocklist.csv`: a `title` header, then one title per row. Each title has its spaces replaced with underscores, is casefolded, and is base64 encoded.

Only articles matched by the article blocklist are listed. Titles excluded by the [title blocklist](#title-blocklist) are not, since the offline uploader already reads the same files.

### Title blocklist

When building an index, the job also skips articles whose title is in:

- `page_ignore.csv` and `dynamic_wikipedia_blocklist.csv` in `apps/merino/merino/data/wikipedia/`, which are shared with the [offline uploader](./wikipedia-offline-uploader.md#what-gets-filtered-out).
- `WIKIPEDIA_TITLE_BLOCKLIST` in `apps/merino/merino/utils/blocklists.py`, which the Wikipedia provider also checks at query time. See the [Wikipedia blocklist runbook](../blocklist-wikipedia.md).

Titles are compared after replacing spaces with underscores and casefolding, so `Hercule Poirot` in an export matches a `hercule_poirot` entry. The shared files only affect indexing, not the provider's query-time filtering.

## Where the exports come from

The `copy-export` step reads Wikimedia's CirrusSearch index dumps from
<https://dumps.wikimedia.org/other/cirrus_search_index/>. That listing holds one directory per
weekly snapshot (`20260816/`), and within each snapshot one directory per index
(`index_name=enwiki_content/`). Upstream shards each index into many bzip2 files to parallelize
dump generation — English is currently around 66 shards of roughly 630 MB each.

The job traverses snapshots newest-first and copies the shards of the first complete one to GCS,
**one object per shard**, under a prefix named for the snapshot:

```
<gcs_path>/<lang>wiki-<date>-cirrussearch-content/
    <lang>wiki_content-<date>-00000.json.bz2
    ...
    _SUCCESS
```

Shards are copied three at a time. dumps.wikimedia.org states that _"Downloads are also rate limited and capped at 3 connections per-IP"_ and blocks clients that work around it. `DOWNLOAD_CONCURRENCY` in `filemanager.py` must not be raised.

### Success markers

A snapshot only counts as complete once Wikimedia writes a `_SUCCESS` marker beside its shards, which happens roughly 12 hours after the directory first appears. A snapshot without the marker is skipped in favour of the previous one, so a run logging `Currently up to date` shortly after a new snapshot appears is expected rather than a failure.

### Resuming a failed copy

A failed `copy-export` leaves whatever shards it managed to copy in place and does not write the marker. Re-running it skips shards already on GCS at their upstream size and re-fetches the rest, so a retry resumes rather than re-transferring all shards. A shard that was truncated by a failed write
has the wrong size and is re-copied.

Note that objects from the previous single-file layout
(`<lang>wiki-<date>-cirrussearch-content.json.bz2`) are ignored, not deleted. They can be removed manually once a run under the new layout has succeeded.

## Cross-cluster replication

### Prerequisites

Auto-follow patterns must be configured for wikipedia indices on follower clusters. Auto-follow should _ignore_ any indices with the "temp-" prefix, as temporary indices are used to perform operations on leader indices which don't replicate to followers (e.g. refresh, force-merge segments). Index lifecycle management rules are not cloned, so all follower clusters must be set up with appropriate ILM rules.

Every production cluster, leader and followers alike, must run at least 2 nodes. Wikipedia indices use `index.auto_expand_replicas: 0-all`, which keeps one copy of the index on every node. On a single-node cluster that means no replicas at all, so there is no redundancy. This is acceptable for local development and CI, where it also lets indices reach green health, but not in production. With 2 or more nodes, `0-all` behaves the same as `1-all`. The difference is that a cluster that temporarily drops to a single node reports green rather than yellow, so monitor node count directly rather than relying on index health to flag a lost node.

### Indexing Wikipedia

Creating indices with new data dumps proceeds as follows:

1. **Build under a temporary name.** Documents are indexed into `temp-<index>`, which is
   then refreshed and force merged to a single segment. Followers must be configured to ignore this index. Refreshes and force merges on the leader don't replicate to followers, so perform these operations on the temporary index before cloning
   to an index that _is_ replicated.
2. **Clone to the real name.** The build index is write-blocked, and once it reaches green
   health (which cloning requires; the job waits up to 10 minutes) it is cloned to
   `<index>`, and the write block is lifted on the clone. Auto-follow picks up the clone, and
   each follower bootstraps by copying its finished, searchable segments.
3. **Wait for followers.** Before the alias is flipped, the job polls the leader for
   the CCR retention leases on `<index>`. Each follower holds one lease per primary
   shard, and the follower has caught up once its leases retain nothing at or below
   the leader's global checkpoint. The job waits at least `follower_discovery_period`
   so that auto-follow has time to find the index, then waits until every follower it
   found has caught up. It logs `Discovered follower` with `seconds_since_clone` for each
   follower, which helps when tuning the discovery period. If the leader has no
   followers, the job logs `Index has no followers` and continues.

   The leader only learns about a follower once it holds a lease, so the discovery
   period is a heuristic. A follower whose auto-follow picks up the index after the
   period ends isn't waited on. It bootstraps with the alias already flipped, so on that
   cluster the alias points at an index that is still recovering. Keep the period
   comfortably above the `seconds_since_clone` values you see in production.
4. **Flip the alias.** Alias changes replicate separately from the data, so the alias
   only moves once the followers hold the full index. The job also waits (up to 10
   minutes) for the clone to reach green on the leader, so it never starts serving
   with unallocated replicas. Replicas recover while followers catch up, so this
   rarely adds time.

If followers haven't caught up within `follower_sync_timeout`, the job fails and the alias
keeps pointing at the previous index. The `temp-` build index is always deleted, whether
the run succeeds or fails. It is also created with the backup policy, so if the job is
killed before it can clean up, ILM expires the build index too.

The new index is not deleted when a run fails. Deleting it on the leader wouldn't delete
the followers' copies, and the job has no access to followers to clean them up. Instead,
the clone is created with the expiring `<language>wiki_backup_policy`, which replicates to
followers, so ILM on the leader and on each follower expires an index that was never
published, the same way it expires superseded ones. The never-delete
`<language>wiki_policy` is only attached once followers have caught up, just before the
alias flip. If the run fails between those two steps, the job switches the index back to
the backup policy, and because the index is still followed, that change reaches the
followers too.

If running on a cluster that has no followers, the job will wait out the full `follower_discovery_period` (see [configuration](#configuration) below) but
otherwise should proceed successfully.

### Follower sync settings

These settings control how long the job waits for followers before it flips the alias. They're part of the job's [configuration](#configuration), and you can also set them with the matching `merino-jobs wikipedia-indexer index` CLI options:

| Setting                       | Default | Description                                                                                                     |
| ----------------------------- | ------- | --------------------------------------------------------------------------------------------------------------- |
| `follower_sync_timeout`       | `3600`  | Seconds to wait for followers to replicate the new index before failing the run.                                |
| `follower_sync_poll_interval` | `15`    | Seconds between checks on follower progress.                                                                    |
| `follower_discovery_period`   | `120`   | Minimum seconds to wait for auto-follow to pick up the new index. Followers that appear later aren't waited on. |

Environment variables follow the pattern
`MERINO_JOBS__WIKIPEDIA_INDEXER__FOLLOWER_SYNC_TIMEOUT`, and the CLI options follow the
pattern `--follower-sync-timeout`.

### Testing locally

`moon run workspace:services-up-ccr` starts a local leader (`es01`, port 9200) and follower
(`es02`, port 9201) with a matching auto-follow pattern. See
[Elasticsearch in Dependencies](../../dev/dependencies.md#elasticsearch), which also
covers the 30-day trial license that CCR requires locally.

## Search as you type index

`index-search-as-you-type` builds a second index, in which `title` is a `search_as_you_type` field. It is a test of a replacement for the completion suggester, which keeps its data in JVM heap. No provider queries this index yet.

The command runs in its own Airflow task after `index`, so a failure doesn't affect the suggest index, and a retry doesn't build the suggest index again. It does these steps:

1. Find the index that the suggest alias (`enwiki-v1`) serves.
2. Create `sayt-enwiki-<date>-v1-<timestamp>`, sorted by weight, without replicas and with the expiring `enwiki_backup_policy`.
3. Reindex the titles and weights in a background task, and check that no document failed and that both indices have the same number of documents.
4. Force merge the index to one segment, add a replica on every node, and wait for green health.
5. Attach the never-delete `enwiki_policy`, move the `sayt-enwiki-v1` alias to the new index, and attach the backup policy to the older `sayt-` indices.

If a step fails before the alias moves, the alias keeps pointing at the previous index and the command deletes the new one. If the reindex didn't finish within `reindex_timeout`, the new index is left for ILM to expire, because the reindex can still be writing to it.

The `sayt-` names don't match the auto-follow patterns, so the index and its alias exist only on the leader cluster (us-west1). The API keys for the job and for Merino need access to `sayt-enwiki-*`, which is set in `webservices-infra`.

## Configuration

The indexer's settings live under `[default.jobs.wikipedia_indexer]` in
`apps/merino/merino/configs/default.toml`. The location of the article blocklist lives under
`[default.jobs.wikipedia_article_blocklist]`, because the article blocklist job writes it and
the indexer reads it. You can override any setting with an environment variable, and most also have a matching CLI option.

| Setting                                           | Description                                                                                                     |
| ------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| `es_url`, `es_api_key`                            | The Elasticsearch cluster to index into.                                                                        |
| `gcs_path`, `gcp_project`                         | Where `copy-export` writes the exports and where the other commands read them from.                             |
| `export_base_url`                                 | Where `copy-export` reads the exports from.                                                                     |
| `supported_languages`                             | Languages `copy-export` and `blocklist-only` runs accept. See [Languages and modes](#languages-and-modes).                          |
| `<lang>_es_alias`                                 | The alias the index for `<lang>` is published under.                                                            |
| `search_as_you_type_languages`                    | Languages `index-search-as-you-type` accepts.                                                                   |
| `<lang>_search_as_you_type_es_alias`              | The alias the [search as you type index](#search-as-you-type-index) for `<lang>` is published under.            |
| `reindex_timeout`                                 | Seconds to wait for the search as you type reindex before failing the run. Defaults to `7200`.                  |
| `reindex_poll_interval`                           | Seconds between checks on the reindex. Defaults to `15`.                                                        |
| `index_version`                                   | The index version, filled into `{version}` in the alias.                                                        |
| `total_docs`                                      | Estimate of the documents in the export. Used for progress reporting and [scoring](#scoring).                   |
| `blocklist_file_url`                              | The category blocklist the article blocklist job reads.                                                         |
| `blocked_titles_destination`                      | Where to upload the [blocked titles](#blocked-titles). Empty means `<article blocklist prefix>/blocked_titles`. |
| `follower_*`                                      | See [Follower sync settings](#follower-sync-settings).                                                          |
| `wikipedia_article_blocklist.gcs_storage_bucket`  | The bucket the article blocklist is written to and read from. Blocked titles are uploaded here too. Required.   |
| `wikipedia_article_blocklist.gcs_storage_project` | The GCP project of that bucket. Required.                                                                       |
| `wikipedia_article_blocklist.destination_prefix`  | The folder in that bucket for the article blocklist. Required.                                                  |


## Running the job in Airflow

Normally, the job is set as a cron to run at set intervals as a [DAG in Airflow][airflow_docs].
There may be instances you need to manually re-run the job from the Airflow dashboard.

### Grid View Tab (Airflow UI)

1. Visit the [Airflow dashboard for `merino_jobs`][merino_jobs-grid].
2. In the Grid View Tab, select the task you want to re-run.
3. Click on 'Clear Task' and the executor will re-run the job.
   ![merino_jobs UI Diagram](dag_ui_wiki.png "merino_jobs UI Diagram")

### Graph View Tab (Airflow UI) - Alternative

1. Visit the [Airflow dashboard for `merino_jobs`][merino_jobs-graph].
2. From the Graph View Tab, Click on the `wikipedia_indexer_build_index_production` task.
   ![merino_jobs Wikipedia Indexer Graph View](wiki_graph_view.png "merino_jobs UI Graph View")
3. Click on 'Clear' and the job will re-run.
   ![merino_jobs UI Task Instance Clear](wiki_task_instance_clear.png "merino_jobs UI Task Clear")

Note: You can also re-run the stage job, but the changes won't reflect in production. Stage should be re-run in the event of an error before running in prod to verify the correction of an error.

See Airflow's [documentation on re-running DAGs][airflow_rerun_dag] for more information and implementation details.
See Airflow's [documentation on re-running DAGs][airflow_rerun_dag] for more information and implementation details.

To see the code for the `merino_jobs` DAG, visit the [telemetry-airflow repo][merino_jobs_repo]. The source for the job is also in the ['code' tab][merino_jobs_code] in the airflow console.

To see the Wikipedia Indexer code that is run when the job is invoked, visit [Merino `jobs/wikipedia_indexer`][wini_job_dir].

[wiki_blocklist_runbook]: https://github.com/mozilla-services/merino-py/blob/main/docs/operations/blocklist-wikipedia.md
[wini_job_dir]: https://github.com/mozilla-services/merino-py/tree/main/apps/merino/merino/jobs/wikipedia_indexer
[airflow_docs]: https://airflow.apache.org/docs/apache-airflow/stable/public-airflow-interface.html#dags
[airflow_rerun_dag]: https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/dag-run.html#re-run-dag
[merino_jobs_repo]: https://github.com/mozilla/telemetry-airflow/blob/main/dags/merino_jobs.py
[merino_jobs_code]: https://workflow.telemetry.mozilla.org/dags/merino_jobs/code?root=
[merino_jobs-grid]: https://workflow.telemetry.mozilla.org/dags/merino_jobs/grid
[merino_jobs-graph]: https://workflow.telemetry.mozilla.org/dags/merino_jobs/graph?root=
