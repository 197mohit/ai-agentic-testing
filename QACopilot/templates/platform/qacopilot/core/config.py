"""Loads all YAML configs and exposes typed accessors for QACopilot."""
from __future__ import annotations

import os
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

# qacopilot/core/config.py → parents[3] == QACopilot product root
PLATFORM_ROOT = Path(__file__).resolve().parents[3]
CONFIGS_DIR = PLATFORM_ROOT / "configs"

try:
    from dotenv import dotenv_values, load_dotenv

    _ENV_FILE = PLATFORM_ROOT / ".env"
    # Standalone: only QACopilot/.env (never pg_automation/.env). override=True so
    # defined keys win over a shell that sourced a parent monorepo .env earlier.
    load_dotenv(dotenv_path=_ENV_FILE, override=True)
    # Keys absent or commented-out in .env must not linger from `source ../.env`.
    _file_vals = dotenv_values(_ENV_FILE) if _ENV_FILE.is_file() else {}
    for _var in ("QACOPILOT_LLM_CHAIN", "QACOPILOT_EXECUTION_MODE"):
        if not (_file_vals.get(_var) or "").strip():
            os.environ.pop(_var, None)
except ImportError:
    pass


def _load_yaml(name: str) -> Dict[str, Any]:
    path = CONFIGS_DIR / name
    if not path.exists():
        return {}
    with open(path) as f:
        return yaml.safe_load(f) or {}


def load_llm_config() -> Dict[str, Any]:
    # No lru_cache — re-read on each call so --llm changes take effect without
    # restarting worker processes.
    return _load_yaml("llm.yaml")


def load_llm_routing_config() -> Dict[str, Any]:
    return _load_yaml("llm-routing.yaml")


# TTL-based cache for services.yaml — avoids stale-forever @lru_cache in long-running workers
# while preventing thundering-herd disk reads on every call.
_SERVICES_CACHE: Dict[str, Any] = {"val": None, "ts": 0.0}
_SERVICES_CACHE_TTL: float = 60.0  # seconds


def load_services_config() -> Dict[str, Any]:
    now = time.monotonic()
    if _SERVICES_CACHE["val"] is not None and (now - _SERVICES_CACHE["ts"]) < _SERVICES_CACHE_TTL:
        return _SERVICES_CACHE["val"]
    val = _load_yaml("services.yaml")
    _SERVICES_CACHE["val"] = val
    _SERVICES_CACHE["ts"] = now
    return val


def force_reload_services_config() -> Dict[str, Any]:
    """Immediately expire the services.yaml cache and reload from disk."""
    _SERVICES_CACHE["ts"] = 0.0
    return load_services_config()


@lru_cache(maxsize=None)
def load_integrations_config() -> Dict[str, Any]:
    return _load_yaml("integrations.yaml")


@lru_cache(maxsize=None)
def load_jenkins_config() -> Dict[str, Any]:
    return _load_yaml("jenkins.yaml")


@lru_cache(maxsize=None)
def load_k8s_config() -> Dict[str, Any]:
    return _load_yaml("k8s.yaml")


def get_platform_root() -> Path:
    return PLATFORM_ROOT


def get_jira_url() -> str:
    env = os.getenv("JIRA_BASE_URL", "").strip() or os.getenv("JIRA_URL", "").strip()
    if env:
        return env.rstrip("/")
    cfg = load_integrations_config()
    return (cfg.get("jira", {}) or {}).get("url", "").rstrip("/")


def get_jira_token() -> str:
    return os.getenv("JIRA_TOKEN", "")


def get_jira_email() -> str:
    return os.getenv("JIRA_EMAIL", "")


def get_checkout_root() -> Path:
    env = os.getenv("GIT_CHECKOUT_ROOT", "").strip()
    if env:
        return Path(env).expanduser()
    cfg = load_integrations_config()
    raw = cfg.get("git", {}).get("checkout_root")
    if raw:
        return Path(raw).expanduser()
    return Path.home() / "pgRepos"


def get_service_config(service: str) -> Optional[Dict[str, Any]]:
    services = load_services_config().get("services", {})
    return services.get(service)


def get_jenkinsmcp_service(service: str) -> str:
    """Return the JenkinsMCP services.json key for a QACopilot service.

    Some services have a different key in JenkinsMCP's services.json than in
    QACopilot's services.yaml (e.g. 'ui' → 'checkoutjs').  Without this override
    JenkinsMCP's fuzzy matcher can pick the wrong job (e.g. 'merchant-pgpui').

    Falls back to the QACopilot service name when no override is configured.
    """
    svc = get_service_config(service)
    if svc:
        return svc.get("jenkinsmcp_service") or service
    return service


def get_skill_key_for_service(service: str) -> str:
    """Return the skill directory name for a service.

    Reads ``skill_key`` from ``configs/services.yaml``.  Falls back to the
    service name itself so callers never have to handle a missing key.
    """
    svc = get_service_config(service)
    if svc:
        return svc.get("skill_key") or service
    return service


def get_service_repo_path(service: str) -> Path:
    """Resolved local clone path for a service (config or checkout_root/service)."""
    svc = get_service_config(service)
    if svc:
        for key in ("local_path", "repo_path"):
            val = svc.get(key)
            if val:
                return Path(val).expanduser()
    return get_checkout_root() / service


def get_service_worktree_path(service: str, run_id: str) -> Path:
    """Isolated git worktree path for a single batch run.

    Layout: <checkout_root>/.worktrees/<run_id>/<service>
    Each batch member gets its own working tree so parallel same-service
    Jiras never share a checkout directory.
    """
    return get_checkout_root() / ".worktrees" / run_id / service


def get_default_llm_provider() -> str:
    cfg = load_llm_config()
    return cfg.get("llm", {}).get("provider", "claude")


def get_provider_config(provider: str) -> Dict[str, Any]:
    cfg = load_llm_config()
    return cfg.get("providers", {}).get(provider, {})


def get_pgp_automation_root() -> Path:
    """
    Absolute path to the pgp_automation Maven module (contains pom.xml, src/test/java).

    Resolution order:
      1. PGP_AUTOMATION_ROOT environment variable
      2. integrations.yaml → pgp_automation.root
      3. Auto: <parent of QACopilot>/pgp_automation if that directory exists
    """
    env = os.getenv("PGP_AUTOMATION_ROOT", "").strip()
    if env:
        p = Path(env).expanduser()
        if p.is_dir():
            return p.resolve()
        raise FileNotFoundError(
            f"PGP_AUTOMATION_ROOT is set but not a directory: {p}"
        )

    cfg = load_integrations_config()
    raw = (cfg.get("pgp_automation") or {}).get("root", "")
    if raw:
        p = Path(raw).expanduser()
        if p.is_dir():
            return p.resolve()
        raise FileNotFoundError(
            f"integrations.yaml pgp_automation.root is not a directory: {p}"
        )

    auto = get_platform_root().parent / "pgp_automation"
    if auto.is_dir():
        return auto.resolve()

    raise FileNotFoundError(
        "Could not resolve pgp_automation root. "
        "Set PGP_AUTOMATION_ROOT in .env to the absolute path of the pgp_automation module, "
        "or set pgp_automation.root in configs/integrations.yaml."
    )


def get_pgp_automation_base_branch() -> str:
    """Base branch for pgp_automation scaffold commits.

    Resolution order:
      1. PGP_AUTOMATION_BASE_BRANCH environment variable
      2. integrations.yaml → pgp_automation.base_branch
      3. "release_qa" (framework default)
    """
    env = os.getenv("PGP_AUTOMATION_BASE_BRANCH", "").strip()
    if env:
        return env
    cfg = load_integrations_config()
    return (cfg.get("pgp_automation") or {}).get("base_branch", "release_qa")


def get_pgp_automation_java_test_root() -> Path:
    return get_pgp_automation_root() / "src" / "test" / "java"


def get_pgp_automation_java_main_root() -> Path:
    return get_pgp_automation_root() / "src" / "main" / "java"


def get_monorepo_root() -> Optional[Path]:
    """
    Optional Paytm automation monorepo root (contains PROJECT_CONTEXT.md, pgp_automation/, etc.).

    Resolution order:
      1. PG_AUTOMATION_MONOREPO_ROOT environment variable
      2. integrations.yaml → monorepo.root
      3. Parent of pgp_automation if that folder is named pgp_automation
      4. Parent of QACopilot if pgp_automation exists there as sibling
    """
    env = os.getenv("PG_AUTOMATION_MONOREPO_ROOT", "").strip()
    if env:
        p = Path(env).expanduser()
        if p.is_dir():
            return p.resolve()
        return None

    cfg = load_integrations_config()
    raw = (cfg.get("monorepo") or {}).get("root", "")
    if raw:
        p = Path(raw).expanduser()
        if p.is_dir():
            return p.resolve()

    try:
        pgp = get_pgp_automation_root()
        if pgp.name == "pgp_automation":
            parent = pgp.parent
            if parent.is_dir():
                return parent.resolve()
    except FileNotFoundError:
        pass

    sibling = get_platform_root().parent / "pgp_automation"
    if sibling.is_dir():
        return sibling.parent.resolve()

    return None


def get_allure_analyzer_root() -> Path:
    """
    Path to AllureAIAnalyzer checkout (contains run_cli.py).

    Resolution order:
      1. ALLURE_ANALYZER_ROOT environment variable
      2. integrations.yaml → allure.analyzer_root
      3. <monorepo>/AllureAIAnalyzer if present
    """
    env = os.getenv("ALLURE_ANALYZER_ROOT", "").strip()
    if env:
        p = Path(env).expanduser()
        if p.is_dir():
            return p.resolve()
        raise FileNotFoundError(f"ALLURE_ANALYZER_ROOT is not a directory: {p}")

    cfg = load_integrations_config()
    raw = (cfg.get("allure") or {}).get("analyzer_root", "")
    if raw:
        p = Path(raw).expanduser()
        if p.is_dir():
            return p.resolve()

    mono = get_monorepo_root()
    if mono:
        candidate = mono / "AllureAIAnalyzer"
        if candidate.is_dir():
            return candidate.resolve()

    raise FileNotFoundError(
        "AllureAIAnalyzer root not found. Set ALLURE_ANALYZER_ROOT, "
        "or allure.analyzer_root in configs/integrations.yaml, "
        "or place AllureAIAnalyzer under the automation monorepo."
    )


def get_allure_reports_dir() -> Path:
    cfg = load_integrations_config()
    raw = (cfg.get("allure") or {}).get("reports_dir", "")
    if raw:
        return Path(raw).expanduser()
    mono = get_monorepo_root()
    if mono:
        return mono / "AllureAIAnalyzer" / "allure_ai_reports"
    return get_platform_root() / "outputs" / "allure_reports"
