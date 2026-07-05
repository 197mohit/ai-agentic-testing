"""CLI command: workers — start and manage Kafka workers."""
from __future__ import annotations

import logging
import threading
from typing import Optional

import typer

from ..core.kafka_config import get_bootstrap_servers, get_kafka_config, is_kafka_enabled

app = typer.Typer(help="Kafka worker management (Phase 3)")

_WORKER_MAP = {
    "jira":              "qacopilot.workers.jira_worker.JiraWorker",
    "repo":              "qacopilot.workers.repo_worker.RepoWorker",
    "diff":              "qacopilot.workers.diff_worker.DiffWorker",
    "qa":                "qacopilot.workers.qa_worker.QAWorker",
    "context_barrier":   "qacopilot.workers.context_barrier_worker.ContextBarrierWorker",
    "scaffold":          "qacopilot.workers.scaffold_worker.ScaffoldWorker",
    "memory":            "qacopilot.workers.memory_worker.MemoryWorker",
    "deployment":        "qacopilot.workers.jenkins_worker.JenkinsWorker",
    "deployment_manual": "qacopilot.workers.jenkins_worker.ManualDeploymentWorker",
    # Phase 5: parallel retrieval pre-fetch (separate consumer group from "qa")
    "retrieval":         "qacopilot.workers.retrieval_enrichment_worker.RetrievalEnrichmentWorker",
    # Design doc: parallel Confluence fetch + LLM test case generation (listens to jira_fetched)
    "design_doc":        "qacopilot.workers.design_doc_worker.DesignDocWorker",
    # PR merge gate — waits for Bitbucket PR to be merged before deployment starts
    "pr_merge_wait":           "qacopilot.workers.pr_merge_wait_worker.PRMergeWaitWorker",
    # Config PR phase — raises property PRs + waits for merge before deployment
    "config_pr":               "qacopilot.workers.config_pr_worker.ConfigPRWorker",
    "config_pr_merge_wait":    "qacopilot.workers.config_pr_merge_waiter.ConfigPRMergeWaiter",
    # Deployment verification + regression gating pipeline
    "deployment_verification": "qacopilot.workers.deployment_verification_worker.DeploymentVerificationWorker",
    "regression_trigger":      "qacopilot.workers.regression_trigger_worker.RegressionTriggerWorker",
    "jira_completion":         "qacopilot.workers.jira_completion_worker.JiraCompletionWorker",
}


@app.command("start")
def start(
    worker: Optional[str] = typer.Option(
        None, "--worker", "-w",
        help=f"Specific worker to start: {', '.join(_WORKER_MAP)}. Omit to start all."
    ),
):
    """Start Kafka workers. Blocks until interrupted (Ctrl+C).

    Requires Kafka running and enabled: true in configs/kafka.yaml.
    Start Kafka: docker run -p 9092:9092 apache/kafka:3.7.0
    """
    from ..bootstrap_path import ensure_platform_path

    ensure_platform_path()

    if not is_kafka_enabled():
        typer.echo("Kafka is disabled. Set enabled: true in configs/kafka.yaml and start Kafka first.", err=True)
        typer.echo("  docker run -p 9092:9092 apache/kafka:3.7.0")
        raise typer.Exit(1)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    targets = {worker: _WORKER_MAP[worker]} if worker else _WORKER_MAP
    if worker and worker not in _WORKER_MAP:
        typer.echo(f"Unknown worker '{worker}'. Choose from: {', '.join(_WORKER_MAP)}", err=True)
        raise typer.Exit(1)

    typer.echo(f"Kafka: {get_bootstrap_servers()}")
    typer.echo(f"Starting {len(targets)} worker(s): {', '.join(targets)}\n")

    threads = []
    for name, cls_path in targets.items():
        module_path, cls_name = cls_path.rsplit(".", 1)
        import importlib
        module = importlib.import_module(module_path)
        worker_cls = getattr(module, cls_name)
        instance = worker_cls()
        t = threading.Thread(target=instance.run, daemon=True, name=f"{name}-worker")
        t.start()
        threads.append(t)
        typer.echo(f"  ✓ {name}-worker started")

    typer.echo("\nAll workers running. Press Ctrl+C to stop.\n")
    try:
        for t in threads:
            t.join()
    except KeyboardInterrupt:
        typer.echo("\nStopping workers...")


@app.command("list")
def list_workers():
    """List all available workers and their Kafka topics."""
    from ..core.kafka_config import get_topic

    typer.echo("Available workers:\n")
    topic_map = {
        "jira":              ("workflow_requested",   "jira_fetched"),
        "repo":              ("jira_fetched",         "repo_ready"),
        "diff":              ("repo_ready",           "diff_done"),
        "qa":                ("diff_done",            "qa_plan_done"),
        "scaffold":          ("qa_plan_done",         "scaffold_done"),
        "memory":                  (("deployment_completed", "deployment_failed"), "memory_updated"),
        "pr_merge_wait":           ("scaffold_done",          "pr_merged"),
        "config_pr":               ("pr_merged",              "config_pr_raised"),
        "config_pr_merge_wait":    ("config_pr_raised",       "config_pr_merged"),
        "deployment":              ("config_pr_merged",       "deployment_deployed"),
        "deployment_manual":       ("deployment_requested",   "deployment_deployed"),
        "deployment_verification": ("deployment_deployed",    "deployment_verified"),
        "regression_trigger":      ("deployment_verified",    "regression_completed"),
        "jira_completion":         ("regression_completed",   "deployment_completed"),
        "retrieval":               ("diff_done",              "retrieval_metrics"),
        "design_doc":              ("jira_fetched",           "design_doc_done"),
    }
    for name, (t_in, t_out) in topic_map.items():
        if isinstance(t_in, tuple):
            t_in_disp = " + ".join(get_topic(k) for k in t_in)
        else:
            t_in_disp = get_topic(t_in)
        typer.echo(f"  {name:<8}  {t_in_disp:<60} → {get_topic(t_out)}")

    enabled = is_kafka_enabled()
    typer.echo(f"\nKafka enabled: {'yes' if enabled else 'no (set enabled: true in configs/kafka.yaml)'}")


@app.command("init-topics")
def init_topics(
    partitions: int = typer.Option(1, "--partitions", "-p", help="Number of partitions per topic."),
    replication: int = typer.Option(1, "--replication", "-r", help="Replication factor."),
):
    """Create all Kafka topics defined in configs/kafka.yaml.

    Safe to run multiple times — existing topics are skipped.
    Run this once after starting Kafka for the first time:

      docker run -p 9092:9092 apache/kafka:3.7.0
      python main.py workers init-topics
      python main.py workers start
    """
    if not is_kafka_enabled():
        typer.echo("Kafka is disabled. Set enabled: true in configs/kafka.yaml first.", err=True)
        raise typer.Exit(1)

    try:
        from confluent_kafka.admin import AdminClient, NewTopic
    except ImportError:
        typer.echo("confluent_kafka not installed. Run: pip install confluent-kafka", err=True)
        raise typer.Exit(1)

    bootstrap = get_bootstrap_servers()
    cfg = get_kafka_config()
    topic_names = list(cfg.get("topics", {}).values())

    if not topic_names:
        typer.echo("No topics defined in kafka.yaml topics: section.", err=True)
        raise typer.Exit(1)

    typer.echo(f"Broker : {bootstrap}")
    typer.echo(f"Topics : {len(topic_names)} (partitions={partitions}, replication={replication})\n")

    admin = AdminClient({"bootstrap.servers": bootstrap})
    new_topics = [NewTopic(t, num_partitions=partitions, replication_factor=replication) for t in topic_names]
    futures = admin.create_topics(new_topics)

    created = skipped = errors = 0
    for topic, future in futures.items():
        try:
            future.result()
            typer.echo(f"  created  {topic}")
            created += 1
        except Exception as e:
            msg = str(e).lower()
            if "already exists" in msg or "topic_already_exists" in msg:
                typer.echo(f"  exists   {topic}")
                skipped += 1
            else:
                typer.echo(f"  ERROR    {topic}: {e}", err=True)
                errors += 1

    typer.echo(f"\nDone — created={created}  already_existed={skipped}  errors={errors}")
    if errors:
        raise typer.Exit(1)
