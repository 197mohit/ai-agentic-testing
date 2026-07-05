"""CLI command: scaffold — generate Java tests + TestNG XML from context-test-agent output."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from ..agents.scaffold_agent import ScaffoldAgent

_LLM_PROVIDERS = ["gemini", "claude", "openai", "ollama"]


def _ask_mode() -> tuple[bool, Optional[str]]:
    """Interactive prompt: ask user which generation mode they want."""
    typer.echo("\nHow do you want to generate the Java tests?")
    typer.echo("  [1] Stubs only        (you implement the body manually)")
    typer.echo("  [2] Full implementation via LLM  (LLM writes complete test methods)")

    while True:
        choice = typer.prompt("Choose [1/2]").strip()
        if choice == "1":
            return False, None
        if choice == "2":
            break
        typer.echo("  Please enter 1 or 2.")

    typer.echo("\nWhich LLM provider?")
    for i, name in enumerate(_LLM_PROVIDERS, 1):
        typer.echo(f"  [{i}] {name}")

    while True:
        raw = typer.prompt(f"Choose [1-{len(_LLM_PROVIDERS)}]").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(_LLM_PROVIDERS):
            return True, _LLM_PROVIDERS[int(raw) - 1]
        typer.echo(f"  Please enter a number between 1 and {len(_LLM_PROVIDERS)}.")


def scaffold(
    ticket_id: str = typer.Argument(..., help="Jira ticket ID, e.g. PG-4027"),
    write: bool = typer.Option(False, "--write", help="Write files to disk (default: dry-run)"),
    implement: Optional[bool] = typer.Option(
        None, "--implement/--no-implement",
        help="Generate full implementations via LLM. Omit to be asked interactively."
    ),
    llm: Optional[str] = typer.Option(
        None, "--llm",
        help="LLM provider: claude|openai|gemini|ollama. Omit to be asked interactively."
    ),
    service: Optional[str] = typer.Option(
        None, "--service", "-s",
        help="Service name for context loading (e.g. merchant-status)"
    ),
    source: Optional[Path] = typer.Option(
        None, "--from",
        help="Specific context_test markdown file (default: latest in outputs/context_test/)"
    ),
    no_git: bool = typer.Option(False, "--no-git", help="Skip git branch setup"),
    no_compile_gate: bool = typer.Option(
        False, "--no-compile-gate",
        help="Skip the post-write `mvn -q test-compile` quality gate (default: gate is on with --write).",
    ),
    max_repair_attempts: int = typer.Option(
        1, "--max-repair-attempts",
        min=0, max=64,
        help="Hint for repair rounds (compile loop uses its own hard cap).",
    ),
):
    """
    Generate Java tests and TestNG XML for a Jira ticket.

    \b
    If --implement / --no-implement is not passed, you will be asked interactively.

    \b
    Mode 1 — Stubs:
      Generates TODO stub methods — you fill in the body manually.

    \b
    Mode 2 — Full implementation (--implement --llm <provider>):
      LLM reads PROJECT_CONTEXT.md, CLAUDE.md, .mdc patterns, service memory,
      and existing test examples — then generates complete, runnable test methods.

    \b
    Default is DRY-RUN — nothing written to disk unless --write is passed.
    """
    typer.echo(f"\nScaffold: {ticket_id}" + ("  [DRY-RUN]" if not write else "  [WRITE]"))

    # Resolve mode — interactive if neither --implement nor --no-implement was given
    if implement is None:
        implement, llm = _ask_mode()
    elif implement and not llm:
        typer.echo("  --implement requires --llm <provider>. Example: --implement --llm gemini", err=True)
        raise typer.Exit(1)

    typer.echo(f"\nMode: {'Full implementation via ' + llm if implement else 'Stubs (manual)'}\n")

    agent = ScaffoldAgent()
    try:
        result = agent.run(
            ticket_id=ticket_id,
            service=service or "",
            source_file=source,
            write=write,
            skip_git=no_git,
            implement=implement,
            llm_override=llm,
            compile_gate_enabled=not no_compile_gate,
            max_repair_attempts=max_repair_attempts,
        )
    except FileNotFoundError as e:
        typer.echo(f"\nError: {e}", err=True)
        raise typer.Exit(1)
    except ValueError as e:
        typer.echo(f"\nError: {e}", err=True)
        raise typer.Exit(1)
    except RuntimeError as e:
        typer.echo(f"\nGit error: {e}", err=True)
        raise typer.Exit(1)

    typer.echo(result.summary())
    typer.echo(result.next_steps(write_mode=write))
    if write:
        if result.pr_url:
            typer.echo(f"\n[5/6] Files written ✓")
            typer.echo(f"[6/6] PR raised ✓  →  {result.pr_url}")
        elif result.pr_error:
            typer.echo(f"\n[5/6] Files written ✓")
            typer.echo(f"[6/6] PR skipped — {result.pr_error}", err=True)
        else:
            typer.echo("\n[5/6] Files written ✓")
