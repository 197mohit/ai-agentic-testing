"""Named pipeline phases for LLM routing (configs/llm-routing.yaml).

Phases that map to entries in configs/llm-routing.yaml.phases.
Use these constants instead of raw strings to avoid typos.
"""

# NOTE: JIRA_PARSE and PR_EXTRACT were removed — no agent uses them.
# If you add a jira-parsing or PR-extraction phase, add constants here
# AND add the matching entry to configs/llm-routing.yaml.

DIFF_SUMMARY = "diff_summary"
QA_PLAN_BASIC = "qa_plan_basic"
CONTEXT_TEST_PLAN = "context_test_plan"
TESTCASE_GENERATION = "testcase_generation"
REPAIR_PATCH = "repair_patch"
COMPILE_REPAIR = "compile_repair"
MEMORY_UPDATE = "memory_update"
ARCHITECTURE_ANALYSIS = "architecture_analysis"
SEMANTIC_COVERAGE_REASONING = "semantic_coverage_reasoning"
ADAPTIVE_LEARNING_GOVERNANCE = "adaptive_learning_governance"
# Phase 0: auto-generate pgp_automation wrapper classes for new service endpoints.
API_WRAPPER_GENERATION = "api_wrapper_generation"
