# review-testcases

Review, validate, and optionally regenerate test cases from a context-test report before scaffold runs.

## Usage
```
/review-testcases PG-4244
```

## Path setup

```bash
QACOPILOT_ROOT="${QACOPILOT_ROOT:-$(python3 -c "
import pathlib, sys
for p in [pathlib.Path.cwd()] + list(pathlib.Path.cwd().parents):
    if (p/'main.py').exists() and (p/'platform').exists():
        print(p); sys.exit()
print(pathlib.Path.cwd())
" 2>/dev/null || pwd)}"
```

## Step 1 — Find and open the context-test output

```bash
ls -lt "$QACOPILOT_ROOT/outputs/context_test/" | grep PG-4244 | head -3
```

Read Section 5 of the latest file. Each test case block must look like:

```markdown
- **Class:** `scripts.SomeServiceTests`
- **Method:** `testPaymentStatus_SUCCESS()`
- **Type:** API
- **Priority:** P0
- **Precondition:** Active PGOnly order in PENDING state
- **Steps:**
  1. Call GetPaymentStatus with valid orderId
  2. Assert resultStatus = TXN_SUCCESS
- **Assertion:** body.resultInfo.resultStatus == TXN_SUCCESS, resultCode == 01
- **API Under Test:** GetPaymentStatus
- **Data Dependency:** test.existing.orderid
- **Allowed Symbols Used:** GetPaymentStatusDTO, GetPaymentStatus, SoftAssertions, Reporter
- **Forbidden Symbols Avoided:** executePaymentFlow, validateResponse
---
```

## Step 2 — Validate each test case

Check for each block:
- [ ] `**Class:**` present and uses `scripts.<ClassName>` format
- [ ] `**Method:**` is a valid Java identifier (camelCase, no parentheses in the name)
- [ ] `**Type:**` is one of: API, UI, DB, E2E
- [ ] `**Priority:**` is one of: P0, P1, P2
- [ ] `**Assertion:**` is specific (not "pass", "N/A", "TODO", empty)
- [ ] `**Allowed Symbols Used:**` does NOT include: executePaymentFlow, validateResponse, User.getCreditCard, ms-pgp-model DTOs, PaymentDTO.Builder, getAggrMid(), new HashMap<
- [ ] Blocks separated by `---`

## Step 3 — Check for forbidden patterns

These will cause scaffold to fall back to stubs:
```
setCardNumber(     → must be setCreditCardNumber( or setDebitCardNumber(
setExpiryMonth(    → must be setExpMonth(
setExpiryYear(     → must be setExpYear(
setCardCVV(        → must be setCvvNumber(
setExtendInfo(new  → must be setMERC_UNQ_REF(
setInvoiceNo(      → must be setMERC_UNQ_REF(
new HashMap<       → not needed for order/payment construction
OrderFactory.getOrderDTO(  → must be new OrderFactory.PGOnly(merchant, theme).build()
```

## Step 4 — Regenerate if needed

If Section 5 is malformed or has weak test cases, regenerate:

```bash
cd "$QACOPILOT_ROOT" && source .venv/bin/activate

# Regenerate context-test only (--full without scaffold)
python main.py qa plan PG-4244 --full --llm claude 2>&1

# Then run scaffold separately
python main.py scaffold PG-4244 --write --implement --llm gemini
```

## Step 5 — Run scaffold dry-run first

```bash
cd "$QACOPILOT_ROOT" && source .venv/bin/activate

# Dry run — shows what would be generated without writing files
python main.py scaffold PG-4244 --implement --llm gemini 2>&1
```

Check output for:
- Number of test cases parsed
- Any HARD spec errors (invalid Java identifiers, missing class names)
- WARN spec errors (trivial assertions — will produce weak tests)

## Step 6 — Run scaffold with write

```bash
cd "$QACOPILOT_ROOT" && source .venv/bin/activate
python main.py scaffold PG-4244 --write --implement --llm gemini --max-repair-attempts 2 2>&1
```

## What scaffold produces

| Output | Path (relative to project roots) |
|--------|----------------------------------|
| Java test class | `$PGP_ROOT/src/test/java/scripts/<ServiceName>Tests.java` |
| TestNG XML | `$PGP_ROOT/testsuite/temp/PG-4244.xml` |
| Run suite | `cd $PGP_ROOT && mvn clean test -DsuiteXmlFile=testsuite/temp/PG-4244.xml` |

## API shape reference (most common mistakes)

```java
// TxnStatus — root-level fields
TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
txnStatus.executeUntilNotPending();
txnStatus.validateStatus("TXN_SUCCESS").validateRespCode("01").AssertAll();

// GetPaymentStatus — body.resultInfo.* shape (NOT root-level)
GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(orderId, Constants.MerchantType.PGOnly).build();
Response response = new GetPaymentStatus(dto).execute();
JsonPath jp = response.jsonPath();
softly.assertThat(jp.getString("body.resultInfo.resultStatus")).isEqualToIgnoringCase("TXN_SUCCESS");
softly.assertThat(jp.getString("body.resultInfo.resultCode")).isEqualTo("01");

// NEVER mix TxnStatus field names into GetPaymentStatus assertions
```
