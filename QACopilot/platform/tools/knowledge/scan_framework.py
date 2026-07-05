"""
scan_framework.py — Framework Intelligence Extractor

Scans pgp_automation + autumn Java sources and produces:
  knowledge/framework/api_surface.yaml
  knowledge/framework/constants_map.yaml
  knowledge/framework/compile_traps.yaml
  knowledge/framework/assertion_patterns.yaml
  knowledge/framework/test_architecture.yaml

Usage:
  python main.py knowledge scan-framework
  python main.py knowledge scan-framework --pgp-root /path/to/pgp_automation
"""
from __future__ import annotations

import re
import sys
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

logger = logging.getLogger(__name__)

# ── Priority file list — sourced from context_loader.py ───────────────────────
# These are the files QACopilot already considers "important" for test generation.
# We derive priority class names from this list — single source of truth.

def _load_priority_class_names() -> set:
    """
    Read _JAVA_API_FILES + _AUTUMN_API_FILES from context_loader.py and
    extract class names (filename stem without .java).
    """
    loader_path = Path(__file__).resolve().parents[2] / "qacopilot" / "core" / "context_loader.py"
    names: set = set()
    if not loader_path.exists():
        logger.warning("context_loader.py not found at %s — using fallback priority list", loader_path)
        return {
            "TxnStatus", "OrderFactory", "PGPBaseTest", "Constants",
            "CashierPage", "CashierPageFactory", "ResponsePage",
            "OrderDTO", "PaymentDTO", "PGPHelpers", "BaseApi", "BaseApiV2",
            "LocalConfig", "DataReaderUtil", "DatabaseUtil", "GetPaymentStatus",
            "GetPaymentStatusDTO",
        }
    src = loader_path.read_text(encoding="utf-8")
    # Extract all quoted .java paths from _JAVA_API_FILES and _AUTUMN_API_FILES
    for path_str in re.findall(r'"([^"*]+\.java)"', src):
        stem = Path(path_str).stem   # e.g. "TxnStatus" from "com/paytm/api/TxnStatus.java"
        if stem and stem != "*":
            names.add(stem)
    logger.info("Priority classes from context_loader.py: %s", sorted(names))
    return names


# ── Path resolution ────────────────────────────────────────────────────────────

def _find_roots() -> Tuple[Optional[Path], Optional[Path]]:
    """Find pgp_automation and autumn roots from QACopilot's standard locations."""
    qacopilot_root = Path(__file__).resolve().parents[3]  # QACopilot/
    parent = qacopilot_root.parent                        # pg_automation/

    pgp = parent / "pgp_automation"
    autumn = parent / "autumn" / "autumn"

    pgp_root = pgp if pgp.is_dir() else None
    autumn_root = autumn if autumn.is_dir() else None
    return pgp_root, autumn_root


# ── Java source scanner ────────────────────────────────────────────────────────

# Regex patterns for lightweight Java parsing
_RE_PACKAGE      = re.compile(r'^\s*package\s+([\w.]+)\s*;', re.MULTILINE)
_RE_CLASS        = re.compile(
    r'^\s*public\s+(?:(?:abstract|final|static)\s+)*(?:class|interface|enum)\s+(\w+)'
    r'(?:\s+extends\s+([\w.<>, ]+?))?(?:\s+implements\s+([\w.<>, ]+?))?\s*\{',
    re.MULTILINE
)
_RE_PUBLIC_METHOD = re.compile(
    r'^\s*(?:@\w+(?:\([^)]*\))?\s+)*'          # optional annotations
    r'public\s+'
    r'(?:(?:static|final|synchronized|default|abstract)\s+)*'
    r'([\w<>\[\].,? ]+?)\s+'                    # return type
    r'(\w+)\s*'                                 # method name
    r'\(([^)]*)\)',                             # parameters
    re.MULTILINE
)
_RE_ENUM_VALUES  = re.compile(r'^\s*([A-Z][A-Z0-9_]+)\s*(?:\(|,|;|\n)', re.MULTILINE)
_RE_PUBLIC_CONST = re.compile(
    r'^\s*public\s+static\s+(?:final\s+)?(\w[\w<>]*)\s+([A-Z_][A-Z0-9_]*)\s*=\s*([^;]+);',
    re.MULTILINE
)
_RE_ANNOTATION   = re.compile(r'@(\w+)(?:\([^)]*\))?')


@dataclass
class MethodInfo:
    name: str
    return_type: str
    params: str
    is_static: bool = False
    annotations: List[str] = field(default_factory=list)
    note: str = ""


@dataclass
class ClassInfo:
    name: str
    package: str
    source_file: str
    extends: str = ""
    implements: str = ""
    methods: List[MethodInfo] = field(default_factory=list)
    constants: List[Dict] = field(default_factory=list)
    enum_values: List[str] = field(default_factory=list)
    is_enum: bool = False
    layer: str = "pgp"  # pgp | autumn


def _parse_java_file(path: Path, layer: str = "pgp") -> Optional[ClassInfo]:
    try:
        src = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return None

    pkg_match = _RE_PACKAGE.search(src)
    package = pkg_match.group(1) if pkg_match else ""

    cls_match = _RE_CLASS.search(src)
    if not cls_match:
        return None

    cls_name = cls_match.group(1)
    extends  = (cls_match.group(2) or "").strip()
    impl     = (cls_match.group(3) or "").strip()
    is_enum  = bool(re.search(r'\bpublic\s+(?:static\s+)?enum\s+' + re.escape(cls_name), src))

    info = ClassInfo(
        name=cls_name,
        package=package,
        source_file=str(path),
        extends=extends,
        implements=impl,
        is_enum=is_enum,
        layer=layer,
    )

    # Methods
    for m in _RE_PUBLIC_METHOD.finditer(src):
        ret    = m.group(1).strip()
        mname  = m.group(2).strip()
        params = re.sub(r'\s+', ' ', m.group(3).strip())
        # skip constructors (return type same as class name or empty)
        if mname == cls_name:
            continue
        is_static = bool(re.search(r'\bstatic\b', ret + " " + m.group(0)[:40]))
        # extract annotations from lines just above the match
        before = src[:m.start()].rsplit('\n', 6)
        annots = []
        for line in before[-5:]:
            annots += _RE_ANNOTATION.findall(line)
        info.methods.append(MethodInfo(
            name=mname,
            return_type=ret,
            params=params,
            is_static=is_static,
            annotations=annots,
        ))

    # Public constants (UPPER_SNAKE_CASE)
    for c in _RE_PUBLIC_CONST.finditer(src):
        info.constants.append({
            "type": c.group(1),
            "name": c.group(2),
            "value": c.group(3).strip().strip('"'),
        })

    # Enum values
    if is_enum:
        info.enum_values = _RE_ENUM_VALUES.findall(src)

    return info


# ── Scan target directories ────────────────────────────────────────────────────

# (relative to pgp_automation root or autumn root)
_PGP_SCAN_DIRS = [
    ("",               "pgp"),   # root: LocalConfig.java, GlobalConfig.java, etc.
    ("api",            "pgp"),
    ("apphelpers",     "pgp"),
    ("appconstants",   "pgp"),
    ("base/test",      "pgp"),
    ("dto",            "pgp"),
    ("pages",          "pgp"),
]
_AUTUMN_SCAN_DIRS = [
    ("src/main/java/com/paytm/framework/api",        "autumn"),
    ("src/main/java/com/paytm/framework/core",       "autumn"),
    ("src/main/java/com/paytm/framework/datareader", "autumn"),
    ("src/main/java/com/paytm/framework/reporting",  "autumn"),
    ("src/main/java/com/paytm/framework/utils",      "autumn"),
]


def _collect_classes(pgp_root: Path, autumn_root: Optional[Path]) -> List[ClassInfo]:
    classes: List[ClassInfo] = []
    src_root = pgp_root / "src" / "main" / "java" / "com" / "paytm"

    for rel_dir, layer in _PGP_SCAN_DIRS:
        target = src_root / rel_dir if rel_dir else src_root
        if not target.is_dir():
            logger.warning("PGP scan dir not found: %s", target)
            continue
        # Root package: only immediate files (no rglob) to avoid duplicate scanning
        java_files = target.glob("*.java") if rel_dir == "" else target.rglob("*.java")
        for jf in java_files:
            ci = _parse_java_file(jf, layer)
            if ci:
                classes.append(ci)

    if autumn_root:
        for rel_dir, layer in _AUTUMN_SCAN_DIRS:
            target = autumn_root / rel_dir
            if not target.is_dir():
                logger.warning("Autumn scan dir not found: %s", target)
                continue
            for jf in target.rglob("*.java"):
                ci = _parse_java_file(jf, layer)
                if ci:
                    classes.append(ci)

    return classes


# ── Build api_surface.yaml ─────────────────────────────────────────────────────

# Priority classes loaded once at module level from context_loader.py
# These get FULL method extraction (no cap) — they are the LLM's primary API reference
_PRIORITY_CLASSES: set = _load_priority_class_names()

# Classes that are noise for test generation
_SKIP_CLASSES = {
    "AnnotationTransformer", "RPTestListener", "ReporterConfig",
    "CustomExtentITestListenerAdapter", "MasterReport", "PassedReport",
}

def _build_api_surface(classes: List[ClassInfo]) -> Dict:
    out: Dict = {
        "_meta": {
            "description": "Auto-generated API surface from pgp_automation + autumn source",
            "total_classes": len(classes),
            "note": "DO NOT EDIT MANUALLY — regenerate with: python main.py knowledge scan-framework",
        },
        "priority_classes": {},
        "api_clients": {},
        "helper_classes": {},
        "page_objects": {},
        "dto_classes": {},
        "framework_classes": {},
    }

    for ci in classes:
        if ci.name in _SKIP_CLASSES:
            continue

        entry = {
            "package": ci.package,
            "import": f"{ci.package}.{ci.name}" if ci.package else ci.name,
            "layer": ci.layer,
        }
        if ci.extends:
            entry["extends"] = ci.extends
        if ci.implements:
            entry["implements"] = ci.implements
        if ci.is_enum:
            entry["type"] = "enum"
            entry["values"] = ci.enum_values[:50]  # cap
        if ci.name in _PRIORITY_CLASSES:
            entry["_priority"] = True
            entry["_source"] = "context_loader._JAVA_API_FILES"

        if ci.methods:
            # Priority classes get full method list; others capped at 40
            method_list = ci.methods if ci.name in _PRIORITY_CLASSES else ci.methods[:40]
            entry["methods"] = [
                {
                    "name": m.name,
                    "signature": f"{m.return_type} {m.name}({m.params})",
                    "returns": m.return_type,
                    **({"static": True} if m.is_static else {}),
                    **({"annotations": m.annotations} if m.annotations else {}),
                }
                for m in method_list
            ]
        if ci.constants:
            entry["constants"] = [
                {"name": c["name"], "value": c["value"], "type": c["type"]}
                for c in ci.constants[:30]
            ]

        # Route to the right bucket
        if ci.name in _PRIORITY_CLASSES:
            out["priority_classes"][ci.name] = entry
        elif "api" in ci.source_file.lower() and ci.layer == "pgp":
            out["api_clients"][ci.name] = entry
        elif "helper" in ci.name.lower() or "Helper" in ci.name:
            out["helper_classes"][ci.name] = entry
        elif "page" in ci.name.lower() or "Page" in ci.name:
            out["page_objects"][ci.name] = entry
        elif "dto" in ci.source_file.lower() or "DTO" in ci.name or "Factory" in ci.name:
            out["dto_classes"][ci.name] = entry
        elif ci.layer == "autumn":
            out["framework_classes"][ci.name] = entry
        else:
            out["api_clients"][ci.name] = entry

    # Counts
    for bucket, data in out.items():
        if isinstance(data, dict) and bucket != "_meta":
            pass
    out["_meta"]["buckets"] = {
        k: len(v) for k, v in out.items() if isinstance(v, dict) and k != "_meta"
    }
    return out


# ── Build constants_map.yaml ───────────────────────────────────────────────────

# Regex to find inner enum/interface/class blocks inside Constants.java
_RE_INNER_ENUM = re.compile(
    r'public\s+(?:static\s+)?enum\s+(\w+)\s*\{([^}]*)\}',
    re.DOTALL
)
_RE_INNER_INTERFACE = re.compile(
    r'public\s+(?:static\s+)?interface\s+(\w+)\s*\{([^}]*)\}',
    re.DOTALL
)
_RE_INTERFACE_STRING = re.compile(
    r'String\s+(\w+)\s*=\s*"([^"]*)"'
)
# Matches MerchantType entries like:  PGOnly, PGOnly_PG2_Refund,
_RE_ENUM_ENTRY = re.compile(r'\b([A-Z][A-Za-z0-9_]+)\s*(?:,|;|\()')


def _extract_constants_java_inner(constants_path: Path) -> Dict:
    """Parse Constants.java inner enums and interfaces directly."""
    src = constants_path.read_text(encoding="utf-8", errors="ignore")

    result: Dict = {"enums": {}, "interfaces": {}}

    # Extract inner enums
    for m in _RE_INNER_ENUM.finditer(src):
        enum_name = m.group(1)
        body = m.group(2)
        values = []
        for line in body.split('\n'):
            line = line.strip()
            if not line or line.startswith('//') or line.startswith('private') or line.startswith('public'):
                continue
            em = _RE_ENUM_ENTRY.match(line)
            if em:
                val = em.group(1)
                if len(val) >= 2 and not val[0].islower():
                    values.append(val)
        if values:
            result["enums"][enum_name] = {
                "values": values,
                "class": f"Constants.{enum_name}",
                "import": "com.paytm.appconstants.Constants",
            }

    # Extract inner interfaces (like PayMode, Gateway, Bank which are interfaces with String constants)
    for m in _RE_INNER_INTERFACE.finditer(src):
        iface_name = m.group(1)
        body = m.group(2)
        constants_found = _RE_INTERFACE_STRING.findall(body)
        if constants_found:
            result["interfaces"][iface_name] = {
                "constants": {k: v for k, v in constants_found},
                "class": f"Constants.{iface_name}",
                "import": "com.paytm.appconstants.Constants",
            }

    return result


def _build_constants_map(classes: List[ClassInfo], pgp_root: Optional[Path] = None) -> Dict:
    out: Dict = {
        "_meta": {
            "description": "Auto-generated constants from Constants.java and PGPBaseTest.java",
            "note": "Use these exact names in generated test code",
        },
        "enums": {},
        "interfaces": {},
        "static_constants": {},
    }

    pgpbase_class = next((c for c in classes if c.name == "PGPBaseTest"), None)

    # Parse Constants.java inner enums directly (regex on full source)
    if pgp_root:
        constants_path = pgp_root / "src/main/java/com/paytm/appconstants/Constants.java"
        if constants_path.exists():
            inner = _extract_constants_java_inner(constants_path)
            out["enums"].update(inner["enums"])
            out["interfaces"].update(inner["interfaces"])

    # PGPBaseTest.Label enum (user labels)
    if pgpbase_class:
        out["enums"]["Label"] = {
            "description": "User label enum for ResourceManager — use with userManager.acquire(Label.X)",
            "class": "PGPBaseTest.Label",
            "import": "com.paytm.base.test.PGPBaseTest",
            "note": "60+ labels — BASIC, CLOSEORDER, POSTPAID, UPIPUSH, SAVEDVPA, COFT, WALLETBALANCE, etc.",
        }

    # Key business constants — manually curated based on PROJECT_CONTEXT
    out["business_constants"] = {
        "TXN_SUCCESS": {"value": "TXN_SUCCESS", "usage": "Expected STATUS on successful payment"},
        "TXN_FAILURE": {"value": "TXN_FAILURE", "usage": "Expected STATUS on failed payment"},
        "PENDING":     {"value": "PENDING",     "usage": "STATUS when txn not yet confirmed"},
        "INVALID_REFUND_REQUEST": {"code": "600", "msg": "Invalid refund request or restricted by bank"},
        "REFUND_PENDING":         {"code": "601", "msg": "Refund request pending"},
        "TXN_SUCCESS_RESPCODE":   {"value": "01", "msg": "Txn Success"},
        "TXN_FAILURE_RESPCODE":   {"value": "810", "msg": "ORDER IS CLOSE."},
    }

    # ValidationType — critical for assertion style
    out["validation_types"] = {
        "NON_EMPTY": "Assert field is present and not empty",
        "EMPTY":     "Assert field is empty",
        "NOT_PRESENT": "Assert field is absent from response",
        "usage": "Pass to validate* methods on TxnStatus/ResponsePage: validateTxnId(ValidationType.NON_EMPTY)",
    }

    return out


# ── Build compile_traps.yaml ───────────────────────────────────────────────────

def _build_compile_traps() -> Dict:
    return {
        "_meta": {
            "description": "Known compile traps in pgp_automation test generation",
            "note": "Check this list before assuming a symbol or pattern is valid",
        },
        "traps": [
            {
                "id": "CT-001",
                "symptom": "cannot find symbol: method assertAll()",
                "cause": "TxnStatus uses AssertAll() with capital A, not assertAll()",
                "wrong":  "txnStatus.assertAll()",
                "correct": "txnStatus.AssertAll()",
                "priority": "P0",
            },
            {
                "id": "CT-002",
                "symptom": "reference to Assertions is ambiguous",
                "cause": "Both org.assertj.core.api.Assertions and org.testng.Assert are on classpath",
                "wrong":  "import org.testng.Assert;  then Assertions.assertThat(...)",
                "correct": "import org.assertj.core.api.Assertions;  // always explicit",
                "priority": "P0",
            },
            {
                "id": "CT-003",
                "symptom": "@Optional parameter ignored — test always skips",
                "cause": "@Optional without @Parameters causes TestNG to ignore the parameter binding",
                "wrong":  "@Optional(\"enhancedweb\") String theme",
                "correct": "@Parameters({\"theme\"})  @Test...  public void test(@Optional(\"enhancedweb\") String theme)",
                "priority": "P0",
            },
            {
                "id": "CT-004",
                "symptom": "cannot find symbol: method build()",
                "cause": "OrderFactory inner class used directly instead of via factory pattern",
                "wrong":  "new OrderDTO().build()",
                "correct": "new OrderFactory.PGOnly(MerchantType.PGOnly, theme).build()",
                "priority": "P0",
            },
            {
                "id": "CT-005",
                "symptom": "incompatible types: String cannot be converted to MerchantType",
                "cause": "Hardcoded MID string used where Constants.MerchantType is expected",
                "wrong":  "new OrderFactory.PGOnly(\"MID123\", theme).build()",
                "correct": "new OrderFactory.PGOnly(Constants.MerchantType.PGOnly, theme).build()",
                "note": "When you need the actual MID: MerchantType.PGOnly.getId()",
                "priority": "P0",
            },
            {
                "id": "CT-006",
                "symptom": "SoftAssert vs SoftAssertions — wrong class used",
                "cause": "TestNG SoftAssert and AssertJ SoftAssertions both exist, different API",
                "wrong":  "SoftAssert softly = new SoftAssert();  softly.assertEquals(...)",
                "correct": "SoftAssertions softly = new SoftAssertions();  softly.assertThat(...).isEqualTo(...);  softly.assertAll();",
                "note": "Prefer AssertJ SoftAssertions — more readable and consistent with rest of codebase",
                "priority": "P1",
            },
            {
                "id": "CT-007",
                "symptom": "cannot find symbol: method executeUntilNotPending()",
                "cause": "Calling on new TxnStatus() without constructor params — wrong constructor",
                "wrong":  "new TxnStatus().executeUntilNotPending()",
                "correct": "PGPHelpers.getTxnStatus(mid, orderId).executeUntilNotPending()",
                "priority": "P0",
            },
            {
                "id": "CT-008",
                "symptom": "NullPointerException at txnStatusResponse.getSTATUS()",
                "cause": "execute() not called before accessing txnStatusResponse",
                "wrong":  "TxnStatus ts = new TxnStatus(mid, orderId); ts.validateSuccessResponse();",
                "correct": "TxnStatus ts = new TxnStatus(mid, orderId); ts.execute(); ts.validateSuccessResponse(); ts.AssertAll();",
                "note": "PGPHelpers.getTxnStatus() handles execute() internally — prefer that",
                "priority": "P0",
            },
            {
                "id": "CT-009",
                "symptom": "test method not found by TestNG / not executed",
                "cause": "Method name does not follow camelCase or has underscore prefix",
                "wrong":  "public void test_successfulRefund()",
                "correct": "public void successfulRefund()",
                "note": "TestNG discovers methods by @Test annotation, but naming convention matters for reporting",
                "priority": "P1",
            },
            {
                "id": "CT-010",
                "symptom": "PGPException must be declared in throws clause",
                "cause": "Methods using MerchantManager or auth flows throw PGPException",
                "wrong":  "public void myTest() { new OrderFactory.Hybrid(...) }",
                "correct": "public void myTest() throws PGPException { new OrderFactory.Hybrid(...) }",
                "priority": "P1",
            },
            {
                "id": "CT-011",
                "symptom": "cannot access Constants.MerchantType.getId()",
                "cause": "MerchantType enum values accessed via wrong method — getId() not always available",
                "correct": "Use MerchantType.PGOnly directly in OrderFactory. For MID string: check if getId() exists or use MerchantType.PGOnly.name()",
                "priority": "P1",
            },
            {
                "id": "CT-012",
                "symptom": "DataProvider method not found",
                "cause": "@DataProvider name must exactly match dataProvider= attribute in @Test",
                "wrong":  "@DataProvider(name=\"themes\")  +  @Test(dataProvider=\"theme\")",
                "correct": "@DataProvider(name=\"theme\")  +  @Test(dataProvider=\"theme\")",
                "priority": "P1",
            },
            {
                "id": "CT-013",
                "symptom": "static import conflict — multiple getChecksum() methods",
                "cause": "PGPUtil.getChecksum and PGPHelpers.getChecksum both exist",
                "correct": "Use PGPUtil.getChecksum(merchantKey, treemap) for checksum generation. Do not static import both.",
                "priority": "P1",
            },
            {
                "id": "CT-014",
                "symptom": "userManager.getForWrite() not found",
                "cause": "Wrong method name — resource manager uses acquire(Label) pattern",
                "wrong":  "User user = userManager.getForWrite(Label.BASIC)",
                "correct": "User user = userManager.acquire(Label.BASIC)",
                "note": "getForWrite() appears in some old tests but is not the standard API",
                "priority": "P0",
            },
            {
                "id": "CT-015",
                "symptom": "Groovy JsonSlurper import compile error",
                "cause": "Groovy dependency not available in all build profiles",
                "correct": "Use Jackson ObjectMapper or RestAssured JsonPath instead of groovy.json.JsonSlurper for new tests",
                "priority": "P2",
            },
        ]
    }


# ── Build assertion_patterns.yaml ──────────────────────────────────────────────

def _build_assertion_patterns() -> Dict:
    return {
        "_meta": {
            "description": "Standard assertion patterns used in pgp_automation",
            "note": "Use these patterns — do not invent new assertion styles",
        },
        "patterns": {
            "txn_status_success": {
                "description": "Assert transaction was successful via TxnStatus API",
                "when": "After payment initiation + optional poll",
                "pattern": [
                    "TxnStatus txnStatus = PGPHelpers.getTxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());",
                    "txnStatus.validateTxnId(ValidationType.NON_EMPTY)",
                    "        .validateSuccessResponse()",
                    "        .AssertAll();",
                ],
                "note": "AssertAll() — capital A. Chain validate* before AssertAll.",
                "priority": "P0",
            },
            "txn_status_poll_until_not_pending": {
                "description": "Poll TxnStatus until transaction leaves PENDING state",
                "when": "UPI, NB, and async payment flows where result is not immediate",
                "pattern": [
                    "TxnStatus txnStatus = PGPHelpers.getTxnStatus(mid, orderId);",
                    "txnStatus.executeUntilNotPending()",
                    "         .validateSuccessResponse()",
                    "         .AssertAll();",
                ],
                "note": "Use executeUntilNotPending() — never assert on a single execute() for async flows",
                "priority": "P0",
            },
            "response_page_validation": {
                "description": "Assert payment response page fields after UI payment",
                "when": "After cashierPage.payBy() completes",
                "pattern": [
                    "ResponsePage responsePage = new ResponsePage();",
                    "responsePage.waitUntilLoads()",
                    "            .validateStatus(\"TXN_SUCCESS\")",
                    "            .validateTxnId(ValidationType.NON_EMPTY)",
                    "            .validateMid(orderDTO.getMID())",
                    "            .validateOrderId(orderDTO.getORDER_ID())",
                    "            .validateCheckSum(MerchantType.PGOnly.getKey())",
                    "            .validateResponsePageParameters()",
                    "            .assertAll();",
                ],
                "priority": "P0",
            },
            "soft_assertions": {
                "description": "Multiple assertions that all run before reporting failures",
                "when": "Validating multiple fields on same response object",
                "pattern": [
                    "SoftAssertions softly = new SoftAssertions();",
                    "softly.assertThat(response.jsonPath().getString(\"STATUS\"))",
                    "      .as(\"STATUS mismatch\")",
                    "      .isEqualTo(\"TXN_SUCCESS\");",
                    "softly.assertThat(response.jsonPath().getString(\"TXNID\"))",
                    "      .as(\"TXNID must be non-empty\")",
                    "      .isNotEmpty();",
                    "softly.assertAll();",
                ],
                "note": "Import: import org.assertj.core.api.SoftAssertions; — NOT org.testng.asserts.SoftAssert",
                "priority": "P1",
            },
            "refund_validation": {
                "description": "Full refund flow: initiate + poll status",
                "when": "After successful payment, testing refund scenario",
                "pattern": [
                    "// Step 1: initiate refund",
                    "PGPHelpers.initiateRefundRequest(mid, merchantKey, orderId, orderId, txnAmount, txnId, \"\");",
                    "// Step 2: poll refund status",
                    "PGPHelpers.getRefundStatus(mid, merchantKey, orderId, true)",
                    "          .validateSuccessRefund()",
                    "          .assertAll();",
                ],
                "note": "Never assert refund success from initiateRefundRequest() response alone — always poll getRefundStatus()",
                "priority": "P0",
            },
            "assertj_single": {
                "description": "Single field hard assertion using AssertJ",
                "when": "One-off assertion on a specific field",
                "pattern": [
                    "Assertions.assertThat(response.jsonPath().getString(\"STATUS\"))",
                    "          .as(\"STATUS should be TXN_SUCCESS\")",
                    "          .isEqualTo(\"TXN_SUCCESS\");",
                ],
                "note": "Import: import org.assertj.core.api.Assertions;",
                "priority": "P1",
            },
            "status_code_check": {
                "description": "HTTP status code assertion on API response",
                "when": "After executeAndReturn() or execute()",
                "pattern": [
                    "Assertions.assertThat(response.getStatusCode()).isEqualTo(200);",
                    "// For callbacks that may return 200/302/500:",
                    "Assertions.assertThat(response.getStatusCode()).isIn(200, 302, 500);",
                ],
                "note": "Bank callback endpoints often return 302 or 500 on success — use isIn() not strict 200",
                "priority": "P1",
            },
        }
    }


# ── Build test_architecture.yaml ───────────────────────────────────────────────

def _build_test_architecture() -> Dict:
    return {
        "_meta": {
            "description": "pgp_automation test architecture — inheritance, lifecycle, patterns",
            "source": "Derived from PROJECT_CONTEXT.md + source analysis",
        },
        "inheritance_chain": {
            "description": "Every test class must follow this chain",
            "chain": "BaseTest (autumn) → PGPBaseTest (pgp_automation) → YourTestClass",
            "declaration": "public class YourTest extends PGPBaseTest { }",
            "import": "import com.paytm.base.test.PGPBaseTest;",
        },
        "test_method_anatomy": {
            "required_annotations": ["@Test"],
            "optional_annotations": ["@Parameters", "@Owner", "@Feature", "@Step"],
            "typical_structure": [
                "1. prerequisite block (validateRefundAllowed, etc.)",
                "2. order creation (OrderFactory.X.build())",
                "3. payment execution (cashierPage.payBy() or API call)",
                "4. assertions (TxnStatus poll + validate + AssertAll)",
                "5. optional: refund or reconciliation steps",
            ],
        },
        "order_creation_patterns": {
            "PGOnly": "new OrderFactory.PGOnly(MerchantType.PGOnly, theme).build()",
            "WalletOnly": "new OrderFactory.WalletOnly(MerchantType.WalletOnly, theme, user).build()",
            "Hybrid": "new OrderFactory.Hybrid(MerchantType.Hybrid, theme, user).build()",
            "with_amount": "new OrderFactory.PGOnly(MerchantType.PGOnly, theme).setTXN_AMOUNT(\"10.50\").build()",
            "note": "Always use Constants.MerchantType enum — never raw MID strings",
        },
        "user_management": {
            "acquire": "User user = userManager.acquire(Label.BASIC);",
            "release": "// Auto-released in @AfterMethod — do NOT call release() manually",
            "with_balance": "User user = userManager.acquire(Label.WALLETBALANCE);",
            "note": "If user not available → SkipException thrown by FailureHandlingListener automatically",
        },
        "payment_execution": {
            "UI_flow": [
                "CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);",
                "cashierPage.payBy(PayMode.CC);  // or DC, NB, UPI, WALLET",
            ],
            "API_flow": [
                "// Use specific API class extending BaseApi",
                "SomePaymentApi api = new SomePaymentApi();",
                "api.buildRequest(params...);",
                "Response response = api.executeAndReturn();",
            ],
        },
        "suite_xml_structure": {
            "location": "pgp_automation/testsuite/",
            "run_command": "mvn test -DsuiteXmlFile=testsuite/YourSuite.xml -Pautomation",
            "minimal_structure": [
                "<suite name=\"your-suite\">",
                "  <test name=\"Test Name\">",
                "    <classes>",
                "      <class name=\"scripts.YourPackage.YourTest\"/>",
                "    </classes>",
                "  </test>",
                "</suite>",
            ],
        },
        "parallel_execution": {
            "thread_safe": "DriverManager uses ThreadLocal — tests are thread-safe by design",
            "user_pool": "ResourceManager ensures each thread gets a unique User",
            "caution": "Static variables in test classes break parallel execution — avoid",
        },
        "known_groups": {
            "smoke": "Fast, critical path tests — run in smoke suite",
            "bug": "Known broken — FailureHandlingListener converts failure to SKIP",
            "to_be_fixed": "Skipped before invocation",
        },
        "reporting": {
            "allure_annotations": ["@Feature", "@Owner", "@Step", "@Issue"],
            "step_logging": "report.info(\"step message\")  // logs to both Allure and ReportPortal",
            "note": "report is inherited from PGPBaseTest as Reporter.report",
        },
    }


# ── Main entry point ───────────────────────────────────────────────────────────

def scan(pgp_root: Optional[Path] = None, autumn_root: Optional[Path] = None,
         output_dir: Optional[Path] = None) -> Dict[str, Path]:
    """
    Scan framework and write knowledge/framework/*.yaml files.
    Returns dict of {filename: path_written}.
    """
    if pgp_root is None or autumn_root is None:
        auto_pgp, auto_autumn = _find_roots()
        pgp_root    = pgp_root    or auto_pgp
        autumn_root = autumn_root or auto_autumn

    if pgp_root is None:
        raise RuntimeError(
            "pgp_automation root not found. Set PGP_AUTOMATION_ROOT env var or "
            "place QACopilot next to pgp_automation."
        )

    if output_dir is None:
        qacopilot_root = Path(__file__).resolve().parents[3]
        output_dir = qacopilot_root / "knowledge" / "framework"

    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"Scanning pgp_automation: {pgp_root}")
    print(f"Scanning autumn:         {autumn_root or '(not found — skipping)'}")
    print(f"Output:                  {output_dir}")
    print()

    # 1. Collect all classes
    classes = _collect_classes(pgp_root, autumn_root)
    print(f"Parsed {len(classes)} Java classes")

    written: Dict[str, Path] = {}

    # 2. api_surface.yaml
    api_surface = _build_api_surface(classes)
    p = output_dir / "api_surface.yaml"
    p.write_text(_dump_yaml(api_surface), encoding="utf-8")
    total_methods = sum(
        len(v.get("methods", [])) for bucket in api_surface.values()
        if isinstance(bucket, dict)
        for v in bucket.values() if isinstance(v, dict)
    )
    print(f"api_surface.yaml      — {len(classes)} classes, ~{total_methods} methods")
    written["api_surface"] = p

    # 3. constants_map.yaml
    constants_map = _build_constants_map(classes, pgp_root=pgp_root)
    p = output_dir / "constants_map.yaml"
    p.write_text(_dump_yaml(constants_map), encoding="utf-8")
    print(f"constants_map.yaml    — {len(constants_map.get('enums', {}))} enums")
    written["constants_map"] = p

    # 4. compile_traps.yaml
    traps = _build_compile_traps()
    p = output_dir / "compile_traps.yaml"
    p.write_text(_dump_yaml(traps), encoding="utf-8")
    print(f"compile_traps.yaml    — {len(traps['traps'])} traps seeded")
    written["compile_traps"] = p

    # 5. assertion_patterns.yaml
    patterns = _build_assertion_patterns()
    p = output_dir / "assertion_patterns.yaml"
    p.write_text(_dump_yaml(patterns), encoding="utf-8")
    print(f"assertion_patterns.yaml — {len(patterns['patterns'])} patterns")
    written["assertion_patterns"] = p

    # 6. test_architecture.yaml
    arch = _build_test_architecture()
    p = output_dir / "test_architecture.yaml"
    p.write_text(_dump_yaml(arch), encoding="utf-8")
    print(f"test_architecture.yaml — written")
    written["test_architecture"] = p

    print(f"\nDone. Knowledge files written to: {output_dir}")
    return written


def _dump_yaml(data: Dict) -> str:
    return yaml.dump(data, allow_unicode=True, default_flow_style=False,
                     sort_keys=False, width=120)


# ── CLI shim (called from main.py knowledge scan-framework) ───────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import argparse
    parser = argparse.ArgumentParser(description="Scan framework and build knowledge/framework/ YAML files")
    parser.add_argument("--pgp-root",    type=Path, default=None)
    parser.add_argument("--autumn-root", type=Path, default=None)
    parser.add_argument("--output-dir",  type=Path, default=None)
    args = parser.parse_args()
    scan(pgp_root=args.pgp_root, autumn_root=args.autumn_root, output_dir=args.output_dir)
