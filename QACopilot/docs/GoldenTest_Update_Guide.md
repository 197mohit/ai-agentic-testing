# Golden Test Update Guide

**When to use this guide:**
Jab aap pehle se approved Golden Tests ko update karna chahte ho — naaye tests add karna ho, purane remove karna ho, ya replace karna ho.

---

## Golden Tests Kya Hote Hain

Golden Tests wo 20 manually approved test cases hain jo QACopilot ke test generation ka reference bante hain. Ye `knowledge/golden_tests/` folder mein store hote hain.

```
knowledge/golden_tests/
├── candidates_top50.yaml     ← Scorer output (Phase 2); UI/API reads + writes this directly
├── score_report.yaml         ← Full scored list
├── review_log.yaml           ← Audit trail — auto-appended by the API on every approve/reject/skip
└── behavioral/
    ├── GT-001.yaml           ← Approved test ka behavioral extraction
    ├── GT-002.yaml
    └── ...
```

> **2026-06-29 update:** `review_log.yaml` ab exist karta hai aur **automatically maintained hota
> hai** — `POST /knowledge/candidates/{rank}/review` (jo UI use karta hai) har action pe khud
> ek entry append karta hai (`golden_id`, `rank`, `class`, `method`, `notes`, `reviewed_by`,
> `reviewed_at`). Manual update karne ki zaroorat nahi hai — code se verified
> (`platform/qacopilot/orchestrator/app.py::_append_review_log()`), isolated test se confirm kiya.

---

## Scenario 1 — Pehli Baar Approve Karna (Phase 3)

**Kab:** Saturday review session mein, `candidates_top50.yaml` se 20 tests select karne hain.

> **Correction (2026-06-29) — pehle ye guide "manual YAML edit karo" bolta tha, jo galat tha.**
> Verified karke: real approval mechanism **UI/API se hota hai**, manual YAML edit se nahi.
> Neeche dono tareeke diye hain — UI wala primary/recommended hai.

### Tareeka A — Review UI se (Recommended, normal use)

**Step 1:** Browser mein kholo: `http://localhost:5173/ui/knowledge`

**Step 2:** Top pe apna naam/email field bharo (ek baar — localStorage mein save ho jaata hai,
dobara nahi poochega). **Ye field 2026-06-29 se mandatory hai** — bina bhare Approve/Reject/Skip
buttons disabled rahenge (audit trail capture karne ke liye).

**Step 3:** Har candidate card expand karo → score breakdown dekho → optional "Reason" likho →
**Approve** / **Reject** / **Skip** click karo.

**Step 4:** Progress bar 20/20 dikhaye to "Ready for Phase 4 ✓" banner aa jaayega.

Behind the scenes: ye UI call `POST /knowledge/candidates/{rank}/review` karta hai, jo
`candidates_top50.yaml` update karta hai AND `review_log.yaml` mein audit entry add karta hai —
dono automatic hain, kuch manual nahi karna.

### Tareeka B — Manual YAML edit (advanced/bulk operations only)

Agar UI available nahi hai (orchestrator down, bulk scripted edit), file directly edit kar sakte ho:

```
/Users/mohitkhare/pg_automation/QACopilot/knowledge/golden_tests/candidates_top50.yaml
```

```yaml
- rank: 4
  class: scripts.api.UPI.UPItransactionPG2
  method: validateMultipleObjectinAdditionalInfo...
  domain: UPI
  score: 18

  # FILL THESE:
  review_status: "approved"        # pending → approved / rejected / deferred
  reviewer_notes: "Best UPI test for additionalInfo validation — covers MERC_UNQ_REF assertion"
  approved: true
  reviewed_by: "your.email@paytmpayments.com"   # manual edit se review_log.yaml auto-update NAHI hoga
```

**Important:** Manual edit se `review_log.yaml` **automatically update nahi hota** — sirf API path
ye karta hai. Agar manually edit karo, to `review_log.yaml` mein khud entry add karo (audit trail
consistent rakhne ke liye), ya is path ko avoid karo jab tak genuinely zaroori na ho.

**Step (dono tareeke ke liye):** 20 approved ho jayein → Phase 4 shuru.

---

## Scenario 2 — Naaya Test Add Karna (Existing Approved Se Bahar)

**Kab:** Scorer ne koi important test miss kar diya ho, ya manually koi test add karna ho.

### Steps:

**Step 1:** `candidates_top50.yaml` mein manually nayi entry add karo:

```yaml
- rank: 51                           # next rank
  class: scripts.Instaproxy.BankResponseServiceCoverageTest
  method: "(all methods)"
  domain: UPI/Instaproxy
  suite: instaproxy.xml
  score: 0                           # manually added — no automated score
  manually_added: true
  review_status: "approved"
  reviewer_notes: "Manually added — critical for ESN/callback pattern. Scorer missed because assertion style is shallow but architectural value is high."
  approved: true
```

**Step 2:** `review_log.yaml` mein entry daalo (audit trail):

```yaml
- action: manual_add
  golden_id: GT-021
  class: scripts.Instaproxy.BankResponseServiceCoverageTest
  method: "(all methods)"
  date: "2026-06-07"
  reviewer: "mohit.khare@paytmpayments.com"
  reason: "Manually added — critical ESN mapping pattern"
```

---

## Scenario 3 — Approved Test Replace Karna

**Kab:** Ek approved golden test outdated ho gaya ho (API change, method deprecated) — usse remove karke naaya add karna ho.

### Steps:

**Step 1:** Purana test revoke karo in `candidates_top50.yaml`:

```yaml
- rank: 5
  class: scripts.EMI.EMI
  method: TXNFailureBajajFNRetryDisable

  # CHANGE THESE:
  review_status: "revoked"
  approved: false
  revoked_on: "2026-07-15"
  revoke_reason: "BajajFN EMI deprecated — method no longer relevant"
```

**Step 2:** Agar behavioral YAML bana tha toh use archive karo:

```bash
# Rename — do not delete (audit trail ke liye)
mv knowledge/golden_tests/behavioral/GT-005.yaml \
   knowledge/golden_tests/behavioral/GT-005_revoked_2026-07-15.yaml
```

**Step 3:** Replacement candidate add karo (Scenario 2 follow karo).

**Step 4:** `review_log.yaml` update karo:

```yaml
- action: revoke
  golden_id: GT-005
  date: "2026-07-15"
  reviewer: "mohit.khare@paytmpayments.com"
  reason: "BajajFN EMI deprecated"
  replaced_by: GT-022
```

---

## Scenario 4 — Quarterly Refresh (New Tests Available)

**Kab:** 3 mahine baad — nayi test files add ho gayi hoon, ya domain coverage badhaani ho.

### Steps:

**Step 1:** Scorer re-run karo:

```bash
cd /Users/mohitkhare/pg_automation/QACopilot
python main.py skill score-tests
```

Ye nayi `candidates_top50.yaml` generate karega (purani replace hogi).

**Step 2:** Current approved tests note karo pehle (backup):

```bash
cp knowledge/golden_tests/candidates_top50.yaml \
   knowledge/golden_tests/candidates_top50_backup_YYYYMMDD.yaml
```

**Step 3:** Nayi candidates mein dekho kya naya aaya hai — purane approved tests compare karo.

**Step 4:** Nayi high-value candidates approve karo (same YAML edit process).

**Step 5:** Agar koi purana approved test nayi list mein nahi hai — manually carry forward karo.

---

## Scenario 5 — Behavioral YAML Outdated Hai

**Kab:** Approved golden test ka Java source code change ho gaya ho (refactoring, new assertions added).

### Steps:

**Step 1:** Updated behavioral extraction run karo (flag hai `--rank`, GT-ID nahi — `--force` zaroori hai warna existing file overwrite nahi hoga):

```bash
python main.py knowledge extract-behavioral --rank 5 --force
```

**Step 2:** Generated YAML review karo:

```
knowledge/golden_tests/behavioral/GT-005_draft.yaml
```

**Step 3:** Draft approve karo → rename to `GT-005.yaml` (replaces old).

**Step 4:** ES re-index karo taaki retrieval latest behavioral use kare:

```bash
python main.py skill index-golden-tests
```

---

## Quick Reference — Kab Kya Karo

| Situation | Action |
|---|---|
| Pehli baar approve | Scenario 1 |
| Scorer ne important test miss kiya | Scenario 2 |
| Test outdated/deprecated | Scenario 3 |
| Quarterly update | Scenario 4 |
| Test source code change hua | Scenario 5 |

---

## Rules — Jo Hamesha Follow Karo

1. **Kabhi bhi `behavioral/GT-XXX.yaml` delete mat karo** — rename karo with `_revoked_DATE` suffix
2. **`review_log.yaml` UI/API se automatic update hota hai** — manual edit (Scenario 1, Tareeka B) karne pe khud entry add karna mat bhoolo, warna audit trail incomplete rahega
3. **Re-index after any change:**
   ```bash
   python main.py skill index-golden-tests
   ```
4. **Approval sirf human karega** — AI ki suggestion acceptable hai but final decision human ka
5. **Minimum 15 approved tests hone chahiye** at all times — agar kam hoon toh immediately naaye add karo

> **Also re-run `skill index-golden-tests` after ANY full `skill reindex --all`** (e.g. embedding
> model change, ES dims change) — confirmed 2026-06-29: a plain reindex does **not** restore
> `run_id=golden_v1` entries in `example_testcases`; they go silently to 0 until this command is
> re-run. See `docs/KIL_Phase1_to_Phase4.md` top-of-doc note for the full incident.

---

## File Locations Summary

| File | Purpose |
|---|---|
| `knowledge/golden_tests/candidates_top50.yaml` | Main review file — approve/reject yahan |
| `knowledge/golden_tests/review_log.yaml` | Audit trail — kaun ne kab kya kiya |
| `knowledge/golden_tests/behavioral/GT-XXX.yaml` | Behavioral extraction — test ka semantic intent |
| `knowledge/golden_tests/score_report.yaml` | Full scored list — manually add ke liye reference |

---

*Last updated: 2026-06-29 (Scenario 1 corrected — real flow is UI/API at `/ui/knowledge`, not
manual YAML edit; `review_log.yaml` now exists and auto-populates via
`POST /knowledge/candidates/{rank}/review`, code-verified with an isolated test; reviewer
name/email now required in the UI before approve/reject/skip)*
*Prior update: 2026-06-29 (fixed 3 broken CLI command examples — `skill index --golden` →
`skill index-golden-tests`, `extract-behavioral GT-005` → `extract-behavioral --rank 5`)*
*Prior update: 2026-06-06*
*Owner: QA Team*
