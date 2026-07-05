"""
Jenkins Agent — MCP Server.

Exposes all Jenkins tools, service registry, and regression pipeline
as an MCP (Model Context Protocol) server that any MCP-compatible
client (Cursor, Claude Desktop, VS Code, etc.) can connect to.

Run:
    python server.py                  # stdio transport (for local clients)
    python server.py --transport sse  # SSE transport (for remote clients)
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

# Ensure the project root is on the path so sibling modules resolve
sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import AppConfig, SafetyConfig
from jenkins_client import JenkinsClient
from guardrails import Guardrails, GuardrailError
from cascade_rules import build_cascade_rules
from actions import JenkinsActions
from service_registry import lookup_service, list_services, SERVICES
from regression import RegressionManager, REGRESSION_PIPELINE, REGRESSION_JOBS
from codecoverage import CodeCoverageManager, UPLOADER_SERVICES, JACOCO_SERVICES
from pipeline import PipelineManager
from store import RunStore

logger = logging.getLogger(__name__)

# ── Auth Middleware ──────────────────────────────────────────────

class _BearerAuthMiddleware:
    """Pure ASGI middleware — BaseHTTPMiddleware breaks SSE streaming."""

    def __init__(self, app, token: str):
        self._app = app
        self._token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            if path not in ("/health", "/tools", "/ui"):
                headers = dict(scope.get("headers", []))
                auth = headers.get(b"authorization", b"").decode()
                if auth != f"Bearer {self._token}":
                    resp = Response(
                        content='{"error":"Unauthorized"}',
                        status_code=401,
                        media_type="application/json",
                    )
                    await resp(scope, receive, send)
                    return
        await self._app(scope, receive, send)


# ── Bootstrap ────────────────────────────────────────────────────

cfg = AppConfig()
client = JenkinsClient(cfg.jenkins)

def _mcp_approval(job_name: str, params: dict | None) -> bool:
    """In MCP mode, protected jobs are auto-denied (no terminal for input)."""
    logger.warning("Auto-denying approval for protected job '%s' (MCP mode — no terminal)", job_name)
    return False

guardrails = Guardrails(cfg.safety, approval_fn=_mcp_approval)
cascade_rules = build_cascade_rules(cfg.safety.aws_account_id if cfg.safety else "")
actions = JenkinsActions(client, guardrails, cascade_rules)
run_store = RunStore()
regression_manager = RegressionManager(client, cascade_rules, store=run_store)
cc_manager = CodeCoverageManager(client, store=run_store)
pipeline_manager = PipelineManager(client, cascade_rules, store=run_store)

# ── MCP Server ───────────────────────────────────────────────────

mcp = FastMCP(
    "jenkins-agent",
    instructions=(
        "Jenkins CI/CD assistant. Use these tools to list jobs, check builds, "
        "trigger deployments, diagnose failures, and run regression pipelines. "
        "When a user mentions a service by name (e.g. 'theia', 'insta'), always "
        "call lookup_service first to resolve it to a Jenkins job path.\n\n"
        "CodeCoverage workflow: When the user asks to run codecoverage for a branch, "
        "follow the 3-step workflow — (1) get parameters and ask user to confirm, "
        "then start_codecoverage, (2) after success ask user to proceed with uploader, "
        "(3) after success ask user to proceed with Jacoco comparison. "
        "Always poll get_codecoverage_status between steps."
    ),
    host=cfg.server.host,
    port=cfg.server.port,
)


# ── Tools: Read operations ───────────────────────────────────────

@mcp.tool()
def list_jobs() -> list[dict]:
    """
    List all Jenkins jobs with their current status and latest build info.
    Recursively lists jobs inside folders with full paths like 'FolderA/job-name'.
    """
    return client.list_jobs()


@mcp.tool()
def get_job_info(job_name: str) -> dict:
    """
    Get detailed information about a specific Jenkins job including last
    successful/failed builds, health report, and queue status.
    Supports folder paths like 'Preprod-BnR/Deploy-theia-service-e2e'.
    """
    return client.get_job_info(job_name)


@mcp.tool()
def get_job_parameters(job_name: str) -> list[dict]:
    """
    Get parameter definitions for a Jenkins job — names, types, defaults, choices.
    Always call this before trigger_build to know which parameters are required.
    """
    return client.get_job_parameters(job_name)


@mcp.tool()
def get_build_status(job_name: str, build_number: int) -> dict:
    """
    Check the result and duration of a specific build number for a job.
    Supports folder paths like 'FolderName/job-name'.
    """
    return client.get_build_status(job_name, build_number)


@mcp.tool()
def get_build_params(job_name: str, build_number: int) -> dict:
    """
    Get the parameters (branch, environment, etc.) and the triggering user for a specific build.
    Use this to check what was deployed, which branch was used, and who triggered it.
    """
    return client.get_build_params(job_name, build_number)


@mcp.tool()
def get_console_log(job_name: str, build_number: int) -> str:
    """
    Retrieve the console output of a build. Essential for diagnosing failures.
    Returns the last ~3000 characters of output.
    """
    return client.get_console_log(job_name, build_number)


@mcp.tool()
def find_builds_by_param(job_name: str, param_name: str, param_value: str) -> list[dict]:
    """
    Search recent builds to find ones where a parameter matches a value.
    Perfect for 'which branch was deployed to QA12?' — search Profile=qa12.
    """
    return client.find_builds_by_param(job_name, param_name, param_value)


@mcp.tool()
def get_queue_info() -> list[dict]:
    """List items currently waiting in the Jenkins build queue."""
    return client.get_queue_info()


# ── Tools: Service registry ──────────────────────────────────────

@mcp.tool()
def lookup_service_tool(service_name: str) -> dict:
    """
    Look up a service by name to get its Jenkins job mappings.
    Returns the build job, deploy job, and parameter names for environment/branch.
    ALWAYS call this first when a user mentions a service like 'theia', 'insta', etc.
    """
    return lookup_service({"service_name": service_name})


@mcp.tool()
def list_services_tool() -> dict:
    """List all known services and their Jenkins job mappings."""
    return list_services({})


# ── Tools: Write operations (guarded) ────────────────────────────

@mcp.tool()
def deploy_service(component_name: str, branch_name: str, environment: str) -> dict:
    """
    Deploy a named service to a given environment using a specific branch.

    This is the single-call deployment tool — no prior lookup needed.

    Steps performed internally:
      1. Resolve component_name → Jenkins deploy_job, env_param, branch_param
         (via services.json — 39 services known)
      2. Build params: {env_param: environment, branch_param: branch_name}
      3. Auto-fill cascade params (env_devops, env_qa, env_namespace, account_id)
      4. Pass through guardrails (allowlist, rate limit, protected-job approval)
      5. POST to Jenkins buildWithParameters

    Examples:
      deploy_service("theia", "hotfix/payment-fix", "qa12")
      deploy_service("mapping-service", "dev_integration", "ite")
      deploy_service("insta", "RU_2_Feb_2026", "qa15")

    Returns the queued build info dict, or an error dict if the service
    is unknown or guardrails block the trigger.
    """
    svc = lookup_service({"service_name": component_name})
    if "error" in svc:
        return svc

    deploy_job   = svc.get("deploy_job")
    env_param    = svc.get("env_param", "Profile")
    branch_param = svc.get("branch_param")

    if not deploy_job:
        return {"error": f"Service '{component_name}' has no deploy_job configured"}
    if not branch_param:
        return {"error": f"Service '{component_name}' has no branch_param configured"}

    params = {env_param: environment, branch_param: branch_name}
    return actions.trigger_build(deploy_job, params)


@mcp.tool()
def trigger_build(job_name: str, params: dict | None = None) -> dict:
    """
    Trigger a new Jenkins build with optional parameters.
    Guarded by allowlist, rate limit, and approval for protected jobs.
    Supports folder paths like 'FolderName/job-name'.
    """
    return actions.trigger_build(job_name, params or {})


@mcp.tool()
def abort_build(job_name: str, build_number: int) -> dict:
    """
    Abort/stop a currently running Jenkins build.
    Guarded by allowlist and approval for protected jobs.
    """
    return actions.abort_build(job_name, build_number)


@mcp.tool()
def run_regression(profile: str, branch: str) -> dict:
    """
    Start a full regression deployment pipeline in the background.
    Returns immediately with a run_id — the server stays responsive.
    Use get_regression_status(run_id) to poll for live progress.
    Deploys 17 services across 3 phases with parallel and sequential execution.
    """
    guardrails.authorize_trigger(
        f"REGRESSION:{profile}", {"profile": profile, "branch": branch}
    )
    return regression_manager.start(profile, branch)


@mcp.tool()
def get_regression_status(run_id: str) -> dict:
    """
    Get live progress of a background regression deployment.
    Shows current phase, current job, completed jobs with results,
    and the full report once finished.
    Call this periodically after run_regression to track progress.
    """
    return regression_manager.get_status(run_id)


@mcp.tool()
def list_regression_runs() -> list[dict]:
    """
    List all regression runs (active and completed) with their status.
    Use this to find run_ids for get_regression_status.
    """
    return regression_manager.list_runs()


# ── Tools: Pipeline (deploy + regression + test) ─────────────────

@mcp.tool()
def run_pipeline(
    profile: str,
    branch: str,
    pre_deploy: list[str] | None = None,
    run_tests: bool = True,
    test_job: str = "pgp-ondemand-regression",
    test_branch: str | None = None,
    test_params: dict | None = None,
) -> dict:
    """
    Run a full deploy + test pipeline in the background. Two modes:

    Mode A — pre_deploy given (e.g. ["theia", "mapping-service"]):
      1. Deploy ONLY those services in parallel (monitored)
      2. Any failure → ABORT immediately, no tests run
      3. All SUCCESS → run test job

    Mode B — pre_deploy empty or not provided:
      1. Full regression deployment (17 services, 3 phases)
      2. All SUCCESS → run test job
      3. Any failure → skip tests

    Parameters:
      profile     — target environment: "qa8", "qa12", "ite", etc.
      branch      — branch for all service deployments
      pre_deploy  — list of service names to deploy first (empty = full regression)
      run_tests   — set False to skip test execution (deploy only)
      test_job    — service name or job name for test execution
                    (default: "pgp-ondemand-regression")
      test_branch — branch for test job (default: same as branch)
                    Set this when test code lives on a different branch than services.
      test_params — extra parameters for the test job, e.g.:
                    {"SuiteFileName": "merchantstatus.xml"}
                    {"SuiteFileName": "smoke_suite/smoke.xml", "TEST_CASE_RETRY_COUNT": "1"}

    Returns immediately with run_id. Use get_pipeline_status(run_id) to poll.

    Examples:
      run_pipeline("qa12", "RU_2_Feb_2026")
      run_pipeline("qa12", "RU_2_Feb_2026", pre_deploy=["theia"])
      run_pipeline("qa12", "RU_2_Feb_2026", pre_deploy=["theia"], test_branch="master")
      run_pipeline("qa12", "RU_2_Feb_2026", test_params={"SuiteFileName": "merchantstatus.xml"})
    """
    return pipeline_manager.start(profile, branch, pre_deploy, run_tests, test_job, test_branch, test_params)


@mcp.tool()
def get_pipeline_status(run_id: str) -> dict:
    """
    Get live progress of a background pipeline run.
    Shows current phase, deploy results, regression jobs, and test result.
    Poll this after run_pipeline to track progress.
    """
    return pipeline_manager.get_status(run_id)


@mcp.tool()
def list_pipeline_runs() -> list[dict]:
    """
    List all pipeline runs (active and completed) with their status and mode.
    Use this to find run_ids for get_pipeline_status.
    """
    return pipeline_manager.list_runs()


# ── Tools: CodeCoverage workflow ──────────────────────────────────

@mcp.tool()
def start_codecoverage(params: dict) -> dict:
    """
    Step 1 of CodeCoverage workflow: trigger the CodeCoverage job in background.
    Pass the branch parameters (TheiaBranch, InstaBranch, etc.).
    Before triggering, automatically saves the LAST SUCCESSFUL build date
    (used as LRD in Step 3).
    Returns a run_id to track all 3 steps.

    Before calling, get_job_parameters('Preprod-BnR/CodeCoverage') to show
    the user what parameters are available and let them customize values.
    """
    return cc_manager.start_step1(params)


@mcp.tool()
def start_codecoverage_uploader(
    run_id: str,
    date: str | None = None,
    executed_on: str = "CodeCoverage",
) -> dict:
    """
    Step 2 of CodeCoverage workflow: run PGP_CodeCoverage_Uploader for all 11
    services sequentially (Communication-Gateway, InstaProxy, Mapping-Service, etc.).
    Requires Step 1 to be SUCCESS. Ask user before calling.
    date defaults to today's date (YYYY/MM/DD format).
    """
    return cc_manager.start_step2(run_id, date, executed_on)


@mcp.tool()
def start_jacoco_comparison(run_id: str) -> dict:
    """
    Step 3 of CodeCoverage workflow: run PGP_JacocoReportComparison for all 10
    services sequentially. LRD is automatically set to the last successful
    CodeCoverage build date that was saved before Step 1 ran.
    Requires Step 2 to be SUCCESS. Ask user before calling.
    """
    return cc_manager.start_step3(run_id)


@mcp.tool()
def get_codecoverage_status(run_id: str) -> dict:
    """
    Get live progress of a CodeCoverage workflow run.
    Shows status of all 3 steps, current service being processed,
    per-service results, and the saved completion date.
    """
    return cc_manager.get_status(run_id)


@mcp.tool()
def list_codecoverage_runs() -> list[dict]:
    """List all CodeCoverage workflow runs with their step statuses."""
    return cc_manager.list_runs()


# ── Resources ────────────────────────────────────────────────────

@mcp.resource("jenkins://services")
def services_resource() -> str:
    """Service-to-Jenkins-job mapping registry (all known services)."""
    return json.dumps(SERVICES, indent=2)


@mcp.resource("jenkins://regression/pipeline")
def regression_pipeline_resource() -> str:
    """Regression pipeline definition — phases, chains, and job ordering."""
    return json.dumps(REGRESSION_PIPELINE, indent=2)


@mcp.resource("jenkins://regression/jobs")
def regression_jobs_resource() -> str:
    """Regression job configuration — labels, branch params, and fixed params."""
    return json.dumps(REGRESSION_JOBS, indent=2)


# ── Prompts ──────────────────────────────────────────────────────

@mcp.prompt()
def regression_deploy(profile: str, branch: str) -> str:
    """Pre-built prompt for running a regression deployment."""
    return (
        f"Run a full regression deployment on environment '{profile}' "
        f"with branch '{branch}'. Deploy all 17 services across 3 phases. "
        f"Report any failures with their console log diagnosis."
    )


@mcp.prompt()
def check_deployment(service: str, environment: str) -> str:
    """Pre-built prompt to check which branch is deployed."""
    return (
        f"Which branch is currently deployed for the service '{service}' "
        f"on the '{environment}' environment? "
        f"First lookup the service, then search recent builds for Profile={environment}."
    )


@mcp.prompt()
def codecoverage_workflow(branch: str) -> str:
    """Pre-built prompt to run the full 3-step CodeCoverage workflow."""
    return (
        f"Run the CodeCoverage workflow for branch '{branch}'.\n\n"
        f"Step 1: Call get_job_parameters('Preprod-BnR/CodeCoverage') to get parameters. "
        f"Set all branch parameters to '{branch}' and show the user the full parameter "
        f"list for confirmation. Once confirmed, call start_codecoverage with the params.\n\n"
        f"Step 2: After Step 1 succeeds, ask the user if they want to proceed with "
        f"CodeCoverage Uploader. If yes, call start_codecoverage_uploader.\n\n"
        f"Step 3: After Step 2 succeeds, ask the user if they want to run "
        f"JacocoReportComparison. If yes, call start_jacoco_comparison (LRD is auto-set).\n\n"
        f"Poll get_codecoverage_status after each step to track progress."
    )


@mcp.prompt()
def diagnose_failure(job_name: str, build_number: int) -> str:
    """Pre-built prompt to diagnose a build failure."""
    return (
        f"The build #{build_number} of job '{job_name}' has failed. "
        f"Get the build status, then read the console log, and diagnose "
        f"the root cause. Suggest a fix."
    )


# ── Health endpoint ──────────────────────────────────────────────

@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> JSONResponse:
    """Liveness check — public, no auth required."""
    ok = client.ping()
    return JSONResponse(
        {
            "status": "ok" if ok else "degraded",
            "jenkins": "reachable" if ok else "unreachable",
            "transport": cfg.server.transport,
        },
        status_code=200 if ok else 503,
    )


# ── Tools REST endpoint ──────────────────────────────────────────

@mcp.custom_route("/tools", methods=["GET"])
async def list_tools_api(request: Request) -> JSONResponse:
    """Return all registered MCP tools as JSON. Public — no auth required."""
    tools = await mcp.list_tools()
    return JSONResponse([
        {
            "name": t.name,
            "description": (t.description or "").strip(),
            "inputSchema": t.inputSchema,
        }
        for t in tools
    ])


# ── UI dashboard ─────────────────────────────────────────────────

_CATEGORY_MAP = {
    "list_jobs": "Read", "get_job_info": "Read", "get_job_parameters": "Read",
    "get_build_status": "Read", "get_build_params": "Read", "get_console_log": "Read",
    "find_builds_by_param": "Read", "get_queue_info": "Read",
    "lookup_service_tool": "Registry", "list_services_tool": "Registry",
    "trigger_build": "Write", "abort_build": "Write",
    "run_regression": "Regression", "get_regression_status": "Regression",
    "list_regression_runs": "Regression",
    "run_pipeline": "Pipeline", "get_pipeline_status": "Pipeline",
    "list_pipeline_runs": "Pipeline",
    "start_codecoverage": "CodeCoverage", "start_codecoverage_uploader": "CodeCoverage",
    "start_jacoco_comparison": "CodeCoverage", "get_codecoverage_status": "CodeCoverage",
    "list_codecoverage_runs": "CodeCoverage",
}

_UI_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Jenkins MCP — Tools</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#0f1117;color:#e2e8f0;min-height:100vh}
  header{background:#1a1d27;border-bottom:1px solid #2d3148;padding:18px 32px;display:flex;align-items:center;gap:16px}
  header h1{font-size:20px;font-weight:600;color:#f8fafc}
  header span{font-size:13px;color:#64748b;margin-left:auto}
  .badge{display:inline-block;font-size:11px;font-weight:600;padding:2px 8px;border-radius:4px;letter-spacing:.4px}
  .badge-read{background:#1e3a5f;color:#60a5fa}
  .badge-registry{background:#1a3a2a;color:#4ade80}
  .badge-write{background:#3a1e1e;color:#f87171}
  .badge-regression{background:#2d1b6e;color:#a78bfa}
  .badge-codecoverage{background:#3a2800;color:#fb923c}
  main{max-width:1100px;margin:0 auto;padding:28px 24px}
  .controls{display:flex;gap:12px;margin-bottom:24px;flex-wrap:wrap;align-items:center}
  input[type=search]{background:#1a1d27;border:1px solid #2d3148;color:#e2e8f0;padding:8px 14px;border-radius:6px;font-size:14px;width:280px;outline:none}
  input[type=search]:focus{border-color:#4f6ef7}
  .filter-btns{display:flex;gap:6px;flex-wrap:wrap}
  .filter-btn{background:#1a1d27;border:1px solid #2d3148;color:#94a3b8;padding:5px 12px;border-radius:5px;font-size:12px;cursor:pointer;transition:all .15s}
  .filter-btn:hover,.filter-btn.active{border-color:#4f6ef7;color:#e2e8f0;background:#1e2340}
  .count{color:#64748b;font-size:13px}
  .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(480px,1fr));gap:16px}
  .card{background:#1a1d27;border:1px solid #2d3148;border-radius:8px;padding:18px;transition:border-color .15s}
  .card:hover{border-color:#4f6ef7}
  .card-header{display:flex;align-items:center;gap:10px;margin-bottom:10px}
  .card-header code{font-family:'SF Mono',Menlo,monospace;font-size:14px;color:#c4b5fd;font-weight:600}
  .desc{font-size:13px;color:#94a3b8;line-height:1.55;margin-bottom:12px}
  .params-title{font-size:11px;font-weight:600;color:#475569;text-transform:uppercase;letter-spacing:.6px;margin-bottom:6px}
  table{width:100%;border-collapse:collapse;font-size:12px}
  th{text-align:left;color:#475569;font-weight:500;padding:4px 8px;border-bottom:1px solid #1e2535}
  td{padding:4px 8px;color:#94a3b8;vertical-align:top}
  td:first-child{color:#e2e8f0;font-family:'SF Mono',Menlo,monospace;white-space:nowrap}
  td.req{color:#f87171;font-size:11px}
  .no-params{color:#475569;font-size:12px;font-style:italic}
  .hidden{display:none}
  .section-label{font-size:12px;font-weight:600;color:#475569;text-transform:uppercase;letter-spacing:.6px;margin:24px 0 12px;padding-bottom:6px;border-bottom:1px solid #2d3148}
</style>
</head>
<body>
<header>
  <h1>Jenkins MCP</h1>
  <span id="stats">Loading…</span>
</header>
<main>
  <div class="controls">
    <input type="search" id="search" placeholder="Search tools…" oninput="filter()">
    <div class="filter-btns" id="filters"></div>
    <span class="count" id="count"></span>
  </div>
  <div id="root"></div>
</main>
<script>
const COLORS={Read:'read',Registry:'registry',Write:'write',Regression:'regression',CodeCoverage:'codecoverage'};
const CAT_MAP=CATEGORY_MAP_PLACEHOLDER;
let allTools=[], activeFilter='All';

async function load(){
  const r=await fetch('/tools');
  allTools=await r.json();
  document.getElementById('stats').textContent=`${allTools.length} tools  •  MCP SSE`;
  buildFilters();
  render();
}

function buildFilters(){
  const cats=['All',...Object.keys(COLORS)];
  const el=document.getElementById('filters');
  cats.forEach(c=>{
    const b=document.createElement('button');
    b.className='filter-btn'+(c==='All'?' active':'');
    b.textContent=c==='All'?`All (${allTools.length})`:c;
    b.onclick=()=>{activeFilter=c;document.querySelectorAll('.filter-btn').forEach(x=>x.classList.remove('active'));b.classList.add('active');filter()};
    el.appendChild(b);
  });
}

function filter(){
  const q=document.getElementById('search').value.toLowerCase();
  const visible=allTools.filter(t=>{
    const matchCat=activeFilter==='All'||(CAT_MAP[t.name]||'Read')===activeFilter;
    const matchQ=!q||t.name.toLowerCase().includes(q)||t.description.toLowerCase().includes(q);
    return matchCat&&matchQ;
  });
  document.getElementById('count').textContent=visible.length===allTools.length?'':`${visible.length} shown`;
  render(visible);
}

function render(tools){
  tools=tools||allTools;
  const bycat={};
  tools.forEach(t=>{const c=CAT_MAP[t.name]||'Read';(bycat[c]=bycat[c]||[]).push(t)});
  const root=document.getElementById('root');
  root.innerHTML='';
  Object.entries(COLORS).forEach(([cat,cls])=>{
    const group=bycat[cat];
    if(!group||!group.length)return;
    const label=document.createElement('div');
    label.className='section-label';
    label.textContent=`${cat} (${group.length})`;
    root.appendChild(label);
    const grid=document.createElement('div');
    grid.className='grid';
    group.forEach(t=>{
      const props=t.inputSchema.properties||{};
      const req=t.inputSchema.required||[];
      const hasParams=Object.keys(props).length>0;
      let paramRows='';
      if(hasParams){
        paramRows=Object.entries(props).map(([k,v])=>`
          <tr>
            <td>${k}</td>
            <td>${v.type||'any'}</td>
            <td class="req">${req.includes(k)?'required':''}</td>
            <td>${v.description||v.default!==undefined?`default: ${v.default}`:''}</td>
          </tr>`).join('');
      }
      grid.innerHTML+=`
        <div class="card">
          <div class="card-header">
            <code>${t.name}</code>
            <span class="badge badge-${cls}">${cat}</span>
          </div>
          <div class="desc">${t.description||'—'}</div>
          ${hasParams?`<div class="params-title">Parameters</div>
          <table><thead><tr><th>Name</th><th>Type</th><th></th><th>Notes</th></tr></thead>
          <tbody>${paramRows}</tbody></table>`:'<div class="no-params">No parameters</div>'}
        </div>`;
    });
    root.appendChild(grid);
  });
}
load();
</script>
</body>
</html>"""


@mcp.custom_route("/runs", methods=["GET"])
async def list_runs_api(request: Request) -> JSONResponse:
    """
    Live status of all runs (pipeline + regression + codecoverage).
    Reads from in-memory managers — no RunStore init, no RUNNING→ERROR marking.
    Public — no auth required.

    Query params:
      ?type=pipeline | regression | codecoverage   (filter by type)
    """
    run_type = request.query_params.get("type")
    result = {}
    if not run_type or run_type == "pipeline":
        result["pipeline"] = pipeline_manager.list_runs()
    if not run_type or run_type == "regression":
        result["regression"] = regression_manager.list_runs()
    if not run_type or run_type == "codecoverage":
        result["codecoverage"] = cc_manager.list_runs()
    return JSONResponse(result)


@mcp.custom_route("/run-status", methods=["GET"])
async def run_status_api(request: Request) -> JSONResponse:
    """
    Live status of a specific run by run_id.
    Checks pipeline → regression → codecoverage managers (in-memory first).
    Public — no auth required.

    Query param: ?id=<run_id>

    Example: curl http://localhost:9001/run-status?id=abc123def456
    """
    run_id = request.query_params.get("id", "").strip()
    if not run_id:
        return JSONResponse({"error": "Missing query param: ?id=<run_id>"}, status_code=400)

    for manager in (pipeline_manager, regression_manager, cc_manager):
        result = manager.get_status(run_id)
        if "error" not in result:
            return JSONResponse(result)

    return JSONResponse({"error": f"No run found with id '{run_id}'"}, status_code=404)


@mcp.custom_route("/ui", methods=["GET"])
async def ui_dashboard(request: Request) -> Response:
    """Browser dashboard — shows all MCP tools with params. Public — no auth."""
    cat_json = json.dumps(_CATEGORY_MAP)
    html = _UI_HTML.replace("CATEGORY_MAP_PLACEHOLDER", cat_json)
    return Response(content=html, media_type="text/html")


# ── Entry point ──────────────────────────────────────────────────

def main():
    """Entry point for `jenkins-agent-mcp` CLI command and `uvx` execution."""
    errors = cfg.jenkins.validate()
    if errors:
        logger.error("Jenkins config errors: %s", errors)
        print(f"Config errors: {errors}", file=sys.stderr)
        sys.exit(1)

    if cfg.server.transport == "stdio":
        mcp.run()
        return

    import uvicorn

    app = mcp.sse_app()

    if cfg.server.auth_token:
        app.add_middleware(_BearerAuthMiddleware, token=cfg.server.auth_token)
        logger.info("Auth enabled — Bearer token required")
    else:
        logger.warning("Server starting WITHOUT authentication — internal use only")

    logger.info(
        "Jenkins MCP server → http://%s:%d/sse", cfg.server.host, cfg.server.port
    )
    uvicorn.run(app, host=cfg.server.host, port=cfg.server.port)


if __name__ == "__main__":
    main()
