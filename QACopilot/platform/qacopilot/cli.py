#!/usr/bin/env python3
"""
QACopilot — CLI entry (Typer).

Usage:
  python main.py jira scan
  python main.py jira analyze PG-2157
  python main.py repo clone merchant-status
  python main.py repo checkout merchant-status feature/PG-2157-fix
  python main.py repo sync merchant-status
  python main.py diff PG-2157
  python main.py qa plan PG-2157
  python main.py coverage merchant-status
  python main.py allure latest
  python main.py memory update merchant-status
  python main.py run PG-2157
  python main.py run PG-2157 --full --llm gemini
  python main.py deploy PG-2157 --env qa12
  python main.py deploy status PG-2157
"""
from __future__ import annotations

import typer

from qacopilot.commands.allure_cmd import app as allure_app
from qacopilot.commands.coverage import coverage
from qacopilot.commands.deploy import app as deploy_app
from qacopilot.commands.diff import diff
from qacopilot.commands.jira import app as jira_app
from qacopilot.commands.memory import app as memory_app
from qacopilot.commands.metrics_cmd import app as metrics_app
from qacopilot.commands.qa import app as qa_app
from qacopilot.commands.repo import app as repo_app
from qacopilot.commands.batch_cmd import batch as batch_command
from qacopilot.commands.run import run as run_command
from qacopilot.commands.scaffold import scaffold as scaffold_command
from qacopilot.commands.serve import serve as serve_command
from qacopilot.commands.skill import app as skill_app
from qacopilot.commands.knowledge import app as knowledge_app
from qacopilot.commands.workers_cmd import app as workers_app
from qacopilot.commands.wrapper import wrapper_cmd

app = typer.Typer(
    name="qacopilot",
    help="QACopilot — AI-assisted QA engineering (Jira, repos, diffs, plans, Allure)",
    no_args_is_help=True,
    add_completion=False,
)

app.add_typer(jira_app, name="jira")
app.add_typer(repo_app, name="repo")
app.command("diff")(diff)
app.add_typer(qa_app, name="qa")
app.command("coverage")(coverage)
app.add_typer(allure_app, name="allure")
app.add_typer(memory_app, name="memory")
app.command("scaffold")(scaffold_command)
app.add_typer(metrics_app, name="metrics")
app.command("run")(run_command)
app.command("batch")(batch_command)
app.command("serve")(serve_command)
app.add_typer(workers_app, name="workers")
app.add_typer(deploy_app, name="deploy")
app.add_typer(skill_app, name="skill")
app.add_typer(knowledge_app, name="knowledge")
app.command("wrapper")(wrapper_cmd)


if __name__ == "__main__":
    app()
