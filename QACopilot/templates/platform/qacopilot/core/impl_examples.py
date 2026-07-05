"""Curated examples and API scan helpers for test implementation prompts."""
from __future__ import annotations

from .config import get_pgp_automation_java_main_root

# Known-good examples injected when mining finds nothing relevant.
CURATED_EXAMPLES = """\
// ── Example A: PGOnly E2E CC happy-path (use for E2E/UI tests) ──────────────
@Feature("PGP-XXXX")
@Test(groups = {"smoke", "regression", "pgp-xxxx"}, description = "PGOnly CC payment succeeds end-to-end.")
@Parameters({"theme"})
public void testPGOnly_CC_success(@Optional("enhancedweb_revamp") String theme) throws Exception {
    SoftAssertions softly = new SoftAssertions();
    Constants.MerchantType merchant = Constants.MerchantType.PGOnly;
    OrderDTO orderDTO = new OrderFactory.PGOnly(merchant, theme)
            .setTXN_AMOUNT("1.00")
            .build();
    Reporter.report.info("Creating order: " + orderDTO.getORDER_ID());
    checkoutPage.createOrder(orderDTO);
    CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
    cashierPage.payBy(Constants.PayMode.CC);
    responsePage.waitUntilLoads();
    TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
    txnStatus.executeUntilNotPending();
    txnStatus.validateStatus("TXN_SUCCESS")
             .validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode())
             .validateOrderid(orderDTO.getORDER_ID())
             .AssertAll();
    GetPaymentStatusDTO gpsDto = new GetPaymentStatusDTO.Builder(
            orderDTO.getORDER_ID(), merchant).build();
    Response gpsResponse = new GetPaymentStatus(gpsDto).execute();
    JsonPath jsonPath = gpsResponse.jsonPath();
    Reporter.report.info("GPS resultStatus: " + jsonPath.getString("body.resultInfo.resultStatus"));
    softly.assertThat(jsonPath.getString("body.resultInfo.resultStatus"))
          .as("resultStatus").isEqualToIgnoringCase("TXN_SUCCESS");
    softly.assertThat(jsonPath.getString("body.resultInfo.resultCode"))
          .as("resultCode").isEqualTo(Constants.ResponseCode.TXN_SUCCESS.getRespCode());
    softly.assertThat(jsonPath.getString("body.orderId"))
          .as("orderId").isEqualToIgnoringCase(orderDTO.getORDER_ID());
    softly.assertAll();
}

// ── Example B: Pure API test via GetPaymentStatus (use for API tests) ────────
@Feature("PGP-XXXX")
@Test(groups = {"regression", "pgp-xxxx"}, description = "GetPaymentStatus returns correct status for a known order.")
public void testGetPaymentStatus_knownOrder() throws Exception {
    SoftAssertions softly = new SoftAssertions();
    String orderId = PropertyUtil.getInstance().getValue("test.existing.orderid");
    Reporter.report.info("Calling GetPaymentStatus for orderId: " + orderId);
    GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(
            orderId, Constants.MerchantType.PGOnly).build();
    Response response = new GetPaymentStatus(dto).execute();
    JsonPath jsonPath = response.jsonPath();
    softly.assertThat(jsonPath.getString("body.resultInfo.resultStatus"))
          .as("resultStatus").isEqualToIgnoringCase("TXN_SUCCESS");
    softly.assertThat(jsonPath.getString("body.orderId"))
          .as("orderId").isEqualToIgnoringCase(orderId);
    softly.assertAll();
}

// ── Example C: E2E CC with explicit PaymentDTO card setup ────────────────────
@Feature("PGP-XXXX")
@Test(groups = {"smoke", "regression", "pgp-xxxx"}, description = "PGOnly CC payment with explicit card data.")
@Parameters({"theme"})
public void testPGOnly_CC_explicitCard(@Optional("enhancedweb_revamp") String theme) throws Exception {
    SoftAssertions softly = new SoftAssertions();
    userManager.getForWrite(Label.BASIC);
    Constants.MerchantType merchant = Constants.MerchantType.PGOnly;
    OrderDTO orderDTO = new OrderFactory.PGOnly(merchant, theme)
            .setTXN_AMOUNT("1.00")
            .build();
    Reporter.report.info("Creating order: " + orderDTO.getORDER_ID());
    checkoutPage.createOrder(orderDTO);
    CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
    PaymentDTO paymentDTO = new PaymentDTO();
    paymentDTO.setCreditCardNumber(PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD);
    paymentDTO.setExpMonth(PaymentDTO.EXP_MONTH);
    paymentDTO.setExpYear(PaymentDTO.EXP_YEAR);
    paymentDTO.setCvvNumber("123");
    Reporter.report.info("Paying with HDFC guest checkout card.");
    cashierPage.payBy(Constants.PayMode.CC, paymentDTO);
    responsePage.waitUntilLoads();
    TxnStatus txnStatus = new TxnStatus(orderDTO.getMID(), orderDTO.getORDER_ID());
    txnStatus.executeUntilNotPending();
    txnStatus.validateStatus("TXN_SUCCESS")
             .validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode())
             .AssertAll();
    softly.assertAll();
}

// ── Example D: Negative API test — non-existent / invalid input ──────────────
@Feature("PGP-XXXX")
@Test(groups = {"regression", "pgp-xxxx"}, description = "GetPaymentStatus returns failure for non-existent order.")
public void testGetPaymentStatus_orderNotFound() throws Exception {
    SoftAssertions softly = new SoftAssertions();
    String nonExistentOrderId = "NONEXISTENT_" + System.currentTimeMillis();
    Reporter.report.info("Calling GetPaymentStatus for non-existent orderId: " + nonExistentOrderId);
    GetPaymentStatusDTO dto = new GetPaymentStatusDTO.Builder(
            nonExistentOrderId, Constants.MerchantType.PGOnly).build();
    Response response = new GetPaymentStatus(dto).execute();
    JsonPath jsonPath = response.jsonPath();
    softly.assertThat(jsonPath.getString("body.resultInfo.resultStatus"))
          .as("resultStatus for not-found order").isEqualToIgnoringCase("F");
    softly.assertThat(jsonPath.getString("body.resultInfo.resultCode"))
          .as("resultCode must be present").isNotNull();
    softly.assertAll();
}
"""


def scan_api_classes(service: str) -> str:
    """List existing API classes for the service to avoid duplication."""
    service_key = service.lower().replace("-", "").replace("_", "")
    api_root = get_pgp_automation_java_main_root() / "com" / "paytm" / "api"
    if not api_root.exists():
        return ""
    matches = []
    for java_file in sorted(api_root.rglob("*.java")):
        name = java_file.stem.lower().replace("_", "")
        if service_key in name:
            matches.append(java_file.name)
    return ", ".join(matches) if matches else "none found"
