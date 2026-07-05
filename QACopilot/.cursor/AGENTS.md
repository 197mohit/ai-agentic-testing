# QACopilot Cursor Subagents Index

Subagent definitions live in `.cursor/subagents/*.md`. Each maps to Python agents/workers in `platform/qacopilot/`.

## Pipeline order (orchestrator / CLI)

```
jira-agent → repo-agent → pr-agent → context-test-agent → scaffold-agent
  → [pr_merge_wait] → [config_pr] → deploy-agent → memory-agent
```

Parallel side-workers: `design-doc` (on jira.fetched), `retrieval` (on diff.done).

## Agent reference

| Subagent | Python agent | Stage | When to use |
|----------|-------------|-------|-------------|
| [jira-agent](subagents/jira-agent.md) | `JiraAgent` | Jira_Validation | Fetch ticket, branch, PR, design doc URLs |
| [repo-agent](subagents/repo-agent.md) | `RepoAgent` | PR/Config_Validation | Clone/checkout service repo |
| [pr-agent](subagents/pr-agent.md) | `PRAgent` | TA_Plan/Creation | Git diff + PR-first summary |
| [qa-agent](subagents/qa-agent.md) | `QAAgent` | — | Lightweight QA plan (no `--full`) |
| [context-test-agent](subagents/context-test-agent.md) | `ContextTestAgent` | Knowledge_Building | Deep 7-section analysis + scaffold-ready test cases |
| [scaffold-agent](subagents/scaffold-agent.md) | `ScaffoldAgent` | TC_Creation | Java + TestNG XML + compile gate + PR |
| [deploy-agent](subagents/deploy-agent.md) | `JenkinsAgent` | Deployment / Regression | JenkinsMCP deploy + suite run |
| [memory-agent](subagents/memory-agent.md) | `MemoryAgent` | Context_Saving | Update `memory/<service>.md` |
| [coverage-agent](subagents/coverage-agent.md) | `CoverageAgent` | — | Coverage gap analysis (manual) |
| [allure-agent](subagents/allure-agent.md) | `AllureAgent` | — | Post-run Allure triage (manual) |
| [skill-retrieval-agent](subagents/skill-retrieval-agent.md) | retrieval layer | — | ES indexing, RAG context, KIL |
| [context-agent](subagents/context-agent.md) | `context_loader` | — | Load/sync project context for any agent |
| [cli-agent](subagents/cli-agent.md) | CLI | — | Translate requests to `python main.py` commands |

## Quick CLI entry points

```bash
cd QACopilot && source .venv/bin/activate

python main.py jira analyze PG-XXXX
python main.py repo checkout <service> <branch>
python main.py diff PG-XXXX --service <service>
python main.py qa plan PG-XXXX --full --llm claude
python main.py scaffold PG-XXXX --write --implement --service <service>
python main.py run PG-XXXX --full          # orchestrator mode
python main.py deploy PG-XXXX --env qa12
python main.py memory update <service>
python main.py skill index --all
```

## Context loading priority (test generation)

1. `docs/PG_MerchantStatus_TestCookbook.md`
2. `configs/pgp-automation.mdc`
3. `skills/services/<skill_key>/cookbook.md`
4. `knowledge/` YAMLs (KIL)
5. `memory/<service>.md`
6. Elasticsearch retrieval (when `QACOPILOT_ES_HOST` set)

See [context-agent](subagents/context-agent.md) for full details.

## Related IDE config

- Claude Code commands: `.claude/commands/*.md`
- Claude Code skills: `.claude/skills/*.md`
- Full project context doc: `new_doc/COPilot_cur_context.md`
