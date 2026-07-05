# testcase-plan

Generate a complete QA test case plan for a Jira ticket.

## Usage
```
/testcase-plan PG-2157
/testcase-plan PG-2157 --full --llm claude
```

## Modes

### Standard mode (default)
Uses qa-agent. Suitable when:
- Diff not yet generated
- Quick planning needed
- Ticket has enough description

### Full mode (--full)
Activates context-test-agent. Requires:
- Repo checked out (run /repo-checkout first)
- Branch checked out

Full mode produces 7-section output:
1. What changed
2. Business impact
3. Existing likely coverage
4. Missing automation scenarios
5. New test cases for pgp_automation
6. Regression scope
7. Risk ranking

## MANDATORY before generating test cases
1. Read PROJECT_CONTEXT.md
2. Read QACopilot/configs/pgp-automation.mdc
3. Read all memory/*.md files
4. Read the diff (run /git-diff first)

## Output
- outputs/qa_plans/ (standard mode)
- outputs/context_test/ (full mode)

## CLI equivalent
```bash
python main.py qa plan PG-2157
python main.py qa plan PG-2157 --full
```
