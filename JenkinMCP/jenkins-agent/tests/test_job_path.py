"""Tests for JenkinsClient._job_path conversion."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jenkins_client import JenkinsClient


class TestJobPath:
    def test_simple_job(self):
        assert JenkinsClient._job_path("my-job") == "job/my-job"

    def test_folder_job(self):
        result = JenkinsClient._job_path("Preprod-BnR/Deploy-theia-service-e2e")
        assert result == "job/Preprod-BnR/job/Deploy-theia-service-e2e"

    def test_deeply_nested(self):
        result = JenkinsClient._job_path("A/B/C/my-job")
        assert result == "job/A/job/B/job/C/job/my-job"

    def test_single_segment(self):
        assert JenkinsClient._job_path("deploy") == "job/deploy"
