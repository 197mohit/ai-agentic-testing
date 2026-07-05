# qa-agent

## Role
Lightweight QA plan agent (`QAAgent`). Produces a structured scope narrative without the full 7-section context-test analysis.

For deep analysis (test cases ready for scaffold), use **context-test-agent** with `--full`.

## Responsibilities
- Read Jira ticket + diff summary
- Read service memory and framework context
- Generate structured QA plan with scope and test suggestions
- Categorize tests: API / UI / DB / E2E
- Assign priorities: P0 / P1 / P2
- Suggest TestNG suite XML entries

## Trigger Conditions
- After jira-agent fetches ticket
- After pr-agent generates diff summary
- User asks "what should we test for PG-2157" (quick plan, no scaffold)
- `python main.py qa plan <ticket>` **without** `--full`

**Do NOT use for scaffold input** — run `qa plan --full` (context-test-agent) instead.

## Expected Outputs
- QA scope narrative
- API test cases with endpoint hints
- UI test cases (if applicable)
- DB validation points
- Regression risk areas
- Suggested TestNG suite
- Output file: `outputs/qa_plans/qa_plan_<ticket>_<timestamp>.md`

Orchestrator mode: artifact saved to `outputs/runs/<run_id>/qa_plan.json` (basic plan path only when `full: false`).

## Agent selection

| Command | Agent | Output |
|---------|-------|--------|
| `qa plan PG-XXXX` | `QAAgent` | `outputs/qa_plans/` |
| `qa plan PG-XXXX --full` | `ContextTestAgent` | `outputs/context_test/` + Jira comment |

## Constraints
- MANDATORY: Read `QACopilot/configs/pgp-automation.mdc` before suggesting test code patterns
- MANDATORY: Read `docs/PG_MerchantStatus_TestCookbook.md` for merchant-status / PG checkout flows
- Read `memory/<service>.md` for service-specific patterns
- Never generate generic test cases — all must trace to the diff/ticket
- Test class naming: `scripts.<module>.<ClassName>` under `src/test/java/` (NOT `com.paytm.pgpautomation.*`)
- For parser-safe scaffold blocks, defer to context-test-agent Section 5 format

## Related files
- `platform/qacopilot/agents/qa_agent.py`
- `platform/qacopilot/workers/qa_worker.py`

## CLI Equivalent
```bash
python main.py qa plan PG-2157
python main.py qa plan PG-2157 --service merchant-status --llm claude

# Deep analysis (context-test-agent — required before scaffold)
python main.py qa plan PG-2157 --full --llm claude
```
