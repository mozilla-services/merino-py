"""CLI commands for the Framed Widgets promoter job."""

import asyncio
import logging
import subprocess  # nosec

import typer

from merino.providers.widgets import init_framed_widget_provider, get_framed_widgets_provider

logger = logging.getLogger(__name__)

cli = typer.Typer(
    name="framed_widgets_promoter",
    help="Promotes framed widgets from quarantine buckets to public-facing buckets.",
)


async def _framed_widget_promote_job() -> bool:  # pragma no cover
    """Initialize and get the framed provider to run the promote job."""
    await init_framed_widget_provider()
    provider = get_framed_widgets_provider()
    success = await provider.promote_widget(quarantine_bucket_name="")
    provider.shutdown()

    return success


@cli.command("promote")
def promote():  # pragma: no cover
    """Stub CLI entry point for promoting framed widgets."""
    logger.info("Initializing framed widget provider and running promote.")
    success = asyncio.run(_framed_widget_promote_job())

    logger.info("Promotion job finished", extra={"success": success})

    # verify wiz cli is present and executes
    wiz_result = subprocess.run(
        ["/usr/local/bin/wizcli", "--help"], capture_output=True, check=True
    )  # nosec

    logger.info("Wiz CLI verified", extra={"returncode": wiz_result.returncode})
