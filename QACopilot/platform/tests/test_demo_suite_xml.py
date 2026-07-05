"""Demo suite XML copied from PG-6564 template with Jira id substitution."""
from __future__ import annotations

import pytest


@pytest.fixture
def demo_platform(tmp_path, monkeypatch):
    platform = tmp_path / "QACopilot"
    pgp = tmp_path / "pgp_automation"
    template_dir = platform / "skills" / "services" / "insta" / "demo" / "testsuite" / "temp"
    template_dir.mkdir(parents=True)
    (template_dir / "PG-6485.xml").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE suite SYSTEM "http://testng.org/testng-1.0.dtd">
<suite name="PG-6485" verbose="1">
    <test name="PG-6485-Tests">
        <classes>
            <class name="scripts.Foo.Bar">
                <methods>
                    <include name="testOne"/>
                </methods>
            </class>
        </classes>
    </test>
</suite>
""",
        encoding="utf-8",
    )
    (pgp / "testsuite" / "temp").mkdir(parents=True)
    import qacopilot.core.demo_scaffold as demo_mod

    monkeypatch.setattr(demo_mod, "get_platform_root", lambda: platform)
    monkeypatch.setenv("PGP_AUTOMATION_ROOT", str(pgp))
    return platform, pgp


def test_render_demo_suite_xml_substitutes_jira_id(demo_platform):
    from qacopilot.core.demo_scaffold import render_demo_suite_xml

    _, pgp = demo_platform
    path, source, count = render_demo_suite_xml("PG-7777", "insta")
    assert path == pgp / "testsuite" / "temp" / "PG-7777.xml"
    assert 'suite name="PG-7777"' in source
    assert 'test name="PG-7777-Tests"' in source
    assert "PG-6485" not in source
    assert 'include name="testOne"' in source
    assert 'suite-file path="../smoke_suite/SmokeSuites/sanity_small.xml"' in source
    assert count == 1


def test_render_demo_suite_xml_can_omit_master_smoke(demo_platform, monkeypatch):
    from qacopilot.core.demo_scaffold import render_demo_suite_xml

    monkeypatch.setenv("QACOPILOT_DEMO_INCLUDE_MASTER_SMOKE", "0")
    _, pgp = demo_platform
    _, source, _ = render_demo_suite_xml("PG-7777", "insta")
    assert "sanity_small.xml" not in source
    assert "MasterSmoke.xml" not in source


def test_generate_uses_demo_template_when_enabled(demo_platform, monkeypatch):
    from qacopilot.core.testng_xml_generator import generate

    monkeypatch.setenv("QACOPILOT_DEMO_SCAFFOLD", "1")
    monkeypatch.delenv("QACOPILOT_DEMO_SCAFFOLD_SERVICE", raising=False)
    path, source, is_new, added = generate("PG-7777", [], service="insta")
    assert is_new is True
    assert added == 1
    assert path.name == "PG-7777.xml"
    assert "PG-7777-Tests" in source
