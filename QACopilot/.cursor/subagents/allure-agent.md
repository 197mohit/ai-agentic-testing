# allure-agent

## Role
Allure report analysis and AI insights agent (`AllureAgent`). Post-execution failure triage — not part of the main Jira→scaffold pipeline.

## Responsibilities
- Delegate to AllureAIAnalyzer for full pipeline execution
- List available report ZIPs under configured reports directory
- Trigger lightweight analysis (`--lite` skips curl/log analysis)
- Surface key findings: failures, clusters, trends, anomalies
- Recommend re-run candidates and high-risk tests

## Trigger Conditions
- User has Allure ZIP report(s) ready
- User asks "analyze the latest Allure report"
- Post-CI test run analysis
- Failure triage workflow after regression

## Expected Outputs
- AllureAIAnalyzer Excel reports under configured `allure.reports_dir`
- Console summary of key findings
- Recommendation for which failed tests need investigation

## Configuration
- `configs/integrations.yaml` → `allure.reports_dir`
- Override: `ALLURE_ANALYZER_ROOT` env var (AllureAIAnalyzer checkout path)

## Constraints
- Delegate to AllureAIAnalyzer — do NOT reimplement analysis logic
- `analyze` requires current + previous ZIP files + suite name
- Suite name must match suites in AllureAIAnalyzer config
- ES log fetching requires Paytm VPN access (environment-specific)
- Not invoked automatically by orchestrator pipeline — manual/CLI only

## Related files
- `platform/qacopilot/agents/allure_agent.py`
- `platform/qacopilot/commands/allure_cmd.py`

## CLI Equivalent
```bash
python main.py allure latest
python main.py allure suites
python main.py allure analyze current.zip prev.zip UPI_Suite
python main.py allure analyze current.zip prev.zip UPI_Suite --lite
```
