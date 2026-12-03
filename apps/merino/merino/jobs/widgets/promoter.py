"""CLI commands for the Framed Widgets promoter job."""

import logging
import subprocess  # nosec

import typer


logger = logging.getLogger(__name__)

cli = typer.Typer(
    name="framed_widgets_promoter",
    help="Promotes framed widgets from quarantine buckets to public-facing buckets.",
)


@cli.command("promote")
def promote():  # pragma: no cover
    """Stub CLI entry point for promoting framed widgets."""
    logger.info("Promoter is WIP")

    # verify wiz cli is present and executes
    wiz_result = subprocess.run(
        ["/usr/local/bin/wizcli", "--help"], capture_output=True, check=True
    )  # nosec

    logger.info("Wiz CLI verified", extra={"returncode": wiz_result.returncode})
