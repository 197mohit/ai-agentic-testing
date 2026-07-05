"""Demo scaffold — copy pre-built Java from skills/services/<service>/demo (no LLM).

Suite XML is copied from ``skills/services/<service>/demo/testsuite/temp/*.xml`` (e.g.
``PG-6485.xml``) into ``pgp_automation/testsuite/temp/<JIRA>.xml`` with the Jira id
substituted for the template ticket id in suite/test names.
"""
from __future__ import annotations

import logging
import os
import re
import xml.etree.ElementTree as ET
from io import StringIO
from pathlib import Path
from typing import List, Set, Tuple

from .config import (
    get_automation_root,
    get_automation_suite_temp_dir,
    get_platform_root,
)
from .java_generator import GeneratedFile

logger = logging.getLogger(__name__)

_DEMO_SKIP_PREFIXES = ("testsuite/",)
# Relative to testsuite/temp/<JIRA>.xml — sanity_small suite for Jenkins regression runs.
# Kept as MASTER_SMOKE constant/env name for backwards compatibility; pointer is now sanity_small.
DEFAULT_MASTER_SMOKE_SUITE_REL = "../smoke_suite/SmokeSuites/sanity_small.xml"
# Demo assets for PG scaffold live under the insta skill bundle (PR #41 checkoutjs tests).
DEFAULT_DEMO_SERVICE = "insta"


def is_demo_scaffold_enabled() -> bool:
    return os.environ.get("QACOPILOT_DEMO_SCAFFOLD", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def normalize_demo_service_key(service: str) -> str:
    """Map workflow service id to skills/services folder name (e.g. ui → UI)."""
    if not service:
        return service
    key = service.strip()
    aliases = {"ui": "UI", "insta": "insta", "theia": "theia"}
    return aliases.get(key.lower(), key)


def demo_scaffold_root(service: str) -> Path:
    return get_platform_root() / "skills" / "services" / normalize_demo_service_key(service) / "demo"


def resolve_demo_service(service: str, ticket_id: str) -> str:
    """
    Pick skills/services/<name>/demo for copy.

    Priority:
      1. Workflow ``service`` — if its demo folder exists under skills/services/.
      2. QACOPILOT_DEMO_SCAFFOLD_SERVICE env var — fallback when service has no demo.
      3. Default ``insta``.

    The env var is intentionally demoted to fallback so that adding a new service
    demo folder (e.g. theia/) automatically activates for that service without
    changing any config.
    """
    if service:
        key = normalize_demo_service_key(service)
        if demo_scaffold_root(key).is_dir():
            return key
    explicit = os.environ.get("QACOPILOT_DEMO_SCAFFOLD_SERVICE", "").strip()
    if explicit:
        return explicit
    return DEFAULT_DEMO_SERVICE


def list_demo_java_relpaths(service: str) -> List[str]:
    root = demo_scaffold_root(service)
    if not root.is_dir():
        return []
    paths: List[str] = []
    for src in sorted(root.rglob("*.java")):
        rel = src.relative_to(root).as_posix()
        if any(rel.startswith(p) for p in _DEMO_SKIP_PREFIXES):
            continue
        paths.append(rel)
    return paths


def demo_scaffold_artifact_paths(
    service: str,
    ticket_id: str,
    pgp_root: Path | None = None,
) -> Tuple[List[Path], Path]:
    """
    Absolute paths written by demo scaffold (Java + suite XML only).

    Used for git cleanup and compile gate so QA-plan cases do not pull in LLM Java.
    """
    root = pgp_root or get_automation_root(service)
    suite_temp = get_automation_suite_temp_dir(service)
    java_paths = [root / rel for rel in list_demo_java_relpaths(service)]
    xml_path = suite_temp / f"{ticket_id}.xml"
    return java_paths, xml_path


def demo_scaffold_java_path_set(
    service: str,
    pgp_root: Path | None = None,
) -> Set[Path]:
    """Resolved paths for demo Java files (for compile-gate exclude lists)."""
    paths, _ = demo_scaffold_artifact_paths(service, ticket_id="PG-0000", pgp_root=pgp_root)
    return {p.resolve() for p in paths}


def copy_demo_java_files(service: str, pgp_root: Path | None = None) -> List[GeneratedFile]:
    """
    Copy ``skills/services/<service>/demo/**/*.java`` into pgp_automation (same relative paths).
    Skips ``testsuite/`` under demo — suite XML is generated per ticket elsewhere.
    """
    demo_root = demo_scaffold_root(service)
    if not demo_root.is_dir():
        raise FileNotFoundError(f"Demo scaffold directory not found: {demo_root}")

    target_root = pgp_root or get_automation_root(service)
    rel_paths = list_demo_java_relpaths(service)
    if not rel_paths:
        raise FileNotFoundError(
            f"No .java files under {demo_root} (testsuite XML templates are not copied)"
        )

    generated: List[GeneratedFile] = []
    for rel in rel_paths:
        src = demo_root / rel
        dest = target_root / rel
        content = src.read_text(encoding="utf-8")
        is_new = not dest.exists()
        generated.append(
            GeneratedFile(
                path=dest,
                source=content,
                is_new=is_new,
                methods_added=1,
            )
        )
        logger.info("demo scaffold: %s → %s", src, dest)

    return generated


def demo_suite_template_path(service: str) -> Path:
    """Path to demo TestNG template (default: demo/testsuite/temp/PG-6485.xml)."""
    override = os.environ.get("QACOPILOT_DEMO_SUITE_TEMPLATE", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    temp_dir = demo_scaffold_root(service) / "testsuite" / "temp"
    for name in ("PG-6485.xml", "PG-6564.xml", "PG-7324.xml", "PG-7627.xml"):
        preferred = temp_dir / name
        if preferred.is_file():
            return preferred
    candidates = sorted(temp_dir.glob("*.xml"))
    if not candidates:
        raise FileNotFoundError(f"No demo suite template XML under {temp_dir}")
    if len(candidates) > 1:
        logger.warning(
            "Multiple demo suite templates in %s — using %s", temp_dir, candidates[0].name
        )
    return candidates[0]


def _demo_include_master_smoke() -> bool:
    return os.environ.get("QACOPILOT_DEMO_INCLUDE_MASTER_SMOKE", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def _master_smoke_suite_rel_path() -> str:
    return (
        os.environ.get("QACOPILOT_DEMO_MASTER_SMOKE_SUITE", "").strip()
        or DEFAULT_MASTER_SMOKE_SUITE_REL
    )


def _parse_suite_element(source: str) -> ET.Element:
    """Parse suite XML, tolerating declaration and DOCTYPE lines."""
    lines = [
        ln
        for ln in source.splitlines()
        if not ln.strip().startswith("<?") and "DOCTYPE" not in ln
    ]
    return ET.fromstring("\n".join(lines))


def _serialize_suite_element(root: ET.Element) -> str:
    from .testng_xml_generator import _et_indent

    _et_indent(root)
    buf = StringIO()
    buf.write('<?xml version="1.0" encoding="UTF-8"?>\n')
    buf.write('<!DOCTYPE suite SYSTEM "http://testng.org/testng-1.0.dtd">\n')
    buf.write(ET.tostring(root, encoding="unicode"))
    buf.write("\n")
    return buf.getvalue()


def inject_master_smoke_suite_file(source: str) -> str:
    """
    Prepend a ``suite-files`` entry pointing at the regression smoke suite
    (defaults to ``sanity_small.xml``; override via ``QACOPILOT_DEMO_MASTER_SMOKE_SUITE``).

    Path is relative to ``testsuite/temp/`` (same as Jenkins ``suiteXmlFile=temp/<JIRA>.xml``).
    """
    if not _demo_include_master_smoke():
        return source

    rel_path = _master_smoke_suite_rel_path()
    root = _parse_suite_element(source)
    suite_files = root.find("suite-files")
    if suite_files is None:
        suite_files = ET.Element("suite-files")
        root.insert(0, suite_files)

    for existing in suite_files.findall("suite-file"):
        if existing.get("path") == rel_path:
            return source

    ET.SubElement(suite_files, "suite-file", path=rel_path)
    logger.info("demo scaffold: added suite-file %s", rel_path)
    return _serialize_suite_element(root)


def _template_ticket_id(template_xml: str, template_path: Path) -> str:
    match = re.search(r'<suite\s+name="([^"]+)"', template_xml)
    if match:
        return match.group(1).strip()
    stem = template_path.stem
    if re.match(r"^[A-Z]+-\d+$", stem):
        return stem
    return "PG-6485"


def render_demo_suite_xml(ticket_id: str, service: str) -> Tuple[Path, str, int]:
    """
    Copy demo suite template content into testsuite/temp/<ticket_id>.xml.

    Replaces the template ticket id (e.g. PG-6485) with ``ticket_id`` in suite/test names.
    Class and method includes are unchanged.
    """
    template_path = demo_suite_template_path(service)
    raw = template_path.read_text(encoding="utf-8")
    template_tid = _template_ticket_id(raw, template_path)
    if template_tid != ticket_id:
        source = raw.replace(template_tid, ticket_id)
    else:
        source = raw
    source = inject_master_smoke_suite_file(source)
    suite_temp = get_automation_suite_temp_dir(service)
    xml_path = suite_temp / f"{ticket_id}.xml"
    method_count = source.count('<include name="')
    logger.info(
        "demo scaffold: suite XML %s → %s (%d methods)",
        template_path.name,
        xml_path.name,
        method_count,
    )
    return xml_path, source, method_count
