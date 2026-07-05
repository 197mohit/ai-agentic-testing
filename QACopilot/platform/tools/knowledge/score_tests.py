"""
score_tests.py — Phase 2: Test Quality Scorer

Scores existing pgp_automation tests using:
  1. Passed_Suites/*.xml  — stability + domain signal (human-curated)
  2. smoke_suite/**/*.xml — P0 bonus signal
  3. Java source files    — quality scoring (7 dimensions)

Outputs:
  knowledge/golden_tests/candidates_top50.yaml  — top 50 with breakdown
  knowledge/golden_tests/score_report.yaml      — full report (all stable methods)

Usage:
  python main.py skill score-tests
  python main.py skill score-tests --top 50
"""
from __future__ import annotations

import re
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from xml.etree import ElementTree as ET

import yaml

logger = logging.getLogger(__name__)

# ── Suite → Domain mapping ────────────────────────────────────────────────────

_SUITE_DOMAIN_MAP: Dict[str, str] = {
    "refund":               "Refund",
    "refund.xml":           "Refund",
    "instaproxy":           "UPI/Instaproxy",
    "upi":                  "UPI",
    "upi_offline":          "UPI/Offline",
    "emi":                  "EMI",
    "eminew":               "EMI",
    "savedcard":            "SavedCard",
    "subscription":         "Subscription",
    "subscriptionui":       "Subscription/UI",
    "merchantstatus":       "MerchantStatus",
    "theia1":               "Theia",
    "theia2":               "Theia",
    "theiapg2":             "Theia",
    "checkoutjs_revamp":    "CheckoutJS/UI",
    "checkoutjsrevamp2":    "CheckoutJS/UI",
    "notification":         "Notification",
    "pg2":                  "General/PG2",
    "purehybrid":           "Hybrid",
    "promo":                "Promo/Deals",
    "qr":                   "QR/UPI",
    "sanity":               "Sanity",
    "postpaid":             "Postpaid",
    "mapping_pg2":          "MappingService",
    "mapping_pg2_ppsl":     "MappingService",
    "linkservicepg2":       "LinkService",
    "rtdd":                 "RTDD",
    "redirectional":        "Redirectional",
    "ple":                  "PLE/UPI",
    "pgp-57943":            "General",
    "miscpg2":              "General/Misc",
    "r1": "Regression", "r2": "Regression", "r3": "Regression",
    "r4": "Regression", "r5": "Regression", "r6": "Regression",
    "r7": "Regression", "r8": "Regression", "r9": "Regression",
    "r10": "Regression",
    # Smoke suite names
    "miscsuitepg2":     "General/Misc",
    "miscpg2":          "General/Misc",
    "smokesuitepg2":    "General/PG2",
    "smoketest":        "Smoke",
    "smokewritecases":  "Smoke",
    "smoke":            "Smoke",
    "mastersmoke":      "Smoke",
    "cardcheck":        "Card/Smoke",
    "sanity":           "Sanity",
    "purehybrid":       "Hybrid",
    "pgp57943":         "General",
}

def _suite_to_domain(suite_filename: str) -> str:
    stem = Path(suite_filename).stem.lower().replace("-", "").replace("_", "")
    for key, domain in _SUITE_DOMAIN_MAP.items():
        if stem == key.lower().replace("-", "").replace("_", ""):
            return domain
    # Fallback: use the stem as-is
    return Path(suite_filename).stem.replace("_", " ").title()


# ── XML Parsing ───────────────────────────────────────────────────────────────

@dataclass
class MethodEntry:
    class_name: str       # e.g. "scripts.Refund"
    method_name: str      # e.g. "successfulPGOnlyDCRefund"
    suite_file: str       # e.g. "refund.xml"
    domain: str           # e.g. "Refund"
    excluded: bool = False
    smoke: bool = False   # also in smoke_suite
    java_file: Optional[Path] = None


def _parse_suite_xml(xml_path: Path, smoke: bool = False) -> Tuple[List[MethodEntry], List[MethodEntry]]:
    """
    Parse a TestNG suite XML.
    Returns (included_entries, excluded_entries).
    A class with NO <methods> block means ALL its methods are included.
    """
    included: List[MethodEntry] = []
    excluded: List[MethodEntry] = []
    domain = _suite_to_domain(xml_path.name)

    try:
        tree = ET.parse(xml_path)
    except ET.ParseError as e:
        logger.warning("Failed to parse %s: %s", xml_path.name, e)
        return included, excluded

    for cls_el in tree.iter("class"):
        cls_name = cls_el.get("name", "").strip()
        if not cls_name:
            continue

        methods_el = cls_el.find("methods")
        if methods_el is None:
            # No <methods> block — all methods in this class are stable
            included.append(MethodEntry(
                class_name=cls_name,
                method_name="*",  # wildcard = all methods
                suite_file=xml_path.name,
                domain=domain,
                excluded=False,
                smoke=smoke,
            ))
            continue

        for inc in methods_el.findall("include"):
            mname = inc.get("name", "").strip()
            if mname:
                included.append(MethodEntry(
                    class_name=cls_name,
                    method_name=mname,
                    suite_file=xml_path.name,
                    domain=domain,
                    excluded=False,
                    smoke=smoke,
                ))

        for exc in methods_el.findall("exclude"):
            mname = exc.get("name", "").strip()
            if mname:
                excluded.append(MethodEntry(
                    class_name=cls_name,
                    method_name=mname,
                    suite_file=xml_path.name,
                    domain=domain,
                    excluded=True,
                    smoke=smoke,
                ))

    return included, excluded


def parse_all_suites(pgp_root: Path) -> Tuple[Dict[str, MethodEntry], Set[str]]:
    """
    Parse all Passed_Suites XMLs + smoke_suite XMLs.

    Returns:
        stable_methods: {"{class}::{method}" → MethodEntry}  (included, not excluded)
        excluded_keys:  set of "{class}::{method}" (excluded anywhere)
    """
    passed_dir = pgp_root / "testsuite" / "Passed_Suites"
    smoke_dir  = pgp_root / "testsuite" / "smoke_suite"

    all_included: Dict[str, MethodEntry] = {}
    excluded_keys: Set[str] = set()

    # Parse Passed_Suites
    for xml_path in sorted(passed_dir.glob("*.xml")):
        inc, exc = _parse_suite_xml(xml_path, smoke=False)
        for entry in inc:
            key = f"{entry.class_name}::{entry.method_name}"
            if key not in all_included:
                all_included[key] = entry

        for entry in exc:
            key = f"{entry.class_name}::{entry.method_name}"
            excluded_keys.add(key)

    # Parse smoke suites — mark as smoke=True
    if smoke_dir.is_dir():
        for xml_path in smoke_dir.rglob("*.xml"):
            inc, exc = _parse_suite_xml(xml_path, smoke=True)
            for entry in inc:
                key = f"{entry.class_name}::{entry.method_name}"
                if key in all_included:
                    all_included[key].smoke = True  # upgrade existing entry
                else:
                    all_included[key] = entry
            for entry in exc:
                excluded_keys.add(f"{entry.class_name}::{entry.method_name}")

    # Remove excluded from stable set
    for key in excluded_keys:
        all_included.pop(key, None)

    logger.info("Parsed %d stable methods, %d excluded", len(all_included), len(excluded_keys))
    return all_included, excluded_keys


# ── Java file locator ─────────────────────────────────────────────────────────

def _class_to_java_path(class_name: str, java_test_root: Path) -> Optional[Path]:
    """Convert 'scripts.Refund' → pgp_automation/src/test/java/scripts/Refund.java"""
    rel = class_name.replace(".", "/") + ".java"
    p = java_test_root / rel
    return p if p.exists() else None


# ── Scoring signals ───────────────────────────────────────────────────────────

# Java source patterns for scoring
_RE_ASSERT_SPECIFIC  = re.compile(
    r'(validateSuccessResponse|validateFailureResponse|validateStatus|validateTxnId'
    r'|validateBankName|validateGatewayName|validateRespCode|validatePaymentMode'
    r'|validateRefund|validateSuccessRefund'
    r'|assertThat\([^)]+\)\.(isEqualTo|isIn|contains|isNotEmpty|isNotNull|matches)'
    r'|softly\.assertThat)',
    re.IGNORECASE
)
_RE_ASSERT_SHALLOW   = re.compile(r'isEqualTo\(200\)|assertTrue\(true\)|assertNotNull\(null\)')
_RE_SOFT_ASSERT      = re.compile(r'SoftAssertions|SoftAssert\b')
_RE_CALLBACK         = re.compile(r'BankResponseService|postBankResponse|callback|merchantCallback|peon', re.IGNORECASE)
_RE_ESN_MAPPING      = re.compile(r'esn|ESN|UDF_1|ORDERID.*esn|esn.*ORDERID', re.IGNORECASE)
_RE_REFUND_INITIATE  = re.compile(r'initiateRefundRequest|SyncRefund|initiateSyncRefund|AsyncRefund', re.IGNORECASE)
_RE_REFUND_STATUS    = re.compile(r'getRefundStatus|validateSuccessRefund|RefundStatus', re.IGNORECASE)
_RE_PROVIDER_NAMED   = re.compile(r'\b(HDFC|ICICI|AXIS|SBI|KOTAK|BOB|AMEX|YBL|PAYTM_UPI|NPCI)\b')
_RE_PROVIDER_FIELD   = re.compile(r'validateBankName|BANKNAME|GATEWAYNAME|validateGatewayName')
_RE_MERCHANT_ENUM    = re.compile(r'MerchantType\.\w+|Constants\.MerchantType')
_RE_HARDCODED_MID    = re.compile(r'"[0-9]{10,}"')  # long numeric strings likely MIDs
_RE_THREAD_SLEEP     = re.compile(r'Thread\.sleep')
_RE_LIFECYCLE_MULTI  = re.compile(
    r'(OrderFactory|createOrder|checkoutPage|payBy|getTxnStatus|executeUntilNotPending'
    r'|initiateRefundRequest|getRefundStatus'
    r'|BankResponseService|postBankResponse|postWebhook|merchantCallback'
    r'|UPICreateOrder|ReqVal|ProcessTxnV1)',
    re.IGNORECASE
)
_RE_FAILURE_SCENARIO = re.compile(
    r'(TXN_FAILURE|INVALID_REFUND|verifyRefundFailure|testFailure|failure|Failure'
    r'|Invalid|invalid|Error|error|declined|Decline)',
)
_RE_PENDING_HANDLING = re.compile(r'executeUntilNotPending|PENDING|pendingStatus', re.IGNORECASE)
_RE_API_ONLY         = re.compile(r'BaseApi|BaseApiV2|executeAndReturn\(\)|\.execute\(\)')
_RE_FEATURE_ANNOT    = re.compile(r'@Feature\s*\(')
_RE_ASSERT_ALL       = re.compile(r'\.assertAll\(\)|\.AssertAll\(\)|softly\.assertAll\(\)')


@dataclass
class ScoreBreakdown:
    class_name: str
    method_name: str
    suite_file: str
    domain: str
    smoke: bool

    d1_business_depth:    int = 0   # 0-5
    d2_assertion_quality: int = 0   # 0-5
    d3_provider_coverage: int = 0   # 0-3
    d4_callback_validation: int = 0 # 0-3
    d5_refund_coverage:   int = 0   # 0-2
    d6_maintainability:   int = 0   # 0-3
    d7_location_bonus:    int = 0   # 0-3

    notes: List[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return (self.d1_business_depth + self.d2_assertion_quality +
                self.d3_provider_coverage + self.d4_callback_validation +
                self.d5_refund_coverage + self.d6_maintainability +
                self.d7_location_bonus)

    def to_dict(self) -> dict:
        return {
            "class": self.class_name,
            "method": self.method_name,
            "suite": self.suite_file,
            "domain": self.domain,
            "smoke": self.smoke,
            "total": self.total,
            "breakdown": {
                "business_depth":    self.d1_business_depth,
                "assertion_quality": self.d2_assertion_quality,
                "provider_coverage": self.d3_provider_coverage,
                "callback_validation": self.d4_callback_validation,
                "refund_coverage":   self.d5_refund_coverage,
                "maintainability":   self.d6_maintainability,
                "location_bonus":    self.d7_location_bonus,
            },
            "notes": self.notes,
        }


def _score_method(
    class_name: str,
    method_name: str,
    suite_file: str,
    domain: str,
    smoke: bool,
    java_src: str,          # full file source
    method_src: str,        # method body only (empty if wildcard)
) -> ScoreBreakdown:
    """Score a single test method on 7 dimensions."""

    score = ScoreBreakdown(
        class_name=class_name,
        method_name=method_name,
        suite_file=suite_file,
        domain=domain,
        smoke=smoke,
    )

    # Use method body if available, else whole file (for wildcard "*")
    src = method_src if method_src.strip() else java_src

    # ── D1: Business Depth (0-5) ──────────────────────────────────────────────
    lifecycle_hits = len(_RE_LIFECYCLE_MULTI.findall(src))
    if lifecycle_hits >= 3:
        score.d1_business_depth += 2
        score.notes.append("multi-step lifecycle")
    elif lifecycle_hits >= 2:
        score.d1_business_depth += 1

    if _RE_FAILURE_SCENARIO.search(method_name) or _RE_FAILURE_SCENARIO.search(src[:500]):
        score.d1_business_depth += 1
        score.notes.append("failure scenario")

    if _RE_PENDING_HANDLING.search(src):
        score.d1_business_depth += 1
        score.notes.append("pending state handling")

    if _RE_API_ONLY.search(src) and "payBy" not in src and "CashierPage" not in src:
        score.d1_business_depth += 1
        score.notes.append("API test (stable)")

    score.d1_business_depth = min(score.d1_business_depth, 5)

    # ── D2: Assertion Quality (0-5) ───────────────────────────────────────────
    specific_hits = len(_RE_ASSERT_SPECIFIC.findall(src))
    if specific_hits >= 5:
        score.d2_assertion_quality += 3
    elif specific_hits >= 3:
        score.d2_assertion_quality += 2
    elif specific_hits >= 1:
        score.d2_assertion_quality += 1

    if _RE_SOFT_ASSERT.search(src):
        score.d2_assertion_quality += 1
        score.notes.append("soft assertions")

    if _RE_ASSERT_ALL.search(src):
        score.d2_assertion_quality += 1
        score.notes.append("assertAll present")

    shallow_hits = len(_RE_ASSERT_SHALLOW.findall(src))
    if shallow_hits > 0:
        score.d2_assertion_quality = max(0, score.d2_assertion_quality - 1)

    score.d2_assertion_quality = min(score.d2_assertion_quality, 5)

    # ── D3: Provider Coverage (0-3) ───────────────────────────────────────────
    providers = set(_RE_PROVIDER_NAMED.findall(src))
    if providers:
        score.d3_provider_coverage += 2 if len(providers) >= 2 else 1
        score.notes.append(f"providers: {','.join(sorted(providers)[:3])}")

    if _RE_PROVIDER_FIELD.search(src):
        score.d3_provider_coverage += 1
        score.notes.append("provider field assertion")

    score.d3_provider_coverage = min(score.d3_provider_coverage, 3)

    # ── D4: Callback Validation (0-3) ─────────────────────────────────────────
    if _RE_CALLBACK.search(src):
        score.d4_callback_validation += 1
        score.notes.append("callback/peon present")

    if _RE_ESN_MAPPING.search(src):
        score.d4_callback_validation += 1
        score.notes.append("ESN mapping")

    # If callback AND specific assertions both present
    if score.d4_callback_validation >= 1 and specific_hits >= 2:
        score.d4_callback_validation = min(score.d4_callback_validation + 1, 3)

    score.d4_callback_validation = min(score.d4_callback_validation, 3)

    # ── D5: Refund Coverage (0-2) ─────────────────────────────────────────────
    if _RE_REFUND_INITIATE.search(src):
        score.d5_refund_coverage += 1
        score.notes.append("refund initiation")
    if _RE_REFUND_STATUS.search(src):
        score.d5_refund_coverage += 1
        score.notes.append("refund status poll")

    score.d5_refund_coverage = min(score.d5_refund_coverage, 2)

    # ── D6: Maintainability (0-3) ─────────────────────────────────────────────
    if _RE_MERCHANT_ENUM.search(src):
        score.d6_maintainability += 1
    else:
        score.notes.append("warn: no MerchantType enum")

    if not _RE_THREAD_SLEEP.search(src):
        score.d6_maintainability += 1
    else:
        score.notes.append("warn: Thread.sleep present")

    if not _RE_HARDCODED_MID.search(src):
        score.d6_maintainability += 1
    else:
        score.notes.append("warn: possible hardcoded MID")

    score.d6_maintainability = min(score.d6_maintainability, 3)

    # ── D7: Location Bonus (0-3) ──────────────────────────────────────────────
    # Already in Passed_Suites = +2 (guaranteed since we only score from there)
    score.d7_location_bonus = 2
    if smoke:
        score.d7_location_bonus = 3
        score.notes.append("smoke suite")

    return score


# ── Method body extractor ─────────────────────────────────────────────────────

_RE_METHOD_START = re.compile(
    r'(@\w+[^@{]*?)?'
    r'(?:public|protected)\s+(?:(?:static|void|final)\s+)*'
    r'(?:void|[\w<>\[\]]+)\s+',
    re.DOTALL
)

def _extract_method_body(src: str, method_name: str) -> str:
    """Extract the body of a specific test method from Java source."""
    # Find: public void methodName(  or  public ReturnType methodName(
    pattern = re.compile(
        r'(?:@\w+[^\n]*\n\s*)*'         # annotations
        r'public\s+\w[\w<>\[\]]*\s+'    # public ReturnType
        r'' + re.escape(method_name) + r'\s*\([^)]*\)',
        re.DOTALL
    )
    m = pattern.search(src)
    if not m:
        return ""

    start = m.start()
    # Find opening brace
    brace_pos = src.find('{', m.end())
    if brace_pos < 0:
        return ""

    # Count braces to find end of method
    depth = 0
    i = brace_pos
    while i < len(src):
        if src[i] == '{':
            depth += 1
        elif src[i] == '}':
            depth -= 1
            if depth == 0:
                return src[start:i+1]
        i += 1
    return src[start:]  # fallback


# ── Main scoring pipeline ─────────────────────────────────────────────────────

def score_all(pgp_root: Path) -> List[ScoreBreakdown]:
    """
    Parse all Passed_Suites XMLs, score each stable method, return sorted results.
    """
    java_test_root = pgp_root / "src" / "test" / "java"

    stable_methods, _ = parse_all_suites(pgp_root)

    # Group by class to avoid re-reading files
    class_to_methods: Dict[str, List[MethodEntry]] = {}
    for key, entry in stable_methods.items():
        class_to_methods.setdefault(entry.class_name, []).append(entry)

    results: List[ScoreBreakdown] = []
    files_read = 0

    for class_name, entries in class_to_methods.items():
        java_path = _class_to_java_path(class_name, java_test_root)
        if java_path is None:
            # Class not found in test source — skip
            continue

        try:
            java_src = java_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        files_read += 1

        for entry in entries:
            if entry.method_name == "*":
                # Wildcard: score the whole class as one representative entry
                # Use class name as the "method" for display
                s = _score_method(
                    class_name=class_name,
                    method_name="(all methods)",
                    suite_file=entry.suite_file,
                    domain=entry.domain,
                    smoke=entry.smoke,
                    java_src=java_src,
                    method_src="",
                )
                results.append(s)
            else:
                method_src = _extract_method_body(java_src, entry.method_name)
                s = _score_method(
                    class_name=class_name,
                    method_name=entry.method_name,
                    suite_file=entry.suite_file,
                    domain=entry.domain,
                    smoke=entry.smoke,
                    java_src=java_src,
                    method_src=method_src,
                )
                results.append(s)

    logger.info("Scored %d methods from %d Java files", len(results), files_read)
    # Sort by total score descending, then by smoke (smoke tests first at same score)
    results.sort(key=lambda s: (s.total, s.smoke), reverse=True)
    return results


# ── Output builders ───────────────────────────────────────────────────────────

def build_candidates_yaml(
    results: List[ScoreBreakdown],
    top_n: int = 50,
    max_per_domain: int = 6,
) -> dict:
    """
    Build the candidates_top50.yaml structure with diversity constraint.
    max_per_domain: max candidates from any single domain (prevents EMI dominating).
    """
    domain_count: Dict[str, int] = {}
    top: List[ScoreBreakdown] = []
    for s in results:
        if len(top) >= top_n:
            break
        cnt = domain_count.get(s.domain, 0)
        if cnt >= max_per_domain:
            continue
        top.append(s)
        domain_count[s.domain] = cnt + 1

    # Domain distribution
    domain_counts: Dict[str, int] = {}
    for s in top:
        domain_counts[s.domain] = domain_counts.get(s.domain, 0) + 1

    candidates = []
    for rank, s in enumerate(top, 1):
        candidates.append({
            "rank": rank,
            "class": s.class_name,
            "method": s.method_name,
            "suite": s.suite_file,
            "domain": s.domain,
            "smoke": s.smoke,
            "score": s.total,
            "breakdown": {
                "business_depth":      s.d1_business_depth,
                "assertion_quality":   s.d2_assertion_quality,
                "provider_coverage":   s.d3_provider_coverage,
                "callback_validation": s.d4_callback_validation,
                "refund_coverage":     s.d5_refund_coverage,
                "maintainability":     s.d6_maintainability,
                "location_bonus":      s.d7_location_bonus,
            },
            "notes": s.notes,
            "review_status": "pending",
            "reviewer_notes": "",
            "approved": False,
        })

    return {
        "_meta": {
            "description": "Top candidates for Golden Test selection — requires human review",
            "total_candidates": len(candidates),
            "max_score": 24,
            "note": "Human must approve before a test becomes a Golden Test",
            "next_step": "Run: python main.py knowledge review-tests",
        },
        "domain_distribution": domain_counts,
        "candidates": candidates,
    }


def build_score_report_yaml(results: List[ScoreBreakdown]) -> dict:
    """Build the full score_report.yaml (all scored methods)."""
    domain_counts: Dict[str, int] = {}
    score_dist: Dict[int, int] = {}
    for s in results:
        domain_counts[s.domain] = domain_counts.get(s.domain, 0) + 1
        score_dist[s.total] = score_dist.get(s.total, 0) + 1

    return {
        "_meta": {
            "total_scored": len(results),
            "score_distribution": dict(sorted(score_dist.items(), reverse=True)),
            "domain_distribution": domain_counts,
        },
        "all_scored": [s.to_dict() for s in results[:1000]],  # cap to 1000 for file size
    }


# ── Main entry point ──────────────────────────────────────────────────────────

def score(
    pgp_root: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    top_n: int = 50,
    max_per_domain: int = 6,
) -> dict:
    """
    Score all stable test methods and write output YAML files.
    Returns summary stats.
    """
    if pgp_root is None:
        qacopilot_root = Path(__file__).resolve().parents[3]
        pgp_root = qacopilot_root.parent / "pgp_automation"

    if not pgp_root.is_dir():
        raise RuntimeError(f"pgp_automation not found at {pgp_root}")

    if output_dir is None:
        qacopilot_root = Path(__file__).resolve().parents[3]
        output_dir = qacopilot_root / "knowledge" / "golden_tests"

    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"Scoring tests from: {pgp_root}")
    print(f"Output:             {output_dir}")
    print()

    results = score_all(pgp_root)

    if not results:
        print("No scoreable tests found. Check pgp_automation path.")
        return {}

    # Score distribution summary
    high   = sum(1 for s in results if s.total >= 16)
    medium = sum(1 for s in results if 10 <= s.total < 16)
    low    = sum(1 for s in results if s.total < 10)
    smoke  = sum(1 for s in results if s.smoke)

    print(f"Total scored:   {len(results)}")
    print(f"High (≥16):     {high}")
    print(f"Medium (10-15): {medium}")
    print(f"Low (<10):      {low}")
    print(f"Smoke suite:    {smoke}")
    print()

    # Domain distribution of top 50
    top50 = results[:top_n]
    domain_counts: Dict[str, int] = {}
    for s in top50:
        domain_counts[s.domain] = domain_counts.get(s.domain, 0) + 1
    print(f"Top {top_n} domain distribution:")
    for domain, count in sorted(domain_counts.items(), key=lambda x: -x[1]):
        print(f"  {domain}: {count}")
    print()

    # Write candidates_top50.yaml
    cand_data = build_candidates_yaml(results, top_n, max_per_domain=max_per_domain)
    cand_path = output_dir / f"candidates_top{top_n}.yaml"
    cand_path.write_text(
        yaml.dump(cand_data, allow_unicode=True, default_flow_style=False, sort_keys=False, width=120),
        encoding="utf-8"
    )
    print(f"candidates_top{top_n}.yaml — written")

    # Write score_report.yaml
    report_data = build_score_report_yaml(results)
    report_path = output_dir / "score_report.yaml"
    report_path.write_text(
        yaml.dump(report_data, allow_unicode=True, default_flow_style=False, sort_keys=False, width=120),
        encoding="utf-8"
    )
    print(f"score_report.yaml          — written ({len(results)} entries)")

    return {
        "total_scored": len(results),
        "high_quality": high,
        "smoke_tests":  smoke,
        "top_n": top_n,
        "candidates_path": str(cand_path),
        "report_path": str(report_path),
    }


# ── CLI shim ──────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import argparse
    parser = argparse.ArgumentParser(description="Score pgp_automation test methods")
    parser.add_argument("--pgp-root",   type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--top",        type=int,  default=50)
    args = parser.parse_args()
    score(pgp_root=args.pgp_root, output_dir=args.output_dir, top_n=args.top)
