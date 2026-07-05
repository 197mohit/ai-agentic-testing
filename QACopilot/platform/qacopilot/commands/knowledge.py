"""knowledge sub-commands — Knowledge Intelligence Layer CLI."""
from __future__ import annotations

from typing import Optional

import typer

app = typer.Typer(
    name="knowledge",
    help="Knowledge Intelligence Layer commands (behavioral extraction, indexing).",
    no_args_is_help=True,
)


@app.command("extract-behavioral")
def extract_behavioral_cmd(
    all_approved: bool = typer.Option(False, "--all-approved", help="Process all approved candidates"),
    rank: Optional[int] = typer.Option(None, "--rank", help="Process only the candidate with this rank"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing behavioral YAML files"),
    llm: Optional[str] = typer.Option(None, "--llm", help="LLM provider override: claude|openai|gemini|ollama"),
):
    """
    Phase 4: Extract behavioral intent YAMLs from approved golden test methods.

    Reads:
      knowledge/golden_tests/candidates_top50.yaml  (review_status: approved)

    Writes:
      knowledge/golden_tests/behavioral/GT-001.yaml
      knowledge/golden_tests/behavioral/GT-002.yaml
      ...

    Each YAML captures: lifecycle steps, mandatory assertions, API classes,
    providers, merchant type, and a key insight about the test pattern.

    Examples:
      python main.py knowledge extract-behavioral --all-approved
      python main.py knowledge extract-behavioral --all-approved --llm claude
      python main.py knowledge extract-behavioral --rank 5
      python main.py knowledge extract-behavioral --rank 5 --force
    """
    if not all_approved and rank is None:
        typer.echo("Error: specify --all-approved or --rank <N>", err=True)
        raise typer.Exit(1)

    import sys
    from pathlib import Path as _Path
    _tools = str(_Path(__file__).resolve().parents[2] / "tools")
    if _tools not in sys.path:
        sys.path.insert(0, _tools)

    try:
        from knowledge.extract_behavioral import extract
    except ImportError as exc:
        typer.echo(f"extract_behavioral.py not found: {exc}", err=True)
        raise typer.Exit(1)

    label = f"rank={rank}" if rank is not None else "all approved"
    typer.echo(f"Phase 4 — Behavioral Extraction ({label})")
    typer.echo("=" * 50)

    stats = extract(rank_filter=rank, force=force, llm_override=llm)

    if stats.get("error"):
        typer.echo(f"Error: {stats['error']}", err=True)
        raise typer.Exit(1)

    typer.echo(f"  extracted:          {stats.get('extracted', 0)}")
    typer.echo(f"  skipped (exists):   {stats.get('skipped_exists', 0)}")
    typer.echo(f"  skipped (no body):  {stats.get('skipped_no_body', 0)}")
    typer.echo(f"  failed:             {stats.get('failed', 0)}")

    behavioral_dir = (
        _Path(__file__).resolve().parents[3]
        / "knowledge" / "golden_tests" / "behavioral"
    )
    typer.echo(f"\nOutput: {behavioral_dir}/")


@app.command("build-coverage")
def build_coverage_cmd():
    """
    Phase 7: Build coverage ontology from business invariants + behavioral YAMLs.

    Reads:
      knowledge/business/**/*.yaml          (Phase 4b — business invariants)
      knowledge/golden_tests/behavioral/    (Phase 4 — behavioral YAMLs)
      pgp_automation/src/test/java/         (@Test descriptions — keyword match)

    Writes:
      knowledge/coverage/ontology.yaml      — all scenarios with coverage status
      knowledge/coverage/gaps.yaml          — missing + partial, P0 first
      knowledge/coverage/scenario_matrix.yaml — provider × paymode × lifecycle

    Run after Phase 4b business YAMLs are written.
    """
    import sys
    from pathlib import Path as _Path
    _tools = str(_Path(__file__).resolve().parents[2] / "tools")
    if _tools not in sys.path:
        sys.path.insert(0, _tools)

    try:
        from knowledge.build_coverage import build
    except ImportError as exc:
        typer.echo(f"build_coverage.py not found: {exc}", err=True)
        raise typer.Exit(1)

    typer.echo("Phase 7 — Coverage Ontology Builder")
    typer.echo("=" * 50)

    stats = build()

    if stats.get("error"):
        typer.echo(f"Error: {stats['error']}", err=True)
        raise typer.Exit(1)

    typer.echo(f"  total scenarios:  {stats.get('total_scenarios', 0)}")
    typer.echo(f"  covered:          {stats.get('covered', 0)}")
    typer.echo(f"  partial:          {stats.get('partial', 0)}")
    typer.echo(f"  missing:          {stats.get('missing', 0)}")
    typer.echo(f"  P0 gaps:          {stats.get('p0_gaps', 0)}")
    typer.echo(f"\n  ontology → {stats.get('ontology_path', '')}")
    typer.echo(f"  gaps     → {stats.get('gaps_path', '')}")
    typer.echo(f"  matrix   → {stats.get('matrix_path', '')}")

    typer.echo("\nIndexing ontology into ES coverage_graph …")
    try:
        from qacopilot.retrieval.coverage_graph import get_manager
        indexed = get_manager().populate_from_ontology()
        typer.echo(f"  ES coverage_graph: {indexed} new nodes indexed")
        if indexed == 0:
            typer.echo("  (all nodes already present or ES unavailable — no action needed)")
    except Exception as exc:
        typer.echo(f"  ES index skipped: {exc}", err=True)
