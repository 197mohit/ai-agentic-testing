"""Tree-sitter Java chunker for microservice source repos (Phase 2).

Indexes method-level bodies from get_service_repo_path() — NOT automation contracts
(chunk_java_file in chunk_builder.py handles those separately).

Skip-path regex must stay aligned with context_loader._SVC_SKIP_PATHS.
"""
from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Keep in sync with context_loader._SVC_SKIP_PATHS
_SVC_SKIP_PATHS = re.compile(
    r"src/test/|/test/|Test\.java$|Tests\.java$|"
    r"\.xml$|\.yaml$|\.yml$|\.properties$|pom\.xml$|"
    r"\.md$|\.txt$|\.json$"
)

_MAIN_JAVA_MARKER = "src/main/java/"

_PARSER = None
_JAVA_LANGUAGE = None


def _get_parser():
    """Lazy-init tree-sitter parser (import cost paid once per process)."""
    global _PARSER, _JAVA_LANGUAGE
    if _PARSER is not None:
        return _PARSER
    import tree_sitter_java as tsjava
    from tree_sitter import Language, Parser

    _JAVA_LANGUAGE = Language(tsjava.language())
    _PARSER = Parser(_JAVA_LANGUAGE)
    return _PARSER


def should_index_java_path(rel_path: str) -> bool:
    """Return True if *rel_path* (repo-relative) is eligible for service-code indexing."""
    norm = rel_path.replace("\\", "/")
    if not norm.endswith(".java"):
        return False
    if _SVC_SKIP_PATHS.search(norm):
        return False
    if _MAIN_JAVA_MARKER not in norm:
        return False
    return True


def make_chunk_id(service: str, source_file_path: str, class_name: str, method_name: str) -> str:
    raw = "|".join(p for p in (service, source_file_path, class_name, method_name) if p)
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def body_checksum(method_body: str) -> str:
    return hashlib.sha256(method_body.encode("utf-8", errors="replace")).hexdigest()


def build_enriched_content(
    package: str,
    imports: List[str],
    class_name: str,
    class_header: str,
    method_signature: str,
    method_body: str,
    *,
    max_content_chars: int = 6000,
) -> str:
    parts: List[str] = []
    if package:
        parts.append(f"package {package};")
    if imports:
        parts.append("\n".join(imports))
    if class_name or class_header:
        parts.append(f"\n// class: {class_name}")
        if class_header:
            parts.append(class_header.strip())
    if method_signature:
        parts.append(f"\n// method: {method_signature.split('(')[0].split()[-1] if '(' in method_signature else method_signature}")
        parts.append(method_signature.strip())
    if method_body:
        parts.append(method_body.strip())

    text = "\n".join(parts)
    if len(text) > max_content_chars:
        return text[:max_content_chars] + "\n... (truncated)"
    return text


@dataclass
class ServiceCodeChunk:
    chunk_id: str
    service: str
    repo_id: str
    source_file_path: str
    class_name: str
    method_name: str
    method_signature: str
    content: str
    body_checksum: str
    compile_success_weight: float = 1.0
    embedding: Optional[List[float]] = None

    def to_doc(self) -> Dict[str, Any]:
        doc: Dict[str, Any] = {
            "chunk_id": self.chunk_id,
            "service": self.service,
            "repo_id": self.repo_id,
            "source_file_path": self.source_file_path,
            "class_name": self.class_name,
            "method_name": self.method_name,
            "method_signature": self.method_signature,
            "content": self.content,
            "body_checksum": self.body_checksum,
            "compile_success_weight": self.compile_success_weight,
            "indexed_at": datetime.now(timezone.utc).isoformat(),
        }
        if self.embedding is not None:
            doc["embedding"] = self.embedding
        return doc


def _node_text(source: bytes, node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _extract_package_and_imports(root, source: bytes) -> Tuple[str, List[str]]:
    package = ""
    imports: List[str] = []
    for i in range(root.child_count):
        child = root.child(i)
        if child.type == "package_declaration":
            package = _node_text(source, child).replace("package", "").replace(";", "").strip()
        elif child.type == "import_declaration":
            imports.append(_node_text(source, child).strip())
    return package, imports


def _class_header(source: bytes, type_node) -> str:
    full = _node_text(source, type_node)
    brace = full.find("{")
    if brace >= 0:
        return full[: brace + 1].strip()
    return full.strip()


def _method_signature(source: bytes, method_node) -> str:
    body = method_node.child_by_field_name("body")
    if body is not None:
        sig_bytes = source[method_node.start_byte : body.start_byte]
        return sig_bytes.decode("utf-8", errors="replace").strip()
    return _node_text(source, method_node).strip()


def _walk_methods(node, source: bytes, acc: List) -> None:
    if node.type == "method_declaration":
        acc.append(node)
    for i in range(node.child_count):
        _walk_methods(node.child(i), source, acc)


def chunk_java_file_service_code(
    java_text: str,
    *,
    file_path: str,
    service: str,
    repo_id: str,
    max_body_chars: int = 4000,
    max_content_chars: int = 6000,
) -> List[ServiceCodeChunk]:
    """Parse one Java file; emit one chunk per method with a non-empty body."""
    if not java_text or not java_text.strip():
        return []

    source = java_text.encode("utf-8", errors="replace")
    try:
        tree = _get_parser().parse(source)
    except Exception as exc:
        logger.debug("[service_code_chunker] parse failed %s: %s", file_path, exc)
        return []

    root = tree.root_node
    package, imports = _extract_package_and_imports(root, source)

    method_nodes: List = []
    for i in range(root.child_count):
        _walk_methods(root.child(i), source, method_nodes)

    chunks: List[ServiceCodeChunk] = []
    rel_path = file_path.replace("\\", "/")

    for method_node in method_nodes:
        name_node = method_node.child_by_field_name("name")
        body_node = method_node.child_by_field_name("body")
        if name_node is None or body_node is None:
            continue
        if body_node.child_count == 0:
            continue

        method_name = _node_text(source, name_node)
        method_body = _node_text(source, body_node)
        if not method_body.strip():
            continue
        if len(method_body) > max_body_chars:
            method_body = method_body[:max_body_chars] + "\n... (body truncated)"

        # Enclosing type
        type_node = method_node.parent
        class_name = ""
        class_header = ""
        while type_node is not None:
            if type_node.type in ("class_declaration", "interface_declaration", "enum_declaration"):
                tn = type_node.child_by_field_name("name")
                class_name = _node_text(source, tn) if tn else ""
                class_header = _class_header(source, type_node)
                break
            type_node = type_node.parent

        method_signature = _method_signature(source, method_node)
        checksum = body_checksum(method_body)
        content = build_enriched_content(
            package,
            imports,
            class_name,
            class_header,
            method_signature,
            method_body,
            max_content_chars=max_content_chars,
        )
        chunk_id = make_chunk_id(service, rel_path, class_name, method_name)
        chunks.append(
            ServiceCodeChunk(
                chunk_id=chunk_id,
                service=service,
                repo_id=repo_id,
                source_file_path=rel_path,
                class_name=class_name,
                method_name=method_name,
                method_signature=method_signature,
                content=content,
                body_checksum=checksum,
            )
        )

    return chunks
