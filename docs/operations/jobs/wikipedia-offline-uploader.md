# Merino Jobs Operation

## Wikipedia Offline Uploader Job

The `wiki-offline-uploader upload` builds Wikipedia suggestions from the most viewed pages
and uploads one Remote Settings record per language (`data-wikipedia-<lang>`). It's currently being run manually.

For each language it:

1. Adds up the last `--days` days (default 90) of top page views from
   `https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{language}.wikipedia.org/{access_type}`.
2. Drops filtered pages (see below), then builds up to 7,000 suggestions whose keywords are title prefixes.
3. Replaces the language's existing `wikipedia` records, unless `--keep-existing-records` is passed.

### What gets filtered out

- Internal pages, such as `Special:Search`.
- Titles in `page_ignore.csv` and `dynamic_wikipedia_blocklist.csv`, in
  `apps/merino/merino/data/wikipedia/`. The [Wikipedia indexer](./dynamic-wiki-indexer.md#title-blocklist)
  excludes the same titles when it builds its index.
- Titles in `{lang}-latest.csv` in `--blocklist-dir`. These are the
  [blocked titles](./dynamic-wiki-indexer.md#blocked-titles) written by the Wikipedia indexer job.

### Running the job

1. Download the blocked titles from the article blocklist bucket:

   ```
   gcloud storage cp "gs://<bucket>/<prefix>/blocked_titles/*-latest.csv" wiki-blocklists/
   ```

   A language with no file is uploaded without them, and only an info log says so.

2. Dry run, then upload to dev with `--auth "Bearer ..."` instead of `--dry-run`:

   ```
   uv run merino-jobs wiki-offline-uploader upload \
       --server https://remote-settings-dev.allizom.org/v1 \
       --languages en,fr,it \
       --blocklist-dir wiki-blocklists \
       --dry-run
   ```

3. Upload to production once dev looks right.

> **Warning:** `--server` defaults to the production Remote Settings server. Always pass it
> explicitly when testing.

Other options: `--languages` defaults to all 21 languages in `LOCALES_MAPPING`, `--collection` to
`quicksuggest-other`, `--score` to `0.25`, and `--access-type` to `all-access`. Run with `--help`
for the full list.
