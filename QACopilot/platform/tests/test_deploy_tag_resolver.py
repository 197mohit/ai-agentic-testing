"""Unit tests for deploy_tag_resolver — Argo CD image-tag needle resolution.

No live API calls; no external deps.  All tests run offline.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from qacopilot.core.deploy_tag_resolver import (
    _alternates,
    _dedupe,
    build_image_tag,
    deploy_result_details,
    deploy_result_status,
    enrich_deployment_with_image_tag,
    parse_instaproxy_tag_from_text,
    resolve_expected_image_tags,
)

# ── helpers ───────────────────────────────────────────────────────────────────

_EMPTY_K8S_CFG: dict = {"services": {}, "verification": {}}


def _k8s_cfg(service: str, **svc_overrides) -> dict:
    """Build a minimal k8s config with one service entry."""
    return {"services": {service: svc_overrides}, "verification": {}}


# ── deploy_result_status / deploy_result_details ──────────────────────────────

def test_deploy_result_status_dict():
    assert deploy_result_status({"result": "SUCCESS"}) == "SUCCESS"


def test_deploy_result_status_string():
    assert deploy_result_status("FAILURE") == "FAILURE"


def test_deploy_result_status_none_entry():
    assert deploy_result_status(None) == "UNKNOWN"


def test_deploy_result_status_missing_key():
    assert deploy_result_status({}) == "UNKNOWN"


def test_deploy_result_details_dict():
    d = {"result": "SUCCESS", "jenkins_build_number": 42}
    assert deploy_result_details(d) == d


def test_deploy_success_when_pre_deploy_entry_is_dict():
    """Regression: deploy_phase must not treat dict deploy entry as failure."""
    entry = {
        "result": "SUCCESS",
        "jenkins_deploy_job": "Preprod-BnR/middleware+checkoutjs-e2e",
        "jenkins_build_number": 5334,
    }
    deploy_result = deploy_result_status(entry)
    pipeline_status = "COMPLETED"
    assert deploy_result == "SUCCESS"
    assert pipeline_status == "COMPLETED"
    assert deploy_result in ("SUCCESS", "COMPLETED")


def test_deploy_result_details_string():
    assert deploy_result_details("SUCCESS") == {}


# ── build_image_tag ───────────────────────────────────────────────────────────

def test_build_image_tag():
    assert build_image_tag("openstackqa", 5316, 3639) == "openstackqa-5316_3639"


# ── _dedupe ───────────────────────────────────────────────────────────────────

def test_dedupe_preserves_order():
    assert _dedupe(["b", "a", "b", "c", "a"]) == ["b", "a", "c"]


def test_dedupe_strips_whitespace():
    assert _dedupe([" a ", "a", "b "]) == ["a", "b"]


def test_dedupe_removes_empty():
    assert _dedupe(["", "a", "  "]) == ["a"]


# ── _alternates ───────────────────────────────────────────────────────────────

def test_alternates_full():
    result = _alternates("prof-10_5", 10, 5)
    assert result[0] == "prof-10_5"
    assert "10_5" in result
    assert "10" in result


def test_alternates_dedupes():
    # If primary IS "10_5" then "10_5" should appear only once
    result = _alternates("10_5", 10, 5)
    assert result.count("10_5") == 1


def test_alternates_no_parent_docker():
    result = _alternates("tag", None, None)
    assert result == ["tag"]


# ── resolve_expected_image_tags ───────────────────────────────────────────────

@patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=_EMPTY_K8S_CFG)
def test_resolve_from_expected_image_tag_field(mock_cfg):
    """explicit expected_image_tag from Jenkins → highest priority."""
    details = {
        "expected_image_tag": "openstackqa-5316_3639",
        "jenkins_build_number": 5316,
        "docker_build_number": 3639,
        "profile": "openstackqa",
    }
    primary, candidates, source = resolve_expected_image_tags(
        "insta", "ite", details, ""
    )
    assert primary == "openstackqa-5316_3639"
    assert source == "jenkins_console"
    assert primary in candidates


@patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=_EMPTY_K8S_CFG)
def test_resolve_from_build_numbers(mock_cfg):
    """profile + build numbers → standard format."""
    details = {
        "profile": "openstackqa",
        "jenkins_build_number": 100,
        "docker_build_number": 7,
    }
    primary, candidates, source = resolve_expected_image_tags(
        "insta", "ite", details, ""
    )
    assert primary == "openstackqa-100_7"
    assert source == "jenkins_build_numbers"
    assert "100_7" in candidates


@patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=_EMPTY_K8S_CFG)
def test_resolve_custom_template(mock_cfg):
    """image_tag_template override in k8s.yaml."""
    cfg = _k8s_cfg("insta", image_tag_template="{profile}:{jenkins_build}.{docker_build}")
    with patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=cfg):
        details = {"profile": "qa", "jenkins_build_number": 5, "docker_build_number": 2}
        primary, _, source = resolve_expected_image_tags("insta", "ite", details)
        assert primary == "qa:5.2"
        assert source == "jenkins_build_numbers"


@patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=_EMPTY_K8S_CFG)
def test_resolve_partial_needle_no_profile(mock_cfg):
    """When profile absent: fall back to partial build-number candidates."""
    details = {"jenkins_build_number": 200, "docker_build_number": 3}
    primary, candidates, source = resolve_expected_image_tags(
        "merchant", "ite", details
    )
    assert source == "jenkins_partial"
    assert "200_3" in candidates
    assert "200" in candidates


@patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=_EMPTY_K8S_CFG)
def test_resolve_git_branch_fallback(mock_cfg):
    """No build numbers at all → fall back to git branch."""
    primary, candidates, source = resolve_expected_image_tags(
        "merchant", "ite", {}, service_branch="feat/PG-9999"
    )
    assert primary == "feat/PG-9999"
    assert source == "git_branch_fallback"


@patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=_EMPTY_K8S_CFG)
def test_resolve_no_info_returns_empty(mock_cfg):
    primary, candidates, source = resolve_expected_image_tags(
        "merchant", "ite", {}
    )
    assert primary == ""
    assert candidates == []
    assert source == "none"


# ── multi-candidate support: no overwrite ────────────────────────────────────

@patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=_EMPTY_K8S_CFG)
def test_candidates_contain_multiple_needles(mock_cfg):
    """Ensure candidates list contains at least primary + numeric fallback."""
    details = {
        "profile": "openstackqa",
        "jenkins_build_number": 321,
        "docker_build_number": 12,
    }
    primary, candidates, source = resolve_expected_image_tags(
        "insta", "ite", details
    )
    # Must have at least primary and "321_12" as fallback
    assert len(candidates) >= 2
    assert "openstackqa-321_12" in candidates
    assert "321_12" in candidates


# ── enrich_deployment_with_image_tag ─────────────────────────────────────────

@patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=_EMPTY_K8S_CFG)
def test_enrich_sets_expected_tag_fields(mock_cfg):
    result = {
        "pre_deploy_results": {
            "insta": {
                "result": "SUCCESS",
                "profile": "openstackqa",
                "jenkins_build_number": 50,
                "docker_build_number": 4,
            }
        },
        "service_branch": "",
    }
    enriched = enrich_deployment_with_image_tag(result, "insta", "ite")
    assert enriched["expected_tag"] == "openstackqa-50_4"
    assert "openstackqa-50_4" in enriched["expected_tag_candidates"]
    assert enriched["expected_tag_source"] == "jenkins_build_numbers"


@patch("qacopilot.core.deploy_tag_resolver.load_k8s_config", return_value=_EMPTY_K8S_CFG)
def test_enrich_no_pre_deploy_results(mock_cfg):
    """Missing pre_deploy_results falls through to no-info path."""
    result = {"service_branch": "main"}
    enriched = enrich_deployment_with_image_tag(result, "merchant", "ite")
    assert enriched["expected_tag"] == "main"
    assert enriched["expected_tag_source"] == "git_branch_fallback"


# ── parse_instaproxy_tag_from_text ────────────────────────────────────────────

def test_parse_instaproxy_tag_from_text_match():
    text = "Deploying instaproxy:openstackqa-5316_3639 to k8s"
    parsed = parse_instaproxy_tag_from_text(text)
    assert parsed is not None
    assert parsed["profile"] == "openstackqa"
    assert parsed["jenkins_build_number"] == 5316
    assert parsed["docker_build_number"] == 3639
    assert parsed["expected_image_tag"] == "openstackqa-5316_3639"


def test_parse_instaproxy_tag_from_text_no_match():
    assert parse_instaproxy_tag_from_text("no tag here") is None
    assert parse_instaproxy_tag_from_text("") is None
    assert parse_instaproxy_tag_from_text(None) is None


def test_parse_instaproxy_tag_case_insensitive():
    text = "INSTAPROXY:Qa-10_2"
    parsed = parse_instaproxy_tag_from_text(text)
    assert parsed is not None
    assert parsed["jenkins_build_number"] == 10
    assert parsed["docker_build_number"] == 2
