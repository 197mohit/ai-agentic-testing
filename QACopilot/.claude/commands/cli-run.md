# cli-run

Run any platform CLI command from within Claude Code.

## Usage
```
/cli-run jira ready-for-qa
/cli-run qa plan PG-2157 --full --llm claude
/cli-run diff PG-2157 --service merchant-status
```

## Full command reference

```bash
# Jira
python main.py jira scan
python main.py jira ready-for-qa
python main.py jira analyze PG-2157

# Repo
python main.py repo checkout <service> <branch>
python main.py repo clone <url> <service>
python main.py repo pull <service>

# Diff
python main.py diff PG-2157
python main.py diff PG-2157 --service merchant-status --llm gemini

# QA
python main.py qa plan PG-2157
python main.py qa plan PG-2157 --full --llm claude

# Coverage
python main.py coverage merchant-status

# Allure
python main.py allure analyze current.zip prev.zip UPI_Suite
python main.py allure suites

# Memory
python main.py memory update merchant-status
python main.py memory show merchant-status
```

## LLM override
Add `--llm <provider>` to any command that supports it:
- `--llm claude` (default — deep reasoning)
- `--llm openai` (balanced coding + reasoning)
- `--llm gemini` (large context)
- `--llm ollama` (offline/private)

## Working directory
Always run from: `QACopilot/`
