# debug-scaffold

Diagnose and recover from scaffold failures for a ticket.

## Usage
```
/debug-scaffold PG-4244
```

## Path configuration

All paths are resolved from `configs/integrations.yaml` and env vars.
No hardcoded machine paths — see `run-ticket` for setup details.

```bash
# Resolve roots once, then use throughout
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "
import pathlib, sys
for p in [pathlib.Path.cwd()] + list(pathlib.Path.cwd().parents):
    if (p/'main.py').exists() and (p/'platform').exists():
        print(p); sys.exit()
print(pathlib.Path.cwd())
" 2>/dev/null || pwd)}"
cd "$QACOPILOT_ROOT" && source .venv/bin/activate
PGP_ROOT=$(python3 -c "from platform.qacopilot.core.config import get_pgp_automation_root; print(get_pgp_automation_root())")
```

## Step 1 — Find the context-test output file

```bash
ls -lt "$QACOPILOT_ROOT/outputs/context_test/" | grep PG-4244 | head -5
```

Open the latest file and verify Section 5 (NEW TEST CASES) is well-formed:
- Every test case must start with `**Class:**`
- Fields must be: Class, Method, Type, Priority, Precondition, Steps, Assertion, API Under Test, Data Dependency
- Test cases must be separated by `---`
- Method name must be a valid Java identifier (no spaces, no parentheses in name itself)

## Step 2 — Re-run scaffold only (no Jira/diff/context-test)

```bash
cd "$QACOPILOT_ROOT" && source .venv/bin/activate
python main.py scaffold PG-4244 --write --implement --llm gemini --max-repair-attempts 2 2>&1
```

## Step 3 — Check compile errors

```bash
cd "$PGP_ROOT"
mvn -q test-compile 2>&1 | tail -40
```

## Step 4 — Find the generated Java file

```bash
# By modification time
find "$PGP_ROOT/src/test/java" -name "*.java" -newer "$PGP_ROOT/src/test/java" -maxdepth 5 2>/dev/null | head -10

# Or by branch
git -C "$PGP_ROOT" log --oneline -5
git -C "$PGP_ROOT" diff HEAD~1 --name-only
```

## Common compile errors and fixes

| Error | Cause | Fix |
|-------|-------|-----|
| `cannot find symbol: setCreditCardNumber` | Wrong PaymentDTO setter | Must be `setCreditCardNumber`, `setDebitCardNumber`, `setExpMonth`, `setExpYear`, `setCvvNumber` |
| `cannot find symbol: setTxnAmount` | Wrong setter — LLM hallucination | Must be `setTXN_AMOUNT(...)` |
| `cannot find symbol: getTheme()` | Wrong getter | Must be `getTHEME()` |
| `new SoftAssertion()` | Wrong class name | Must be `new SoftAssertions()` (plural) |
| `OrderFactory.getOrderDTO(` | Fake static method | Must be `new OrderFactory.PGOnly(merchant, theme).build()` |
| `getAggrMid()` | Null for PGOnly | Use `new GetPaymentStatusDTO.Builder(orderId, merchant).build()` only |
| `import com.paytm.apphelpers.Reporter` | Wrong package | Must be `com.paytm.framework.reporting.Reporter` |
| `setExtendInfo(new HashMap` | Wrong type | Use `.setMERC_UNQ_REF(invoiceNo)` instead |

## Step 5 — Manual fix + push + PR

```bash
cd "$PGP_ROOT"
git checkout PG-4244-branch

# Fix the Java file, then:
mvn -q test-compile              # verify clean compile
git add src/test/java/scripts/.../*.java  testsuite/temp/PG-4244.xml
git commit -m "fix: PG-4244 compile errors"
git push origin PG-4244-branch

# Then raise PR manually or re-run scaffold:
cd "$QACOPILOT_ROOT" && source .venv/bin/activate
python main.py scaffold PG-4244 --write --implement --llm gemini
```

## Step 6 — Verify scaffold result artifact

```bash
ls -lt "$QACOPILOT_ROOT/outputs/runs/" | head -5
# Open latest run's scaffold.json:
cat "$QACOPILOT_ROOT/outputs/runs/<run_id>/scaffold.json"
```

Key fields to check:
- `skipped`: if `true`, check `reason`
- `compile_ok`: `true` / `false` / `null` (null = mvn not found or gate disabled)
- `compile_attempts`: number of repair passes tried
- `pr_url`: PR link if raised
- `pr_error`: reason if PR not raised
