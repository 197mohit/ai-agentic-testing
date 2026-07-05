"""CLI command: wrapper — detect and generate missing pgp_automation API wrappers.

Usage:
  python main.py wrapper PG-2157 --service insta
  python main.py wrapper PG-2157 --service insta --dry-run       # print only, no write
  python main.py wrapper PG-2157 --service insta --llm claude
"""
from __future__ import annotations

from typing import Optional

import typer


def wrapper_cmd(
    ticket_id: str = typer.Argument(..., help="Jira ticket ID, e.g. PG-4027"),
    service: str = typer.Option(..., "--service", "-s", help="Service key, e.g. insta"),
    dry_run: bool = typer.Option(
        False, "--dry-run",
        help="Generate Java code but do NOT write files or update java-api-index.yaml.",
    ),
    llm: Optional[str] = typer.Option(
        None, "--llm",
        help="LLM provider override: claude|openai|gemini|cursor. Default: from llm-routing.yaml.",
    ),
) -> None:
    """Detect missing pgp_automation API wrappers for a Jira ticket's changed service files.

    Reads the diff artifact from the ticket's most recent pipeline run, identifies
    Controller/Resource/Handler classes that lack automation framework wrappers,
    and generates them via LLM.

    Without --dry-run, writes new wrapper Java files to pgp_automation/src/main/java
    and updates the service's java-api-index.yaml.
    """
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logger = logging.getLogger(__name__)

    typer.echo(f"\n🔍  Checking diff for ticket {ticket_id} (service={service})...")

    from ..core.context_loader import load_diff_hints_for_ticket
    diff_text, changed_files = load_diff_hints_for_ticket(ticket_id)

    if not changed_files:
        typer.echo("⚠️  No changed files found in diff artifact. Run the pipeline first.")
        raise typer.Exit(code=1)

    typer.echo(f"    {len(changed_files)} changed file(s) in diff.")

    from ..agents.api_wrapper_agent import ApiWrapperAgent

    agent = ApiWrapperAgent(llm_override=llm)

    if dry_run:
        typer.echo("🔧  DRY-RUN mode — will NOT write files.")

    result = agent.detect_and_generate(
        service=service,
        changed_files=changed_files,
        diff_text=diff_text,
        dry_run=dry_run,
    )

    typer.echo("")

    if result.skipped_reason:
        typer.echo(f"ℹ️  Skipped: {result.skipped_reason}")
        raise typer.Exit(code=0)

    if result.skipped_files:
        typer.echo(f"⏭️  Skipped files ({len(result.skipped_files)}):")
        for path, reason in result.skipped_files:
            typer.echo(f"   • {path}")
            typer.echo(f"     Reason: {reason}")

    if result.generated_wrappers:
        action = "Would generate" if dry_run else "Generated"
        typer.echo(f"\n✅  {action} {len(result.generated_wrappers)} wrapper(s):")
        for w in result.generated_wrappers:
            typer.echo(f"\n   📄  {w.relative_path}")
            typer.echo(f"      Source: {w.source_service_file}")
            if dry_run:
                typer.echo(f"      Java code preview (first 300 chars):")
                typer.echo("      " + w.java_code[:300].replace("\n", "\n      "))
            else:
                if w.pgp_path:
                    typer.echo(f"      Written: {w.pgp_path}")
                if w.audit_path:
                    typer.echo(f"      Audit:   {w.audit_path}")
        if not dry_run and result.index_updated:
            typer.echo(f"\n📋  java-api-index.yaml updated.")
    else:
        typer.echo("ℹ️  No new wrappers generated.")
        typer.echo("    (All changed controller files appear to have existing wrappers,")
        typer.echo("     or no controller/resource files were changed in this diff.)")

    typer.echo("")
