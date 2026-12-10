"""CLI commands for the Framed Widgets promoter job."""

import asyncio
import logging

import typer

from merino.configs import settings
from merino.providers.widgets import get_framed_widgets_provider, init_framed_widget_provider
from merino.providers.widgets.iframed.backends.protocol import PromotionStatus

# only enabled in stage while the promotion process is validated
_promoter_enabled = settings.widgets.providers.framed.promoter_enabled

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
def promote() -> None:  # pragma: no cover
    """CLI entry point for promoting framed widgets."""
    # exit before initializing the provider, so nothing is set up when promotion is disabled
    if not _promoter_enabled:
        return

    logger.info("Initializing framed widget provider and running promote.")
    promotion_results = asyncio.run(_framed_widget_promote_job())

    logger.info("Promotion job finished", extra={"results": promotion_results})
