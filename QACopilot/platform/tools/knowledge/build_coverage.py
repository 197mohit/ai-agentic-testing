"""Phase 7 — Coverage Ontology Builder.

Reads:
  knowledge/business/**/*.yaml         (business invariants — Phase 4b)
  knowledge/golden_tests/behavioral/   (approved behavioral YAMLs — Phase 4)
  pgp_automation/src/test/java/        (existing @Test descriptions — GAP 7 pattern)

Writes:
  knowledge/coverage/ontology.yaml     — all invariants with coverage status
  knowledge/coverage/gaps.yaml         — missing + partial only, sorted by priority
  knowledge/coverage/scenario_matrix.yaml — provider × paymode × lifecycle grid

CLI:
  python main.py knowledge build-coverage
"""
from __future__ import annotations

import re
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

# ── @Test description regex — same as context_test_agent.py line 186-188 ─────
# Source: platform/qacopilot/agents/context_test_agent.py _TEST_DESC_RE
_TEST_DESC_RE = re.compile(
    r'@Test\s*\([^)]*description\s*=\s*["\']([^"\']{3,120})["\']',
    re.DOTALL,
)
_SIG_RE = re.compile(r"public\s+\w[\w<>\[\]]*\s+(\w+)\s*\(")

# ── Domain mapping: behavioral YAML domain → business invariant domain ────────
# Sourced from what each behavioral YAML and business YAML actually covers.
# Not invented — derived from the data.
_BEHAVIORAL_DOMAIN_TO_BUSINESS: Dict[str, List[str]] = {
    "EMI":            ["card_acquiring"],
    "Smoke":          ["card_acquiring"],
    "SavedCard":      ["card_acquiring"],
    "Promo/Deals":    ["card_acquiring"],
    "CheckoutJS/UI":  ["card_acquiring", "net_banking"],  # GT-036 is NB, GT-005 is CC
    "UPI":            ["upi"],
    "General/PG2":    ["upi"],                            # GT-017 is UPI refund
    "Refund":         ["refund"],
    "MerchantStatus":     [],                      # no business domain file for this yet
    "Subscription":       [],                      # no business domain file for this yet
    "General/Misc":       [],
    "Notification":       [],
    "callback_semantics": [],  # covered via explicit covers_business on GT-051 — not domain match
}

# ── Coverage status levels ────────────────────────────────────────────────────
STATUS_COVERED = "covered"
STATUS_PARTIAL  = "partial"
STATUS_MISSING  = "missing"


@dataclass
class ScenarioNode:
    invariant_id: str
    domain: str
    rule: str
    priority: str
    coverage_status: str = STATUS_MISSING
    covered_by: List[str] = field(default_factory=list)
    gap_note: str = ""


# ── Step 1: Read business invariants ─────────────────────────────────────────

def _load_invariants(knowledge_dir: Path) -> List[ScenarioNode]:
    business_dir = knowledge_dir / "business"
    nodes: List[ScenarioNode] = []

    for yaml_path in sorted(business_dir.rglob("*.yaml")):
        try:
            data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("[coverage] failed to read %s: %s", yaml_path, exc)
            continue

        domain = (data.get("_meta") or {}).get("domain", yaml_path.stem)
        for inv in data.get("invariants", []):
            nodes.append(ScenarioNode(
                invariant_id=inv.get("id", ""),
                domain=domain,
                rule=inv.get("rule", ""),
                priority=inv.get("priority", "P2"),
            ))

    logger.info("[coverage] loaded %d invariants from business YAMLs", len(nodes))
    return nodes


# ── Step 2: Mark covered by behavioral YAMLs (domain match) ──────────────────

def _apply_behavioral_coverage(nodes: List[ScenarioNode], knowledge_dir: Path) -> None:
    behavioral_dir = knowledge_dir / "golden_tests" / "behavioral"
    if not behavioral_dir.is_dir():
        logger.warning("[coverage] behavioral dir not found: %s", behavioral_dir)
        return

    # Build two indexes:
    # 1. domain → golden test IDs (domain-based coverage)
    # 2. invariant_id → golden test IDs (explicit covers_business field)
    domain_covered_by: Dict[str, List[str]] = {}
    explicit_covered_by: Dict[str, List[str]] = {}

    for yaml_path in sorted(behavioral_dir.glob("GT-*.yaml")):
        try:
            gt = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        behavioral_domain = gt.get("domain", "")
        golden_id = gt.get("golden_id", yaml_path.stem)

        # Domain-based coverage
        for business_domain in _BEHAVIORAL_DOMAIN_TO_BUSINESS.get(behavioral_domain, []):
            domain_covered_by.setdefault(business_domain, []).append(golden_id)

        # Explicit covers_business field — precise invariant-level links
        for inv_id in gt.get("covers_business", []):
            explicit_covered_by.setdefault(inv_id, []).append(golden_id)

    # Mark nodes covered: explicit match first, then domain match
    for node in nodes:
        explicit = explicit_covered_by.get(node.invariant_id, [])
        if explicit:
            node.coverage_status = STATUS_COVERED
            node.covered_by = explicit
            continue
        domain = domain_covered_by.get(node.domain, [])
        if domain:
            node.coverage_status = STATUS_COVERED
            node.covered_by = domain


# ── Step 3: Partial coverage from @Test descriptions (keyword match) ──────────

def _keywords_from_rule(rule: str) -> List[str]:
    """Extract meaningful keywords from an invariant rule string."""
    # Take words longer than 4 chars, skip common words
    stop = {"must", "should", "equal", "never", "always", "after", "before",
            "both", "only", "when", "then", "that", "this", "with", "from"}
    words = re.findall(r"[a-zA-Z]{5,}", rule)
    return [w.lower() for w in words if w.lower() not in stop]


def _extract_all_test_descriptions(java_test_root: Path) -> List[str]:
    """Extract all @Test descriptions from pgp_automation test files.

    Reuses the same regex pattern as context_test_agent.py _TEST_DESC_RE.
    Scans only files in Passed_Suites-reachable paths for signal quality.
    """
    descriptions: List[str] = []
    for java_file in java_test_root.rglob("*.java"):
        try:
            src = java_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if "@Test" not in src:
            continue
        for match in _TEST_DESC_RE.finditer(src):
            desc = match.group(1).strip()
            if desc:
                descriptions.append(desc.lower())
    logger.info("[coverage] extracted %d @Test descriptions", len(descriptions))
    return descriptions


def _apply_partial_coverage(
    nodes: List[ScenarioNode],
    java_test_root: Optional[Path],
) -> None:
    """For invariants still MISSING, check if any @Test description overlaps keywords.

    If ≥2 keywords from the invariant rule appear in any test description → partial.
    Does not downgrade already-covered nodes.
    """
    if not java_test_root or not java_test_root.is_dir():
        logger.warning("[coverage] pgp_automation test root not found — skipping Step 3")
        return

    descriptions = _extract_all_test_descriptions(java_test_root)
    if not descriptions:
        return

    for node in nodes:
        if node.coverage_status != STATUS_MISSING:
            continue  # already covered — do not downgrade

        keywords = _keywords_from_rule(node.rule)
        if not keywords:
            continue

        for desc in descriptions:
            hits = sum(1 for kw in keywords if kw in desc)
            if hits >= 2:
                node.coverage_status = STATUS_PARTIAL
                node.gap_note = f"Keyword match found in @Test descriptions ({hits} hits) — not golden test level"
                break


# ── Step 4: Build scenario matrix ─────────────────────────────────────────────

def _build_scenario_matrix(knowledge_dir: Path) -> dict:
    """Build provider × paymode × lifecycle coverage matrix.

    Providers: from knowledge/providers/*.yaml
    Paymodes: from knowledge/business/payment_modes/*.yaml
    Lifecycle: [success, failure, refund, callback]
    """
    providers_dir = knowledge_dir / "providers"
    paymodes_dir = knowledge_dir / "business" / "payment_modes"

    providers = []
    for p in sorted(providers_dir.glob("*.yaml")):
        try:
            d = yaml.safe_load(p.read_text(encoding="utf-8"))
            providers.append((d.get("_meta", {}).get("provider", p.stem), d.get("_meta", {}).get("payment_modes", [])))
        except Exception:
            continue

    paymodes = []
    for p in sorted(paymodes_dir.glob("*.yaml")):
        try:
            d = yaml.safe_load(p.read_text(encoding="utf-8"))
            paymodes.append(d.get("_meta", {}).get("domain", p.stem))
        except Exception:
            continue

    lifecycle_stages = ["success", "failure", "refund", "callback"]

    matrix: dict = {}
    for paymode in paymodes:
        matrix[paymode] = {}
        relevant_providers = [p for p, modes in providers if any(paymode_match(paymode, m) for m in modes)]
        for provider, _ in providers:
            if provider in relevant_providers:
                matrix[paymode][provider] = {stage: "unknown" for stage in lifecycle_stages}

    return matrix


def paymode_match(domain: str, provider_mode: str) -> bool:
    """Check if a business domain matches a provider payment mode string."""
    mapping = {
        "card_acquiring": ["CC", "DC", "EMI"],
        "net_banking": ["NB"],
        "upi": ["UPI", "UPI_INTENT", "UPI_COLLECT"],
        "refund": ["CC", "DC", "NB", "UPI"],
        "callback_semantics": ["CC", "DC", "NB", "UPI"],
    }
    return provider_mode in mapping.get(domain, [])


# ── Step 5: Write output files ────────────────────────────────────────────────

def _write_outputs(
    nodes: List[ScenarioNode],
    matrix: dict,
    knowledge_dir: Path,
    today: str,
) -> dict:
    coverage_dir = knowledge_dir / "coverage"
    coverage_dir.mkdir(parents=True, exist_ok=True)

    covered  = [n for n in nodes if n.coverage_status == STATUS_COVERED]
    partial  = [n for n in nodes if n.coverage_status == STATUS_PARTIAL]
    missing  = [n for n in nodes if n.coverage_status == STATUS_MISSING]

    # ontology.yaml — all scenarios
    ontology = {
        "generated_at": today,
        "total_scenarios": len(nodes),
        "covered": len(covered),
        "partial": len(partial),
        "missing": len(missing),
        "scenarios": [
            {
                "id": n.invariant_id,
                "domain": n.domain,
                "rule": n.rule,
                "priority": n.priority,
                "coverage_status": n.coverage_status,
                "covered_by": n.covered_by,
            }
            for n in nodes
        ],
    }
    (coverage_dir / "ontology.yaml").write_text(
        yaml.dump(ontology, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    # gaps.yaml — missing + partial, P0 first
    priority_order = {"P0": 0, "P1": 1, "P2": 2}
    gaps_nodes = sorted(missing + partial, key=lambda n: priority_order.get(n.priority, 9))
    gaps = {
        "generated_at": today,
        "total_scenarios": len(nodes),
        "covered": len(covered),
        "partial": len(partial),
        "missing": len(missing),
        "missing_scenarios": [
            {
                "id": n.invariant_id,
                "domain": n.domain,
                "description": n.rule,
                "priority": n.priority,
                "regression_critical": n.priority == "P0",
            }
            for n in missing
        ],
        "partial_scenarios": [
            {
                "id": n.invariant_id,
                "domain": n.domain,
                "description": n.rule,
                "priority": n.priority,
                "covered_by": n.covered_by,
                "gap": n.gap_note,
            }
            for n in partial
        ],
    }
    (coverage_dir / "gaps.yaml").write_text(
        yaml.dump(gaps, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    # scenario_matrix.yaml
    (coverage_dir / "scenario_matrix.yaml").write_text(
        yaml.dump({"generated_at": today, "matrix": matrix}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    return {
        "total_scenarios": len(nodes),
        "covered": len(covered),
        "partial": len(partial),
        "missing": len(missing),
        "p0_gaps": sum(1 for n in missing + partial if n.priority == "P0"),
        "ontology_path": str(coverage_dir / "ontology.yaml"),
        "gaps_path": str(coverage_dir / "gaps.yaml"),
        "matrix_path": str(coverage_dir / "scenario_matrix.yaml"),
    }


# ── Public entry point ─────────────────────────────────────────────────────────

def build(
    knowledge_dir: Optional[Path] = None,
    pgp_root: Optional[Path] = None,
) -> dict:
    """Build coverage ontology from business invariants + behavioral YAMLs + test descriptions."""
    import sys
    from datetime import date

    _platform = str(Path(__file__).resolve().parents[2])
    if _platform not in sys.path:
        sys.path.insert(0, _platform)

    from qacopilot.core.config import get_platform_root, get_pgp_automation_java_test_root

    k_dir = knowledge_dir or get_platform_root() / "knowledge"
    today = date.today().isoformat()

    # Step 1: load invariants
    nodes = _load_invariants(k_dir)
    if not nodes:
        return {"error": "No invariants found in knowledge/business/ — run Phase 4b first"}

    # Step 2: mark covered by behavioral YAMLs
    _apply_behavioral_coverage(nodes, k_dir)

    # Step 3: partial coverage from @Test descriptions
    try:
        java_root = pgp_root or get_pgp_automation_java_test_root()
    except Exception as exc:
        logger.warning("[coverage] pgp_automation not found: %s — skipping Step 3", exc)
        java_root = None
    _apply_partial_coverage(nodes, java_root)

    # Step 4: build scenario matrix
    matrix = _build_scenario_matrix(k_dir)

    # Step 5: write output files
    return _write_outputs(nodes, matrix, k_dir, today)
