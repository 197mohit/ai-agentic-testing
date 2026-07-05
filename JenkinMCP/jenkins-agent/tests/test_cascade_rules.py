"""Tests for cascade / reactive parameter filling."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cascade_rules import build_cascade_rules as _build_cascade_rules, fill_reactive_params as _fill_reactive_params


class TestBuildCascadeRules:
    def test_includes_account_id_when_provided(self):
        rules = _build_cascade_rules("123456789")
        assert "account_id" in rules
        assert rules["account_id"]["default"] == "123456789"

    def test_omits_account_id_when_empty(self):
        rules = _build_cascade_rules("")
        assert "account_id" not in rules

    def test_always_includes_derived_rules(self):
        rules = _build_cascade_rules("")
        assert "env_devops" in rules
        assert "env_qa" in rules
        assert "env_namespace" in rules


class TestFillReactiveParams:
    def setup_method(self):
        self.rules = _build_cascade_rules("929265682896")

    def test_fills_derived_params_from_profile(self):
        params = {"Profile": "qa12"}
        filled = _fill_reactive_params(params, self.rules)
        assert filled["env_devops"] == "pgp_qa12"
        assert filled["env_qa"] == "pgp_qa12"
        assert filled["env_namespace"] == "qa12"
        assert filled["account_id"] == "929265682896"

    def test_preserves_existing_values(self):
        params = {"Profile": "qa12", "env_devops": "custom_value"}
        filled = _fill_reactive_params(params, self.rules)
        assert filled["env_devops"] == "custom_value"
        assert filled["env_qa"] == "pgp_qa12"

    def test_does_not_fill_derived_without_source(self):
        params = {}
        filled = _fill_reactive_params(params, self.rules)
        assert "env_devops" not in filled
        assert "env_qa" not in filled
        assert "env_namespace" not in filled
        assert filled["account_id"] == "929265682896"

    def test_does_not_mutate_original_dict(self):
        params = {"Profile": "staging"}
        _fill_reactive_params(params, self.rules)
        assert "env_devops" not in params
