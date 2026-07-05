"""
Reactive / cascade parameter derivation for Jenkins Active Choices.

Active Choices Reactive Parameters (like env_devops, env_qa, env_namespace)
don't auto-compute when builds are triggered via the Jenkins API. This module
derives their values from the Profile parameter based on configurable rules.
"""

from __future__ import annotations


def build_cascade_rules(account_id: str) -> dict[str, dict]:
    """Build the cascade rule set, optionally including the AWS account_id."""
    rules: dict[str, dict] = {
        "env_devops": {"derive_from": "Profile", "template": "pgp_{value}"},
        "env_qa": {"derive_from": "Profile", "template": "pgp_{value}"},
        "env_namespace": {"derive_from": "Profile", "template": "{value}"},
    }
    if account_id:
        rules["account_id"] = {"default": account_id}
    return rules


def fill_reactive_params(params: dict, cascade_rules: dict[str, dict]) -> dict:
    """Auto-fill reactive/cascade parameters that Jenkins can't compute via API."""
    filled = dict(params)
    for param_name, rule in cascade_rules.items():
        if filled.get(param_name):
            continue
        if "derive_from" in rule:
            source_value = filled.get(rule["derive_from"], "")
            if source_value:
                filled[param_name] = rule["template"].format(value=source_value)
        elif "default" in rule:
            filled[param_name] = rule["default"]
    return filled
