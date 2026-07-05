#!/usr/bin/env python3
"""
poller.py — QA ticket watcher.

Polls JIRA every 60 seconds for tickets that are ready for automated QA.

Two-pass strategy:
  Pass 1 — Direct tasks:
    status="Ready For QA" + assignee=POLLER_TASK_ASSIGNEE
    + component in TARGET_COMPONENTS + issuetype != Epic → queued directly.

  Pass 2 — Epic expansion:
    issuetype=Epic + status="Ready For QA" + assignee=POLLER_EPIC_ASSIGNEE
    → for each such Epic, fetch its linked child tasks (via "Epic Link" or parent)
    → filter children: status="Ready For QA" + assignee=POLLER_TASK_ASSIGNEE
                       + component in TARGET_COMPONENTS + issuetype != Epic
    → queue qualifying child tasks (NOT the Epic itself).

For each qualifying ticket, launches automate.py which:
  1. Transitions ticket → IN QA
  2. Triggers QACopilot full pipeline (scaffold → PR → Jenkins → ArgoCD →
     regression → Jira comment → memory)
  3. On success: reassigns + transitions → QA Signed off

Launches at most 1 ticket at a time. State (processed ticket keys) is
persisted to poller_state.json so the same ticket is never triggered twice,
even across restarts.

Configuration (QACopilot/.env):
    POLLER_TASK_ASSIGNEE=mohit.khare@paytmpayments.com   # tasks / child tickets assignee
    POLLER_EPIC_ASSIGNEE=deepak7.verma@paytmpayments.com # epic owner (Pass 2 epic filter)

Usage:
    python3 poller.py                          # foreground
    nohup python3 poller.py > poller.log 2>&1 & # background
"""
from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

# ── Config ─────────────────────────────────────────────────────────────────────

ROOT          = Path(__file__).parent        # QACopilot/orchestrator/
QACOPILOT_DIR = ROOT.parent                  # QACopilot/
QACOPILOT_PYTHON = next(
    (QACOPILOT_DIR / rel for rel in (".venv/bin/python", "venv/bin/python") if (QACOPILOT_DIR / rel).exists()),
    QACOPILOT_DIR / ".venv" / "bin" / "python",   # default — shows clear error if missing
)
STATE_FILE    = ROOT / "poller_state.json"

POLL_INTERVAL   = 60    # seconds between polls when idle
ACTIVE_INTERVAL = 5     # seconds between reap checks while batch running
MAX_CONCURRENT  = 1     # max simultaneous automate.py processes


def _load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from a .env file into os.environ.

    Simple parser — no external dependency (python-dotenv not required).
    Keys already present in os.environ are NOT overridden (shell env wins).
    """
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


# Load QACopilot/.env so POLLER_ASSIGNEE (and other keys) are available
_load_dotenv(QACOPILOT_DIR / ".env")

# ── Jira filter ────────────────────────────────────────────────────────────────
# Override via QACopilot/.env:
#   POLLER_TASK_ASSIGNEE=mohit.khare@paytmpayments.com   # assignee for Pass-1 tasks + epic children
#   POLLER_EPIC_ASSIGNEE=deepak7.verma@paytmpayments.com # assignee for Pass-2 epic look-up
#
# POLLER_TASK_ASSIGNEE  — who the individual QA tasks (and epic-child tasks) are assigned to.
# POLLER_EPIC_ASSIGNEE  — who owns the parent Epics in Pass 2.

TARGET_STATUS = "Ready For QA"

# Task-level assignee (Pass 1 + epic child filter)
TARGET_TASK_ASSIGNEE = os.environ.get(
    "POLLER_TASK_ASSIGNEE",
    os.environ.get("POLLER_ASSIGNEE", "mohit.khare@paytmpayments.com"),   # backward compat
)

# Epic-level assignee (Pass 2 epic filter)
TARGET_EPIC_ASSIGNEE = os.environ.get(
    "POLLER_EPIC_ASSIGNEE",
    os.environ.get("POLLER_EXTRA_EPIC_ASSIGNEES", "deepak7.verma@paytmpayments.com").split(",")[0].strip(),
)

TARGET_COMPONENTS = [
    "theia",
    "insta",
    "UI",
    "Merchant Status",
    "Refund",
    "Refund service",
    "UPI PSP Processor",
]

# Deployment environment passed to automate.py → QACopilot --env
# Set POLLER_ENV in QACopilot/.env to override (e.g. POLLER_ENV=qa12)
# Falls back to QACopilot's jenkins.yaml default_environment when not set.
POLLER_ENV: str | None = os.environ.get("POLLER_ENV") or None

# Build JQL component fragment
_components_jql = ", ".join(
    f'"{c}"' if " " in c else c for c in TARGET_COMPONENTS
)

# Pass 1: direct tasks — non-Epic, assigned to task assignee, Ready For QA, matching component.
POLL_JQL_TASKS = (
    f'status = "{TARGET_STATUS}" '
    f'AND assignee = "{TARGET_TASK_ASSIGNEE}" '
    f'AND component in ({_components_jql}) '
    f'AND issuetype != Epic '
    'ORDER BY updated DESC'
)

# Pass 2: Epics — assigned to epic owner + status=Ready For QA.
# Epic khud Ready For QA hona chahiye tabhi uske children check honge.
POLL_JQL_EPICS = (
    f'assignee = "{TARGET_EPIC_ASSIGNEE}" '
    f'AND issuetype = Epic '
    f'AND status = "{TARGET_STATUS}" '
    'ORDER BY updated DESC'
)

# JQL fragment applied to child tasks of each epic (no ORDER BY — used as sub-filter).
# Children must be: Ready For QA + assigned to task assignee + matching component + not Epic.
_EPIC_CHILD_FILTER = (
    f'status = "{TARGET_STATUS}" '
    f'AND assignee = "{TARGET_TASK_ASSIGNEE}" '
    f'AND component in ({_components_jql}) '
    f'AND issuetype != Epic'
)

# Helper script path (runs inside QACopilot venv via subprocess)
_HELPER_SCRIPT = ROOT / "poller_jira_helper.py"

# ── Logging ────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

# ── State ──────────────────────────────────────────────────────────────────────

def _load_state() -> set[str]:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return set(data.get("processed", []))
        except Exception as e:
            logger.warning("Could not read state file: %s — starting fresh", e)
    return set()


def _save_state(processed: set[str]) -> None:
    STATE_FILE.write_text(
        json.dumps({"processed": sorted(processed)}, indent=2),
        encoding="utf-8",
    )

# ── JIRA polling ───────────────────────────────────────────────────────────────

def _run_helper(cmd: str, *args: str, timeout: int = 30) -> list[dict]:
    """Call poller_jira_helper.py inside the QACopilot venv. Returns parsed JSON list."""
    if not QACOPILOT_PYTHON.exists():
        logger.error("QACopilot venv not found at %s", QACOPILOT_PYTHON)
        return []
    if not _HELPER_SCRIPT.exists():
        logger.error("poller_jira_helper.py not found at %s", _HELPER_SCRIPT)
        return []
    try:
        proc = subprocess.run(
            [str(QACOPILOT_PYTHON), str(_HELPER_SCRIPT), cmd, *args],
            cwd=str(QACOPILOT_DIR),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            logger.warning(
                "Helper [%s] failed (rc=%d): %s", cmd, proc.returncode, proc.stderr.strip()
            )
            return []
        return json.loads(proc.stdout.strip() or "[]")
    except subprocess.TimeoutExpired:
        logger.warning("Helper [%s] timed out after %ds", cmd, timeout)
        return []
    except Exception as exc:
        logger.warning("Helper [%s] error: %s", cmd, exc)
        return []


def _fmt_tickets(tickets: list[dict]) -> str:
    """Format a list of ticket dicts as 'KEY(component), ...' for single-line logs."""
    return ", ".join(
        f"{t['key']}({t.get('component', '?')})" for t in tickets
    ) or "none"


def _find_qualifying_tickets() -> list[str]:
    """
    Two-pass Jira query. Each pass emits exactly ONE compact log line.

    Pass 1 — Direct tasks:
        status=Ready For QA + assignee=TASK_ASSIGNEE + component + issuetype != Epic.

    Pass 2 — Epic expansion:
        Epics where status=Ready For QA + assignee=EPIC_ASSIGNEE
        → for each, fetch child tasks: status=Ready For QA + assignee=TASK_ASSIGNEE + component
        → queue qualifying children (NOT the Epic itself).

    Returns a deduplicated list of qualifying issue keys.
    """
    seen: dict[str, dict] = {}  # key → ticket dict (dedup)

    # ── Pass 1: direct tasks ──────────────────────────────────────────────────
    direct_tasks = _run_helper("fetch_tasks", POLL_JQL_TASKS)
    for t in direct_tasks:
        key = t["key"]
        if key not in seen:
            seen[key] = t
    logger.info(
        "[P1] direct tasks: %d found → %s",
        len(direct_tasks), _fmt_tickets(direct_tasks),
    )

    # ── Pass 2: epic expansion ────────────────────────────────────────────────
    # Only Epics that are themselves "Ready For QA" (assigned to epic owner) are expanded.
    epics = _run_helper("fetch_tasks", POLL_JQL_EPICS)
    epic_parts: list[str] = []

    for epic in epics:
        epic_key = epic["key"]
        # Fetch children of this epic that match task criteria
        child_tasks = _run_helper(
            "fetch_epic_tasks",
            epic_key,
            _EPIC_CHILD_FILTER,
            timeout=30,
        )
        new_children: list[dict] = []
        for t in child_tasks:
            key = t["key"]
            if key not in seen:
                seen[key] = t
                new_children.append(t)
        if new_children:
            epic_parts.append(f"{epic_key}→[{_fmt_tickets(new_children)}]")
        else:
            epic_parts.append(f"{epic_key}→0children")

    logger.info(
        "[P2] epics (Ready For QA by %s): %d checked → %s",
        TARGET_EPIC_ASSIGNEE, len(epics), " | ".join(epic_parts) if epic_parts else "none",
    )

    return list(seen.keys())

# ── Launch ─────────────────────────────────────────────────────────────────────

def _launch(ticket_key: str) -> subprocess.Popen:
    cmd = [
        "python3", str(ROOT / "automate.py"),
        ticket_key,
    ]
    if POLLER_ENV:
        cmd += ["--env", POLLER_ENV]
    logger.info("Launching: %s", " ".join(cmd))
    return subprocess.Popen(cmd, cwd=str(ROOT))

# ── Main loop ──────────────────────────────────────────────────────────────────

_stop = False


def _handle_signal(signum, _frame):
    global _stop
    logger.info("Signal %d received — stopping after current poll", signum)
    _stop = True


def main() -> None:
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info(
        "Poller started — interval=%ds, max_concurrent=%d",
        POLL_INTERVAL, MAX_CONCURRENT,
    )
    logger.info("Task assignee (Pass 1 + epic children): %s", TARGET_TASK_ASSIGNEE)
    logger.info("Epic assignee  (Pass 2 epic filter):   %s", TARGET_EPIC_ASSIGNEE)
    logger.info("JQL [tasks]: %s", POLL_JQL_TASKS)
    logger.info("JQL [epics]: %s", POLL_JQL_EPICS)
    logger.info("Epic child filter: %s", _EPIC_CHILD_FILTER)
    logger.info("State: %s", STATE_FILE)

    processed: set[str] = _load_state()
    in_flight: dict[str, subprocess.Popen] = {}

    if processed:
        logger.info(
            "Resuming — %d ticket(s) already processed: %s",
            len(processed), sorted(processed),
        )

    _poll_cycle = 0

    while not _stop:
        _poll_cycle += 1

        # ── Reap completed in-flight processes ────────────────────────────────
        for key in list(in_flight):
            rc = in_flight[key].poll()
            if rc is not None:
                icon = "✓" if rc == 0 else "✗"
                outcome = "QA Signed off" if rc == 0 else f"pipeline failed (exit={rc})"
                logger.info("[DONE] %s %s → %s", icon, key, outcome)
                del in_flight[key]

        # ── Poll + launch only when no active batch ───────────────────────────
        if not in_flight:
            try:
                qualifying = _find_qualifying_tickets()
            except Exception as e:
                logger.warning("[POLL #%d] error: %s — retrying next cycle", _poll_cycle, e)
                qualifying = []

            new = [k for k in qualifying if k not in processed]

            if new:
                batch = new[:MAX_CONCURRENT]
                queued = new[MAX_CONCURRENT:]
                logger.info(
                    "[LAUNCH] qualify=%d | new=%d | launching=%s%s",
                    len(qualifying), len(new), batch,
                    f" | queued={queued}" if queued else "",
                )
                for key in batch:
                    in_flight[key] = _launch(key)
                    processed.add(key)
                _save_state(processed)
            elif qualifying:
                logger.info(
                    "[POLL #%d] qualify=%d | all already processed → idle",
                    _poll_cycle, len(qualifying),
                )
            else:
                logger.debug("[POLL #%d] qualify=0 → idle", _poll_cycle)
        else:
            logger.info(
                "[RUN] ⏳ %s running (%ds interval)",
                list(in_flight.keys()), ACTIVE_INTERVAL,
            )

        # ── Sleep in 1s chunks so SIGINT is handled promptly ─────────────────
        interval = ACTIVE_INTERVAL if in_flight else POLL_INTERVAL
        for _ in range(interval):
            if _stop:
                break
            time.sleep(1)

    # Graceful shutdown — wait for in-flight pipelines
    if in_flight:
        logger.info(
            "Waiting for %d in-flight pipeline(s): %s",
            len(in_flight), list(in_flight.keys()),
        )
        for key, proc in in_flight.items():
            proc.wait()
            logger.info("[%s] pipeline exited (code=%d)", key, proc.returncode)

    logger.info("Poller stopped.")


if __name__ == "__main__":
    main()
