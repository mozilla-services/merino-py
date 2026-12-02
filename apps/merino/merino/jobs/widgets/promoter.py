"""CLI commands for the Framed Widgets promoter job."""

import subprocess
import typer


cli = typer.Typer(
    name="framed_widget_promoter",
    help="Promotes framed widgets from quarantine buckets to public-facing buckets.",
)


@cli.command("promote")
def update_particle():  # pragma: no cover
    """Init"""
    
    print("Promoter is WIP!")

    wiz_result = subprocess.run(["/tmp/wizcli", "--help"], capture_output=True)

    print(wiz_result)
