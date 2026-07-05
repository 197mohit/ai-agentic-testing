"""Generate TestNG XML suite files matching the existing pg_automation format."""
from __future__ import annotations

import sys
from collections import defaultdict
from io import StringIO
from pathlib import Path
from typing import List, Optional, Tuple
import xml.etree.ElementTree as ET


def _et_indent(root, space: str = "    ") -> None:
    """ET.indent() backport — ET.indent added in Python 3.9."""
    if sys.version_info >= (3, 9):
        ET.indent(root, space=space)
        return
    _indent_elem(root, space, level=0)


def _indent_elem(elem, space: str, level: int) -> None:
    i = "\n" + level * space
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = i + space
        if not elem.tail or not elem.tail.strip():
            elem.tail = i
        for child in elem:
            _indent_elem(child, space, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = i
    elif level and (not elem.tail or not elem.tail.strip()):
        elem.tail = i

from .automation_context import current_automation_service
from .config import get_automation_suite_temp_dir
from .test_parser import TestCase


def _testsuite_temp_dir(service: Optional[str] = None) -> Path:
    return get_automation_suite_temp_dir(service or current_automation_service())


def _xml_source(ticket_id: str, cases: List[TestCase]) -> str:
    by_class: dict = defaultdict(list)
    for tc in cases:
        by_class[tc.fqn].append(tc)

    class_blocks = []
    for fqn, tc_list in by_class.items():
        method_lines = "\n".join(
            f'                    <include name="{tc.method_name}"/>'
            for tc in tc_list
        )
        class_blocks.append(
            f'            <class name="{fqn}">\n'
            f'                <methods>\n'
            f'{method_lines}\n'
            f'                </methods>\n'
            f'            </class>'
        )

    classes_block = "\n".join(class_blocks)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE suite SYSTEM "http://testng.org/testng-1.0.dtd">\n'
        f'<suite name="{ticket_id}" verbose="1">\n\n'
        f'    <test name="{ticket_id}-Tests">\n'
        f'        <classes>\n'
        f'{classes_block}\n'
        f'        </classes>\n'
        f'    </test>\n\n'
        f'</suite>\n'
    )


def _merge_into_existing(xml_path: Path, cases: List[TestCase]) -> Tuple[str, int]:
    tree = ET.parse(xml_path)
    root = tree.getroot()

    existing: dict = defaultdict(set)
    for cls_el in root.iter("class"):
        cname = cls_el.get("name", "")
        for inc in cls_el.iter("include"):
            existing[cname].add(inc.get("name", ""))

    added = 0
    test_el = root.find("test")
    if test_el is None:
        test_el = ET.SubElement(root, "test", name="merged")
    classes_el = test_el.find("classes")
    if classes_el is None:
        classes_el = ET.SubElement(test_el, "classes")

    by_class: dict = defaultdict(list)
    for tc in cases:
        by_class[tc.fqn].append(tc)

    for fqn, tc_list in by_class.items():
        cls_el = next(
            (c for c in classes_el.findall("class") if c.get("name") == fqn), None
        )
        if cls_el is None:
            cls_el = ET.SubElement(classes_el, "class", name=fqn)
        methods_el = cls_el.find("methods")
        if methods_el is None:
            methods_el = ET.SubElement(cls_el, "methods")
        for tc in tc_list:
            if tc.method_name not in existing[fqn]:
                ET.SubElement(methods_el, "include", name=tc.method_name)
                added += 1

    _et_indent(root)
    buf = StringIO()
    buf.write('<?xml version="1.0" encoding="UTF-8"?>\n')
    buf.write('<!DOCTYPE suite SYSTEM "http://testng.org/testng-1.0.dtd">\n')
    buf.write(ET.tostring(root, encoding="unicode"))
    buf.write("\n")
    return buf.getvalue(), added


def generate(
    ticket_id: str,
    cases: List[TestCase],
    service: str = "",
) -> Tuple[Path, str, bool, int]:
    try:
        from .demo_scaffold import is_demo_scaffold_enabled, render_demo_suite_xml, resolve_demo_service

        if is_demo_scaffold_enabled():
            demo_svc = resolve_demo_service(service, ticket_id)
            xml_path, source, method_count = render_demo_suite_xml(ticket_id, demo_svc)
            return xml_path, source, True, method_count
    except ImportError:
        pass

    xml_path = _testsuite_temp_dir(service) / f"{ticket_id}.xml"
    if xml_path.exists():
        source, added = _merge_into_existing(xml_path, cases)
        return xml_path, source, False, added
    source = _xml_source(ticket_id, cases)
    return xml_path, source, True, len(cases)


def write(xml_path: Path, source: str) -> None:
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    xml_path.write_text(source, encoding="utf-8")
