#!/usr/bin/env python3
"""
Internal helper — run with JenkinsMCP venv Python.

Called by automate.py as a subprocess:
    <jenkins-venv-python> _jenkins_pipeline_run.py \
        --profile qa12 \
        --dev-branch feature/PG-2157 \
        --service merchant-status \
        --automation-branch PG-2157-branch

Prints JSON status to stdout on completion.
All other logging goes to stderr so automate.py can capture stdout cleanly.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

JENKINS_AGENT_DIR = Path(__file__).parent.parent.parent / "JenkinsMCP" / "jenkins-agent"
sys.path.insert(0, str(JENKINS_AGENT_DIR))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", required=True)
    parser.add_argument("--dev-branch", required=True)
    parser.add_argument("--service", nargs="*", default=[])
    parser.add_argument("--no-deploy", action="store_true", help="Skip deploy — run tests only")
    parser.add_argument("--automation-branch")
    parser.add_argument("--xml-suite", help="SuiteFileName override for PGP_OnDemand_Regression")
    parser.add_argument("--no-tests", action="store_true", help="Skip test phase — deploy only")
    args = parser.parse_args()

    from config import AppConfig          # type: ignore[import]
    from jenkins_client import JenkinsClient  # type: ignore[import]
    from cascade_rules import build_cascade_rules  # type: ignore[import]
    from pipeline import PipelineManager  # type: ignore[import]
    from store import RunStore            # type: ignore[import]

    cfg = AppConfig()
    errors = cfg.jenkins.validate()
    if errors:
        print(json.dumps({"error": f"Jenkins config errors: {errors}"}))
        sys.exit(1)

    client = JenkinsClient(cfg.jenkins)
    cascade = build_cascade_rules(cfg.safety.aws_account_id if cfg.safety else "")
    store = RunStore(db_path=JENKINS_AGENT_DIR / "runs.db")
    pm = PipelineManager(client, cascade, store=store)

    effective_test_branch = args.automation_branch or args.dev_branch
    run_tests = not args.no_tests

    test_params: dict = {}
    if args.xml_suite:
        test_params["SuiteFileName"] = args.xml_suite

    result = pm.start(
        profile=args.profile,
        branch=args.dev_branch,
        pre_deploy=[] if args.no_deploy else args.service,
        run_tests=run_tests,
        test_branch=effective_test_branch if run_tests else None,
        test_params=test_params or None,
    )

    run_id = result["run_id"]
    print(f"  pipeline run_id:  {run_id}", file=sys.stderr)
    print(f"  mode:             {result.get('mode', '')}", file=sys.stderr)
    print(file=sys.stderr)

    last_phase = None
    while True:
        status = pm.get_status(run_id)
        phase = status.get("current_phase", "")
        overall = status.get("status", "RUNNING")

        if phase != last_phase:
            print(f"  [{overall:8}]  {phase}", file=sys.stderr)
            last_phase = phase

        if overall != "RUNNING":
            break

        time.sleep(15)

    final = pm.get_status(run_id)
    # Write JSON result to stdout for automate.py to parse
    print(json.dumps(final))


if __name__ == "__main__":
    main()
