"""CLI commands for the Framed Widgets promoter job."""

import asyncio
import logging
import subprocess  # nosec

import typer

from merino.providers.widgets import get_framed_widgets_provider, init_framed_widget_provider
from merino.providers.widgets.iframed.backends.protocol import PromotionStatus
from merino.configs import settings


# pull in wiz creds for verification
_wiz_client_id = settings.widgets.providers.framed.wiz_client_id
_wiz_client_secret = settings.widgets.providers.framed.wiz_client_secret


logger = logging.getLogger(__name__)

cli = typer.Typer(
    name="framed_widgets_promoter",
    help="Promotes framed widgets from quarantine buckets to public-facing buckets.",
)


async def _framed_widget_promote_job() -> dict[str, PromotionStatus] | None:  # pragma no cover
    """Initialize and get the framed provider to run the promote job."""
    await init_framed_widget_provider()
    provider = get_framed_widgets_provider()

    try:
        return await provider.promote_widgets()
    finally:
        # always stop the provider's refresh cron, even if promotion raises
        provider.shutdown()


@cli.command("promote")
def promote():  # pragma: no cover
    """Stub CLI entry point for promoting framed widgets."""
    logger.info("Initializing framed widget provider and running promote.")
    promotion_results = asyncio.run(_framed_widget_promote_job())

    logger.info("Promotion job finished", extra={"results": promotion_results})

    # verify wiz cli is present and executes
    wiz_result = subprocess.run(
        ["/usr/local/bin/wizcli", "--help"], capture_output=True, check=True
    )  # nosec

    logger.info("Wiz CLI verified", extra={"returncode": wiz_result.returncode})

    # verify wiz secrets were injected properly
    if not _wiz_client_id:
        logger.info("Wiz client ID missing")

    if not _wiz_client_secret:
        logger.info("Wiz client secret missing")
