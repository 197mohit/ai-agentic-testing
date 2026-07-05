"""DesignDocWorker — consumes jira.fetched, fetches Confluence design docs,
generates simple English test cases via LLM, saves design_doc.json artifact.

Runs in parallel with RepoWorker (both listen to jira_fetched).
The design_doc.json artifact is consumed by QAWorker before calling
ContextTestAgent.analyze() — injected into the QA plan prompt as
_design_doc_section() so the LLM understands business requirements
alongside the code diff.
"""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Tuple

from ..core.kafka_config import get_topic
from ..core.run_state import load_artifact
from ..events.schema import QACopilotEvent
from .base_worker import BaseWorker

logger = logging.getLogger(__name__)

_MAX_PAGES = 4
_PAGE_CHAR_BUDGET = 4000
_FALLBACK_CHAR_BUDGET = 2000


class DesignDocWorker(BaseWorker):
    topic_in = get_topic("jira_fetched")
    topic_out = get_topic("design_doc_done")
    stage_name = "design_doc"
    group_key = "design_doc"
    # Parallel side-effect worker — must NOT overwrite the main pipeline's run status.
    # Without this, historical jira_fetched messages consumed on fresh group start would
    # set already-completed runs back to status="running" / current_stage="design_doc".
    updates_run_status = False

    def process(self, event: QACopilotEvent) -> dict:
        jira_art = load_artifact(event.run_id, "jira")
        if not jira_art:
            logger.warning("[%s] design_doc: jira artifact not found", event.run_id[:8])
            return {"test_cases_en": "", "source_urls": [], "fallback_used": True, "component": ""}

        doc_urls: List[Dict] = jira_art.get("design_doc_urls", [])
        component: str = jira_art.get("child_component", "")
        child_desc: str = jira_art.get("description", "")
        parent_desc: str = jira_art.get("parent_description", "")

        page_contents: List[str] = []
        source_urls: List[str] = []
        if doc_urls:
            page_contents, source_urls = self._fetch_pages(
                doc_urls[:_MAX_PAGES], event.run_id[:8]
            )

        fallback_used = not page_contents
        if fallback_used:
            logger.info(
                "[%s] design_doc: no Confluence content fetched — falling back to Jira descriptions",
                event.run_id[:8],
            )

        test_cases_en = self._generate(
            page_contents=page_contents,
            component=component,
            child_desc=child_desc,
            parent_desc=parent_desc,
            fallback_used=fallback_used,
            run_prefix=event.run_id[:8],
        )

        return {
            "test_cases_en": test_cases_en,
            "source_urls": source_urls,
            "fallback_used": fallback_used,
            "component": component,
        }

    # ── Confluence fetch ────────────────────────────────────────────────────────

    def _fetch_pages(
        self, entries: List[Dict], run_prefix: str
    ) -> Tuple[List[str], List[str]]:
        import requests
        from requests.auth import HTTPBasicAuth
        from ..core.config import get_jira_url, get_jira_email, get_jira_token

        base_url = get_jira_url().rstrip("/")
        auth = HTTPBasicAuth(get_jira_email(), get_jira_token())

        contents: List[str] = []
        fetched_urls: List[str] = []

        for entry in entries:
            page_id = entry.get("page_id", "")
            label = entry.get("label", "UNLABELED")
            src_url = entry.get("url", "")
            if not page_id:
                continue
            try:
                api_url = f"{base_url}/wiki/rest/api/content/{page_id}?expand=body.view.value"
                resp = requests.get(api_url, auth=auth, timeout=20)
                resp.raise_for_status()
                html = resp.json().get("body", {}).get("view", {}).get("value", "")
                plain = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html)).strip()
                if plain:
                    contents.append(f"[{label}]\n{plain[:_PAGE_CHAR_BUDGET]}")
                    fetched_urls.append(src_url)
                    logger.info(
                        "[%s] design_doc: fetched %s page_id=%s (%d chars)",
                        run_prefix, label, page_id, len(plain),
                    )
                else:
                    logger.warning(
                        "[%s] design_doc: page_id=%s returned empty body", run_prefix, page_id
                    )
            except Exception as exc:
                logger.warning(
                    "[%s] design_doc: failed to fetch page_id=%s: %s", run_prefix, page_id, exc
                )

        return contents, fetched_urls

    # ── LLM generation ──────────────────────────────────────────────────────────

    def _generate(
        self,
        page_contents: List[str],
        component: str,
        child_desc: str,
        parent_desc: str,
        fallback_used: bool,
        run_prefix: str,
    ) -> str:
        from ..llm.router import get_provider_for_phase
        from ..llm.phases import CONTEXT_TEST_PLAN

        component_str = component or "the selected component"

        if fallback_used:
            context = (
                f"CHILD JIRA DESCRIPTION:\n{child_desc[:_FALLBACK_CHAR_BUDGET]}\n\n"
                f"PARENT JIRA DESCRIPTION:\n{parent_desc[:_FALLBACK_CHAR_BUDGET]}"
            )
            source_label = "Jira descriptions (no design docs found)"
        else:
            context = "\n\n".join(page_contents)
            source_label = "PRD/HLD/LLD/SA documents"

        prompt = (
            f"You are an SDET. Based on the {source_label} below, identify test scenarios "
            f"for the component: {component_str}.\n\n"
            f"{context}\n\n"
            f"Step 1: Identify the 5-10 most critical requirements or behaviors that MUST be "
            f"tested for {component_str}. Focus only on {component_str} — ignore unrelated flows.\n\n"
            f"Step 2: For each requirement, write one simple English sentence describing what "
            f"to verify (no code, no headers).\n\n"
            f"Output: plain numbered list only.\n"
            f"Example:\n"
            f"1. Verify that a successful payment returns TXN_SUCCESS status.\n"
            f"2. Verify that an invalid card number returns an appropriate error.\n"
        )

        try:
            llm = get_provider_for_phase(CONTEXT_TEST_PLAN)
            response = llm.complete(prompt)
            result = response.text.strip()
            logger.info(
                "[%s] design_doc: generated %d chars of test cases (fallback=%s)",
                run_prefix, len(result), fallback_used,
            )
            return result
        except Exception as exc:
            logger.warning("[%s] design_doc: LLM call failed: %s", run_prefix, exc)
            return ""


if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO)
    DesignDocWorker().run()
