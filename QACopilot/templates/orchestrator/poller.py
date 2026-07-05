#!/usr/bin/env python3
"""
poller.py — QA ticket watcher.

Polls JIRA every 60 seconds for tickets that are ready for automated QA:
  - Status:    "Ready For QA"
  - Assignee:  configured via POLLER_ASSIGNEE in QACopilot/.env
  - Component: one of theia | insta | UI | Merchant Status | UPI PSP Processor

For each qualifying ticket, launches automate.py which:
  1. Transitions ticket → IN QA
  2. Triggers QACopilot full pipeline (scaffold → PR → Jenkins → ArgoCD →
     regression → Jira comment → memory)
  3. On success: reassigns + transitions → QA Signed off

Launches at most 5 tickets concurrently. State (processed ticket keys) is
persisted to poller_state.json so the same ticket is never triggered twice,
even across restarts.

Configuration (QACopilot/.env):
    POLLER_ASSIGNEE=mohit.khare@paytmpayments.com   # Jira assignee filter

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
# Override any of these via QACopilot/.env:
#   POLLER_ASSIGNEE=mohit.khare@paytmpayments.com

TARGET_STATUS   = "Ready For QA"
TARGET_ASSIGNEE = os.environ.get("POLLER_ASSIGNEE", "mohit.khare@paytmpayments.com")
TARGET_COMPONENTS = [
    "theia",
    "insta",
    "UI",
    "Merchant Status",
    "UPI PSP Processor",
]

# Build JQL — component list quoted and comma-separated
_components_jql = ", ".join(
    f'"{c}"' if " " in c else c for c in TARGET_COMPONENTS
)
POLL_JQL = (
    f'status = "{TARGET_STATUS}" '
    f'AND assignee = "{TARGET_ASSIGNEE}" '
    f'AND component in ({_components_jql}) '
    'ORDER BY updated DESC'
)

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

# Inline script — runs inside QACopilot venv.
# Searches Jira directly by status + assignee + component.
# Returns list of {key, summary, component} dicts.
_FETCH_TICKETS_SCRIPT = (
    "import sys, json; sys.path.insert(0, 'platform'); "
    "from qacopilot.core.jira_client import JiraClient; "
    "c = JiraClient(); "
    "data = c._search_issues(sys.argv[1], 50, ['summary', 'components', 'assignee', 'status']); "
    "out = []; "
    "[ out.append({"
    "  'key': i['key'], "
    "  'summary': i['fields'].get('summary', ''), "
    "  'component': i['fields']['components'][0]['name'] if i['fields'].get('components') else ''"
    "}) for i in data.get('issues', []) ]; "
    "print(json.dumps(out))"
)


def _find_qualifying_tickets() -> list[str]:
    """
    Query Jira directly for tickets matching:
      status="Ready For QA" + assignee=POLLER_ASSIGNEE (from .env) + component in TARGET_COMPONENTS

    Returns a deduplicated list of qualifying issue keys.
    """
    if not QACOPILOT_PYTHON.exists():
        logger.error("QACopilot venv not found at %s", QACOPILOT_PYTHON)
        return []

    try:
        proc = subprocess.run(
            [str(QACOPILOT_PYTHON), "-c", _FETCH_TICKETS_SCRIPT, POLL_JQL],
            cwd=str(QACOPILOT_DIR),
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            logger.warning("Jira query failed (rc=%d): %s", proc.returncode, proc.stderr.strip())
            return []
        tickets = json.loads(proc.stdout.strip())
    except subprocess.TimeoutExpired:
        logger.warning("Jira query timed out")
        return []
    except Exception as e:
        logger.warning("Jira query error: %s", e)
        return []

    if not tickets:
        logger.debug("No qualifying tickets found")
        return []

    logger.info("Found %d qualifying ticket(s):", len(tickets))
    for t in tickets:
        logger.info("  %s  [%s]  %s", t["key"], t["component"], t["summary"][:60])

    return [t["key"] for t in tickets]

# ── Launch ─────────────────────────────────────────────────────────────────────

def _launch(ticket_key: str) -> subprocess.Popen:
    cmd = [
        "python3", str(ROOT / "automate.py"),
        ticket_key,
    ]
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
    logger.info("JQL: %s", POLL_JQL)
    logger.info("State: %s", STATE_FILE)

    processed: set[str] = _load_state()
    in_flight: dict[str, subprocess.Popen] = {}

    if processed:
        logger.info(
            "Resuming — %d ticket(s) already processed: %s",
            len(processed), sorted(processed),
        )

    while not _stop:
        # ── Reap completed in-flight processes ────────────────────────────────
        for key in list(in_flight):
            rc = in_flight[key].poll()
            if rc is not None:
                icon = "✓" if rc == 0 else "✗"
                logger.info(
                    "%s [%s] automate.py finished (exit=%d)%s",
                    icon, key, rc,
                    " — JIRA updated to 'QA Signed off'" if rc == 0 else " — pipeline failed",
                )
                del in_flight[key]

        # ── Poll + launch only when no active batch ───────────────────────────
        if not in_flight:
            try:
                qualifying = _find_qualifying_tickets()
            except Exception as e:
                logger.warning("Poll error: %s — will retry next cycle", e)
                qualifying = []

            new = [k for k in qualifying if k not in processed]

            if new:
                batch = new[:MAX_CONCURRENT]
                logger.info(
                    "New batch: %d ticket(s) found, launching %d (max %d): %s",
                    len(new), len(batch), MAX_CONCURRENT, batch,
                )
                for key in batch:
                    in_flight[key] = _launch(key)
                    processed.add(key)
                _save_state(processed)

                if len(new) > MAX_CONCURRENT:
                    logger.info(
                        "%d ticket(s) queued for next batch: %s",
                        len(new) - MAX_CONCURRENT, new[MAX_CONCURRENT:],
                    )
            elif qualifying:
                logger.info(
                    "Poll: %d qualifying ticket(s), all already processed",
                    len(qualifying),
                )
            else:
                logger.debug("No qualifying tickets found")
        else:
            logger.info("Batch in progress (%d running): %s", len(in_flight), list(in_flight.keys()))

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
