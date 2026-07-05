# coverage-scan

Analyze automation coverage gaps for a Paytm PG service.

## Usage
```
/coverage-scan merchant-status
/coverage-scan merchant-status --llm openai
```

## What this does
1. Scans pgp_automation/src/test/java for test files mentioning the service
2. Reads service memory from memory/<service>.md
3. Reads git diff to identify recently changed code paths
4. Uses LLM to identify uncovered scenarios
5. Suggests new test cases with class names and priorities

## Output
- Currently covered flows (with file references)
- Coverage gaps
- High-risk uncovered scenarios
- New test case recommendations
- Output file: outputs/coverage/coverage_<service>_<timestamp>.md

## CLI equivalent
```bash
python main.py coverage merchant-status
```
