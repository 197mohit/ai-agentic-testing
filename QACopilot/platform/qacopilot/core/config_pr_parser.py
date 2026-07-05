"""
config_pr_parser.py — Parse Jira description for config property changes.

Extracts structured PropertyChange objects from Jira ticket description.
Supports 3 repo types: middleware, resources, config_server.

Jira description format:

  Middleware properties
  <ServiceName> : /etc/appconf/<filename>
  key=value
  key2=value2

  Resources properties
  <ServiceName> : /etc/appconf/project/<filename>
  key=value

  Configserver Properties:
  <serviceName>: <filename>
  key=value                   (for .properties files)
  key: value                  (for .yaml files)
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Config server services that are allowed to have PRs raised
CONFIG_SERVER_ALLOWED_SERVICES = {"pg-proxy-api-gateway", "upi-psp-processor"}

# Section header patterns in Jira description
_RE_MIDDLEWARE_HEADER = re.compile(
    r"middleware\s+propert", re.IGNORECASE
)
_RE_RESOURCES_HEADER = re.compile(
    r"resources?\s+propert", re.IGNORECASE
)
_RE_CONFIGSERVER_HEADER = re.compile(
    r"config\s*server\s+propert", re.IGNORECASE
)

# Service + file line: "ThEia : /etc/appconf/redis.properties"
_RE_SERVICE_FILE_LINE = re.compile(
    r"^([A-Za-z0-9_\-]+)\s*:\s*(/etc/appconf(?:/project)?/[^\s:]+)"
    r"(?:\s*:\s*(.+))?$"
)

# Config server service + file: "pg-proxy-api-gateway: application.properties"
_RE_CS_SERVICE_FILE = re.compile(
    r"^([A-Za-z0-9_\-]+)\s*:\s*([A-Za-z0-9_\-\.]+)\s*$"
)

# Key=value or key: value property line
_RE_KV_EQUALS = re.compile(r"^([A-Za-z0-9_.\-\[\]]+)\s*=\s*(.+)$")
_RE_KV_COLON  = re.compile(r"^([A-Za-z0-9_.\-\[\]]+)\s*:\s*(.+)$")


@dataclass
class PropertyChange:
    """A single property file change extracted from Jira description."""
    repo_type: str          # "middleware" | "resources" | "config_server"
    service: str            # service name (lowercase)
    filename: str           # just the filename, e.g. "redis.properties"
    changes: Dict[str, str] # {key: value}
    is_yaml: bool = False   # True for .yml/.yaml config_server files


def parse_jira_description(description: str) -> List[PropertyChange]:
    """
    Parse Jira ticket description and extract all property changes.

    Returns empty list if no property change sections found.
    """
    if not description or not description.strip():
        return []

    lines = description.splitlines()
    changes: List[PropertyChange] = []

    # Detect sections by scanning for header keywords
    sections = _split_into_sections(lines)

    for section_type, section_lines in sections:
        if section_type == "middleware":
            changes.extend(_parse_middleware_section(section_lines))
        elif section_type == "resources":
            changes.extend(_parse_resources_section(section_lines))
        elif section_type == "config_server":
            changes.extend(_parse_config_server_section(section_lines))

    logger.info(
        "Parsed %d property change(s) from Jira description: %s",
        len(changes),
        [(c.repo_type, c.service, c.filename) for c in changes],
    )
    return changes


def _split_into_sections(lines: List[str]) -> List[tuple]:
    """
    Split lines into (section_type, lines) tuples based on header keywords.
    """
    sections = []
    current_type: Optional[str] = None
    current_lines: List[str] = []

    for line in lines:
        stripped = line.strip()
        if _RE_MIDDLEWARE_HEADER.search(stripped):
            if current_type:
                sections.append((current_type, current_lines))
            current_type = "middleware"
            current_lines = []
        elif _RE_RESOURCES_HEADER.search(stripped):
            if current_type:
                sections.append((current_type, current_lines))
            current_type = "resources"
            current_lines = []
        elif _RE_CONFIGSERVER_HEADER.search(stripped):
            if current_type:
                sections.append((current_type, current_lines))
            current_type = "config_server"
            current_lines = []
        else:
            if current_type:
                current_lines.append(line)

    if current_type and current_lines:
        sections.append((current_type, current_lines))

    return sections


def _extract_kv_pairs(lines: List[str], start_idx: int) -> tuple[Dict[str, str], int]:
    """
    Consume key=value lines starting at start_idx.
    Returns (changes_dict, next_line_idx).
    """
    changes: Dict[str, str] = {}
    i = start_idx
    while i < len(lines):
        line = lines[i].strip()
        if not line or line.startswith("#"):
            i += 1
            continue
        m = _RE_KV_EQUALS.match(line)
        if m:
            changes[m.group(1).strip()] = m.group(2).strip()
            i += 1
        else:
            break  # non-kv line → new service block or end
    return changes, i


def _parse_middleware_section(lines: List[str]) -> List[PropertyChange]:
    """
    Parse middleware section lines.
    Format: <ServiceName> : /etc/appconf/<filename>
    followed by key=value lines.
    """
    result: List[PropertyChange] = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        m = _RE_SERVICE_FILE_LINE.match(line)
        if m:
            service = m.group(1).lower().strip()
            raw_path = m.group(2).strip()
            # Strip /etc/appconf/ prefix
            filename = raw_path.replace("/etc/appconf/", "").lstrip("/")
            # Inline value on same line?
            inline = m.group(3)
            changes: Dict[str, str] = {}
            if inline:
                km = _RE_KV_EQUALS.match(inline.strip())
                if km:
                    changes[km.group(1).strip()] = km.group(2).strip()
            i += 1
            more, i = _extract_kv_pairs(lines, i)
            changes.update(more)
            if changes:
                result.append(PropertyChange(
                    repo_type="middleware",
                    service=service,
                    filename=filename,
                    changes=changes,
                ))
        else:
            i += 1
    return result


def _parse_resources_section(lines: List[str]) -> List[PropertyChange]:
    """
    Parse resources_qa section lines.
    Format: <ServiceName> : /etc/appconf/project/<filename>
    followed by key=value lines.
    """
    result: List[PropertyChange] = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        m = _RE_SERVICE_FILE_LINE.match(line)
        if m:
            service = m.group(1).lower().strip()
            raw_path = m.group(2).strip()
            # Strip /etc/appconf/project/ prefix
            filename = re.sub(r"^/etc/appconf(/project)?/", "", raw_path).lstrip("/")
            inline = m.group(3)
            changes: Dict[str, str] = {}
            if inline:
                km = _RE_KV_EQUALS.match(inline.strip())
                if km:
                    changes[km.group(1).strip()] = km.group(2).strip()
            i += 1
            more, i = _extract_kv_pairs(lines, i)
            changes.update(more)
            if changes:
                result.append(PropertyChange(
                    repo_type="resources",
                    service=service,
                    filename=filename,
                    changes=changes,
                ))
        else:
            i += 1
    return result


def _parse_config_server_section(lines: List[str]) -> List[PropertyChange]:
    """
    Parse config-resource-server section lines.
    Format: <serviceName>: <filename>
    followed by key=value (properties) or key: value (yaml) lines.
    Only pg-proxy-api-gateway and upi-psp-processor are allowed.
    """
    result: List[PropertyChange] = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        m = _RE_CS_SERVICE_FILE.match(line)
        if m:
            service = m.group(1).lower().strip()
            filename = m.group(2).strip()

            if service not in CONFIG_SERVER_ALLOWED_SERVICES:
                logger.warning(
                    "Config server PR skipped for service '%s' — not in allowed list %s",
                    service, CONFIG_SERVER_ALLOWED_SERVICES,
                )
                i += 1
                continue

            is_yaml = filename.endswith((".yml", ".yaml"))
            i += 1
            changes: Dict[str, str] = {}

            # For yaml files accept both "key: value" and "key=value"
            while i < len(lines):
                l = lines[i].strip()
                if not l or l.startswith("#"):
                    i += 1
                    continue
                me = _RE_KV_EQUALS.match(l)
                mc = _RE_KV_COLON.match(l) if is_yaml else None
                if me:
                    changes[me.group(1).strip()] = me.group(2).strip()
                    i += 1
                elif mc:
                    changes[mc.group(1).strip()] = mc.group(2).strip()
                    i += 1
                else:
                    break

            if changes:
                result.append(PropertyChange(
                    repo_type="config_server",
                    service=service,
                    filename=filename,
                    changes=changes,
                    is_yaml=is_yaml,
                ))
        else:
            i += 1
    return result
