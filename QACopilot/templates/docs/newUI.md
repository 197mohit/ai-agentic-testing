# QACopilot — New UI (React SPA)

_Last updated: 2026-05-13 — Full redesign from Alpine.js single-file to React SPA_

---

## Overview

The QACopilot orchestrator UI has been completely redesigned from a single-file Alpine.js page into a production-grade React SPA. The backend FastAPI server is unchanged except for two additive lines that mount the built assets directory.

**Before:** `platform/qacopilot/static/index.html` — 477 lines, Alpine.js + Tailwind CDN, single page, no routing  
**After:** `frontend/` — Vite + React 18 + TypeScript + TanStack Query + Zustand + Framer Motion, multi-page SPA

---

## What Changed

### 1. Backend Changes (minimal, additive only)

File: `platform/qacopilot/orchestrator/app.py`

**Added `StaticFiles` mount for built assets:**

```python
from fastapi.staticfiles import StaticFiles

_ASSETS_DIR = _STATIC_DIR / "assets"
if _ASSETS_DIR.exists():
    app.mount("/ui/assets", StaticFiles(directory=str(_ASSETS_DIR)), name="ui-assets")
```

**Updated `/ui` route to handle client-side routing (all `/ui/*` paths return `index.html`):**

```python
@app.get("/ui", response_class=HTMLResponse, include_in_schema=False)
@app.get("/ui/{path:path}", response_class=HTMLResponse, include_in_schema=False)
def ui(path: str = ""):
    """Serve the React SPA — all /ui/* routes return index.html (client-side routing)."""
    html_path = _STATIC_DIR / "index.html"
    ...
```

No API endpoints changed. No existing routes modified.

---

### 2. New Frontend Project

**Location:** `QACopilot/frontend/`  
**Build output:** `platform/qacopilot/static/` (replaces old `index.html`)

#### Tech Stack

| Concern | Library | Version |
|---|---|---|
| Framework | React | 18.3.x |
| Language | TypeScript | 5.6.x |
| Build tool | Vite | 5.4.x |
| Routing | React Router v6 | 6.30.x |
| Server state | TanStack Query (React Query) | 5.x |
| UI state | Zustand | 5.x |
| Styling | Tailwind CSS | 3.4.x |
| Animation | Framer Motion | 12.x |
| Icons | Lucide React | latest |
| Date formatting | date-fns | 4.x |
| Class merging | clsx + tailwind-merge | latest |

#### Commands

```bash
# Development (with HMR, proxied to FastAPI on :8000)
cd QACopilot/frontend
npm run dev          # QA→ http://localhost:5173/ui

# Production build (outputs to platform/qacopilot/static/)
npm run build

# Type check only
npx tsc --noEmit
```

Dev server proxies `/workflow`, `/dlq`, `/health`, `/status` to `http://localhost:8000` — no CORS config needed.

---

## Page Structure (Routes)

All routes are prefixed with `/ui` (Vite `base: '/ui/'`).

| Route | Page | Description |
|---|---|---|
| `/ui` | Dashboard | Trigger form + recent 10 runs |
| `/ui/runs` | Runs | Full filterable/searchable run history |
| `/ui/runs/:runId` | RunDetail | Pipeline timeline, deployment panel, token cost, event log |
| `/ui/dlq` | DLQ | Dead letter queue management with requeue |

---

## File Structure

```
frontend/
├── vite.config.ts              # base: '/ui/', outDir: '../platform/qacopilot/static'
├── tailwind.config.js          # Dark theme design tokens
├── tsconfig.app.json           # @/* alias → ./src/*
└── src/
    ├── main.tsx                # React root mount
    ├── App.tsx                 # QueryClient + BrowserRouter + Routes
    ├── index.css               # Tailwind directives + global dark styles + component classes
    │
    ├── lib/
    │   ├── types.ts            # WorkflowRun, WorkflowEvent, DlqEvent, TokenUsage, DeploymentArtifact, etc.
    │   ├── api.ts              # Typed fetch wrappers for all 12 backend endpoints
    │   └── utils.ts            # cn(), fmtRelative(), fmtDuration(), fmtTokens(), STATUS_CONFIG, STAGE_ORDER
    │
    ├── store/
    │   └── ui.ts               # Zustand: statusFilter, serviceFilter, searchQuery, toasts
    │
    ├── hooks/
    │   ├── useRuns.ts          # useRuns(), useCreateRun(), useRetryRun()
    │   ├── useRun.ts           # useRun(), useRunEvents(), useRunArtifacts(), useRunTokens()
    │   ├── useDlq.ts           # useDlq(), useDlqCount(), useRequeueDlq()
    │   └── useSystemStatus.ts  # useSystemStatus() — connected, activeRuns, dlqCount, version
    │
    ├── components/
    │   ├── layout/
    │   │   ├── Layout.tsx      # Top nav + StatusBar + <Outlet /> + ToastContainer
    │   │   └── StatusBar.tsx   # Orchestrator health · Active runs · Workers · Kafka · DLQ count
    │   ├── ui/
    │   │   ├── StatusBadge.tsx # <StatusBadge status="running" /> + <StatusDot />
    │   │   └── Toast.tsx       # <ToastContainer /> — Framer Motion animated toasts (4s auto-dismiss)
    │   ├── workflow/
    │   │   ├── TriggerForm.tsx # New run form with mode toggle + advanced accordion
    │   │   ├── RunRow.tsx      # Single run row — status, ticket, service, stage, duration, LLM, error
    │   │   └── RunFilters.tsx  # Search input + status filter tabs (All/Running/Done/Failed/Queued)
    │   ├── run-detail/
    │   │   ├── PipelineTimeline.tsx  # Stage-by-stage visual flow with icons, durations, artifact links
    │   │   ├── DeploymentPanel.tsx   # Jenkins status, env, Java version, suite results, Allure link
    │   │   ├── TokenUsage.tsx        # Per-stage token bars (input/output) + totals
    │   │   └── EventLog.tsx          # Collapsible Kafka event table (event_type, stage, status, error)
    │   └── dlq/
    │       └── DlqTable.tsx    # DLQ rows with expand-on-click error detail + Requeue button
    │
    └── pages/
        ├── Dashboard.tsx       # TriggerForm + recent 10 runs table
        ├── Runs.tsx            # Full run list with client-side filter/search
        ├── RunDetail.tsx       # 2-column: timeline + deployment | meta + tokens
        └── Dlq.tsx             # DLQ table with dead/requeued counts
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

- **UI font:** Inter (Google Fonts) — headings, labels, body
- **Code/IDs/timestamps:** JetBrains Mono — run IDs, ticket IDs, stage durations, token counts, error text

### Reusable CSS Classes (defined in `index.css` `@layer components`)

| Class | Description |
|---|---|
| `.card` | `bg-[#111114] border border-[#33333d] rounded-xl` |
| `.btn-primary` | Indigo filled button |
| `.btn-ghost` | Transparent hover button |
| `.input` | Dark styled form input with focus ring |
| `.label` | `text-xs font-medium text-[#9090a0] mb-1.5` |

---

## Key Components in Detail

### TriggerForm

Replaces the old flat form row. Changes:
- Jira ID validates `/^[A-Z]+-\d+$/` client-side before submit
- Environment field (missing in old UI) — dropdown from `ENV_OPTIONS` in `utils.ts`
- Pipeline mode radio: `QA Plan only` vs `Full pipeline` (replaces raw `--full` checkbox)
- Advanced accordion hides max_repair_attempts, compile gate toggle, skip memory — not visible by default
- On success: navigates directly to `/ui/runs/:runId` (new run detail page)

### PipelineTimeline

Replaces the old flat `stage | status | timestamp` table. Changes:
- Vertical timeline with connecting lines (gray → emerald as stages complete)
- Stage icons: `✓` completed, `✗` failed, spinning loader for running, circle for pending
- Duration per stage (computed from `started` → `completed` event timestamps)
- Inline summary extracted from artifacts: e.g. `12 test cases`, `+312 −47 lines`, `Java 21 · qa12`
- Inline action links from artifacts: `View PR`, `Allure`, `Jenkins`

### DeploymentPanel

New — did not exist in old UI. Surfaces `GET /workflow/:id/artifacts` → `deployment` artifact:
- Environment, service, branch, Java version (with coffee icon), current phase, suite result counts
- Jenkins and Allure external links
- Result color-coded: `SUCCESS` → emerald, `FAILURE` → red, `IN_PROGRESS` → blue pulse

### RunRow

Replaces the old click-to-expand-below pattern. Now navigates to `/ui/runs/:runId`.  
Columns: status dot · ticket + PR badge · service · status badge · stage · duration · LLM · error preview · relative time · retry button (hover-only).

### EventLog

New — did not exist in old UI. Collapsible table of all `workflow_events` rows for a run.  
Shows: time · event_type · stage · status (color-coded) · error.

### TokenUsage

Replaces the old side-by-side table. Now shows a mini bar chart per stage (proportional to max stage total) + input/output split in blue/emerald + total row.

### StatusBar

New — replaces single `● live` dot. Shows:
- Orchestrator health (green/red pill with version)
- Active run count (live from `GET /workflow`)
- Worker count (static 7)
- Kafka status (derived from health endpoint)
- DLQ dead count (amber warning pill, hidden when 0)

### Toast Notifications

New — replaces `alert()`. Framer Motion animated toasts slide up from bottom-right, auto-dismiss after 4 seconds, dismissable with `×`. Three types: `success`, `error`, `info`.

---

## State Management

### Server State — TanStack Query

| Hook | Endpoint | Refetch interval |
|---|---|---|
| `useRuns(limit)` | `GET /workflow?limit=N` | Every 5s |
| `useRun(id)` | `GET /workflow/:id` | Every 3s while running, stops on terminal |
| `useRunEvents(id)` | `GET /workflow/:id/events` | Every 3s |
| `useRunArtifacts(id)` | `GET /workflow/:id/artifacts` | 10s stale time |
| `useRunTokens(id)` | `GET /workflow/:id/tokens` | 10s stale time |
| `useDlq(limit)` | `GET /dlq?limit=N` | Every 15s |
| `useSystemStatus()` | `GET /health` + derived | Every 10s |

### UI State — Zustand (`store/ui.ts`)

- `statusFilter` — `'all' | 'queued' | 'running' | 'completed' | 'failed'`
- `searchQuery` — filters runs by jira_id and service name
- `serviceFilter` — service name substring filter
- `toasts` — array of active toast notifications with auto-dismiss

---

## API Surface Used

All existing endpoints, no new endpoints required:

| Method | Path | Used by |
|---|---|---|
| `GET` | `/health` | StatusBar |
| `GET` | `/workflow?limit=N` | Dashboard, Runs |
| `POST` | `/workflow` | TriggerForm |
| `GET` | `/workflow/:id` | RunDetail |
| `GET` | `/workflow/:id/events` | RunDetail → EventLog |
| `GET` | `/workflow/:id/artifacts` | RunDetail → PipelineTimeline, DeploymentPanel |
| `GET` | `/workflow/:id/tokens` | RunDetail → TokenUsage |
| `POST` | `/workflow/:id/retry` | RunRow, RunDetail |
| `GET` | `/dlq?limit=N` | Dlq page, useDlqCount |
| `POST` | `/dlq/:id/requeue` | DlqTable |

---

## What Was Removed / Replaced

| Old (Alpine.js) | New (React) |
|---|---|
| `alert()` for errors | Toast notifications (Framer Motion) |
| `setInterval` polling | React Query `refetchInterval` (conditional) |
| Click-to-expand panel below list | Full `/ui/runs/:id` route |
| Flat `stage/status/time` table | Visual `PipelineTimeline` with connectors |
| No deployment visibility | `DeploymentPanel` (env, Java, Jenkins, suite) |
| No artifact display | Inline summaries + links from `GET /artifacts` |
| Side-by-side token table | Bar chart `TokenUsage` component |
| Single `● live` dot | Full `StatusBar` with active runs + DLQ count |
| Raw `--full` checkbox | Pipeline mode radio toggle |
| No routing | React Router: `/`, `/runs`, `/runs/:id`, `/dlq` |
| No search/filter | Filter bar: search + status tabs |
| No toast system | `ToastContainer` with auto-dismiss |
| No duration column | Duration shown on every run row |
| Pastel gradient background | Dark engineering dashboard (`#0a0a0b`) |
| JetBrains Mono body font | Inter (UI) + JetBrains Mono (code/IDs only) |

---

## Build Artifacts

After `npm run build`, the following are written to `platform/qacopilot/static/`:

```
platform/qacopilot/static/
├── index.html          # SPA entry point (~0.47 kB)
└── assets/
    ├── index-*.js      # Bundled React app (~435 kB raw, ~135 kB gzip)
    └── index-*.css     # Compiled Tailwind (~20 kB raw, ~4.7 kB gzip)
```

FastAPI serves `index.html` for all `/ui/*` routes and `assets/*` via the `StaticFiles` mount at `/ui/assets`.

---

## Development Workflow

```
┌─────────────────┐        proxy         ┌──────────────────────┐
│  Vite dev       │  /workflow, /dlq  →   │  FastAPI             │
│  :5173          │  /health, /status →   │  :8000               │
│  (HMR)          │                       │  (SQLite, Kafka)     │
└─────────────────┘                       └──────────────────────┘
        ↓ npm run build
┌─────────────────────────────────┐
│  platform/qacopilot/static/     │  ← FastAPI serves this at /ui
│  index.html + assets/           │
└─────────────────────────────────┘
```

Start backend:
```bash
cd QACopilot && source venv/bin/activate && python main.py serve --port 8000
```

Start frontend dev server:
```bash
cd QACopilot/frontend && npm run dev
```

Access:
- Dev (HMR): `http://localhost:5173/ui`
- Prod (built): `http://localhost:8000/ui`

---

## Future Work (Not Yet Implemented)

| Feature | Blocker | Notes |
|---|---|---|
| SSE live stream | Needs `GET /workflow/:id/stream` endpoint | Replace polling with `EventSource`; 15-line FastAPI addition |
| Agent monitoring page | Needs `GET /agents` endpoint + worker heartbeats | Phase 3 |
| Service autocomplete | Needs `GET /services` endpoint | Backed by `load_services_config()` |
| `GET /status` endpoint | Backend addition | Consolidate Kafka + active runs + DLQ into one status response |
| Dark/light toggle | Currently dark-only | CSS custom property swap |
| Command palette (`⌘K`) | UI only | Search runs, trigger, navigate |
| Artifact content viewer | UI only | Show QA plan markdown, scaffold diff inline |
