"""CLI: qacopilot metrics — inspect scaffold dogfood metrics."""
from __future__ import annotations

import typer

from ..core import metrics as metrics_log

app = typer.Typer(help="Scaffold dogfood metrics (compile gate / repair / forbidden tokens).")


@app.command("show")
def show(
    limit: int = typer.Option(20, "--limit", "-n", min=1, max=500, help="Number of recent rows to display."),
    summary_only: bool = typer.Option(False, "--summary", help="Only print aggregate summary, no rows."),
):
    """Print recent metric rows and an aggregate summary."""
    path = metrics_log.metrics_path()
    if not path.exists():
        typer.echo(f"No metrics yet. Expected file: {path}")
        typer.echo("Run a scaffold with --write to create the first row.")
        raise typer.Exit(0)

    typer.echo(f"Metrics file: {path}\n")

    if not summary_only:
        rows = metrics_log.read_recent(limit=limit)
        if rows:
            cols = ["timestamp_utc", "ticket_id", "mode", "llm_provider",
                    "compile_ok", "compile_attempts", "forbidden_hits",
                    "llm_failures", "duration_seconds"]
            typer.echo(" | ".join(cols))
            typer.echo("-" * 110)
            for r in rows:
                typer.echo(" | ".join(r.get(c, "") for c in cols))
            typer.echo("")

    s = metrics_log.summary()
    typer.echo("Aggregate summary")
    typer.echo("-----------------")
    for k, v in s.items():
        typer.echo(f"  {k:30s} {v}")


@app.command("path")
def path():
    """Print the absolute path of the metrics CSV."""
    typer.echo(str(metrics_log.metrics_path()))
