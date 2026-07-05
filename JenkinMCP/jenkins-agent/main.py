#!/usr/bin/env python3
"""
Jenkins Agent CLI — interactive chat interface.

Usage:
    python main.py                   Start interactive chat
    python main.py --check           Verify Jenkins + Gemini connectivity
    python main.py -q "list jobs"    One-shot query (non-interactive)
"""

from __future__ import annotations

import argparse
import sys

from rich.console import Console
from rich.panel import Panel

from config import AppConfig
from agent import JenkinsAgent
from jenkins_client import JenkinsClient

console = Console()

BANNER = """\
[bold green]Jenkins Agent[/bold green] — AI-powered Jenkins assistant (Gemini)
Type your request in natural language. The agent can list jobs,
check builds, read logs, trigger builds, and diagnose failures.

Commands:
  [bold]/reset[/bold]   — clear conversation history
  [bold]/quit[/bold]    — exit the agent
"""


def check_connectivity(config: AppConfig) -> bool:
    """Verify that Jenkins and Gemini are reachable."""
    ok = True

    console.print("\n[bold]Checking Jenkins connectivity...[/bold]")
    try:
        client = JenkinsClient(config.jenkins)
        if client.ping():
            console.print("  [green]✓[/green] Jenkins is reachable")
        else:
            console.print("  [red]✗[/red] Jenkins returned non-200 (check URL/credentials)")
            ok = False
    except Exception as exc:
        console.print(f"  [red]✗[/red] Jenkins error: {exc}")
        ok = False

    console.print("[bold]Checking Gemini connectivity...[/bold]")
    try:
        from google import genai
        gem = genai.Client(api_key=config.gemini.api_key)
        gem.models.list()
        console.print("  [green]✓[/green] Gemini API key is valid")
    except Exception as exc:
        console.print(f"  [red]✗[/red] Gemini error: {exc}")
        ok = False

    return ok


def run_interactive(agent: JenkinsAgent) -> None:
    """Main REPL loop."""
    console.print(Panel(BANNER, border_style="cyan"))

    while True:
        try:
            user_input = console.input("[bold blue]you>[/bold blue] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Goodbye.[/dim]")
            break

        if not user_input:
            continue

        if user_input.lower() in ("/quit", "/exit", "quit", "exit"):
            console.print("[dim]Goodbye.[/dim]")
            break

        if user_input.lower() in ("/reset", "/clear"):
            agent.reset()
            console.print("[dim]Conversation history cleared.[/dim]")
            continue

        try:
            response = agent.chat(user_input)
            agent.display_response(response)
        except KeyboardInterrupt:
            console.print("\n[dim]Request cancelled.[/dim]")
        except Exception as exc:
            console.print(f"[red]Error: {exc}[/red]")


def run_oneshot(agent: JenkinsAgent, query: str) -> None:
    """Execute a single query and exit."""
    try:
        response = agent.chat(query)
        agent.display_response(response)
    except Exception as exc:
        console.print(f"[red]Error: {exc}[/red]")
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Jenkins Agent CLI")
    parser.add_argument("-q", "--query", help="One-shot query (non-interactive)")
    parser.add_argument("--check", action="store_true", help="Check connectivity and exit")
    args = parser.parse_args()

    config = AppConfig()
    errors = config.validate()
    if errors:
        console.print("[red]Configuration errors:[/red]")
        for err in errors:
            console.print(f"  [red]•[/red] {err}")
        console.print("\n[dim]Copy .env.example to .env and fill in your credentials.[/dim]")
        sys.exit(1)

    if args.check:
        success = check_connectivity(config)
        sys.exit(0 if success else 1)

    agent = JenkinsAgent(config)

    if args.query:
        run_oneshot(agent, args.query)
    else:
        run_interactive(agent)


if __name__ == "__main__":
    main()
