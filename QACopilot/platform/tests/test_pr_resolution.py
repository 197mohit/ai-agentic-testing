"""Service PR resolution — branch lookup, repo filtering, DECLINED PRs."""
from unittest.mock import MagicMock, patch

from qacopilot.core.bitbucket_client import (
    _pick_best_pr_for_branch,
    get_bitbucket_coords_for_service,
    is_automation_pr_url,
    lookup_pr_by_branch,
    parse_cloud_pr_url,
    pr_url_belongs_to_service,
    resolve_service_pr_url,
    select_service_pr_url,
)


def test_parse_cloud_pr_url():
    url = "https://bitbucket.org/ppslteam/instaproxy/pull-requests/24"
    assert parse_cloud_pr_url(url) == ("ppslteam", "instaproxy", 24)


def test_is_automation_pr_url():
    assert is_automation_pr_url("https://bitbucket.org/ppslteam/pgp_automation/pull-requests/15")
    assert not is_automation_pr_url("https://bitbucket.org/ppslteam/instaproxy/pull-requests/24")


def test_pr_url_belongs_to_service_insta():
    insta_pr = "https://bitbucket.org/ppslteam/instaproxy/pull-requests/24"
    auto_pr = "https://bitbucket.org/ppslteam/pgp_automation/pull-requests/15"
    assert pr_url_belongs_to_service(insta_pr, "insta") is True
    assert pr_url_belongs_to_service(auto_pr, "insta") is False


def test_select_service_pr_url_prefers_instaproxy():
    candidates = [
        "https://bitbucket.org/ppslteam/pgp_automation/pull-requests/15",
        "https://bitbucket.org/ppslteam/instaproxy/pull-requests/24",
    ]
    picked = select_service_pr_url(candidates, "insta")
    assert picked == candidates[1]


def test_select_service_pr_url_none_when_only_automation():
    candidates = ["https://bitbucket.org/ppslteam/pgp_automation/pull-requests/15"]
    assert select_service_pr_url(candidates, "insta") is None


def test_pick_best_pr_declined_over_wrong_branch():
    declined = {
        "id": 24,
        "state": "DECLINED",
        "source": {"branch": {"name": "feat/PG-5920"}},
        "links": {"html": {"href": "https://bitbucket.org/ppslteam/instaproxy/pull-requests/24"}},
    }
    merged_wrong_branch = {
        "id": 99,
        "state": "MERGED",
        "source": {"branch": {"name": "dev_integration_puppet"}},
    }
    best = _pick_best_pr_for_branch([merged_wrong_branch, declined], "feat/PG-5920")
    assert best is declined


def test_lookup_pr_by_branch_filters_declined_when_merged_requested():
    """DECLINED PRs are filtered out when state=MERGED is requested.

    Bitbucket sometimes returns DECLINED PRs even when queried with state=MERGED.
    _pr_matches_requested_states() must drop them so lookup_pr_by_branch returns None,
    preventing a DECLINED PR from being mistaken for a MERGED one.
    """
    declined_pr = {
        "id": 24,
        "state": "DECLINED",
        "source": {"branch": {"name": "feat/PG-5920"}},
        "links": {"html": {"href": "https://bitbucket.org/ppslteam/instaproxy/pull-requests/24"}},
    }
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {"values": [declined_pr]}

    with patch("qacopilot.core.bitbucket_client.requests.get", return_value=mock_resp):
        url = lookup_pr_by_branch(
            "ppslteam",
            "instaproxy",
            "feat/PG-5920",
            "user",
            "pass",
            states=("MERGED",),
        )
    # DECLINED must be filtered; result is None, not the DECLINED PR URL
    assert url is None


def test_resolve_service_pr_url_branch_lookup_wins():
    jira_wrong = "https://bitbucket.org/ppslteam/pgp_automation/pull-requests/15"
    svc_right = "https://bitbucket.org/ppslteam/instaproxy/pull-requests/24"
    with patch(
        "qacopilot.core.bitbucket_client.find_pr_url_for_service_branch",
        return_value=svc_right,
    ):
        assert resolve_service_pr_url("insta", "feat/PG-5920", jira_wrong) == svc_right


def test_resolve_service_pr_url_rejects_wrong_repo():
    jira_wrong = "https://bitbucket.org/ppslteam/pgp_automation/pull-requests/15"
    with patch(
        "qacopilot.core.bitbucket_client.find_pr_url_for_service_branch",
        return_value=None,
    ):
        assert resolve_service_pr_url("insta", "feat/PG-5920", jira_wrong) is None


def test_get_bitbucket_coords_clone_url_first():
    coords = get_bitbucket_coords_for_service("insta")
    assert coords[0] == ("ppslteam", "instaproxy")
