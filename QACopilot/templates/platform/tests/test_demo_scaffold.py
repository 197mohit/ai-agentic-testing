"""Tests for demo scaffold (copy Java from skills demo, skip LLM)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture
def demo_tree(tmp_path, monkeypatch):
    platform = tmp_path / "QACopilot"
    skills = platform / "skills" / "services" / "insta" / "demo"
    java_rel = "src/test/java/scripts/Foo/BarTest.java"
    (skills / java_rel).parent.mkdir(parents=True)
    (skills / java_rel).write_text("public class BarTest {}\n", encoding="utf-8")
    (skills / "testsuite/temp/PG-6564.xml").parent.mkdir(parents=True)
    (skills / "testsuite/temp/PG-6564.xml").write_text("<suite/>", encoding="utf-8")

    pgp = tmp_path / "pgp_automation"
    pgp.mkdir()

    import qacopilot.core.demo_scaffold as demo_mod

    monkeypatch.setattr(demo_mod, "get_platform_root", lambda: platform)
    return skills, pgp, java_rel


def test_list_demo_java_skips_testsuite(demo_tree):
    from qacopilot.core.demo_scaffold import demo_scaffold_root, list_demo_java_relpaths

    skills, _, java_rel = demo_tree
    assert demo_scaffold_root("insta") == skills
    assert list_demo_java_relpaths("insta") == [java_rel]


def test_copy_demo_java_files(demo_tree):
    from qacopilot.core.demo_scaffold import copy_demo_java_files

    _, pgp, java_rel = demo_tree
    files = copy_demo_java_files("insta", pgp_root=pgp)
    assert len(files) == 1
    files[0].write()
    dest = pgp / java_rel
    assert dest.read_text(encoding="utf-8").startswith("public class BarTest")
    assert not (pgp / "testsuite/temp/PG-6564.xml").exists()


def test_normalize_demo_service_key_maps_ui():
    from qacopilot.core.demo_scaffold import demo_scaffold_root, normalize_demo_service_key

    assert normalize_demo_service_key("ui") == "UI"
    assert demo_scaffold_root("ui").name == "demo"
    assert "services/UI/demo" in str(demo_scaffold_root("ui"))


def test_resolve_demo_service_defaults_to_insta(monkeypatch):
    from qacopilot.core.demo_scaffold import resolve_demo_service

    monkeypatch.delenv("QACOPILOT_DEMO_SCAFFOLD_SERVICE", raising=False)
    assert resolve_demo_service("", "PG-6485") == "insta"
    assert resolve_demo_service("insta", "PG-6485") == "insta"
    monkeypatch.setenv("QACOPILOT_DEMO_SCAFFOLD_SERVICE", "insta")
    assert resolve_demo_service("", "PG-6485") == "insta"


def test_demo_scaffold_artifact_paths(demo_tree, monkeypatch):
    from qacopilot.core.demo_scaffold import demo_scaffold_artifact_paths

    _, pgp, java_rel = demo_tree
    monkeypatch.setenv("PGP_AUTOMATION_ROOT", str(pgp))
    java_paths, xml_path = demo_scaffold_artifact_paths("insta", "PG-7777", pgp_root=pgp)
    assert java_paths == [pgp / java_rel]
    assert xml_path == pgp / "testsuite" / "temp" / "PG-7777.xml"


def test_is_demo_scaffold_enabled(monkeypatch):
    from qacopilot.core.demo_scaffold import is_demo_scaffold_enabled

    monkeypatch.delenv("QACOPILOT_DEMO_SCAFFOLD", raising=False)
    assert is_demo_scaffold_enabled() is False
    monkeypatch.setenv("QACOPILOT_DEMO_SCAFFOLD", "1")
    assert is_demo_scaffold_enabled() is True
