"""Tests for TA doc, automation scaffold skip, and post-execution hooks."""
from __future__ import annotations

from unittest.mock import MagicMock, patch


def test_should_skip_automation_scaffold_case_insensitive():
    from qacopilot.core.config import should_skip_automation_scaffold

    with patch("qacopilot.core.config.get_automation_scaffold_skip_config") as mock_cfg:
        mock_cfg.return_value = (True, ["Coft", "Settlement", "Accounting"])
        skip, reason = should_skip_automation_scaffold(["COFT"])
        assert skip is True
        assert "COFT" in reason

        skip2, _ = should_skip_automation_scaffold(["settlement"])
        assert skip2 is True

        skip3, _ = should_skip_automation_scaffold(["Insta"])
        assert skip3 is False


def test_should_skip_automation_scaffold_disabled():
    from qacopilot.core.config import should_skip_automation_scaffold

    with patch("qacopilot.core.config.get_automation_scaffold_skip_config") as mock_cfg:
        mock_cfg.return_value = (False, ["Coft"])
        skip, reason = should_skip_automation_scaffold(["COFT"])
        assert skip is False
        assert reason == ""


@patch("qacopilot.integrations.ta_doc_client.requests.post")
def test_generate_ta_doc_success(mock_post):
    from qacopilot.integrations.ta_doc_client import generate_ta_doc

    mock_resp = MagicMock()
    mock_resp.ok = True
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"status": "ok"}
    mock_post.return_value = mock_resp

    with patch("qacopilot.integrations.ta_doc_client.get_ta_doc_config") as mock_cfg:
        mock_cfg.return_value = {
            "enabled": True,
            "url": "https://example.test/v1/ta/generate",
            "confluence_path": "https://paytmpayments.atlassian.net/wiki/spaces/PG2/",
            "post_jira_comment": True,
        }
        result = generate_ta_doc("PG-6112")

    assert result["success"] is True
    mock_post.assert_called_once()
    body = mock_post.call_args.kwargs["json"]
    assert body["jira_key"] == "PG-6112"
    assert body["post_jira_comment"] is True


@patch("qacopilot.integrations.ta_doc_client.requests.post")
def test_generate_ta_doc_failure_non_fatal(mock_post):
    from qacopilot.integrations.ta_doc_client import generate_ta_doc

    mock_resp = MagicMock()
    mock_resp.ok = False
    mock_resp.status_code = 500
    mock_resp.text = "internal error"
    mock_resp.json.side_effect = ValueError("not json")
    mock_post.return_value = mock_resp

    with patch("qacopilot.integrations.ta_doc_client.get_ta_doc_config") as mock_cfg:
        mock_cfg.return_value = {"enabled": True, "url": "https://example.test/v1/ta/generate"}
        result = generate_ta_doc("PG-6112")

    assert result["success"] is False
    assert "HTTP 500" in result["error"]


def test_post_execution_hook_placeholder():
    from qacopilot.hooks.post_execution import run_post_execution_hooks

    result = run_post_execution_hooks(run_id="", jira_id="PG-6112", status="completed")
    assert result["placeholder"] is True
    assert result["debug_request"]["available"] is False


def test_normalize_suite_xml_for_jenkins():
    from qacopilot.core.config import normalize_suite_xml_for_jenkins

    assert normalize_suite_xml_for_jenkins("COFT-Sanity.xml", "coft-center") == "COFT-Sanity.xml"
    assert normalize_suite_xml_for_jenkins("PG-6112.xml", "insta") == "temp/PG-6112.xml"
    assert normalize_suite_xml_for_jenkins("Passed_Suites/sanity.xml", "insta") == "Passed_Suites/sanity.xml"


def test_resolve_regression_sanity_suite_component_map():
    from qacopilot.core.config import resolve_regression_sanity_suite

    with patch("qacopilot.core.config.load_integrations_config") as mock_cfg:
        mock_cfg.return_value = {
            "automation_scaffold": {
                "component_sanity_suites": {"Coft": "COFT-Sanity.xml"},
                "default_sanity_suite": "sanity.xml",
            }
        }
        assert resolve_regression_sanity_suite("coft-center", components=["COFT"]) == "COFT-Sanity.xml"
        assert resolve_regression_sanity_suite("unknown", components=["Other"]) == "sanity.xml"


def test_build_sanity_only_deployment_payload():
    from qacopilot.events.schema import QACopilotEvent
    from qacopilot.workers.deploy_helpers import build_sanity_only_deployment_payload

    event = QACopilotEvent(
        event_id="e1",
        event_type="config.pr.merged",
        run_id="run-12345678",
        jira_id="PG-6112",
        service="coft-center",
        stage="deployment",
        payload={"skip_automation_scaffold": True, "skipped": True},
        metadata={"environment": "ite"},
    )

    with patch("qacopilot.workers.deploy_helpers.load_artifact") as mock_art, patch(
        "qacopilot.workers.deploy_helpers.get_automation_base_branch", return_value="CoftServiceMaster"
    ), patch(
        "qacopilot.workers.deploy_helpers.resolve_regression_sanity_suite",
        return_value="COFT-Sanity.xml",
    ), patch(
        "qacopilot.workers.deploy_helpers.get_jenkinsmcp_service", return_value="coft"
    ):
        mock_art.return_value = {
            "branch": "feature/coft-fix",
            "components": ["COFT"],
        }
        payload, err = build_sanity_only_deployment_payload(event, event.payload)

    assert err == ""
    assert payload is not None
    assert payload.service_branch == "feature/coft-fix"
    assert payload.automation_branch == "CoftServiceMaster"
    assert payload.suite_xml == "COFT-Sanity.xml"
    assert payload.environment == "ite"
