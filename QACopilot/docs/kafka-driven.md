# QACopilot — Kafka-Driven Architecture (Hinglish Context)

> **Note:** Yeh document original planning phase ka hai. As-built architecture ke liye dekho:
> - **[Architecture_phasewise.md](Architecture_phasewise.md)** — English (as built, Phase 1–4 complete)
> - **[Architecture_phasewise_Hinglish.md](Architecture_phasewise_Hinglish.md)** — Hinglish (as built)
>
> Is document mein actual topic names aur Phase 4 definition purani hai — actual implementation mein Phase 4 = DLQ consumer + Alpine.js UI hai (not Avro/Prometheus/Jenkins).

> **2026-05 update:** Scaffold pipeline ab **`docs/PG_MerchantStatus_TestCookbook.md`** se aligned prompts, **`mvn -q test-compile`** compile gate, aur **`outputs/metrics.csv`** dogfood metrics use karti hai — detail ke liye **[Architecture_phasewise.md](Architecture_phasewise.md)** / **[USAGE.md](USAGE.md)** dekho.
>
> **2026-05 (b):** **`python main.py run … --full`** + **`POST /workflow`** se **`max_repair_attempts`** (0–2) aur **`compile_gate_enabled`** bhejo — yeh Kafka event **`metadata`** mein copy hoke **ScaffoldWorker** → **ScaffoldAgent** tak jaate hain (**`run --direct`** pe scaffold stage nahi).
>
> **2026-05 (c) — Phase 5 (JenkinMCP deployment):** **`JenkinsWorker`** ab **`qacopilot.scaffold.done`** consume karta hai aur service deploy + TestNG suite run trigger karta hai via **JenkinMCP's `PipelineManager`**. Credentials JenkinMCP ke apne `.env` se aate hain — QACopilot mein duplicate nahi hote. CLI: **`python main.py deploy PG-2157`**. Detail: **[docs/pilotJenkins.md](pilotJenkins.md)**.
> **Stale as of 2026-07-01:** this was true in May but the chain has since grown — `JenkinsWorker` (the `deployment` worker) now consumes `qacopilot.config.pr.merged`, not `qacopilot.scaffold.done` directly. 3 new stages were inserted in between: `pr_merge_wait → config_pr → config_pr_merge_wait`. Verified against `commands/workers_cmd.py:97-114`'s `topic_map`. Current full chain documented in `docs/OrchestratorCommands.md`.
>
> **2026-05-07 — Bug Fixes & Hardening:** `BASE_BRANCH` dynamic hai (`PGP_AUTOMATION_BASE_BRANCH` env var / `integrations.yaml pgp_automation.base_branch`); `automation_branch` har jagah `pgp_git.branch_name_for()` se; suite XML path extraction dead loop fix; `base` + `environment` retry pe preserve; service name kebab-normalize; `from_json()` unknown fields tolerate. Full list: **[Architecture_phasewise.md → Bug Fixes & Hardening](Architecture_phasewise.md)**.

_Last updated: 2026-05-07 round 2 — claudecode provider, kafka_config error messages, kafka.yaml YAML fix. (planning doc — superseded by Architecture_phasewise.md)_

---

## QACopilot Kya Hai?

QACopilot ek AI-assisted QA engineering platform hai jo Paytm Payment Gateway ke QA engineers ke liye banaya gaya hai.
Iska kaam hai — Jira ticket se lekar test case generation, scaffold, aur Allure report analysis tak ka poora pipeline
automatically handle karna, taaki QA engineers ka waqt mundane cheezon mein waste na ho.

### Abhi Ka Flow (Sequential, Single-Process)

```
Jira Ticket
    ↓
JiraAgent — ticket fetch, branch extract
    ↓
RepoAgent — git checkout service repo
    ↓
PRAgent — git diff generate + LLM diff summary
    ↓
QAAgent — LLM se QA plan + test cases suggest
    ↓
ContextTestAgent — full code context analysis
    ↓
ScaffoldAgent — Java stub/impl + TestNG XML generate
    ↓
MemoryAgent — service memory update
    ↓
AllureAgent — report analysis
```

**Problem:** Sab kuch ek hi process mein chalta hai, linearly. Agar ek step fail ho, poora pipeline rok jaata hai.
Koi correlation nahi across runs. Outputs sirf flat files hain — timestamp se differentiate hote hain.

---

## Run ID Kya Hai? (Phase 1 — Abhi Implement Hoga)

Har pipeline execution ka ek unique `run_id` (UUID) hoga.

```
outputs/
└── runs/
    └── a3f9c1d2-...../          ← run_id folder
        ├── run_meta.json         ← ticket, llm, timestamp, status
        ├── jira.json             ← JiraIssue data
        ├── diff.json             ← diff stat + summary
        ├── qa_plan.json          ← QA plan text (--full: also carries context-test output,
        │                            type="context_test", see correction below)
        └── scaffold.json         ← generated file paths
```
> **Correction (2026-07-01):** this was the planned file layout — as built, there is **no separate
> `context_test.json`**. Verified `commands/run.py:545`: `--full` mode's context-test output is saved
> as `save_artifact(run_id, "qa_plan", {"type": "context_test", "output_path": ..., **skill_meta})` —
> i.e. it goes into `qa_plan.json` with a `type` field, not its own file. `run_meta.json`, `jira.json`,
> `diff.json`, `scaffold.json` all confirmed real (`run_state.py`, `run.py:444,482,515,585`).

**Faida:** 
- Ek ticket ke multiple runs differentiate ho sakte hain
- Ek run ke andar sare artifacts correlated hain
- Baad mein Kafka pe publish karna easy hoga — bas run_id attach karo

---

## Naya CLI Command: `python main.py run PG-2157`

Yeh command poora pipeline ek saath chalata hai — ticket se lekar QA plan tak.

```bash
python main.py run PG-2157
python main.py run PG-2157 --llm gemini --service merchant-status
python main.py run PG-2157 --full   # context-test-agent + scaffold (Kafka workers pe)
python main.py run PG-2157 --full --max-repair-attempts 2 --no-compile-gate
# ↑ corrected 2026-07-01 — was labeled "sirf orchestrator path" (orchestrator-only); not true.
#   commands/run.py's _run_direct() (in-process fallback, used when orchestrator is down)
#   accepts these same params (run.py:399-400, 402) and applies them too.
```

Output:
```
Run ID: a3f9c1d2-4b5e-...
[1/4] Jira fetch...        ✓
[2/4] Diff summary...      ✓
[3/4] QA plan...           ✓
[4/4] Memory update...     ✓
Artifacts: outputs/runs/a3f9c1d2-.../
```

---

## Kafka Architecture — Kyun Chahiye? (Future Vision)

### Current Pain Points

| Problem | Impact |
|---------|--------|
| Sequential execution | Ek step fail → poora pipeline rok |
| No parallelism | Ek ticket ke liye 3-4 min wait |
| No audit trail | Kaunsa LLM call kab hua, pata nahi |
| No distributed support | Ek machine pe hi chalta hai |
| No retry logic | Transient errors pe manual re-run |

### Kafka Se Kya Milega?

```
JiraPoller → [ticket.ready_for_qa] → JiraWorker
                                          ↓
                               [repo.checkout_needed] → RepoWorker
                                          ↓
                               [diff.generate_needed] → DiffWorker
                                          ↓
                               [qa.plan_needed] → QAWorker
                                          ↓
                               [scaffold.needed] → ScaffoldWorker
                                          ↓
                     ┌────────────────────┴─────────────────────┐
                     ▼                                           ▼
        [memory.update_needed] → MemoryWorker     [scaffold.done] → JenkinsWorker
                                                       ↓
                                           deploy service + run suite
                                           via JenkinMCP PipelineManager
                                               ↓              ↓
                                    [deployment.completed] [deployment.failed]
```

Har worker independently scale ho sakta hai. Ek fail hua → Kafka retry karega.
Different tickets parallel chala sakte hain.

---

## Topic Design

| Topic Name | Producer | Consumer | Payload |
|------------|----------|----------|---------|
| `qac.ticket.ready` | JiraPoller | JiraWorker | `{ticket_id, run_id}` |
| `qac.repo.checkout` | JiraWorker | RepoWorker | `{run_id, service, branch}` |
| `qac.diff.generate` | RepoWorker | DiffWorker | `{run_id, service, base_branch}` |
| `qac.qa.plan` | DiffWorker | QAWorker | `{run_id, ticket_id, diff_summary}` |
| `qac.scaffold.ready` | QAWorker | ScaffoldWorker | `{run_id, ticket_id, plan_path}` |
| `qac.memory.update` | ScaffoldWorker | MemoryWorker | `{run_id, service}` |
| `qac.allure.analyze` | External/Cron | AllureWorker | `{run_id, report_path}` |
| `qac.run.events` | All workers | Orchestrator/UI | `{run_id, stage, status, payload}` |

---

## Event Schema (QACopilotEvent)

```json
{
  "event_id": "uuid",
  "run_id": "uuid",
  "ticket_id": "PG-2157",
  "stage": "qa.plan",
  "status": "completed",
  "timestamp": "2026-05-01T10:30:00Z",
  "producer": "QAWorker",
  "payload": {
    "output_path": "outputs/runs/<run_id>/qa_plan.json",
    "llm_provider": "claude",
    "tokens_used": 4200
  },
  "error": null
}
```

---

## Master Orchestrator

FastAPI + SQLite se ek lightweight orchestrator banega:

```
GET  /runs                    → list all runs
GET  /runs/{run_id}           → run detail + all stage statuses
GET  /runs/{run_id}/artifacts → list artifacts
POST /runs                    → trigger new run (ticket_id, llm, options)
POST /runs/{run_id}/retry     → retry from failed stage
```

SQLite table `runs`:
```
run_id | ticket_id | status | started_at | completed_at | stages_json
```

---

## Phase-Wise Migration Plan

### Phase 1 — Run ID + Output Persistence (ABHI)
**No Kafka. Pure Python. Backward compatible.**

- `run_state.py` — `create_run()`, `save_artifact()`, `load_artifact()`
- `outputs/runs/<run_id>/` folder structure
- `python main.py run PG-2157` — naya command jo sab agents chain kare
- Sabhi agents `run_id` accept karein (optional — existing commands break nahi honge)

### Phase 2 — FastAPI Orchestrator
- `orchestrator/` folder — FastAPI app + SQLite
- REST API for run management
- `python main.py run` commands orchestrator ko call karein

### Phase 3 — Kafka Workers
- Kafka Docker Compose setup (dev mein)
- BaseWorker pattern implement karo
- Har agent ko worker mein wrap karo
- Topics + consumer groups configure karo

### Phase 4 — DLQ Consumer + UI ✅ (As Built)
> Original plan mein "Production Hardening" tha (Avro, Prometheus, Jenkins) — actual implementation mein yeh kiya:
- `DLQConsumer` — `qacopilot.dlq` subscribe karta hai, dead events SQLite mein save karta hai
- `requeue_event(dlq_id)` — `retry_count=0` reset karke sahi input topic pe wapas bhejta hai
- `GET /dlq`, `POST /dlq/{id}/requeue` — REST endpoints DLQ manage karne ke liye
- `GET /ui` — **corrected 2026-07-01: this is no longer Alpine.js.** Verified `orchestrator/app.py:946-956`'s own docstring — *"Serve the React SPA — all /ui/* routes return index.html (client-side routing)"* — and `platform/qacopilot/static/index.html` itself (`<title>Vite + React + TS</title>`, bundled `/ui/assets/index-*.js`/`.css`, React's `<div id="root"></div>`). The real frontend is a `frontend/` Vite + React + TypeScript app with multiple pages (`Dashboard.tsx`, `Runs.tsx`, `RunDetail.tsx`, `Dlq.tsx`, `Batches.tsx`, `Deployments.tsx`, `KafkaEvents.tsx`, `GoldenTestReview.tsx`, etc.) — not a single hand-written Alpine.js HTML file. (This single-file description may have been accurate at an earlier point; it no longer is.)
- **Reliability fixes (2026-05-03):**
  - Empty LLM response guard in `context_test_agent.py` — `len(text) < 200` → `RuntimeError` → retry via DLQ
  - `DiffWorker` raw diff `outputs/diffs/full_diff_{ticket}_{ts}.txt` mein likhta hai; `QAWorker` path se padhta hai

---

## BaseWorker Pattern (Phase 3 Reference)

```python
class BaseWorker:
    topic_in: str  # consume from
    topic_out: str  # publish to

    def process(self, event: QACopilotEvent) -> QACopilotEvent:
        raise NotImplementedError

    def run(self):
        for msg in self.consumer:
            event = QACopilotEvent(**msg.value)
            try:
                out_event = self.process(event)
                self.producer.send(self.topic_out, out_event.dict())
            except Exception as e:
                self._send_to_dlq(event, error=str(e))
```

---

## File Structure (Phase 1 + Future)

```
QACopilot/
├── platform/qacopilot/
│   ├── core/
│   │   ├── run_state.py        ← NEW (Phase 1): run_id + artifact persistence
│   │   └── ...
│   ├── commands/
│   │   ├── run.py              ← NEW (Phase 1): `python main.py run PG-2157`
│   │   └── ...
│   ├── orchestrator/           ← NEW (Phase 2): FastAPI + SQLite
│   │   ├── app.py
│   │   ├── models.py
│   │   └── run_store.py
│   └── workers/                ← NEW (Phase 3): Kafka workers
│       ├── base_worker.py
│       ├── jira_worker.py
│       ├── diff_worker.py
│       └── qa_worker.py
├── configs/
│   ├── kafka.yaml              ← NEW (Phase 3)
│   └── ...
└── outputs/
    └── runs/
        └── <run_id>/           ← NEW (Phase 1)
```

---

## Backward Compatibility Guarantee

Phase 1 ke baad bhi yeh sab commands exactly waise kaam karenge jaise pehle karte the:

```bash
python main.py jira analyze PG-2157    ✓ unchanged
python main.py diff PG-2157             ✓ unchanged
python main.py qa plan PG-2157          ✓ unchanged
python main.py scaffold PG-2157         ✓ unchanged
python main.py memory update svc        ✓ unchanged
```

Naya `run` command sirf in sab ko correlated run_id ke saath chain karta hai.
