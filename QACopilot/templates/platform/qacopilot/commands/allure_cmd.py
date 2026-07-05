"""CLI command: allure latest | allure analyze | allure suites"""
from __future__ import annotations

import typer

from ..agents.allure_agent import AllureAgent
from ..core.config import get_allure_reports_dir

app = typer.Typer(help="Allure report analysis (delegates to AllureAIAnalyzer)")
agent = AllureAgent()


@app.command("latest")
def latest(
    limit: int = typer.Option(5, "--limit", "-n", help="How many newest ZIPs to list"),
):
    """List newest Allure report ZIPs under the configured reports directory."""
    reports_dir = get_allure_reports_dir()
    if not reports_dir.exists():
        typer.echo(f"No reports directory: {reports_dir}")
        raise typer.Exit(0)
    zips = sorted(
        reports_dir.rglob("*.zip"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    if not zips:
        typer.echo(f"No .zip files under {reports_dir}")
        return
    typer.echo(f"Newest archives under {reports_dir}:")
    for p in zips:
        typer.echo(f"  {p}")


@app.command("analyze")
def analyze(
    current: str = typer.Argument(..., help="Path to current Allure report ZIP"),
    previous: str = typer.Argument(..., help="Path to previous Allure report ZIP"),
    suite: str = typer.Argument(..., help="Suite name, e.g. UPI_Suite"),
    lite: bool = typer.Option(False, "--lite", help="Skip curl/log analysis"),
):
    """Run AllureAIAnalyzer full pipeline."""
    try:
        if lite:
            agent.analyze_only(current, previous, suite)
        else:
            agent.analyze(current, previous, suite)
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@app.command("suites")
def suites():
    """List available Allure suite names."""
    suite_list = agent.list_suites()
    if suite_list:
        typer.echo("Available suites:")
        for s in suite_list:
            typer.echo(f"  - {s}")
    else:
        typer.echo("No suites found (AllureAIAnalyzer may not be configured).")
