"""Loads all YAML configs and exposes typed accessors for QACopilot."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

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

# TTL-based cache for business_flows.yaml (same pattern)
_FLOWS_CACHE: Dict[str, Any] = {"val": None, "ts": 0.0}

# TTL-based cache for business_scenarios.yaml
_SCENARIOS_CACHE: Dict[str, Any] = {"val": None, "ts": 0.0}


def load_services_config() -> Dict[str, Any]:
    now = time.monotonic()
    if _SERVICES_CACHE["val"] is not None and (now - _SERVICES_CACHE["ts"]) < _SERVICES_CACHE_TTL:
        return _SERVICES_CACHE["val"]
    val = _load_yaml("services.yaml")
    _SERVICES_CACHE["val"] = val
    _SERVICES_CACHE["ts"] = now
    return val


def load_business_flows_config() -> Dict[str, Any]:
    """Load business_flows.yaml with the same TTL caching as services.yaml."""
    now = time.monotonic()
    if _FLOWS_CACHE["val"] is not None and (now - _FLOWS_CACHE["ts"]) < _SERVICES_CACHE_TTL:
        return _FLOWS_CACHE["val"]
    val = _load_yaml("business_flows.yaml")
    _FLOWS_CACHE["val"] = val
    _FLOWS_CACHE["ts"] = now
    return val


def get_business_flow_config(flow: str) -> Optional[Dict[str, Any]]:
    """Return the business_flows.yaml entry for *flow*, or None if not found."""
    flows = load_business_flows_config().get("business_flows", {})
    return flows.get(flow)


def is_business_flow(service: str) -> bool:
    """Return True when *service* is declared as a business flow, not a microservice."""
    return get_business_flow_config(service) is not None


def load_business_scenarios_config() -> Dict[str, Any]:
    """Load business_scenarios.yaml with TTL caching."""
    now = time.monotonic()
    if _SCENARIOS_CACHE["val"] is not None and (now - _SCENARIOS_CACHE["ts"]) < _SERVICES_CACHE_TTL:
        return _SCENARIOS_CACHE["val"]
    val = _load_yaml("business_scenarios.yaml")
    _SCENARIOS_CACHE["val"] = val
    _SCENARIOS_CACHE["ts"] = now
    return val


def get_business_scenario_config(scenario: str) -> Optional[Dict[str, Any]]:
    """Return the business_scenarios.yaml entry for *scenario*, or None if not found."""
    scenarios = load_business_scenarios_config().get("business_scenarios", {})
    return scenarios.get(scenario)


def is_business_scenario(service: str) -> bool:
    """Return True when *service* is declared as a business scenario (e.g. NATIVE_ST, NATIVE_MF)."""
    return get_business_scenario_config(service) is not None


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
    """Return config for *service* — checks services.yaml, business_flows.yaml, business_scenarios.yaml in order."""
    services = load_services_config().get("services", {})
    return services.get(service) or get_business_flow_config(service) or get_business_scenario_config(service)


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


@dataclass(frozen=True)
class AutomationRepoConfig:
    """Resolved automation repo where scaffold writes tests and raises PRs."""

    key: str
    root: Path
    base_branch: str
    java_test_root: Path
    java_main_root: Path
    suite_temp_dir: Path
    suite_relative_prefix: str
    git_src_dir: str
    compile_command: List[str]
    branch_suffix: str
    java_version: int
    java_home: Optional[Path] = None
    autumn_java_root: Optional[Path] = None


@lru_cache(maxsize=None)
def load_automation_repos_config() -> Dict[str, Any]:
    return _load_yaml("automation_repos.yaml")


def get_default_automation_repo_key() -> str:
    cfg = load_automation_repos_config()
    return (cfg.get("default_automation_repo") or "pgp_automation").strip()


def get_automation_repo_key(service: Optional[str] = None) -> str:
    """Map a QACopilot service slug to an automation_repos.yaml registry key."""
    if service:
        svc = get_service_config(service)
        if svc:
            explicit = (svc.get("automation_repo") or "").strip()
            if explicit:
                return explicit
    return get_default_automation_repo_key()


def _resolve_legacy_default_automation_root() -> Path:
    """Backward-compatible root resolution for the default (pgp_automation) repo."""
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
        "Could not resolve default automation repo root. "
        "Set PGP_AUTOMATION_ROOT, automation_repos.yaml → automation_repos.<key>.root, "
        "or integrations.yaml → pgp_automation.root."
    )


def _resolve_legacy_default_base_branch(repo_cfg: Dict[str, Any]) -> str:
    env = os.getenv("PGP_AUTOMATION_BASE_BRANCH", "").strip()
    if env:
        return env
    if repo_cfg.get("base_branch"):
        return str(repo_cfg["base_branch"])
    integrations = load_integrations_config()
    return (integrations.get("pgp_automation") or {}).get(
        "base_branch", "sdlc_automation_branch"
    )


def _resolve_automation_java_version(
    repo_cfg: Dict[str, Any],
    service: Optional[str],
    repo_key: str,
) -> int:
    if service:
        svc_cfg = get_service_config(service) or {}
        raw_override = svc_cfg.get("automation_java_version")
        if raw_override is not None and str(raw_override).strip() != "":
            return int(raw_override)

    raw = repo_cfg.get("java_version")
    if raw is not None and str(raw).strip() != "":
        return int(raw)

    registry = load_automation_repos_config()
    default_raw = registry.get("default_java_version")
    if default_raw is not None and str(default_raw).strip() != "":
        return int(default_raw)

    if repo_key == get_default_automation_repo_key():
        return 11

    jcfg = load_jenkins_config().get("jenkins") or {}
    return int(jcfg.get("default_java_version", 17))


def _resolve_automation_java_home_path(
    java_version: int,
    repo_cfg: Dict[str, Any],
) -> Optional[Path]:
    raw = (repo_cfg.get("java_home") or "").strip()
    if not raw:
        global_homes = load_automation_repos_config().get("java_homes") or {}
        raw = str(
            global_homes.get(java_version)
            or global_homes.get(str(java_version))
            or ""
        ).strip()
    if not raw:
        return None
    home = Path(raw).expanduser()
    return home.resolve() if home.is_dir() else None


def get_automation_repo_config(service: Optional[str] = None) -> AutomationRepoConfig:
    """
    Resolve the automation repo for *service* (or the default repo when None).

    services.yaml may set ``automation_repo: <key>`` for many-to-one mapping.
    """
    from .automation_context import current_automation_service

    if service is None:
        service = current_automation_service()

    repo_key = get_automation_repo_key(service)
    registry = load_automation_repos_config().get("automation_repos") or {}
    repo_cfg = dict(registry.get(repo_key) or {})

    if not repo_cfg and repo_key != get_default_automation_repo_key():
        raise FileNotFoundError(
            f"Unknown automation_repo key {repo_key!r} for service {service!r}. "
            f"Add it under automation_repos in configs/automation_repos.yaml."
        )

    raw_root = (repo_cfg.get("root") or "").strip()
    if raw_root:
        root = Path(raw_root).expanduser()
        if not root.is_absolute():
            root = (PLATFORM_ROOT.parent / root).resolve()
        if not root.is_dir():
            raise FileNotFoundError(
                f"automation_repos.{repo_key}.root is not a directory: {root}"
            )
        root = root.resolve()
    elif repo_key == get_default_automation_repo_key():
        root = _resolve_legacy_default_automation_root()
    else:
        raise FileNotFoundError(
            f"automation_repos.{repo_key}.root is required (service {service!r})."
        )

    base_branch = _resolve_legacy_default_base_branch(repo_cfg) if (
        repo_key == get_default_automation_repo_key()
    ) else str(repo_cfg.get("base_branch") or "main")

    if service:
        svc_cfg = get_service_config(service) or {}
        branch_override = (svc_cfg.get("automation_base_branch") or "").strip()
        if branch_override:
            base_branch = branch_override

    java_test_rel = str(repo_cfg.get("java_test_root") or "src/test/java")
    java_main_rel = str(repo_cfg.get("java_main_root") or "src/main/java")
    suite_temp_rel = str(repo_cfg.get("suite_temp_dir") or "testsuite/temp")
    autumn_raw = (repo_cfg.get("autumn_java_root") or "").strip()
    autumn_root = None
    if autumn_raw:
        autumn_path = Path(autumn_raw).expanduser()
        if not autumn_path.is_absolute():
            autumn_path = (root / autumn_path).resolve()
        autumn_root = autumn_path

    compile_cmd = repo_cfg.get("compile_command") or [
        "mvn", "-q", "clean", "install", "-DskipTests",
    ]
    if isinstance(compile_cmd, str):
        compile_cmd = compile_cmd.split()

    java_version = _resolve_automation_java_version(repo_cfg, service, repo_key)
    java_home = _resolve_automation_java_home_path(java_version, repo_cfg)

    return AutomationRepoConfig(
        key=repo_key,
        root=root,
        base_branch=base_branch,
        java_test_root=(root / java_test_rel).resolve(),
        java_main_root=(root / java_main_rel).resolve(),
        suite_temp_dir=(root / suite_temp_rel).resolve(),
        suite_relative_prefix=str(repo_cfg.get("suite_relative_prefix") or "testsuite").strip("/"),
        git_src_dir=str(repo_cfg.get("git_src_dir") or "src").strip("/"),
        compile_command=list(compile_cmd),
        branch_suffix=str(repo_cfg.get("branch_suffix") or "-branch"),
        java_version=java_version,
        java_home=java_home,
        autumn_java_root=autumn_root,
    )


def suite_xml_path_to_jenkins_relative(xml_path: str | Path, service: Optional[str] = None) -> str:
    """Convert absolute suite XML path to Jenkins job parameter (relative to repo root)."""
    normalized = str(xml_path).replace("\\", "/")
    cfg = get_automation_repo_config(service)
    prefix = cfg.suite_relative_prefix
    marker = f"{prefix}/"
    idx = normalized.find(marker)
    if idx != -1:
        return normalized[idx + len(marker):]
    temp_name = Path(normalized).name
    temp_dir = cfg.suite_temp_dir.name
    return f"{temp_dir}/{temp_name}"


def get_automation_sanity_suite(service: Optional[str] = None) -> str:
    """Optional default regression suite XML for a service (e.g. COFT-Sanity.xml)."""
    if not service:
        return ""
    svc = get_service_config(service) or {}
    return str(svc.get("automation_sanity_suite") or "").strip()


def _component_sanity_suite_map() -> Dict[str, str]:
    cfg = load_integrations_config().get("automation_scaffold") or {}
    raw = cfg.get("component_sanity_suites") or {}
    if not isinstance(raw, dict):
        return {}
    return {str(k).strip().casefold(): str(v).strip() for k, v in raw.items() if str(v).strip()}


def resolve_regression_sanity_suite(
    service: Optional[str],
    *,
    components: Optional[List[str]] = None,
) -> str:
    """
    Resolve Jenkins SuiteFileName for sanity-only deploy/regression.

    Priority: Jira component map → service automation_sanity_suite → global default.
    """
    for comp in components or []:
        label = (comp or "").strip()
        if not label:
            continue
        mapped = _component_sanity_suite_map().get(label.casefold())
        if mapped:
            return mapped

    per_service = get_automation_sanity_suite(service)
    if per_service:
        return per_service

    cfg = load_integrations_config().get("automation_scaffold") or {}
    return str(cfg.get("default_sanity_suite") or "").strip()


def normalize_suite_xml_for_jenkins(suite: str, service: Optional[str] = None) -> str:
    """
    Normalize suite path for Jenkins SuiteFileName.

    Paths already containing ``/`` are returned as-is (e.g. ``temp/PG-123.xml``,
    ``Passed_Suites/sanity.xml``). Bare filenames at the testsuite root (e.g.
    ``COFT-Sanity.xml``) are not forced under ``temp/``.
    """
    suite = (suite or "").strip().lstrip("/")
    if not suite:
        return ""
    if "/" in suite:
        return suite
    # Ticket-scoped temp suites are bare filenames like PG-2157.xml
    cfg = get_automation_repo_config(service)
    temp_dir = cfg.suite_temp_dir.name
    if suite.lower().startswith(f"{temp_dir}/"):
        return suite
    # Jira ticket temp suites: PG-1234.xml → temp/PG-1234.xml
    import re

    if re.match(r"^[A-Z]+-\d+\.xml$", suite, re.IGNORECASE):
        return f"{temp_dir}/{suite}"
    return suite


def get_ta_doc_config() -> Dict[str, Any]:
    """TA doc API settings from integrations.yaml → ta_doc."""
    cfg = load_integrations_config()
    return dict(cfg.get("ta_doc") or {})


def get_automation_scaffold_skip_config() -> tuple[bool, List[str]]:
    """(skip_enabled, component_names) for automation test-generation skip list."""
    cfg = load_integrations_config().get("automation_scaffold") or {}
    enabled = bool(cfg.get("skip_test_generation_enabled", False))
    raw = cfg.get("skip_components") or []
    names = [str(x).strip() for x in raw if str(x).strip()]
    return enabled, names


def should_skip_automation_scaffold(components: Optional[List[str]]) -> tuple[bool, str]:
    """
    Return (True, reason) when Jira *components* match skip_components (case-insensitive).

    Only automation repo test writing is skipped; TA doc and QA planning still run.
    """
    enabled, skip_list = get_automation_scaffold_skip_config()
    if not enabled or not skip_list:
        return False, ""
    skip_norm = {name.casefold() for name in skip_list}
    for comp in components or []:
        label = (comp or "").strip()
        if label and label.casefold() in skip_norm:
            return (
                True,
                f"automation test generation disabled for Jira component '{label}' "
                f"(configured in automation_scaffold.skip_components)",
            )
    return False, ""


def get_pgp_automation_root() -> Path:
    """Backward-compatible alias — default automation repo root."""
    return get_automation_repo_config(None).root


def get_pgp_automation_base_branch() -> str:
    """Backward-compatible alias — default automation repo base branch."""
    return get_automation_repo_config(None).base_branch


def get_pgp_automation_java_test_root(service: Optional[str] = None) -> Path:
    return get_automation_repo_config(service).java_test_root


def get_pgp_automation_java_main_root(service: Optional[str] = None) -> Path:
    return get_automation_repo_config(service).java_main_root


def get_automation_root(service: Optional[str] = None) -> Path:
    return get_automation_repo_config(service).root


def get_automation_base_branch(service: Optional[str] = None) -> str:
    return get_automation_repo_config(service).base_branch


def get_automation_suite_temp_dir(service: Optional[str] = None) -> Path:
    return get_automation_repo_config(service).suite_temp_dir


def get_automation_java_version(service: Optional[str] = None) -> int:
    return get_automation_repo_config(service).java_version


def get_automation_java_home(service: Optional[str] = None) -> Optional[Path]:
    """Resolved JAVA_HOME for the service's automation repo compile gate."""
    from .automation_java import resolve_java_home

    cfg = get_automation_repo_config(service)
    explicit = cfg.java_home
    return resolve_java_home(
        cfg.java_version,
        explicit_home=str(explicit) if explicit else None,
    )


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
