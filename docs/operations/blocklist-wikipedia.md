# How to Add to the Wikipedia Indexer and Provider Blocklist

## Provider - Rapid Blocklist Addition
These steps define how to rapidly add and therefore block a Wikipedia article by its title.

1. In `apps/merino/merino/utils/blocklists.py`, add the lowercased, base64 encoded title to `WIKIPEDIA_TITLE_BLOCKLIST`.

*NOTE:* Encode the title as it appears in Wikipedia, with correct spacing between the words, but all lowercase.
Any underscores in the titles should instead be spaces. The provider lowercases and encodes each suggestion title before checking the list, so an entry that isn't lowercased never matches.

2. Check in the changes to source control, merge a pull request with the new block list and deploy Merino.

## Indexer Job
Since the indexer runs at a regular cadence, you do not need to re-run the Airflow job.
Adding to the blocklist using the steps above is sufficient to rapidly block a title.
The next time the Wikipedia indexer job runs, this title will be excluded during the indexer job.

*NOTE:* There are two blocklists referenced by the Wikipedia Indexer Job:
1. The article blocklist: a CSV of the Wikidata QIDs (`wikibase_item`) of blocked articles, read from GCS at `{gcs_storage_bucket}/{destination_prefix}/latest.csv`, as configured under `jobs.wikipedia_article_blocklist` in `apps/merino/merino/configs/default.toml`. Both jobs read this location from those same settings. It is produced by the `wikipedia-article-blocklist` job, which lists the English articles belonging to a category in the remote category blocklist at `blocklist_file_url`. Since articles are matched by QID rather than by title, the same blocklist applies to other languages. The article blocklist job must run before the indexer for category changes to take effect.
2. Title blocklists: `WIKIPEDIA_TITLE_BLOCKLIST`, an application-level list of titles found at `apps/merino/merino/utils/blocklists.py` as explained above, plus `page_ignore.csv` and `dynamic_wikipedia_blocklist.csv` in `apps/merino/merino/data/wikipedia/`, which are shared with the offline uploader. The CSV files only apply when indexing; the provider does not read them.
