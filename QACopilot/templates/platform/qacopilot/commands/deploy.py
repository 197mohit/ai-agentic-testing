"""CLI command: deploy — trigger a deployment for a Jira ticket or via NLP / flags.

Usage:
  # Auto from latest run artifacts (reads jira.json + scaffold.json)
  python main.py deploy PG-2157 --env qa12

  # Explicit flags
  python main.py deploy --service theia --env qa12 --branch RU_2_Feb_2026 \\
      --test-branch PG-2157-branch --suite merchantstatus.xml

  # NLP string
  python main.py deploy "deploy theia on qa12 using RU_2_Feb_2026 and run merchantstatus.xml"

  # Status check for a previous deployment
  python main.py deploy status PG-2157
"""
from __future__ import annotations

import logging
import re
from typing import Optional

import typer

from ..agents.jenkins_agent import JenkinsAgent, DeploymentError
from ..core.config import load_jenkins_config
from ..core.run_state import load_artifact
from ..parsers.deployment_parser import DeploymentParser, DeploymentPayload

app = typer.Typer(help="Trigger Jenkins deployment and suite execution", no_args_is_help=False)

logger = logging.getLogger(__name__)


@app.command("run")
def deploy_run(
    ticket_or_nlp: Optional[str] = typer.Argument(
        None,
        help="Jira ticket (PG-XXXX) to read context from, or NLP deployment command.",
    ),
    service: Optional[str] = typer.Option(None, "--service", help="Service name (e.g. theia)"),
    env: Optional[str] = typer.Option(None, "--env", "-e", help="QA environment (e.g. qa12)"),
    branch: Optional[str] = typer.Option(None, "--branch", help="Service deployment branch"),
    test_branch: Optional[str] = typer.Option(None, "--test-branch", help="pgp_automation branch"),
    suite: Optional[str] = typer.Option(None, "--suite", help="Suite XML filename (e.g. merchantstatus.xml)"),
    run_id: Optional[str] = typer.Option(None, "--run-id", help="QACopilot run_id to load context from"),
):
    """Trigger a Jenkins deployment + TestNG suite execution."""
    parser = DeploymentParser()
    jcfg = load_jenkins_config().get("jenkins") or {}

    payload: Optional[DeploymentPayload] = None

    # 1. Explicit flags take full precedence
    if service and branch and suite:
        from ..core import pgp_git_client as pgp_git
        jira_id = ticket_or_nlp if ticket_or_nlp and "-" in (ticket_or_nlp or "") else None
        auto_branch = test_branch or (pgp_git.branch_name_for(jira_id) if jira_id else "")
        payload = DeploymentPayload(
            service=service,
            environment=(env or jcfg.get("default_environment", "qa12")).lower(),
            service_branch=branch,
            automation_branch=auto_branch,
            suite_xml=parser._normalise_xml(suite),
            jira_id=jira_id,
        )

    # 2. Ticket ID — load context from run artifacts
    elif ticket_or_nlp and re.match(r'^[A-Z]+-\d+$', ticket_or_nlp):
        jira_id = ticket_or_nlp
        payload = _build_from_artifacts(jira_id, run_id, env, test_branch, suite, jcfg)
        if payload is None:
            typer.echo(
                f"No run artifacts found for {jira_id}. "
                "Run 'python main.py run {jira_id} --full' first, "
                "or provide --service / --branch / --suite explicitly.",
                err=True,
            )
            raise typer.Exit(1)

    # 3. NLP string
    elif ticket_or_nlp:
        payload = parser.parse(ticket_or_nlp)
        if env:
            payload.environment = env.lower()
        if test_branch:
            payload.automation_branch = test_branch
        if suite:
            payload.suite_xml = parser._normalise_xml(suite)

    else:
        typer.echo("Provide a ticket ID, NLP string, or --service/--branch/--suite flags.", err=True)
        raise typer.Exit(1)

    errors = payload.validate()
    if errors:
        typer.echo(f"Deployment payload errors: {errors}", err=True)
        raise typer.Exit(1)

    typer.echo(f"Deploying {payload.service} → {payload.environment}")
    typer.echo(f"  Service branch:     {payload.service_branch}")
    typer.echo(f"  Automation branch:  {payload.automation_branch}")
    typer.echo(f"  Suite:              {payload.suite_xml}")
    typer.echo("")

    def _print_event(topic_key: str, data: dict) -> None:
        icons = {
            "deployment_started":        "▶ Deployment started",
            "suite_execution_started":   "▶ Suite execution started",
            "suite_execution_completed": "✓ Suite completed",
            "suite_execution_failed":    "✗ Suite failed",
            "deployment_completed":      "✓ Deployment completed",
            "deployment_failed":         "✗ Deployment failed",
        }
        label = icons.get(topic_key, topic_key)
        url = data.get("suite_build_url") or data.get("deploy_build_url") or ""
        typer.echo(f"  {label}{(' → ' + url) if url else ''}")

    agent = JenkinsAgent()
    try:
        result = agent.run(
            payload=payload,
            jira_id=payload.jira_id or "manual",
            run_id=run_id or "cli",
            publish=_print_event,
        )
    except DeploymentError as exc:
        typer.echo(f"Deployment failed: {exc}", err=True)
        raise typer.Exit(1)
    except Exception as exc:
        typer.echo(f"Unexpected error: {exc}", err=True)
        logger.exception("deploy command failed")
        raise typer.Exit(1)

    ok = result.get("success", False)
    typer.echo("")
    if ok:
        typer.echo(f"✓ Done — suite: {result.get('suite_result')} | {result.get('suite_build_url')}")
    else:
        typer.echo(
            f"✗ Pipeline finished with issues — "
            f"deploy={result.get('deploy_result')} suite={result.get('suite_result')}",
            err=True,
        )
        raise typer.Exit(1)


@app.command("status")
def deploy_status(
    ticket: str = typer.Argument(..., help="Jira ticket (PG-XXXX)"),
    run_id: Optional[str] = typer.Option(None, "--run-id", help="Specific run_id"),
):
    """Show deployment status for a Jira ticket."""
    artifact = None
    if run_id:
        artifact = load_artifact(run_id, "deployment")
    else:
        # Search recent runs for this ticket's deployment artifact
        from ..core.run_state import RUNS_DIR
        import json
        for run_dir in sorted(RUNS_DIR.iterdir(), reverse=True)[:20]:
            meta_path = run_dir / "run_meta.json"
            if not meta_path.exists():
                continue
            meta = json.loads(meta_path.read_text())
            if meta.get("ticket_id") == ticket:
                dep = run_dir / "deployment.json"
                if dep.exists():
                    artifact = json.loads(dep.read_text())
                    break

    if not artifact:
        typer.echo(f"No deployment artifact found for {ticket}", err=True)
        raise typer.Exit(1)

    typer.echo(f"Deployment — {ticket}")
    typer.echo(f"  Service:           {artifact.get('service')}")
    typer.echo(f"  Environment:       {artifact.get('environment')}")
    typer.echo(f"  Service branch:    {artifact.get('service_branch')}")
    typer.echo(f"  Pipeline status:   {artifact.get('pipeline_status')}")
    typer.echo(f"  Deploy result:     {artifact.get('deploy_result')}")
    typer.echo(f"  Suite result:      {artifact.get('suite_result')}")
    if artifact.get("suite_build_url"):
        typer.echo(f"  Suite URL:         {artifact['suite_build_url']}")
    if artifact.get("error"):
        typer.echo(f"  Error:             {artifact['error']}", err=True)


# ── helpers ───────────────────────────────────────────────────────────────────


def _build_from_artifacts(
    jira_id: str,
    run_id: Optional[str],
    env: Optional[str],
    test_branch: Optional[str],
    suite: Optional[str],
    jcfg: dict,
) -> Optional[DeploymentPayload]:
    """Build DeploymentPayload from QACopilot run artifacts for a ticket."""
    from ..core.run_state import RUNS_DIR
    import json

    def _find_run_dir():
        if run_id:
            p = RUNS_DIR / run_id
            return p if p.exists() else None
        for run_dir in sorted(RUNS_DIR.iterdir(), reverse=True)[:30]:
            meta_path = run_dir / "run_meta.json"
            if not meta_path.exists():
                continue
            meta = json.loads(meta_path.read_text())
            if meta.get("ticket_id") == jira_id:
                return run_dir
        return None

    run_dir = _find_run_dir()
    if run_dir is None:
        return None

    rid = run_dir.name
    scaffold_art = load_artifact(rid, "scaffold") or {}
    jira_art = load_artifact(rid, "jira") or {}

    pr_url = scaffold_art.get("pr_url", "")
    if not pr_url:
        return None

    xml_path = scaffold_art.get("xml_path", "")
    suite_xml = ""
    if suite:
        suite_xml = f"temp/{suite}" if "/" not in suite else suite
    elif xml_path:
        normalized = xml_path.replace("\\", "/")
        idx = normalized.find("testsuite/")
        if idx != -1:
            suite_xml = normalized[idx + len("testsuite/"):]
        else:
            import os
            suite_xml = f"temp/{os.path.basename(xml_path)}"

    # Service: prefer pre-transformed name from jira artifact, else transform components[0]
    svc = jira_art.get("service", "")
    if not svc:
        raw = (jira_art.get("components") or [None])[0] or ""
        svc = raw.lower().replace(" ", "-") if raw else ""

    from ..core import pgp_git_client as pgp_git
    parser = DeploymentParser()
    return DeploymentPayload(
        service=svc,
        environment=(env or jcfg.get("default_environment", "qa12")).lower(),
        service_branch=jira_art.get("branch", ""),
        automation_branch=(test_branch or pgp_git.branch_name_for(jira_id)),
        suite_xml=parser._normalise_xml(suite_xml),
        jira_id=jira_id,
        correlation_id=rid,
    )


@app.callback(invoke_without_command=True)
def deploy(
    ctx: typer.Context,
    ticket_or_nlp: Optional[str] = typer.Argument(None),
    service: Optional[str] = typer.Option(None, "--service"),
    env: Optional[str] = typer.Option(None, "--env", "-e"),
    branch: Optional[str] = typer.Option(None, "--branch"),
    test_branch: Optional[str] = typer.Option(None, "--test-branch"),
    suite: Optional[str] = typer.Option(None, "--suite"),
    run_id: Optional[str] = typer.Option(None, "--run-id"),
):
    """Trigger Jenkins deployment and suite execution.

    Shorthand: python main.py deploy PG-2157 [--env qa12]
    Full:      python main.py deploy run PG-2157 [--env qa12]
    """
    if ctx.invoked_subcommand is not None:
        return
    if ticket_or_nlp is None:
        typer.echo(ctx.get_help())
        raise typer.Exit(0)
    deploy_run(ticket_or_nlp, service, env, branch, test_branch, suite, run_id)
