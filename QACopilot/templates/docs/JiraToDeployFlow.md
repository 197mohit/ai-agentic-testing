# One Jira Ticket — End-to-End Flow

_Ek Jira ticket kaise receive hoti hai, process hoti hai, test generate hota hai, aur deploy hota hai — sab kuch ek jagah._

---

## High-Level Pipeline

```
[API / UI]
    │
    │  POST /workflow  (jira_id, service, llm, max_repair_attempts)
    ▼
[Orchestrator — app.py]
    │
    │  publishes → qacopilot.workflow.requested
    ▼
┌───────────────────────────────────────────────────────────────────────────────┐
│  KAFKA PIPELINE  (workers run as threads, each in its own consumer group)     │
│                                                                               │
│  STEP 1        STEP 2        STEP 3A       STEP 4        STEP 5       STEP 6 │
│  JiraWorker → RepoWorker → DiffWorker → QAWorker → ScaffoldWorker → JenkinsWorker
│                                │                                              │
│                                └── STEP 3B: RetrievalEnrichmentWorker        │
│                                    (parallel, separate consumer group)        │
└───────────────────────────────────────────────────────────────────────────────┘
```

---

## Step-by-Step Detail

---

### STEP 1 — JiraWorker
**Topic in:** `qacopilot.workflow.requested`
**Topic out:** `qacopilot.jira.fetched`
**LLM:** None | **ES:** None

```
workflow.requested event
  ├── jira_id: "PG-2157"
  ├── service: "merchant-status"
  └── metadata: { llm, max_repair_attempts, compile_gate_enabled }

JiraWorker.process():
  1. JiraAgent.fetch("PG-2157")
       └── Jira REST API → GET /rest/api/3/issue/PG-2157
           Returns: summary, description, status, components,
                    labels, assignee, comments[:3]

  2. Branch extraction (in order):
       a. Jira customfield_branch (if set)
       b. Regex in Codion comments: {{branch: feature/foo}}
       c. Derives from ticket: "feature/PG-2157"

  3. PR URL resolution:
       a. Jira dev-status API (Bitbucket linked)
       b. Bitbucket Cloud API: GET /repositories/{workspace}/{slug}/pullrequests
          filtered by source branch = detected branch

  4. Validates: service non-empty, branch plausible

jira.fetched event payload:
  { key, summary, status, components, labels, branch,
    pr_url, assignee, description[:3000], comments[:3] }
```

---

### STEP 2 — RepoWorker
**Topic in:** `qacopilot.jira.fetched`
**Topic out:** `qacopilot.repo.ready`
**LLM:** None | **ES:** None

```
jira.fetched event
  └── branch: "feature/merchant-status-PG-2157"

RepoWorker.process():
  1. Reads: configs/services.yaml → repo path for "merchant-status"
       └── e.g. /Users/mohitkhare/pgRepos/merchant-status/

  2. RepoAgent.checkout(service, branch):
       └── git fetch origin feature/merchant-status-PG-2157
           git checkout feature/merchant-status-PG-2157

  3. If repo not found locally:
       clone_semaphore (max 3 concurrent clones) →
       RepoAgent.clone_service(service) →
         git clone <bitbucket_url> /pgRepos/merchant-status/
       retry checkout after clone

  4. If branch not on remote → skipped=True
     (DiffWorker will use jira-only context, no diff)

repo.ready event payload:
  { service, branch, skipped, reason }
```

---

### STEP 3A — DiffWorker
**Topic in:** `qacopilot.repo.ready`
**Topic out:** `qacopilot.diff.done`
**LLM:** 1× light tier (Haiku) — diff summarization | **ES:** None

```
repo.ready event

DiffWorker.process():

  [PR-First Decision]
  ┌─────────────────────────────────────────────────────────────┐
  │  if pr_url exists:                                          │
  │    PRReader().read(pr_url)                                  │
  │      └── Bitbucket API: diff, commits, description,        │
  │          reviewer comments, merge status                    │
  │                                                             │
  │    score_or_fallback() → confidence 0.0–1.0                │
  │                                                             │
  │    ≥0.65 → "pr_analysis"   (skip git diff entirely)        │
  │    ≥0.40 → "hybrid"        (PR data + git diff merged)     │
  │    <0.40 → "git_diff"      (git diff only)                 │
  │                                                             │
  │  if no pr_url:                                              │
  │    PRAgent.generate_diff(service, base_branch)             │
  │      └── git diff {base}...{feature_branch}                │
  └─────────────────────────────────────────────────────────────┘

  [LLM Call — Haiku]
  prompt = build_diff_summary_prompt_from_context(change_ctx)
           includes: diff text, PR title/desc, reviewer comments
  summary = llm.complete(prompt, timeout=120s)
           → "Added idempotency check in MerchantStatusController,
              modified response schema for v2 endpoint..."

  [Write to disk]
  full_diff → OUTPUTS_DIR/diffs/{run_id}_{ts}.diff  (5MB cap)

  record_diff_decision()  ← metrics.csv

diff.done event payload:
  { summary, source, confidence, diff_text, full_diff_path,
    changed_files[], pr_url, pr_title, pr_description, pr_state,
    pr_author, pr_merged_at, reviewer_comments, fallback_reason }
```

---

### STEP 3B — RetrievalEnrichmentWorker (parallel)
**Topic in:** `qacopilot.diff.done` (consumer group: `retrieval-enrichment-workers`)
**Topic out:** `qacopilot.retrieval.metrics`
**LLM:** None | **ES:** YES — pre-fetches all 5 indices

```
diff.done event  ← SAME event as Step 3A, separate consumer group
                    so it runs in parallel with QAWorker

RetrievalEnrichmentWorker.process():
  query_text = full_diff[:600]   (fallback: summary → service name)

  ┌── RetrievalContextAssembler.assemble(query_text, timeout_ms=2000) ──┐
  │                                                                       │
  │  [5 parallel ES queries — all at once via ThreadPoolExecutor]        │
  │                                                                       │
  │  1. ES index: qacopilot.skill_chunks  (type=cookbook)                │
  │     query: hybrid BM25 + dense vector (all-MiniLM-L6-v2)            │
  │     filter: service="merchant-status"                                 │
  │     → cookbook chunks (test patterns, flow descriptions)              │
  │     budget: 2000 tokens                                               │
  │                                                                       │
  │  2. ES index: qacopilot.java_api_chunks                              │
  │     query: hybrid BM25 + dense vector                                 │
  │     filter: service="merchant-status"                                 │
  │     → method signatures, imports, descriptions                        │
  │     budget: 1500 tokens                                               │
  │                                                                       │
  │  3. ES index: qacopilot.example_testcases                            │
  │     query: hybrid BM25 + dense vector                                 │
  │     filter: service="merchant-status"                                 │
  │     → @Test method bodies (compile-verified)                          │
  │     budget: 1500 tokens                                               │
  │                                                                       │
  │  4. ES index: qacopilot.skill_chunks  (type=provider)                │
  │     filter: provider matched from diff text (upi/wallet/card/nb)     │
  │     → provider behavioral patterns                                    │
  │     budget: 800 tokens                                                │
  │                                                                       │
  │  5. ES index: qacopilot.skill_chunks  (type=forbidden)               │
  │     → anti-patterns to avoid                                          │
  │     budget: 400 tokens                                                │
  │                                                                       │
  │  timeout: 2000ms (longer than inline 500ms — prefetch luxury)        │
  └───────────────────────────────────────────────────────────────────────┘

  if retrieval_ok and not empty:
    prefetch_cache.put(service, query_text, retrieved_context)
    → in-memory cache, TTL 600s, max 100 entries

  publishes → retrieval.metrics
    { cache_status, cookbook_chunks, java_api_chunks,
      example_chunks, elapsed_ms, fallback }
```

---

### STEP 4 — QAWorker
**Topic in:** `qacopilot.diff.done`
**Topic out:** `qacopilot.qa.plan.done` (single-Jira)
**LLM:** 1× heavy tier (Opus, max_tokens=16384) | **ES:** via ContextTestAgent

```
diff.done event

QAWorker.process():

  1. Load jira artifact (from Step 1 output, cached in SQLite)

  2. Load full_diff from disk (full_diff_path) if available

  ┌─────────────────────────────────────────────────────────────────────┐
  │  ContextTestAgent.analyze()  (full=True path — Opus tier)          │
  │                                                                     │
  │  [Context loaded from FILES — always]                               │
  │  ┌────────────────────────────────────────────────────────────┐    │
  │  │ load_framework_context()                                    │    │
  │  │   • QACopilot/PROJECT_CONTEXT.md                           │    │
  │  │   • QACopilot/CLAUDE.md                                    │    │
  │  │   • QACopilot/Allure.md, CARDCheck.md, resolution.md      │    │
  │  │   • pgp-automation.mdc  (from .cursor/rules/ or configs/)  │    │
  │  │   • ~/.claude/*.md  (user local docs)                      │    │
  │  │   budget: 2000 tokens                                       │    │
  │  │                                                             │    │
  │  │ load_service_memory("merchant-status")                      │    │
  │  │   • QACopilot/memory/merchant-status.md                    │    │
  │  │   budget: 500 tokens                                        │    │
  │  │                                                             │    │
  │  │ _scan_existing_tests("merchant-status")                     │    │
  │  │   • rglob pgp_automation/src/test/java/**/*.java            │    │
  │  │     grep for "merchantstatus" in filename/content          │    │
  │  │   → snippet of what's already tested                        │    │
  │  └────────────────────────────────────────────────────────────┘    │
  │                                                                     │
  │  [Retrieval-grounded prompt — ES queried if enabled]               │
  │  ┌────────────────────────────────────────────────────────────┐    │
  │  │ build_retrieval_grounded_prompt()                           │    │
  │  │                                                             │    │
  │  │  query = issue.summary + issue.description[:300]           │    │
  │  │          + full_diff[:300]                                  │    │
  │  │                                                             │    │
  │  │  → RetrievalContextAssembler.assemble(query, timeout=500ms)│    │
  │  │       checks prefetch_cache first (from Step 3B)           │    │
  │  │       cache HIT → skip ES entirely                         │    │
  │  │       cache MISS → 5 parallel ES queries (same as Step 3B) │    │
  │  │                                                             │    │
  │  │  if retrieval_ok:                                           │    │
  │  │    cookbook_block  ← ES chunks (formatted markdown)         │    │
  │  │    java_api_block  ← ES chunks (method sigs + imports)      │    │
  │  │    examples_block  ← ES chunks (@Test method bodies)        │    │
  │  │    provider_block  ← ES chunks (provider patterns)          │    │
  │  │    forbidden_block ← ES chunks (anti-patterns)              │    │
  │  │                                                             │    │
  │  │  if any section empty → fill from FILE fallback:           │    │
  │  │    cookbook   → skills/services/merchant-status/cookbook.md │    │
  │  │    java_api   → java-api-index.yaml → pgp_automation .java │    │
  │  │    examples   → mine_test_examples() from test .java files  │    │
  │  └────────────────────────────────────────────────────────────┘    │
  │                                                                     │
  │  [Coverage gap + duplicate check — ES queried]                     │
  │  ┌────────────────────────────────────────────────────────────┐    │
  │  │ coverage_graph.get_coverage_gaps(service)                   │    │
  │  │   • ES index: qacopilot.coverage_graph                      │    │
  │  │   → known untested scenarios (from prior runs)              │    │
  │  │                                                             │    │
  │  │ coverage_graph.detect_duplicates(proposed_scenarios)        │    │
  │  │   • ES index: qacopilot.example_testcases                   │    │
  │  │   → prevents re-generating already-covered tests            │    │
  │  └────────────────────────────────────────────────────────────┘    │
  │                                                                     │
  │  [LLM Call — Opus, max_tokens=16384]                               │
  │  prompt = framework_ctx + memory + cookbook/ES + java_api/ES       │
  │           + examples/ES + diff + existing_coverage + constraints   │
  │  output = llm.complete(prompt)                                      │
  │         → structured test cases (Jira-style markdown)              │
  │         e.g.:                                                       │
  │           ## TC-1: Verify merchant status for valid orderId         │
  │           **Type:** API  **Priority:** P1                           │
  │           **Steps:** POST /v2/getMerchantStatus → 200 OK           │
  │           **Expected:** { status: "SUCCESS" }                       │
  │                                                                     │
  │  Writes to: OUTPUTS_DIR/{run_id}/context_test_report.md            │
  │  Posts to Jira: JiraClient.add_comment(ticket_id, formatted_cases) │
  └─────────────────────────────────────────────────────────────────────┘

qa.plan.done event payload:
  { jira_id, service, output_path, skill_meta, metadata }
```

---

### STEP 5 — ScaffoldWorker + ScaffoldAgent
**Topic in:** `qacopilot.qa.plan.done`
**Topic out:** `qacopilot.scaffold.done`
**LLM:** 1–N× heavy (Opus) — test impl + repair | **ES:** YES — import injection (L3) + repair patterns + async indexing

```
qa.plan.done event

ScaffoldWorker → scaffold_helpers → ScaffoldAgent.run()

[6-step orchestration inside ScaffoldAgent]

  ── 1. Git branch setup ──────────────────────────────────────────────
  pgp_git.setup_branch_for_ticket("PG-2157", batch_id=None)
    git checkout -b qacopilot/PG-2157
    (or checkout existing if already exists)

  ── 2. Parse test cases ──────────────────────────────────────────────
  find_latest_output("PG-2157")
    → OUTPUTS_DIR/{run_id}/context_test_report.md

  parse(markdown_file)
    → List[TestCase]: TC-1, TC-2, TC-3 ...
      each has: name, description, type, steps, expected

  ── 3. Spec validation ───────────────────────────────────────────────
  validate_spec(cases)
    → filters cases with hard errors (missing steps, empty name, etc.)

  ── 4. Java implementation generation (LLM) ──────────────────────────
  TestImplAgent.generate_implementations(cases, "PG-2157", service, diff_text)

    [Context loaded from FILES + ES for each method]
    ┌──────────────────────────────────────────────────────────────┐
    │ build_impl_prompt_prefix(service, diff_text, changed_files)  │
    │                                                              │
    │  [Cache check first — P-OPT-8]                              │
    │  key = f"{service}:standard:{diff_fingerprint[:8]}"         │
    │  if cache hit (TTL 300s) → reuse prefix, skip all loads     │
    │                                                              │
    │  [ES retrieval — 500ms timeout]                              │
    │  query = diff_text[:600]                                     │
    │  → RetrievalContextAssembler.assemble()                      │
    │     checks prefetch_cache → likely HIT from Step 3B         │
    │     if MISS → 5 parallel ES queries (same as before)        │
    │                                                              │
    │  [File loads — for any section ES didn't populate]          │
    │  cookbook   → skills/services/merchant-status/               │
    │               runtime-cheat-sheet.md  (≤12k chars)          │
    │  java_api   → java-api-index.yaml → actual .java files      │
    │               from pgp_automation/src/main/java/             │
    │               + autumn/src/main/java/                        │
    │               (≤300 lines per file, scored by relevance)     │
    │  examples   → mine_test_examples(service, diff_text)        │
    │               brace-counts @Test methods from test .java     │
    │               top-3 scored files × top-3 methods each        │
    │               max 120 lines per method, 12k total            │
    │                                                              │
    │  Also loads (always from files):                             │
    │  mdc_section     → pgp-automation.mdc (TestNG annotations)  │
    │  service_memory  → memory/merchant-status.md                 │
    │  learned_hints   → Java API overlay (if overlay.yaml exists) │
    └──────────────────────────────────────────────────────────────┘

    [Batch generation — P-OPT-1]
    all test cases sent in ONE LLM call (not per-case)
    prompt = prefix + batch of all test case specs

    [LLM Call — Opus]
    impl_map = llm.complete(batch_prompt)
    → { "TC-1": "full java method body", "TC-2": "...", ... }

  ── 5. Java file generation ──────────────────────────────────────────
  generate_java(cases, "PG-2157", impl_map)
    → creates: MerchantStatusPG2157Test.java
      package: com.paytm.pgpautomation.merchant_status
      class: MerchantStatusPG2157Test extends PGPBaseTest
      methods: @Test void tc1_verifyMerchantStatusForValidOrderId() { ... }

  generate_xml(cases, "PG-2157")
    → creates: PG-2157.xml (TestNG suite file referencing generated class)

  ── 6. Compile gate + repair loop ────────────────────────────────────
  [Runs only if compile_gate_enabled=True, max_repair_attempts=1–4]

  compile_gate.run_compile()
    → mvn compile -pl pgp_automation (checks compilation)
    → returns: ok=True/False, errors=[...]

  if NOT ok and repair_iter < max_repair_attempts:

    Level 1 (repair_iter=1):  ← LLM repair
    Level 2 (repair_iter=2):  ← LLM repair
    ┌──────────────────────────────────────────────────────────────┐
    │ [Targeted context — ES repair tier]                          │
    │ build_impl_prompt_prefix(service, diff_text,                 │
    │   compile_error=error_text)                                  │
    │                                                              │
    │   query = compile_error[:600]  (not diff!)                   │
    │   ES: qacopilot.java_api_chunks                              │
    │       get_java_api_for_symbols(unknown_class_names[:20])     │
    │       → targeted: finds fully-qualified imports for          │
    │         unresolved symbols like "PaymentDTO", "BaseApiV2"    │
    │   + qacopilot.repair_patterns                                │
    │       get_repair_patterns(error_fingerprint)                 │
    │       → previously seen fix for same error type              │
    │                                                              │
    │   [LLM Call — Opus, targeted repair]                         │
    │   prompt: only failing method + its error + imports context  │
    │   → fixed method body                                        │
    └──────────────────────────────────────────────────────────────┘

    Level 3 (repair_iter=3):  ← deterministic, NO LLM
    ┌──────────────────────────────────────────────────────────────┐
    │ _attempt_import_injection(errors)                            │
    │   parse errors: extract unknown symbol names                 │
    │   ES: qacopilot.java_api_chunks                              │
    │       BM25 search on symbol names                            │
    │       → fully-qualified class names                          │
    │   inject "import com.paytm.xxx.YYY;" lines into .java files  │
    │   no LLM — pure text manipulation                            │
    └──────────────────────────────────────────────────────────────┘

    Level 4 (repair_iter=4):  ← deterministic, NO LLM
    ┌──────────────────────────────────────────────────────────────┐
    │ _attempt_stub_fallback()                                     │
    │   replace failing method bodies with:                        │
    │   throw new UnsupportedOperationException("stub");           │
    │   always compiles — marks result.repair_fallback="stub_L4"  │
    └──────────────────────────────────────────────────────────────┘

    compile_gate.run_compile() after each level → loop until ok or exhausted

  ── 7. Commit + Push + PR ────────────────────────────────────────────
  git add MerchantStatusPG2157Test.java PG-2157.xml
  git commit -m "tests: PG-2157 merchant-status auto-scaffold"
  git push origin qacopilot/PG-2157

  bitbucket_client.create_pr()
    → PR: "QACopilot: PG-2157 merchant-status tests"
       source: qacopilot/PG-2157 → target: master

  ── 8. Async self-improvement (fire-and-forget) ──────────────────────
  index_generated_examples_async()
    → if compile ok: index new @Test methods into ES
      qacopilot.example_testcases — future runs learn from this

  coverage_graph.mark_scenario_covered_async()
    → ES: qacopilot.coverage_graph
      marks TC-1, TC-2 scenarios as "covered" for merchant-status

  skill_patch_proposer.propose_and_save()
    → if LLM used new API patterns → proposes overlay.yaml entry
      (human reviews in skill health dashboard)

scaffold.done event payload:
  { pr_url, compile_ok, compile_attempts, repair_fallback,
    xml_path, java_paths[], run_id, skipped }
```

---

### STEP 6 — JenkinsWorker + JenkinsAgent
**Topic in:** `qacopilot.scaffold.done`
**Topic out:** `qacopilot.deployment.started` → `qacopilot.suite.execution.started` → `qacopilot.deployment.completed`
**LLM:** None | **ES:** None

```
scaffold.done event
  └── pr_url: "https://bitbucket.org/.../pull-requests/42"

JenkinsWorker → JenkinsAgent.run(payload)

  1. Validates DeploymentPayload:
       service, environment, feature_branch,
       suite_xml ("PG-2157.xml"), java_version, tomcat_version

  2. RuntimeStackResolver reads services.json
       → java=11, tomcat=9

  3. JenkinsMCPClient.deploy_and_test()  (non-blocking)
       → Jenkins REST API: POST /buildWithParameters
         params: BRANCH, SUITE_XML, ENVIRONMENT, JAVA_VERSION, TOMCAT_VERSION
       → returns pipeline_run_id immediately

  publishes → qacopilot.deployment.started
    { pipeline_run_id, service, environment, branch }

  4. Polling loop (every 30s, timeout per jenkins.yaml):
       JenkinsMCPClient.get_pipeline_status(pipeline_run_id)
         → Jenkins REST API: GET /job/.../build/{id}/api/json
           states: QUEUED → DEPLOYING → TESTING → SUCCESS/FAILURE

       when state == TESTING:
         publishes → qacopilot.suite.execution.started

  5. On terminal state:
       SUCCESS:
         publishes → qacopilot.suite.execution.completed
         publishes → qacopilot.deployment.completed
           { test_url, result: "PASS", elapsed_minutes }

       FAILURE:
         publishes → qacopilot.suite.execution.failed
         publishes → qacopilot.deployment.failed
           { error, test_url, elapsed_minutes }
```

---

## RAG Retrieval — Where & When

```
TIMELINE:
────────────────────────────────────────────────────────────────────────────────
  diff.done published
       │
       ├──── QAWorker starts (consumer group: qa-workers)
       │
       └──── RetrievalEnrichmentWorker starts (consumer group: retrieval-enrichment-workers)
              │  PARALLEL with QAWorker
              │
              │  [ES queries — 5 parallel, 2s timeout]
              │  qacopilot.skill_chunks   (cookbook chunks)
              │  qacopilot.java_api_chunks
              │  qacopilot.example_testcases
              │  qacopilot.skill_chunks   (provider chunks)
              │  qacopilot.skill_chunks   (forbidden chunks)
              │
              └── prefetch_cache.put(service, query_text, context)
                  (in-memory, TTL 600s)

       QAWorker reaches build_retrieval_grounded_prompt():
         → prefetch_cache.get(service, query_text)
            HIT  → uses cached context, 0ms ES cost
            MISS → 5 parallel ES queries, 500ms timeout
                   → FALLBACK to file loads if timeout/unavailable

       ScaffoldWorker reaches build_impl_prompt_prefix():
         → same cache check
            HIT  → reuse (if within 600s window)
            MISS → new ES queries with diff_text[:600] as query
         → compile repair (L1-L2): new ES query on compile_error[:600]
         → compile repair (L3): targeted ES query on unknown symbol names
```

### What comes from ES vs Files

```
                    ┌──────────────────┬──────────────────────────────┐
                    │  ES (Retrieval)  │  Files (Fallback / Always)   │
┌───────────────────┼──────────────────┼──────────────────────────────┤
│ Framework rules   │  ✗               │  PROJECT_CONTEXT.md          │
│                   │                  │  CLAUDE.md                   │
│                   │                  │  pgp-automation.mdc          │
│                   │                  │  ~/.claude/*.md              │
├───────────────────┼──────────────────┼──────────────────────────────┤
│ Cookbook          │  ✓ primary       │  cookbook.md  (if ES empty)  │
│ (test patterns)   │  qacopilot       │  runtime-cheat-sheet.md      │
│                   │  .skill_chunks   │  (impl prompt, always)       │
├───────────────────┼──────────────────┼──────────────────────────────┤
│ Java API          │  ✓ primary       │  java-api-index.yaml         │
│ (method sigs)     │  qacopilot       │  → pgp_automation .java src  │
│                   │  .java_api_chunks│  → autumn .java src          │
├───────────────────┼──────────────────┼──────────────────────────────┤
│ Examples          │  ✓ primary       │  mine_test_examples()        │
│ (@Test bodies)    │  qacopilot       │  brace-counts from           │
│                   │  .example_tests  │  pgp_automation test .java   │
├───────────────────┼──────────────────┼──────────────────────────────┤
│ Provider patterns │  ✓ primary       │  skills/providers/*.yaml     │
│ (UPI/NB/card)     │  qacopilot       │  (if ES empty)               │
│                   │  .skill_chunks   │                              │
├───────────────────┼──────────────────┼──────────────────────────────┤
│ Forbidden tokens  │  ✓ always        │  forbidden-tokens.yaml       │
│ (anti-patterns)   │  qacopilot       │  (if ES empty)               │
│                   │  .skill_chunks   │                              │
├───────────────────┼──────────────────┼──────────────────────────────┤
│ Service memory    │  ✗               │  memory/merchant-status.md   │
├───────────────────┼──────────────────┼──────────────────────────────┤
│ Repair patterns   │  ✓ compile only  │  —                           │
│ (past fixes)      │  qacopilot       │                              │
│                   │  .repair_patterns│                              │
├───────────────────┼──────────────────┼──────────────────────────────┤
│ Coverage graph    │  ✓ always        │  —                           │
│ (known gaps)      │  qacopilot       │                              │
│                   │  .coverage_graph │                              │
└───────────────────┴──────────────────┴──────────────────────────────┘
```

---

## Token Budget per LLM Call

### Call 1 — DiffWorker (Haiku, light)
```
diff text       : ~2000 tok
PR description  : ~500 tok
reviewer comments: ~300 tok
─────────────────────────────
total           : ~2800 tok
```

### Call 2 — QAWorker / ContextTestAgent (Opus, heavy, max=16384)
```
framework ctx   : 2000 tok  (files — always)
service memory  : 500 tok   (file — always)
cookbook (ES)   : 2000 tok  (ES primary / file fallback)
java_api (ES)   : 1500 tok  (ES primary / file fallback)
examples (ES)   : 1500 tok  (ES primary / file fallback)
provider (ES)   : 800 tok   (ES primary / file fallback)
diff            : 4000 tok
existing tests  : ~500 tok  (file scan)
coverage gaps   : ~300 tok  (ES)
constraints     : ~200 tok
─────────────────────────────
total           : ~13,300 tok
```

### Call 3 — ScaffoldWorker / TestImplAgent (Opus, batch)
```
mdc_section     : ~400 tok  (file — always)
service_memory  : 500 tok   (file — always)
runtime cookbook: 12k chars (file or ES)
java_api        : varies    (ES primary / file fallback)
examples        : 12k chars (ES primary / file fallback)
all test specs  : N × ~300 tok
─────────────────────────────
total           : ~8,000–12,000 tok
```

### Calls 4–6 — Compile repair (Opus, targeted, per-failure)
```
compile error   : ~200 tok  (scoped — P-OPT-6)
failing method  : ~300 tok
ES repair ctx   : ~500 tok  (repair_patterns + java_api for symbols)
─────────────────────────────
total           : ~1,000 tok  (vs ~8,000 tok for full re-gen)
```

---

## Complete Kafka Topic Sequence

```
[Request]
  qacopilot.workflow.requested          ← triggered by API POST /workflow

[Step 1 — Jira]
  qacopilot.jira.fetched

[Step 2 — Repo]
  qacopilot.repo.ready

[Step 3A — Diff]
  qacopilot.diff.done

[Step 3B — Retrieval prefetch, parallel]
  qacopilot.retrieval.metrics           ← observability only, no consumer required

[Step 4 — QA Plan]
  qacopilot.qa.plan.done                (single-Jira)
  qacopilot.context.ready               (batch-Jira → ContextBarrierWorker)
  qacopilot.generation.requested        (batch → after all siblings ready)

[Step 5 — Scaffold]
  qacopilot.scaffold.done
  qacopilot.retrieval.index.example     ← async: new examples being indexed
  qacopilot.retrieval.index.repair      ← async: new repair pattern being indexed

[Step 6 — Jenkins]
  qacopilot.deployment.started
  qacopilot.suite.execution.started
  qacopilot.suite.execution.completed   (or .failed)
  qacopilot.deployment.completed        (or .failed)

[Error path — any step]
  qacopilot.dlq                         ← after 3 retries with backoff 10s/30s/60s
```
