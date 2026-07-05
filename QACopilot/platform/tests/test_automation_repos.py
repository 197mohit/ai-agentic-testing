"""Tests for multi-automation-repo config resolution."""
from __future__ import annotations

from pathlib import Path

import pytest


def test_default_repo_key_without_service(monkeypatch, tmp_path):
    pgp = tmp_path / "pgp_automation"
    pgp.mkdir()
    repos_yaml = tmp_path / "automation_repos.yaml"
    repos_yaml.write_text(
        f"""
default_automation_repo: pgp_automation
automation_repos:
  pgp_automation:
    root: {pgp}
    base_branch: main
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("PGP_AUTOMATION_ROOT", str(pgp))

    from qacopilot.core import config as cfg

    monkeypatch.setattr(cfg, "CONFIGS_DIR", tmp_path)
    cfg.load_automation_repos_config.cache_clear()
    cfg.load_integrations_config.cache_clear()

    assert cfg.get_automation_repo_key(None) == "pgp_automation"
    assert cfg.get_automation_repo_config(None).root == pgp.resolve()


def test_service_maps_to_automation_repo(monkeypatch, tmp_path):
    pgp = tmp_path / "pgp_automation"
    alt = tmp_path / "alt_automation"
    pgp.mkdir()
    alt.mkdir()

    repos_yaml = tmp_path / "automation_repos.yaml"
    repos_yaml.write_text(
        f"""
default_automation_repo: pgp_automation
automation_repos:
  pgp_automation:
    root: {pgp}
    base_branch: main_a
  alt_automation:
    root: {alt}
    base_branch: main_b
""",
        encoding="utf-8",
    )

    services_yaml = tmp_path / "services.yaml"
    services_yaml.write_text(
        """
services:
  foo-service:
    automation_repo: alt_automation
    skill_key: foo-service
""",
        encoding="utf-8",
    )

    from qacopilot.core import config as cfg

    monkeypatch.setattr(cfg, "CONFIGS_DIR", tmp_path)
    cfg.load_automation_repos_config.cache_clear()
    cfg.load_services_config.__wrapped__ if hasattr(cfg.load_services_config, "__wrapped__") else None
    cfg._SERVICES_CACHE["ts"] = 0.0
    cfg.load_automation_repos_config.cache_clear()

    resolved = cfg.get_automation_repo_config("foo-service")
    assert resolved.key == "alt_automation"
    assert resolved.root == alt.resolve()
    assert resolved.base_branch == "main_b"


def test_automation_base_branch_override(monkeypatch, tmp_path):
    shared = tmp_path / "pg2_automation"
    shared.mkdir()

    repos_yaml = tmp_path / "automation_repos.yaml"
    repos_yaml.write_text(
        f"""
default_automation_repo: pgp_automation
automation_repos:
  pg2_automation:
    root: {shared}
    base_branch: master
""",
        encoding="utf-8",
    )

    services_yaml = tmp_path / "services.yaml"
    services_yaml.write_text(
        """
services:
  ads:
    automation_repo: pg2_automation
    automation_base_branch: feature/ads-qa
    skill_key: ads
""",
        encoding="utf-8",
    )

    from qacopilot.core import config as cfg

    monkeypatch.setattr(cfg, "CONFIGS_DIR", tmp_path)
    cfg.load_automation_repos_config.cache_clear()
    cfg._SERVICES_CACHE["ts"] = 0.0

    resolved = cfg.get_automation_repo_config("ads")
    assert resolved.base_branch == "feature/ads-qa"


def test_suite_xml_jenkins_relative(monkeypatch, tmp_path):
    root = tmp_path / "auto"
    (root / "testsuite" / "temp").mkdir(parents=True)
    xml = root / "testsuite" / "temp" / "PG-1.xml"
    xml.write_text("<suite/>", encoding="utf-8")

    monkeypatch.setenv("PGP_AUTOMATION_ROOT", str(root))
    from qacopilot.core import config as cfg

    cfg.load_automation_repos_config.cache_clear()
    rel = cfg.suite_xml_path_to_jenkins_relative(xml, service=None)
    assert rel == "temp/PG-1.xml"


def test_automation_java_version_per_repo(monkeypatch, tmp_path):
    repos = {
        "pgp": ("pgp_automation", 11),
        "promo": ("promotions-automation-suite", 21),
        "pg2": ("pg2_settlements_automation", 8),
        "aoa": ("aoa-automation-qa", 11),
    }
    lines = ["default_automation_repo: pgp_automation", "automation_repos:"]
    for name, (key, jv) in repos.items():
        d = tmp_path / key
        d.mkdir()
        lines.append(f"  {key}:")
        lines.append(f"    root: {d}")
        lines.append(f"    java_version: {jv}")

    (tmp_path / "automation_repos.yaml").write_text("\n".join(lines), encoding="utf-8")
    (tmp_path / "services.yaml").write_text(
        """
services:
  promo:
    automation_repo: promotions-automation-suite
  ads:
    automation_repo: pg2_settlements_automation
""",
        encoding="utf-8",
    )

    from qacopilot.core import config as cfg

    monkeypatch.setattr(cfg, "CONFIGS_DIR", tmp_path)
    cfg.load_automation_repos_config.cache_clear()
    cfg._SERVICES_CACHE["ts"] = 0.0

    assert cfg.get_automation_java_version("promo") == 21
    assert cfg.get_automation_java_version("ads") == 8


def test_automation_java_version_override(monkeypatch, tmp_path):
    d = tmp_path / "shared"
    d.mkdir()
    (tmp_path / "automation_repos.yaml").write_text(
        f"""
default_automation_repo: shared
automation_repos:
  shared:
    root: {d}
    java_version: 8
""",
        encoding="utf-8",
    )
    (tmp_path / "services.yaml").write_text(
        """
services:
  ads:
    automation_repo: shared
    automation_java_version: 11
""",
        encoding="utf-8",
    )

    from qacopilot.core import config as cfg

    monkeypatch.setattr(cfg, "CONFIGS_DIR", tmp_path)
    cfg.load_automation_repos_config.cache_clear()
    cfg._SERVICES_CACHE["ts"] = 0.0

    assert cfg.get_automation_java_version("ads") == 11


def test_resolve_java_home_from_env(monkeypatch, tmp_path):
    jdk = tmp_path / "jdk21"
    (jdk / "bin").mkdir(parents=True)
    (jdk / "bin" / "java").write_text("", encoding="utf-8")

    monkeypatch.setenv("QACOPILOT_JAVA_HOME_21", str(jdk))
    from qacopilot.core.automation_java import resolve_java_home

    assert resolve_java_home(21) == jdk.resolve()

