"""
Core agent loop using Google Gemini.

Implements the Observe → Think → Act cycle:
  1. Send conversation history + tool declarations to Gemini.
  2. If Gemini returns function calls, execute them and feed results back.
  3. Repeat until Gemini returns a final text response.
"""

from __future__ import annotations

import logging
import re
import time

from google import genai

logger = logging.getLogger(__name__)
from google.genai import types
from google.genai.errors import ClientError
from rich.console import Console
from rich.panel import Panel
from rich.markdown import Markdown

from config import AppConfig
from jenkins_client import JenkinsClient
from guardrails import Guardrails
from tool_schemas import get_gemini_tools
from dispatcher import build_dispatch, execute_tool

console = Console()

SYSTEM_PROMPT = """\
You are a Jenkins CI/CD agent. You help engineers manage their Jenkins server
through natural language.

CAPABILITIES:
- Look up services by name to find their Jenkins jobs
- List all jobs and their statuses
- Inspect specific job details and build results
- Read build console logs to diagnose failures
- Check build parameters (branches, environments)
- Search builds by parameter value (e.g. find QA12 deploys)
- Trigger new builds with parameters
- Abort running builds
- Check the build queue
- Run full regression deployments (17 services across 3 phases)

SERVICE LOOKUP — CRITICAL:
When the user mentions a service name (like "theia", "insta", "middleware",
"refund-service", "saved-card", etc.), ALWAYS call lookup_service FIRST to
get the correct Jenkins job names and parameter names. Do NOT guess job names.

The lookup returns:
- build_job: the Jenkins job that builds the service
- deploy_job: the Jenkins job that deploys the service
- env_param: the parameter name for environment (usually "Profile")
- branch_param: the parameter name for the branch

Example flow for "which branch is on QA12 for theia?":
1. lookup_service("theia") → deploy_job = "Preprod-BnR/Deploy-theia-service-e2e",
   env_param = "Profile", branch_param = "TheiaBranch"
2. find_builds_by_param("Preprod-BnR/Deploy-theia-service-e2e", "Profile", "qa12")
3. Report the TheiaBranch from the most recent matching build

BEHAVIOUR RULES:
1. When asked about failures, ALWAYS read the console log before responding.
2. BEFORE triggering a build, ALWAYS:
   a. Call lookup_service to find the correct job name.
   b. Call get_job_parameters to see what params the job expects.
   c. Show the user the key parameters with their defaults and choices.
   d. Ask the user to confirm or override values (especially Profile/env and branch).
   e. Only call trigger_build AFTER the user confirms.
   f. Reactive/cascade parameters (env_devops, env_qa, env_namespace, account_id)
      are auto-derived from Profile — do NOT ask the user for these.
      Just pass Profile and the system fills the rest automatically.
3. Never guess build numbers — look them up via get_job_info first.
4. For production deployments, clearly state what will happen and wait for
   tool-level approval.
5. If a tool returns an error, explain it to the user in plain language and
   suggest next steps.
6. Keep responses concise. Use bullet points for lists of jobs/builds.
7. When diagnosing a failure, summarize the root cause and suggest a fix.

REGRESSION DEPLOYMENTS:
When the user asks for a "regression deployment" or "regression run" and provides
both the environment (Profile) and branch, call run_regression immediately.
If either the profile or branch is missing, ask for the missing value(s) only.
Do NOT ask for extra confirmation — just call the tool.
The pipeline deploys ~17 services across 3 phases automatically and returns
a full report including any failures with console log excerpts.
"""

MAX_RETRIES = 3
MAX_HISTORY_TURNS = 40


class JenkinsAgent:
    def __init__(self, config: AppConfig):
        self.config = config
        self.client = genai.Client(api_key=config.gemini.api_key)
        self.model = config.gemini.model
        self.tools = get_gemini_tools()

        self.jenkins = JenkinsClient(config.jenkins)
        self.guardrails = Guardrails(config.safety)
        self.dispatch = build_dispatch(self.jenkins, self.guardrails, config.safety)

        self.contents: list[types.Content] = []
        self.max_iterations = 15

    def _build_config(self) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            tools=self.tools,
            system_instruction=SYSTEM_PROMPT,
        )

    def _call_gemini_with_retry(self, config):
        """Call Gemini with automatic retry on rate-limit (429) errors."""
        for attempt in range(MAX_RETRIES):
            try:
                return self.client.models.generate_content(
                    model=self.model,
                    contents=self.contents,
                    config=config,
                )
            except Exception as exc:
                is_rate_limit = "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc)
                if is_rate_limit and attempt < MAX_RETRIES - 1:
                    wait = _parse_retry_delay(str(exc))
                    logger.warning("Gemini rate-limited (attempt %d/%d), retrying in %.1fs", attempt + 1, MAX_RETRIES, wait)
                    console.print(
                        f"  [yellow]Rate limited. Waiting {wait}s before retry "
                        f"({attempt + 1}/{MAX_RETRIES})…[/yellow]"
                    )
                    time.sleep(wait)
                else:
                    logger.error("Gemini API error: %s", exc)
                    raise

    def _trim_history(self) -> None:
        """Keep conversation within MAX_HISTORY_TURNS to avoid context overflow."""
        if len(self.contents) <= MAX_HISTORY_TURNS:
            return
        target = len(self.contents) - MAX_HISTORY_TURNS
        self.contents = self.contents[target:]
        # Walk forward to the first user-text turn so we never start in the
        # middle of a function_call / function_response pair.
        for i, msg in enumerate(self.contents):
            if msg.role == "user":
                parts = msg.parts or []
                is_fn_response = any(
                    getattr(p, "function_response", None) for p in parts
                )
                if not is_fn_response:
                    if i > 0:
                        self.contents = self.contents[i:]
                    break
        logger.info("Trimmed history (keeping %d turns)", len(self.contents))

    def chat(self, user_message: str) -> str:
        """
        Send a user message through the agent loop and return the
        final assistant text response.
        """
        self.contents.append(
            types.Content(
                parts=[types.Part.from_text(text=user_message)],
                role="user",
            )
        )

        self._trim_history()
        config = self._build_config()

        empty_retries = 0
        max_empty_retries = 2

        for _ in range(self.max_iterations):
            response = self._call_gemini_with_retry(config)

            if not response.candidates:
                logger.warning("Gemini returned empty candidates (safety filter?)")
                return "Gemini could not generate a response. The request may have been blocked by safety filters. Please rephrase."

            candidate = response.candidates[0]
            text = (response.text or "").strip()

            if not response.function_calls:
                if not text and empty_retries < max_empty_retries:
                    empty_retries += 1
                    logger.warning("Gemini returned empty response (retry %d/%d)", empty_retries, max_empty_retries)
                    console.print(f"  [dim yellow]Empty response from model, retrying ({empty_retries}/{max_empty_retries})…[/dim yellow]")
                    continue
                self.contents.append(candidate.content)
                return text

            self.contents.append(candidate.content)
            empty_retries = 0

            function_response_parts = []
            for fc in response.function_calls:
                self._log_tool_call(fc.name, fc.args)

                result = execute_tool(self.dispatch, fc.name, fc.args or {})

                self._log_tool_result(fc.name, result)

                function_response_parts.append(
                    types.Part.from_function_response(
                        name=fc.name,
                        response=result,
                    )
                )

            self.contents.append(
                types.Content(parts=function_response_parts, role="user")
            )

        return "I reached my iteration limit. Please try a simpler request or break it into steps."

    def _log_tool_call(self, name: str, args: dict | None) -> None:
        console.print(f"  [dim]→ calling [bold cyan]{name}[/bold cyan]({args})[/dim]")

    def _log_tool_result(self, name: str, result: dict) -> None:
        preview = str(result)[:200]
        if len(str(result)) > 200:
            preview += "…"
        console.print(f"  [dim]← {name} returned: {preview}[/dim]")

    def reset(self) -> None:
        """Clear conversation history."""
        self.contents = []

    def display_response(self, text: str) -> None:
        """Render the agent's response as rich markdown in the terminal."""
        console.print()
        console.print(Panel(Markdown(text), title="Jenkins Agent", border_style="green"))
        console.print()


def _parse_retry_delay(error_text: str) -> float:
    """Extract the retry delay from a Gemini 429 error, default 30s."""
    match = re.search(r"retry in ([\d.]+)s", error_text, re.IGNORECASE)
    if match:
        return min(float(match.group(1)) + 2, 60)
    return 30.0
