---
name: Provider skill update rule for pgp-automation cookbook
description: When a new provider skill yaml is created, only two things need updating in pgp-automation/cookbook.md
type: feedback
originSessionId: 9d81a4ad-2c97-4dd1-a11a-5bea0fde10b7
---
When a new provider skill is created (e.g. `cc.yaml`, `upi.yaml`, `wallet.yaml`), update `skills/services/pgp-automation/cookbook.md` with exactly two things:

1. Add a new subsection (3b, 3c, etc.) with a **variant selection table** — PayMode, MerchantType, and a short Notes column.
2. Add a **pointer line** at the bottom of that subsection pointing to the provider yaml file.

**Why:** pgp-automation cookbook is the foundation layer (common patterns only). Provider yamls hold the depth. No duplication between them.

**How to apply:** Do NOT update `forbidden-tokens.yaml` or `flows.md` when adding a provider skill unless the new skill introduces a universal compile error or a new core flow that applies to ALL pgp_automation tests (not just that payment mode).

Example pattern used for CC and NB:
- Section 3a → NB variant table + pointer to `skills/providers/netbanking/icici_nb.yaml`
- Section 3b → CC/DC/EMI table + pointer to `skills/providers/cards/cc.yaml`
