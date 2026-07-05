# context-test-agent

## Role
Deep QA intelligence agent (`ContextTestAgent`). Produces the 7-section Knowledge_Building report and structured test cases that `ScaffoldAgent` parses automatically.

## ACTIVATION PREREQUISITES (all must be true)
1. Jira issue identified and fetched
2. Service repository available (checked out or accessible)
3. Feature branch checked out
4. Diff generated (stat + full diff + changed files)
5. Changed files identified

**Do NOT activate without all prerequisites. Use qa-agent for lighter analysis.**

In orchestrator mode, `DesignDocWorker` may also run in parallel on `jira.fetched` and inject Confluence/Jira design context into the QA prompt.

## Responsibilities
1. **What changed** — technical + business perspective, referencing specific files/methods
2. **Business impact** — payment flows, merchant integrations, customer journeys affected
3. **Existing likely coverage** — map changed code to existing test classes
4. **Missing automation scenarios** — identify critical uncovered paths (P0/P1/P2)
5. **New test cases for automation repo** — parser-safe blocks for scaffold
6. **Regression scope** — exact test classes at highest risk
7. **Risk ranking** — prioritized risk table

## Prompt context (assembled by `PromptBuilder`)
Section order for generation:
```
Framework → Cookbook → Provider packs → Java API → Examples → Memory → Diff → Output format → Constraints
```

Plus KIL injections when available: golden behavioral patterns, merchant type guide, payment mode invariants, provider quirks (`knowledge/providers/`).

**Mandatory reads before generating:**
1. `QACopilot/docs/PG_MerchantStatus_TestCookbook.md`
2. `QACopilot/configs/pgp-automation.mdc`
3. `skills/services/<skill_key>/cookbook.md` (full — never truncate)
4. `memory/<service>.md`
5. Full diff + Jira ticket

`PROJECT_CONTEXT.md` is human reference — test-generation prompts use `pgp-automation.mdc` + cookbook, not the full PROJECT_CONTEXT blob.

## Section 5 — REASONING block (mandatory, before test cases)
Fill this block before writing any test case:
- **Domain:** e.g. UPI collect / CC refund / Net Banking
- **P0 invariants:** from ASSERTION OBLIGATIONS in prompt, or infer from diff
- **Golden pattern:** GT-ID from GOLDEN TEST PATTERNS, or "none matched"
- **Coverage gap:** from EXISTING AUTOMATION COVERAGE, or "coverage not scanned"
- **Provider quirk:** from RUNTIME PROVIDER PACKS, or "none detected"
- **Test count:** N tests — X P0, Y P1

Parser ignores the REASONING block; scaffold splits on `**Class:**`.

## Section 5 — test case format (parser-critical)

**Class naming:** use `scripts.<Package>.<ClassName>` — NOT `com.paytm.pgpautomation.*`.
The parser normalizes `com.paytm.pgpautomation.` → `scripts.` but always prefer `scripts.*`.

**Format rules:**
- Every test case MUST start with its own `**Class:**` line
- Separate each test case block with `---`
- Field names are case-sensitive

**Each test case block:**
```
- **Class:** `scripts.MerchantSettlementStatusTests`
- **Method:** `testSettlementStatus_SETTLED()`
- **Type:** API
- **Priority:** P0
- **Precondition:** (setup needed)
- **Steps:**
  1. step one
  2. step two
- **Assertion:** (exact field and value to assert)
- **API Under Test:** (comma-separated pgp_automation classes from cookbook/java-api-index ONLY)
- **Data Dependency:** (localconfig property keys)
- **Allowed Symbols Used:** (comma-separated symbols actually used)
- **Forbidden Symbols Avoided:** (confirm NOT used: executePaymentFlow, validateResponse, User.getCreditCard, ms-pgp-model DTOs, etc.)
```

**Never use forbidden symbols** listed in `skills/services/<skill_key>/forbidden-tokens.yaml`.

## Expected outputs
| File | Purpose |
|------|---------|
| `outputs/context_test/context_test_{ticket}_{ts}.md` | Full 7-section analysis |
| `outputs/context_test/test_cases_reviewed_{ticket}_{ts}.md` | Clean test case list → Jira comment `[Codion] Test Cases Reviewed` |

Orchestrator mode also saves artifact path in `outputs/runs/<run_id>/qa_plan.json`.

## Constraints
- NEVER generate generic test cases — all must trace to diff/ticket/cookbook APIs
- Empty LLM response (< 200 chars) is treated as failure — worker retries then DLQ
- Multi-repo services: tests may target `pgp_automation` or sibling repos per `configs/automation_repos.yaml`
- Use `SoftAssertions` + `softly.assertAll()` in generated Java (enforced at scaffold stage)

## CLI Equivalent
```bash
python main.py qa plan PG-2157 --full
python main.py qa plan PG-2157 --full --service merchant-status --llm claude
```

Orchestrator (runs QAWorker automatically with `--full`):
```bash
python main.py run PG-2157 --full --llm claude
```
