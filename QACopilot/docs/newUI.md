# QACopilot — New UI (React SPA)

_Last updated: 2026-06-29 — synced to current implementation (12 routes, sidebar nav, Knowledge review page, batches, worker logs)_

---

## Overview

The QACopilot orchestrator UI is a React SPA served by the FastAPI backend. The backend is unchanged except for a `StaticFiles` mount and a catch-all `/ui/*` route that returns `index.html` for client-side routing.

**Frontend:** `frontend/` — Vite + React 18 + TypeScript + TanStack Query + Zustand + Framer Motion
**Build output:** `platform/qacopilot/static/` (served by FastAPI at `/ui`)

The app has grown well beyond the original 4-page redesign (Dashboard/Runs/RunDetail/Dlq). It now has 12 routes behind a sidebar nav, but **4 of those routes are placeholder stubs** with no real functionality yet (Deployments, Agents, Kafka Events, Reports) — see [Page Structure](#page-structure-routes) for which pages are actually built out.

---

## Backend Changes (minimal, additive only)

File: `platform/qacopilot/orchestrator/app.py`

```python
from fastapi.staticfiles import StaticFiles

_ASSETS_DIR = _STATIC_DIR / "assets"
if _ASSETS_DIR.exists():
    app.mount("/ui/assets", StaticFiles(directory=str(_ASSETS_DIR)), name="ui-assets")

@app.get("/ui", response_class=HTMLResponse, include_in_schema=False)
@app.get("/ui/{path:path}", response_class=HTMLResponse, include_in_schema=False)
def ui(path: str = ""):
    """Serve the React SPA — all /ui/* routes return index.html (client-side routing)."""
    ...
```

Everything else in `app.py` is API surface (see [API Surface](#api-surface-backend-routes) below) — none of it exists to serve the UI specifically.

---

## Tech Stack

| Concern | Library | Version |
|---|---|---|
| Framework | React | 18.3.x (**not** React 19) |
| Language | TypeScript | 5.6.x |
| Build tool | Vite | 5.4.x |
| Routing | React Router v6 | 6.30.x |
| Server state | TanStack Query (React Query) | 5.100.x |
| UI state | Zustand | 5.x |
| Styling | Tailwind CSS | 3.4.x |
| Animation | Framer Motion | 12.38.x (used only in `Toast.tsx`) |
| Icons | Lucide React | 1.14.x |
| Date formatting | date-fns | 4.1.x |
| Class merging | clsx + tailwind-merge | latest |

No chart library (the token-usage donut is hand-rolled SVG) and no markdown renderer have been added.

#### Commands

```bash
cd QACopilot/frontend
npm run dev          # HMR dev server → http://localhost:5173/ui, proxies API calls to :8000
npm run build        # outputs to ../platform/qacopilot/static/
npx vite build        # use this directly — `tsc -b && vite build` is currently broken; vite alone still works
```

---

## Page Structure (Routes)

All routes are under `basename="/ui"`, nested inside a single shared `<Layout />` route element (sidebar + outlet).

| Route | Page | Status | Description |
|---|---|---|---|
| `/ui` | Dashboard | Built | `TriggerForm` + 10 most recent runs |
| `/ui/runs` | Runs | Built | Full filterable/searchable run history |
| `/ui/runs/:runId` | RunDetail | Built, most complex page | 8-tab run detail (see below) |
| `/ui/batches` | Batches | Built | Multi-Jira batch run list + create form |
| `/ui/batches/:batchId` | BatchDetail | Built | Batch status, per-member progress, retry |
| `/ui/dlq` | Dlq | Built | Dead letter queue management with requeue |
| `/ui/deployments` | Deployments | **Stub** | "Coming soon" placeholder, no data |
| `/ui/agents` | Agents | **Stub** | "Coming soon" placeholder, no data |
| `/ui/kafka` | KafkaEvents | **Stub** | "Coming soon" placeholder, no data |
| `/ui/reports` | Reports | **Stub** | "Coming soon" placeholder, no data |
| `/ui/settings` | Settings | Built, minimal | Orchestrator API key entry (for cancel/delete auth) |
| `/ui/knowledge` | GoldenTestReview | Built, large/complex | Golden Test candidate review (Knowledge Intelligence Layer) |

The 4 stub pages exist in the route table and sidebar today so the nav looks complete, but they render only an icon + a single "coming soon" line — there's no fetch, no real content. Backend endpoints `GET /retrieval/stats` and `GET /retrieval/baseline` already exist and are unconsumed by any page — natural backing data for Reports once it's built.

---

## File Structure

```
frontend/
├── vite.config.ts              # base: '/ui/', outDir: '../platform/qacopilot/static'
├── tailwind.config.js          # Dark theme design tokens
├── tsconfig.app.json           # @/* alias → ./src/*
└── src/
    ├── main.tsx                # React root mount
    ├── App.tsx                 # QueryClient + BrowserRouter + Routes (12 routes, see above)
    ├── index.css                # Tailwind directives + global dark styles + component classes
    │
    ├── lib/
    │   ├── types.ts             # WorkflowRun/Event, Dlq, Tokens, Batch*, Deployment/Diff/Verification/Regression artifacts, Knowledge (GoldenCandidate, ScoreBreakdown)
    │   ├── api.ts               # Typed fetch wrappers — workflow, dlq, batch, knowledge (see API Surface)
    │   ├── utils.ts             # cn(), fmtRelative(), fmtDuration(), fmtTokens(), STATUS_CONFIG, legacy STAGE_ORDER
    │   ├── pipelineStages.ts    # UI_STAGE_ORDER + buildUiStages() — canonical 8-stage derivation from raw events
    │   ├── orchestratorAuth.ts  # Orchestrator API key get/set/clear + auth header builder (env var wins over localStorage)
    │   └── reviewerIdentity.ts  # Golden-test reviewer name/email, persisted in localStorage
    │
    ├── store/
    │   └── ui.ts                # Zustand: statusFilter, serviceFilter, searchQuery, toasts (+ addToast/dismissToast)
    │
    ├── hooks/
    │   ├── useRuns.ts           # useRuns(), useCreateRun(), useRetryRun(), useCancelRun()
    │   ├── useRun.ts            # useRun(), useRunEvents(), useRunArtifacts(), useRunTokens()
    │   ├── useBatches.ts        # useBatches(), useBatch(), useCreateBatch(), useRetryBatch()
    │   ├── useDlq.ts            # useDlq(), useDlqCount(), useRequeueDlq()
    │   ├── useKnowledge.ts      # useCandidates(), useKnowledgeSummary(), useReviewCandidate()
    │   └── useSystemStatus.ts   # useSystemStatus() — connected, activeRuns, dlqCount, version
    │
    ├── components/
    │   ├── layout/
    │   │   ├── Layout.tsx       # Sidebar + slim top bar (status pill) + <Outlet /> + ToastContainer
    │   │   ├── Sidebar.tsx      # Primary nav — Overview/Knowledge sections, quick actions, live filters
    │   │   └── StatusBar.tsx    # ORPHANED — defined but never rendered anywhere (dead code)
    │   ├── ui/
    │   │   ├── StatusBadge.tsx  # <StatusBadge status="running" /> + <StatusDot />
    │   │   └── Toast.tsx        # <ToastContainer /> — Framer Motion animated toasts (4s auto-dismiss)
    │   ├── workflow/
    │   │   ├── TriggerForm.tsx  # New run form with mode toggle + advanced accordion
    │   │   ├── RunRow.tsx       # Single run row — status, ticket, service, stage, duration, LLM, error
    │   │   └── RunFilters.tsx   # Search input + status filter tabs
    │   ├── run-detail/
    │   │   ├── PipelineProgress.tsx  # Horizontal 8-stage stepper (Overview tab)
    │   │   ├── SummaryCards.tsx      # 5 metric cards: Duration, Stages X/8, Status %, PR #, Deploy target
    │   │   ├── PipelineTimeline.tsx  # Vertical timeline + per-stage summaries + PR-aware diff detail panel
    │   │   ├── DeploymentPanel.tsx   # Jenkins/ArgoCD phase status, java/tomcat version, suite results
    │   │   ├── TokenUsage.tsx        # SVG donut chart, per-stage segments + legend + totals
    │   │   ├── EventLog.tsx          # Collapsible Kafka event table (event_type, stage, status, error)
    │   │   └── WorkerLogs.tsx        # Live worker-log tailer (raw fetch polling, not a React Query hook)
    │   └── dlq/
    │       └── DlqTable.tsx     # DLQ rows with expand-on-click error detail + Requeue button
    │
    └── pages/
        ├── Dashboard.tsx        # TriggerForm + recent 10 runs table
        ├── Runs.tsx             # Full run list with client-side filter/search
        ├── RunDetail.tsx        # 8-tab run detail (Overview/Pipeline/Logs/Artifacts/Kafka/Deployment/Allure/Tokens)
        ├── Batches.tsx          # Batch list + create-batch form
        ├── BatchDetail.tsx      # Batch status + per-Jira member table
        ├── Dlq.tsx              # DLQ table with dead/requeued counts
        ├── Deployments.tsx      # STUB — placeholder only
        ├── Agents.tsx           # STUB — placeholder only
        ├── KafkaEvents.tsx      # STUB — placeholder only
        ├── Reports.tsx          # STUB — placeholder only
        ├── Settings.tsx         # Orchestrator API key form
        └── GoldenTestReview.tsx # Golden Test candidate review (Knowledge Intelligence Layer)
```

---

## Design System

### Color Palette (Dark Mode Only)

| Token | Hex | Usage |
|---|---|---|
| `surface-0` | `#0a0a0b` | Page background |
| `surface-1` | `#111114` | Cards, panels |
| `surface-2` | `#18181d` | Inputs, hover states |
| `surface-3` | `#222228` | Active/selected |
| `border` | `#33333d` | Default borders |
| `tx-primary` | `#f0f0f3` | Primary text |
| `tx-secondary` | `#9090a0` | Labels, metadata |
| `tx-muted` | `#5a5a6a` | Placeholders, timestamps |
| `brand` | `#6366f1` | Indigo — buttons, active nav, links |

### Status Colors

| Status | Color | Badge style |
|---|---|---|
| `queued` | Gray `#6b7280` | `bg-gray-500/10 border-gray-500/20` |
| `running` | Blue `#3b82f6` | `bg-blue-500/10 border-blue-500/20` + pulse dot |
| `completed` | Emerald `#22c55e` | `bg-emerald-500/10 border-emerald-500/20` |
| `failed` | Red `#ef4444` | `bg-red-500/10 border-red-500/20` |

### Typography

- **UI font:** Inter — headings, labels, body
- **Code/IDs/timestamps:** JetBrains Mono — run IDs, ticket IDs, stage durations, token counts, error text

### Reusable CSS Classes (`index.css` `@layer components`)

| Class | Description |
|---|---|
| `.card` | `bg-[#111114] border border-[#33333d] rounded-xl` |
| `.btn-primary` | Indigo filled button |
| `.btn-ghost` | Transparent hover button |
| `.input` | Dark styled form input with focus ring |
| `.label` | `text-xs font-medium text-[#9090a0] mb-1.5` |

---

## Navigation

There are currently **two nav surfaces**, which is likely leftover from the sidebar migration rather than intentional:

- **`Sidebar.tsx`** (216px, primary) — Header ("Codion" wordmark) → **Overview** section (Dashboard, Runs, Batches, Deployments, Agents, DLQ with dead-count badge, Kafka Events, Reports) → **Knowledge** section (Golden Tests, with a pending-count badge when the review session isn't complete) → **Quick Actions** (New Run, Retry Run — both just navigate, no logic) → **Filters** (search, status select, service filter, all live-bound to `store/ui.ts`; plus a non-functional "Date: Last 7 days" row marked `// TODO: wire up date range filter`) → version footer.
- **`Layout.tsx`** top bar (secondary, partial) — a slim 48px bar with its own `TopNavItem`s for Dashboard/Runs/Batches/DLQ/Agents/Kafka/Settings (notably missing Deployments/Reports/Knowledge), plus a status pill (active-run count, online/offline dot, version, static "MK" avatar).
- **`StatusBar.tsx`** still exists in the codebase but is never imported/rendered — dead code, candidate for deletion.

---

## Key Components in Detail

### TriggerForm

- Jira ID validates `/^[A-Z]+-\d+$/` client-side before submit
- Environment dropdown (`ENV_OPTIONS` in `utils.ts`)
- Pipeline mode radio: `QA Plan only` vs `Full pipeline`
- Advanced accordion: max_repair_attempts, compile gate toggle, skip memory
- On success: navigates to `/ui/runs/:runId`

### RunDetail (8 tabs)

The most evolved page in the app:

- **Overview** — `PipelineProgress` (horizontal 8-stage stepper) + `SummaryCards` (5 metric cards) + recent-events preview + a right sidebar with run metadata, the `TokenUsage` donut, and quick actions.
- **Pipeline** — `PipelineTimeline` (vertical, see below).
- **Logs** — `WorkerLogs` live tail + collapsible `EventLog`.
- **Artifacts** — collapsible JSON tree per stage.
- **Kafka Events** — full event table, count shown in the tab label.
- **Deployment** — `DeploymentPanel`, or an empty state if not yet deployed.
- **Allure Report** — iframe embed of the regression Allure URL, with fallback messaging while regression/verification is in progress.
- **Token Usage** — the `TokenUsage` donut, standalone.

Header: jira_id, `StatusBadge`, live "polling…" indicator, PR link, run_id/service/duration/started/user metadata, Cancel (if running/queued, requires orchestrator API key), Retry (if failed). A "Download Logs" action downloads the events JSON (not an actual log file), and "Rerun Failed Stage" is stubbed — it just toasts "coming soon."

### PipelineTimeline

Vertical timeline with connecting lines, stage icons, per-stage duration, and a stage-specific summary line (jira summary, diff stat, qa_plan test-case count, deployment env/tag/result, regression suite result). The **diff stage** gets a dedicated `DiffStageDetail` panel: change-source badge (PR Analysis / Hybrid / Git Diff / Jira Only), confidence bar, fallback-reason chip, a PR metadata card (title/state/author/unresolved-comment count/link), and a collapsible "Reviewer Insights" list of PR review comments.

### WorkerLogs

New since the original redesign. Fetches `GET /workflow/{runId}/logs?offset&limit=200` directly via raw `fetch` (bypasses `lib/api.ts` and React Query entirely), polls every 2s while the run is active, auto-scrolls unless the user has scrolled up, color-codes lines by `[INFO]`/`[WARNING]`/`[ERROR]`/`[DEBUG]` markers, and shows a "● live" indicator plus a manual "↓ bottom" jump button.

### DeploymentPanel

Derives two **Pipeline Phase** rows ("Deploy & ArgoCD" and "On-demand testing") with their own pending/running/completed/failed logic based on `currentStage`, ArgoCD verification results, and regression suite results. Also shows environment/service/branch/java-tomcat-version (override vs derived badge), suite pass/fail/skip counts, error block, and links (deploy build / Allure / Jenkins test). Has a dedicated rendering state for `data.skipped`.

### TokenUsage

SVG donut chart (hand-rolled, not a library) with per-stage colored arcs, a center total-token label, and a legend with input/output split plus an aggregate footer row.

### Batches / BatchDetail

`Batches` lists batch runs with a context-ready progress bar and policy chip (strict/best_effort); "New Batch" toggles a `CreateBatchForm` (textarea of Jira IDs, ≥2 required, plus name/service/LLM/environment/policy/skip-memory fields). `BatchDetail` shows stats cards (Total/Context Ready/Failed/Policy), a context-prep progress bar, and a per-Jira members table (context status, run status, current stage, error or PR link, link to `/runs/:run_id`) with a Retry Batch button when failed.

### GoldenTestReview

Golden Test candidate review UI for the Knowledge Intelligence Layer (goal: select 20 best tests as knowledge references). Reviewer name/email input (persisted via `reviewerIdentity.ts`, required before any decision). Progress card with Pending/Approved/Rejected/Skipped counts. Filter bar (status tabs + domain select). Expandable `CandidateCard`s show rank/score, domain badge, smoke flag, class/method/suite, and on expand a 7-metric `ScoreBar` breakdown (business_depth, assertion_quality, provider_coverage, callback_validation, refund_coverage, maintainability, location_bonus), notes chips, a reason input, and Approve/Reject/Skip buttons. Every decision is written to `knowledge/golden_tests/review_log.yaml` with reviewer + timestamp (see `SESSION_HANDOFF_2026-06-29.md`).

### Settings

Single form: Orchestrator API key (password input). Env var `VITE_ORCHESTRATOR_API_KEY` takes precedence over the localStorage value; Save persists via `setOrchestratorApiKey` with toast feedback. This key authorizes Cancel-run and Delete-run calls.

### Toast Notifications

Framer Motion animated toasts, slide up from bottom-right, auto-dismiss after 4s, dismissable with `×`. Three types: `success`, `error`, `info`.

---

## State Management

### Server State — TanStack Query

| Hook | Endpoint | Refetch behavior |
|---|---|---|
| `useRuns(limit)` | `GET /workflow?limit=` | Every 5s, `staleTime` 2s |
| `useRun(id)` | `GET /workflow/:id` | Every 3s while live, stops on `completed`/`failed` |
| `useRunEvents(id)` | `GET /workflow/:id/events` | Every 3s |
| `useRunArtifacts(id)` | `GET /workflow/:id/artifacts` | Every 3s while live, else `staleTime` 10s |
| `useRunTokens(id)` | `GET /workflow/:id/tokens` | `staleTime` 10s, no interval |
| `useBatches(limit)` | `GET /batch?limit=` | Every 5s, `staleTime` 2s |
| `useBatch(id)` | `GET /batch/:id` | Every 3s only while `context_building`/`generating` |
| `useDlq(limit)` | `GET /dlq?limit=` | Every 15s, `staleTime` 8s |
| `useCandidates()` | `GET /knowledge/candidates` | `staleTime` 30s, no interval |
| `useKnowledgeSummary()` | `GET /knowledge/summary` | `staleTime` 10s, no interval |
| `useSystemStatus()` | `GET /health` + derived (`useRuns`, `useDlqCount`) | Every 10s |

`WorkerLogs.tsx`'s log tail is **not** a React Query hook — it's a self-contained `fetch` polling loop, so `GET /workflow/:id/logs` doesn't appear in `lib/api.ts`.

### UI State — Zustand (`store/ui.ts`)

- `statusFilter` — `'all' | 'queued' | 'running' | 'completed' | 'failed'`
- `searchQuery` — filters runs by jira_id and service name
- `serviceFilter` — service name substring filter
- `toasts` — active toast notifications, auto-dismiss after 4s

---

## API Surface (Backend Routes)

All routes live in `platform/qacopilot/orchestrator/app.py`. Frontend consumption noted per row.

| Method | Path | Purpose | Used by |
|---|---|---|---|
| GET | `/health` | Liveness + version | `useSystemStatus` |
| POST | `/workflow` | Trigger new run (Kafka or direct) | `TriggerForm` |
| GET | `/workflow` | List recent runs | Dashboard, Runs |
| GET | `/workflow/:id` | Get run status | RunDetail |
| GET | `/workflow/:id/events` | Stage events for a run | RunDetail → EventLog |
| GET | `/workflow/:id/logs` | Incremental worker-log lines | RunDetail → WorkerLogs (raw fetch) |
| GET | `/workflow/:id/artifacts` | Per-stage artifacts | RunDetail → PipelineTimeline, DeploymentPanel |
| GET | `/runs/:id/verification` | Per-service ArgoCD verification rows | (note: `/runs/` prefix, not `/workflow/`) |
| GET | `/workflow/:id/tokens` | LLM token usage by stage | RunDetail → TokenUsage |
| DELETE | `/workflow/:id` | Delete run (requires API key) | Settings-gated actions |
| POST | `/workflow/delete` | Delete by body (`run_id`/`delete_last`) | — |
| POST | `/workflow/:id/retry` | Retry a failed run | RunRow, RunDetail |
| POST | `/workflow/:id/cancel` | Cooperative cancel | RunDetail |
| POST | `/batch` | Trigger multi-Jira batch | Batches → CreateBatchForm |
| GET | `/batch` | List recent batches | Batches |
| GET | `/batch/:id` | Batch + member statuses | BatchDetail |
| POST | `/batch/:id/retry` | Retry a failed batch | BatchDetail |
| GET | `/dlq` | List dead-letter events | Dlq page, useDlqCount |
| POST | `/dlq/:id/requeue` | Requeue a DLQ event | DlqTable |
| GET | `/retrieval/stats` | ES index sizes, retrieval stats | **unconsumed** — natural fit for Reports |
| GET | `/retrieval/baseline` | Compile-failure baseline KPIs | **unconsumed** — natural fit for Reports |
| GET | `/knowledge/candidates` | List Golden Test candidates | GoldenTestReview |
| POST | `/knowledge/candidates/:rank/review` | Approve/reject/skip a candidate | GoldenTestReview |
| GET | `/knowledge/summary` | Review-session progress | GoldenTestReview, Sidebar badge |
| GET | `/ui`, `/ui/{path}` | Serve SPA `index.html` | (routing) |
| (mount) | `/ui/assets` | Static JS/CSS chunks | (routing) |

---

## What's a Stub (Not Yet Implemented Behind the Route)

| Page | Route | What exists |
|---|---|---|
| Deployments | `/ui/deployments` | Icon + "Deployment history and pipeline monitoring coming soon." No fetch. |
| Agents | `/ui/agents` | Icon + "Active agent monitoring and worker health coming soon." No fetch. |
| KafkaEvents | `/ui/kafka` | Icon + "Real-time Kafka event stream and topic browser coming soon." No fetch. |
| Reports | `/ui/reports` | Icon + "Analytics, trends, and test quality reports coming soon." No fetch. Backend already has `/retrieval/stats` and `/retrieval/baseline` ready to back this once built. |

These pages exist only so the sidebar/route table looks complete — there's no React Query hook, no component composition, just a placeholder card.

---

## Known Issues / Cleanup Candidates

- **Duplicate navigation** — `Sidebar.tsx` (full set) and `Layout.tsx`'s top bar (partial, older-style `TopNavItem`s) both exist; the top bar is missing Deployments/Reports/Knowledge links and looks like a leftover from before the sidebar was added.
- **`StatusBar.tsx` is dead code** — fully built (health pill, active/workers/Kafka/DLQ pills) but never imported anywhere.
- **Sidebar's date-range filter is cosmetic** — renders a "Date: Last 7 days" row with an explicit `// TODO: wire up date range filter` comment; does nothing.
- **RunDetail's "Rerun Failed Stage" button is stubbed** — toasts "coming soon" instead of doing anything.
- **"Download Logs" downloads the events JSON**, not the actual worker log file served by `/workflow/:id/logs`.

---

## Build Artifacts

After `npm run build`:

```
platform/qacopilot/static/
├── index.html          # SPA entry point
└── assets/
    ├── index-*.js      # Bundled React app
    └── index-*.css     # Compiled Tailwind
```

FastAPI serves `index.html` for all `/ui/*` routes and `assets/*` via the `StaticFiles` mount at `/ui/assets`.

---

## Development Workflow

```
┌─────────────────┐        proxy         ┌──────────────────────┐
│  Vite dev       │  API calls       →    │  FastAPI             │
│  :5173          │                       │  :8000               │
│  (HMR)          │                       │  (SQLite, Kafka)     │
└─────────────────┘                       └──────────────────────┘
        ↓ npm run build
┌─────────────────────────────────┐
│  platform/qacopilot/static/     │  ← FastAPI serves this at /ui
│  index.html + assets/           │
└─────────────────────────────────┘
```

```bash
# Backend
cd QACopilot && source venv/bin/activate && python main.py serve --port 8000

# Frontend dev
cd QACopilot/frontend && npm run dev
```

- Dev (HMR): `http://localhost:5173/ui`
- Prod (built): `http://localhost:8000/ui`

---

## Future Work

| Feature | Blocker | Notes |
|---|---|---|
| Build out Deployments page | None — `app.py` likely needs no new endpoints, just a query against existing deployment artifacts | Currently a stub |
| Build out Agents page | Needs `GET /agents` endpoint + worker heartbeats | Currently a stub |
| Build out Kafka Events page | Could reuse existing Kafka event data already captured per-run | Currently a stub |
| Build out Reports page | Backend `GET /retrieval/stats` and `/retrieval/baseline` already exist, unconsumed | Currently a stub |
| Remove duplicate top-bar nav | UI cleanup only | Sidebar already covers everything |
| Delete or wire up `StatusBar.tsx` | Decide: delete dead code, or replace `Layout.tsx`'s top bar with it | Currently orphaned |
| Wire up sidebar date-range filter | UI + filter logic | Currently cosmetic TODO |
| SSE live stream | Needs `GET /workflow/:id/stream` endpoint | Replace polling with `EventSource` |
| Service autocomplete in TriggerForm | Needs `GET /services` endpoint | Backed by `load_services_config()` |
| Dark/light toggle | Currently dark-only | CSS custom property swap |
| Command palette (`⌘K`) | UI only | Search runs, trigger, navigate |
| Artifact content viewer | UI only | Render QA plan markdown / scaffold diff inline instead of raw JSON tree |
