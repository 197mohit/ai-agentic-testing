"""Generate Java TestNG source from parsed TestCase objects.

With impl_map: uses LLM-generated full method bodies.
Without impl_map: falls back to TODO stubs.
"""
from __future__ import annotations

import functools
import logging
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .test_parser import TestCase

logger = logging.getLogger(__name__)


# ── Rewrite rule loader ────────────────────────────────────────────────────────

@functools.lru_cache(maxsize=32)
def _load_rewrite_rules(service: Optional[str] = None) -> List[Tuple[str, str]]:
    """Load (wrong, correct) pairs from yaml — cached per service.

    Merges:
      1. skills/_shared/rewrite-rules.yaml  (global, always loaded)
      2. skills/services/{service}/java-api-index.yaml  rewrite_rules: section (optional)

    Adding a rule to yaml requires no Python code change and takes effect
    on the next process start (lru_cache is process-scoped).
    """
    try:
        import yaml
    except ImportError:
        logger.debug("[rewrite_rules] pyyaml not installed — using empty rule set")
        return []

    from .config import get_platform_root
    rules: List[Tuple[str, str]] = []

    # 1. Global rules
    global_path = get_platform_root() / "skills" / "_shared" / "rewrite-rules.yaml"
    if global_path.exists():
        try:
            data = yaml.safe_load(global_path.read_text(encoding="utf-8")) or {}
            for entry in data.get("rewrite_rules", []):
                if "wrong" in entry and "correct" in entry:
                    rules.append((entry["wrong"], entry["correct"]))
        except Exception as e:
            logger.debug("[rewrite_rules] global load failed: %s", e)

    # 2. Service-specific rules (java-api-index.yaml rewrite_rules: section)
    if service:
        svc_path = get_platform_root() / "skills" / "services" / service / "java-api-index.yaml"
        if svc_path.exists():
            try:
                data = yaml.safe_load(svc_path.read_text(encoding="utf-8")) or {}
                for entry in data.get("rewrite_rules", []):
                    if "wrong" in entry and "correct" in entry:
                        rules.append((entry["wrong"], entry["correct"]))
            except Exception as e:
                logger.debug("[rewrite_rules] service load failed (%s): %s", service, e)

    logger.debug("[rewrite_rules] loaded %d rules (service=%s)", len(rules), service)
    return rules

_PRIORITY_TO_GROUPS = {
    "P0": '{"smoke", "regression"}',
    "P1": '{"regression"}',
    "P2": '{"sanity"}',
}

# Canonical imports for pgp_automation tests. Used selectively — only those whose
# simple class name appears in the generated source are emitted (see _selective_imports).
_CANONICAL_IMPORT_LINES = [
    "import java.time.Duration;",
    "import com.paytm.LocalConfig;",
    "import com.paytm.api.GetPaymentStatus;",
    "import com.paytm.api.TxnStatus;",
    "import com.paytm.api.nativeAPI.InitTxn;",
    "import com.paytm.apphelpers.CommonHelpers;",
    "import com.paytm.apphelpers.NativeHelpers;",
    "import com.paytm.apphelpers.PGPHelpers;",
    "import com.paytm.appconstants.Constants;",
    "import com.paytm.base.test.PGPBaseTest;",
    "import com.paytm.base.test.User;",
    "import com.paytm.dto.GetPaymentStatusRequest.GetPaymentStatusDTO;",
    "import com.paytm.dto.NativeDTO.InitTxn.InitTxnDTO;",
    "import com.paytm.dto.NativeDTO.InitTxn.response.InitTxnResponseDTO;",
    "import com.paytm.dto.OrderDTO;",
    "import com.paytm.dto.OrderFactory;",
    "import com.paytm.dto.PaymentDTO;",
    "import com.paytm.dto.checkoutjs.MerchantConfig;",
    "import com.paytm.framework.api.BaseApi;",
    "import com.paytm.framework.api.BaseApiV2;",
    "import com.paytm.framework.core.DriverManager;",
    "import com.paytm.framework.reporting.Reporter;",
    "import com.paytm.framework.utils.PropertyUtil;",
    "import com.paytm.pages.CashierPage;",
    "import com.paytm.pages.CashierPageFactory;",
    "import com.paytm.pages.CheckoutJsCheckoutPage;",
    "import com.paytm.pages.CheckoutPage;",
    "import com.paytm.pages.ResponsePage;",
    "import io.qameta.allure.Feature;",
    "import io.qameta.allure.Owner;",
    "import io.restassured.path.json.JsonPath;",
    "import io.restassured.response.Response;",
    "import org.assertj.core.api.SoftAssertions;",
    "import org.openqa.selenium.By;",
    "import org.openqa.selenium.WebElement;",
    "import org.openqa.selenium.support.ui.ExpectedConditions;",
    "import org.openqa.selenium.support.ui.WebDriverWait;",
    "import org.testng.annotations.Optional;",
    "import org.testng.annotations.Parameters;",
    "import org.testng.annotations.Test;",
]

_PAGE_OBJECT_FIELDS = """    private final CheckoutPage checkoutPage = new CheckoutPage();
    private final ResponsePage responsePage = new ResponsePage();
"""


def rewrite_llm_body(text: str, service: Optional[str] = None) -> str:
    """Deterministic fixes for LLM hallucinations that are always wrong regardless of context.

    Rules are loaded from skills/_shared/rewrite-rules.yaml (global) and optionally
    from skills/services/{service}/java-api-index.yaml rewrite_rules: section.
    Adding a new rule requires only a yaml edit — no Python change.

    Regex-based rules that cannot be expressed as plain string replacements
    are kept here (SoftAssertion word-boundary, waitUntilLoads chain split).
    """
    if not text:
        return text
    s = text

    # ── Yaml-driven rules (global + service-specific) ─────────────────────────
    for wrong, correct in _load_rewrite_rules(service):
        if wrong in s:
            s = s.replace(wrong, correct)

    # ── Regex-only rules (cannot be expressed as plain string replacements) ───

    # SoftAssertion word-boundary: catches `SoftAssertion softly` (type declaration)
    # Plain replace already handles `new SoftAssertion()` via yaml rule above.
    s = re.sub(r"\bSoftAssertion\b", "SoftAssertions", s)

    # ResponsePage: waitUntilLoads() is void — cannot be chained.
    # Pattern: <indent><var>.waitUntilLoads().<method>(
    # Fix:     <indent><var>.waitUntilLoads();\n<indent><var>.<method>(
    def _split_wait_chain(m: re.Match) -> str:
        indent, var, chained = m.group(1), m.group(2), m.group(3)
        return f"{indent}{var}.waitUntilLoads();\n{indent}{var}.{chained}("

    s = re.sub(
        r"^( *)([\w]+)\.waitUntilLoads\(\)\.(\w+)\(",
        _split_wait_chain,
        s,
        flags=re.MULTILINE,
    )

    return s


def _selective_imports(source: str) -> List[str]:
    """Return only the canonical imports whose simple class name is referenced in source."""
    result = []
    for imp in _CANONICAL_IMPORT_LINES:
        simple = imp.rstrip(";").rsplit(".", 1)[-1]
        if re.search(rf"\b{re.escape(simple)}\b", source):
            result.append(imp)
    return result


def _add_missing_imports(content: str, new_source: str) -> str:
    """Insert imports referenced in new_source that are not already present in content."""
    m = re.search(r"^package\s+[\w.]+;\s*", content, re.MULTILINE)
    if not m:
        return content
    lines_to_add = []
    for imp in _selective_imports(new_source):
        fqn = imp.split()[1].rstrip(";")
        if fqn not in content:
            lines_to_add.append(imp)
    if not lines_to_add:
        return content
    insert_at = m.end()
    return content[:insert_at] + "\n" + "\n".join(lines_to_add) + "\n" + content[insert_at:]


def _ensure_page_object_fields(content: str) -> str:
    """Declare checkoutPage/responsePage if the body references them but fields are missing."""
    lines_add: List[str] = []
    uses_co = bool(re.search(r"\bcheckoutPage\.", content)) or bool(
        re.search(r"\bcheckoutPage\s*\(", content)
    )
    uses_rp = bool(re.search(r"\bresponsePage\.", content)) or bool(
        re.search(r"\bresponsePage\s*\(", content)
    )
    has_co = bool(re.search(r"\bCheckoutPage\s+checkoutPage\b", content))
    has_rp = bool(re.search(r"\bResponsePage\s+responsePage\b", content))
    if uses_co and not has_co:
        lines_add.append("    private final CheckoutPage checkoutPage = new CheckoutPage();")
    if uses_rp and not has_rp:
        lines_add.append("    private final ResponsePage responsePage = new ResponsePage();")
    if not lines_add:
        return content
    m = re.search(r"public\s+class\s+\w+\s+extends\s+PGPBaseTest\s*\{", content)
    if not m:
        return content
    insert_pos = m.end()
    block = "\n" + "\n".join(lines_add) + "\n"
    return content[:insert_pos] + block + content[insert_pos:]


def _testng_groups(tc: TestCase) -> str:
    base = _PRIORITY_TO_GROUPS.get(tc.priority.upper(), '{"regression"}')
    ticket_lower = tc.ticket_id.lower().replace("pgp-", "pg-")
    if ticket_lower:
        base = base.rstrip("}") + f', "{ticket_lower}"}}'
    return base


def _method_stub(tc: TestCase, indent: str = "    ") -> str:
    lines = []
    if tc.ticket_id:
        lines.append(f'{indent}@Feature("{tc.ticket_id}")')
    groups = _testng_groups(tc)
    lines.append(f'{indent}@Test(groups = {groups})')
    lines.append(f'{indent}public void {tc.method_name}() throws Exception {{')
    lines.append(f'{indent}    // Type: {tc.test_type} | Priority: {tc.priority}')
    if tc.precondition:
        lines.append(f'{indent}    // Precondition: {tc.precondition}')
    if tc.data_deps:
        lines.append(f'{indent}    // Data: {tc.data_deps}')
    if tc.steps:
        lines.append(f'{indent}    //')
        lines.append(f'{indent}    // Steps:')
        for i, step in enumerate(tc.steps, 1):
            lines.append(f'{indent}    //   {i}. {step}')
    if tc.assertion:
        lines.append(f'{indent}    //')
        lines.append(f'{indent}    // Assertion: {tc.assertion}')
    lines.append(f'{indent}    //')
    lines.append(f'{indent}    // TODO: Implement test body')
    lines.append(
        f'{indent}    throw new UnsupportedOperationException('
        f'"Stub not yet implemented: {tc.method_name}");'
    )
    lines.append(f'{indent}}}')
    return "\n".join(lines)


def _method_from_impl(impl_body: str, indent: str = "    ") -> str:
    """Re-indent LLM-generated method to match class indentation."""
    impl_body = rewrite_llm_body(impl_body)
    lines = impl_body.splitlines()
    result = []
    for line in lines:
        if line.strip():
            result.append(indent + line.lstrip())
        else:
            result.append("")
    return "\n".join(result)


def _class_source(class_name: str, package: str, cases: List[TestCase], ticket_id: str,
                  impl_map: Optional[Dict[str, str]] = None) -> str:
    today = date.today().isoformat()
    implemented = impl_map is not None

    # Build the class body first so we can scan it for import references.
    body_lines: List[str] = []
    label = "AUTO-GENERATED" if implemented else "AUTO-GENERATED STUB"
    body_lines.append(f"// {label} | Ticket: {ticket_id} | {today}")
    if not implemented:
        body_lines.append("// Review and implement each TODO before running.")
    body_lines.append(f"// Run: mvn clean test -DsuiteXmlFile=testsuite/temp/{ticket_id}.xml")
    body_lines.append(f'@Owner("QA")')
    body_lines.append(f"public class {class_name} extends PGPBaseTest {{")
    body_lines.append("")
    body_lines.append(_PAGE_OBJECT_FIELDS)
    body_lines.append("")
    for tc in cases:
        impl = impl_map.get(tc.method_name) if impl_map else None
        if impl:
            body_lines.append(_method_from_impl(impl))
        else:
            body_lines.append(_method_stub(tc))
        body_lines.append("")
    body_lines.append("}")
    body_str = "\n".join(body_lines)

    # Only emit imports whose simple class name actually appears in the body.
    selected = _selective_imports(body_str)

    lines: List[str] = []
    lines.append(f"package {package};")
    lines.append("")
    for imp in selected:
        lines.append(imp)
    lines.append("")
    lines.append(body_str)
    return "\n".join(lines)


def _existing_methods(java_path: Path) -> List[str]:
    if not java_path.exists():
        return []
    content = java_path.read_text(encoding="utf-8", errors="ignore")
    return _existing_method_names(content)


def _existing_method_names(content: str) -> List[str]:
    return re.findall(r"public\s+void\s+(\w+)\s*\(", content)


def _append_methods_to_existing(java_path: Path, new_cases: List[TestCase],
                                 impl_map: Optional[Dict[str, str]] = None):
    content = java_path.read_text(encoding="utf-8", errors="ignore")
    existing = _existing_method_names(content)
    to_add = [tc for tc in new_cases if tc.method_name not in existing]
    if not to_add:
        return content, 0
    method_sources = []
    for tc in to_add:
        impl = impl_map.get(tc.method_name) if impl_map else None
        if impl:
            method_sources.append(_method_from_impl(impl))
        else:
            method_sources.append(_method_stub(tc))
    new_methods_str = "\n\n".join(method_sources)
    # Only add imports that are referenced in the new methods and missing from the file.
    content = _add_missing_imports(content, new_methods_str)
    content = _ensure_page_object_fields(content)
    insertion = "\n" + new_methods_str + "\n"
    last_brace = content.rfind("}")
    if last_brace == -1:
        return content + insertion, len(to_add)
    updated = content[:last_brace] + insertion + content[last_brace:]
    return updated, len(to_add)


def strip_methods_for_repair(java_path: Path, method_names: set) -> None:
    """
    Remove only the named @Test method blocks from an existing file so the repair
    pass can re-add them with corrected implementations.  All other methods (from
    other tickets) are left untouched.  Writes the file in place.

    Used by the repair loop instead of an unconditional unlink, which would destroy
    pre-existing tests from other tickets in append-mode files.
    """
    if not java_path.exists() or not method_names:
        return
    content = java_path.read_text(encoding="utf-8", errors="ignore")
    lines = content.splitlines(keepends=True)
    out: List[str] = []
    i = 0
    while i < len(lines):
        # Only trigger on @Feature or @Test — the two annotations that open a test method.
        if re.match(r"\s*@(?:Feature|Test)\b", lines[i]):
            # Collect all consecutive annotation lines (may include @Parameters, @Owner, etc.)
            ann: List[str] = []
            j = i
            while j < len(lines) and re.match(r"\s*@", lines[j]):
                ann.append(lines[j])
                j += 1
            # Skip blank separator lines between annotations and signature
            while j < len(lines) and not lines[j].strip():
                ann.append(lines[j])
                j += 1
            if j < len(lines):
                sig = re.search(r"public\s+void\s+(\w+)\s*\(", lines[j])
                if sig and sig.group(1) in method_names:
                    # Walk to closing brace using brace counting
                    brace, entered, k = 0, False, j
                    while k < len(lines):
                        brace += lines[k].count("{") - lines[k].count("}")
                        if brace > 0:
                            entered = True
                        if entered and brace <= 0:
                            k += 1
                            break
                        k += 1
                    # Consume trailing blank line
                    if k < len(lines) and not lines[k].strip():
                        k += 1
                    # Remove preceding blank line that separates methods
                    while out and not out[-1].strip():
                        out.pop()
                    i = k
                    continue
                else:
                    # Not a targeted method — emit annotations, continue from signature
                    out.extend(ann)
                    i = j
                    continue
            else:
                out.extend(ann)
                i = j
                continue
        out.append(lines[i])
        i += 1
    java_path.write_text("".join(out), encoding="utf-8")


class GeneratedFile:
    def __init__(self, path: Path, source: str, is_new: bool, methods_added: int):
        self.path = path
        self.source = source
        self.is_new = is_new
        self.methods_added = methods_added

    def write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.source, encoding="utf-8")

    def label(self) -> str:
        return ("CREATE" if self.is_new else "APPEND") + f"  {self.path}"


def generate(cases: List[TestCase], ticket_id: str,
             impl_map: Optional[Dict[str, str]] = None) -> List[GeneratedFile]:
    grouped: Dict[str, List[TestCase]] = defaultdict(list)
    for tc in cases:
        grouped[tc.fqn].append(tc)
    result = []
    for fqn, tc_list in grouped.items():
        tc0 = tc_list[0]
        java_path = tc0.java_file_path
        if java_path.exists():
            source, added = _append_methods_to_existing(java_path, tc_list, impl_map)
            result.append(GeneratedFile(java_path, source, is_new=False, methods_added=added))
        else:
            source = _class_source(tc0.class_name, tc0.package, tc_list, ticket_id, impl_map)
            result.append(GeneratedFile(java_path, source, is_new=True, methods_added=len(tc_list)))
    return result


