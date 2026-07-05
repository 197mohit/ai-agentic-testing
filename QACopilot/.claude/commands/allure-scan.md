# allure-scan

Run AllureAIAnalyzer on a test report ZIP.

## Usage
```
/allure-scan current.zip previous.zip UPI_Suite
/allure-scan current.zip previous.zip UPI_Suite --lite
```

## What this does
Delegates to AllureAIAnalyzer/run_cli.py for full pipeline:
- Test case parsing + retry detection
- Semantic error clustering
- Time series trend forecasting
- Anomaly detection
- Kibana/ES log correlation (VPN required)
- Excel report generation

## Lite mode (--lite)
Skips curl extraction and Kibana log fetching. Faster.

## Available suites
Run `/allure-scan suites` to list available suite names.

## Output
Excel reports in AllureAIAnalyzer/allure_ai_reports/:
- <suite>_report_<ts>.xlsx
- <suite>_detailed_test_analysis_<ts>.xlsx

## CLI equivalent
```bash
python main.py allure analyze current.zip prev.zip UPI_Suite
python main.py allure suites
```
