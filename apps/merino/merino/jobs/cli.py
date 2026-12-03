"""Entrypoint for the command line interface."""

import logging
import typer

from merino_common.app_configs.config_logging import configure_logging
from merino_common.app_configs.config_sentry import configure_sentry
from merino.configs import settings
from merino.jobs.amo_rs_uploader import amo_rs_uploader_cmd
from merino.jobs.csv_rs_uploader import csv_rs_uploader_cmd
from merino.jobs.engagement_model import cli as engagement_data_cmd
from merino.jobs.engagement_model.amp_live_probe import cli as amp_live_probe_cmd
from merino.jobs.flightaware import cli as flightaware_fetch_schedules_cmd
from merino.jobs.geonames_uploader import geonames_uploader_cmd
from merino.jobs.navigational_suggestions import navigational_suggestions_cmd
from merino.jobs.games import cli as games_tasks_cmd
from merino.jobs.polygon import cli as polygon_ingestion_cmd
from merino.jobs.relevancy_uploader import relevancy_csv_rs_uploader_cmd
from merino.jobs.sportsdata_jobs import cli as sportsdata_cmd
from merino.jobs.wikipedia_article_blocklist import article_blocklist_cmd
from merino.jobs.wikipedia_indexer import indexer_cmd
from merino.jobs.wikipedia_offline_uploader import wiki_offline_uploader_cmd
from merino.jobs.picture_of_the_day import cli as picture_of_the_day_upload_cmd
from merino.jobs.widgets.wrexham import cli as wrexham_cmd
from merino.jobs.widgets.promoter import cli as framed_widgets_promoter_cmd

# Include your new jobs module here.

# NOTE: `pretty_exceptions_show_locals` argument is set to False to avoid api_key and secrets exposure.
cli = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)

# Add the wikipedia-indexer subcommands
cli.add_typer(indexer_cmd, no_args_is_help=True)

# Add the wikipedia-article-blocklist subcommands
cli.add_typer(article_blocklist_cmd, no_args_is_help=True)

# Add the navigational suggestions subcommands
cli.add_typer(navigational_suggestions_cmd, no_args_is_help=True)

# Add the AMO suggestions subcommands
cli.add_typer(amo_rs_uploader_cmd, no_args_is_help=True)

# Add the CSV remote settings uploader subcommands
cli.add_typer(csv_rs_uploader_cmd, no_args_is_help=True)

cli.add_typer(relevancy_csv_rs_uploader_cmd, no_args_is_help=True)

cli.add_typer(geonames_uploader_cmd, no_args_is_help=True)

cli.add_typer(wiki_offline_uploader_cmd, no_args_is_help=True)

# Add the polygon ingest subcommand
cli.add_typer(polygon_ingestion_cmd, no_args_is_help=True)

# Add the flightaware fetch schedules subcommand
cli.add_typer(flightaware_fetch_schedules_cmd, no_args_is_help=True)

# Add the sports fetch data subcommand
cli.add_typer(sportsdata_cmd, no_args_is_help=True)

# Add the engagement data fetch subcommand
cli.add_typer(engagement_data_cmd, no_args_is_help=True)

# Add the AMP live dataset access probe subcommand
cli.add_typer(amp_live_probe_cmd, no_args_is_help=True)

# Add the games task runner subcommand
cli.add_typer(games_tasks_cmd, no_args_is_help=True)

# Add the picture of the day task runner subcommand
cli.add_typer(picture_of_the_day_upload_cmd, no_args_is_help=True)

# Add the Wrexham widget data ingestion subcommand
cli.add_typer(wrexham_cmd, no_args_is_help=True)

# Add the Framed Widget promoter subcommand
cli.add_typer(framed_widgets_promoter_cmd, no_args_is_help=True)


@cli.callback()
def setup():
    """CLI Entrypoint"""
    try:
        configure_sentry(
            mode=settings.sentry.mode,
            dsn=settings.sentry.dsn,
            env=settings.sentry.env,
            traces_sample_rate=settings.sentry.traces_sample_rate,
            default_tags={"server_region": settings.gcp.region},
        )
    except Exception:
        logging.getLogger(__name__).exception("Error configuring Sentry")
    configure_logging(
        log_format=settings.logging.format,
        level=settings.logging.level,
        can_propagate=settings.logging.can_propagate,
        current_env=settings.current_env,
        logger_name="merino",
    )


if __name__ == "__main__":
    cli()
