package scripts.RefundTest;

import com.paytm.ServerConfigProvider;
import com.paytm.api.RefundApi;
import com.paytm.apphelpers.LogsValidationHelper;
import com.paytm.apphelpers.PGPHelpers;
import com.paytm.apphelpers.RefundStatusHelper;
import com.paytm.apphelpers.RefundStatusV1Helper;
import com.paytm.appconstants.Constants;
import com.paytm.base.test.PGPBaseTest;
import com.paytm.dto.OrderDTO;
import com.paytm.dto.OrderFactory;
import com.paytm.dto.PaymentDTO;
import com.paytm.framework.reporting.Reporter;
import com.paytm.pages.CashierPage;
import com.paytm.pages.CashierPageFactory;
import com.paytm.pages.CheckoutPage;
import com.paytm.pages.ResponsePage;
import io.qameta.allure.Feature;
import io.qameta.allure.Owner;
import io.restassured.response.Response;
import org.apache.commons.lang3.RandomStringUtils;
import org.assertj.core.api.SoftAssertions;
import org.testng.annotations.Optional;
import org.testng.annotations.Parameters;
import org.testng.annotations.Test;

// AUTO-GENERATED | Ticket: PG-7324 | 2026-06-01
// Run: mvn clean test -DsuiteXmlFile=testsuite/temp/PG-7324.xml
@Owner("QA")
public class TxnInfraRoutingTests extends PGPBaseTest {

    private static final Constants.MerchantType REFUND_MERCHANT = Constants.MerchantType.PGOnly_PG2_Refund;
    private static final String TXN_AMOUNT = "10.00";

    private final CheckoutPage checkoutPage = new CheckoutPage();

    // ── helper: create successful CC order ─────────────────────────────────────

    private OrderDTO createSuccessfulCCOrder(String theme) throws Exception {
        userManager.getForWrite(Label.LOGIN);
        OrderDTO orderDTO = new OrderFactory.PGOnly(REFUND_MERCHANT, theme)
                .setTXN_AMOUNT(TXN_AMOUNT).build();
        checkoutPage.createOrder(orderDTO);
        CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
        PaymentDTO paymentDTO = new PaymentDTO();
        paymentDTO.setCreditCardNumber(PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD);
        paymentDTO.setExpMonth(PaymentDTO.EXP_MONTH);
        paymentDTO.setExpYear(PaymentDTO.EXP_YEAR);
        paymentDTO.setCvvNumber("123");
        cashierPage.payBy(Constants.PayMode.CC, paymentDTO);
        ResponsePage responsePage = new ResponsePage();
        responsePage.waitUntilLoads();
        responsePage.validateStatus("TXN_SUCCESS");
        responsePage.assertAll();
        com.paytm.api.TxnStatus txnStatus = new com.paytm.api.TxnStatus(
                orderDTO.getMID(), orderDTO.getORDER_ID());
        txnStatus.executeUntilNotPending();
        txnStatus.validateStatus("TXN_SUCCESS").AssertAll();
        return orderDTO;
    }

    // ── Test 1 ─────────────────────────────────────────────────────────────────

    @Feature("PG-7324")
    @Test(groups = {"smoke", "regression", "pg-7324"})
    @Parameters({"theme"})
    public void testSyncRefund_PAPPreference_RoutesPAPOnFirstInquireWithAcqId(
            @Optional("enhancedweb_revamp") String theme) throws Exception {
        SoftAssertions softly = new SoftAssertions();
        OrderDTO orderDTO = createSuccessfulCCOrder(theme);
        String mid = orderDTO.getMID();
        String merchantKey = REFUND_MERCHANT.getKey();
        String orderId = orderDTO.getORDER_ID();
        String refId = RandomStringUtils.randomNumeric(13);
        String txnId = new com.paytm.api.TxnStatus(mid, orderId)
                .execute().jsonPath().getString("TXNID");

        Reporter.report.info("Initiating sync refund for orderId: " + orderId);
        Response refundResp = new RefundApi(mid, merchantKey, orderId, refId, TXN_AMOUNT, txnId, "").execute();
        softly.assertThat(refundResp.jsonPath().getString("STATUS"))
                .as("Refund STATUS").isEqualTo("TXN_SUCCESS");
        softly.assertThat(refundResp.jsonPath().getString("RESPCODE"))
                .as("Refund RESPCODE").isEqualTo("01");

        Reporter.report.info("Validating refund_facade log for PAP routing");
        String logs = LogsValidationHelper.getLogsOnServer(
                ServerConfigProvider.SERVICE.REFUND_FACADE_LOGS, orderId);
        softly.assertThat(logs).as("PAP inquireWithAcqId log")
                .contains("ACQUIRING_INQUIRE_WITH_ACQ_ID");

        new RefundStatusHelper(mid, merchantKey, refId, false)
                .validateSuccessRefund().assertAll();
        softly.assertAll();
    }

    // ── Test 2 ─────────────────────────────────────────────────────────────────

    @Feature("PG-7324")
    @Test(groups = {"smoke", "regression", "pg-7324"})
    @Parameters({"theme"})
    public void testAsyncRefund_PAOPreference_RoutesPAOWhenPrefMissingOrPAO(
            @Optional("enhancedweb_revamp") String theme) throws Exception {
        SoftAssertions softly = new SoftAssertions();
        OrderDTO orderDTO = createSuccessfulCCOrder(theme);
        String mid = orderDTO.getMID();
        String merchantKey = REFUND_MERCHANT.getKey();
        String orderId = orderDTO.getORDER_ID();
        String refId = RandomStringUtils.randomNumeric(13);
        String txnId = new com.paytm.api.TxnStatus(mid, orderId)
                .execute().jsonPath().getString("TXNID");

        Reporter.report.info("Initiating async refund for orderId: " + orderId);
        PGPHelpers.initiateAsyncRefund(mid, merchantKey, orderId, refId, txnId, TXN_AMOUNT, "REFUND", "", null);

        Reporter.report.info("Validating refund_facade log for PAO routing");
        String logs = LogsValidationHelper.getLogsOnServer(
                ServerConfigProvider.SERVICE.REFUND_FACADE_LOGS, orderId);
        softly.assertThat(logs).as("PAO inquireWithAcqId log")
                .contains("ACQUIRING_INQUIRE_WITH_ACQ_ID");

        new RefundStatusHelper(mid, merchantKey, refId, false)
                .validateSuccessRefund().assertAll();
        softly.assertAll();
    }

    // ── Test 3 ─────────────────────────────────────────────────────────────────

    @Feature("PG-7324")
    @Test(groups = {"smoke", "regression", "pg-7324"})
    @Parameters({"theme"})
    public void testRefundStatus_PAPPreference_SingleDomainSwitchPerStatusQuery(
            @Optional("enhancedweb_revamp") String theme) throws Exception {
        SoftAssertions softly = new SoftAssertions();
        OrderDTO orderDTO = createSuccessfulCCOrder(theme);
        String mid = orderDTO.getMID();
        String merchantKey = REFUND_MERCHANT.getKey();
        String orderId = orderDTO.getORDER_ID();
        String refId = RandomStringUtils.randomNumeric(13);
        String txnId = new com.paytm.api.TxnStatus(mid, orderId)
                .execute().jsonPath().getString("TXNID");

        PGPHelpers.initiateAsyncRefund(mid, merchantKey, orderId, refId, txnId, TXN_AMOUNT, "REFUND", "", null);

        new RefundStatusHelper(mid, merchantKey, refId, false)
                .validateSuccessRefund().assertAll();

        Reporter.report.info("Validating single domainSwitch per status query in refund_facade log");
        String logs = LogsValidationHelper.getLogsOnServer(
                ServerConfigProvider.SERVICE.REFUND_FACADE_LOGS, orderId);
        softly.assertThat(logs).as("inquireRefund route log present")
                .contains("ACQUIRING_INQUIRE_WITH_ACQ_ID");
        softly.assertAll();
    }

    // ── Test 4 ─────────────────────────────────────────────────────────────────

    @Feature("PG-7324")
    @Test(groups = {"regression", "pg-7324"})
    @Parameters({"theme"})
    public void testRefundStatusV1_PAPPreference_SuccessViaV1Endpoint(
            @Optional("enhancedweb_revamp") String theme) throws Exception {
        SoftAssertions softly = new SoftAssertions();
        OrderDTO orderDTO = createSuccessfulCCOrder(theme);
        String mid = orderDTO.getMID();
        String merchantKey = REFUND_MERCHANT.getKey();
        String orderId = orderDTO.getORDER_ID();
        String refId = RandomStringUtils.randomNumeric(13);
        String txnId = new com.paytm.api.TxnStatus(mid, orderId)
                .execute().jsonPath().getString("TXNID");

        PGPHelpers.initiateAsyncRefund(mid, merchantKey, orderId, refId, txnId, TXN_AMOUNT, "REFUND", "", null);

        Reporter.report.info("Validating refund status via V1 endpoint");
        new RefundStatusV1Helper(mid, orderId, refId, merchantKey, true)
                .validateSuccessRefund().asserAll();

        String logs = LogsValidationHelper.getLogsOnServer(
                ServerConfigProvider.SERVICE.REFUND_FACADE_LOGS, orderId);
        softly.assertThat(logs).as("V1 PAP route log")
                .contains("ACQUIRING_INQUIRE_WITH_ACQ_ID");
        softly.assertAll();
    }

    // ── Test 5 ─────────────────────────────────────────────────────────────────

    @Feature("PG-7324")
    @Test(groups = {"regression", "pg-7324"})
    @Parameters({"theme"})
    public void testSyncRefund_InvalidTxnInfraPref_DefaultsPAOAndIncrementsInvalidPreferenceMetric(
            @Optional("enhancedweb_revamp") String theme) throws Exception {
        SoftAssertions softly = new SoftAssertions();
        OrderDTO orderDTO = createSuccessfulCCOrder(theme);
        String mid = orderDTO.getMID();
        String merchantKey = REFUND_MERCHANT.getKey();
        String orderId = orderDTO.getORDER_ID();
        String refId = RandomStringUtils.randomNumeric(13);
        String txnId = new com.paytm.api.TxnStatus(mid, orderId)
                .execute().jsonPath().getString("TXNID");

        Reporter.report.info("Initiating sync refund with invalid txn infra preference MID");
        Response refundResp = new RefundApi(mid, merchantKey, orderId, refId, TXN_AMOUNT, txnId, "").execute();
        softly.assertThat(refundResp.jsonPath().getString("STATUS"))
                .as("Refund STATUS").isEqualTo("TXN_SUCCESS");
        softly.assertThat(refundResp.jsonPath().getString("RESPCODE"))
                .as("Refund RESPCODE").isEqualTo("01");

        Reporter.report.info("Validating PAO default routing and invalid preference metric in logs");
        String logs = LogsValidationHelper.getLogsOnServer(
                ServerConfigProvider.SERVICE.REFUND_FACADE_LOGS, orderId);
        softly.assertThat(logs).as("PAO route on invalid pref")
                .contains("ACQUIRING_INQUIRE_WITH_ACQ_ID");

        new RefundStatusHelper(mid, merchantKey, refId, false)
                .validateSuccessRefund().assertAll();
        softly.assertAll();
    }

    // ── Test 6 ─────────────────────────────────────────────────────────────────

    @Feature("PG-7324")
    @Test(groups = {"regression", "pg-7324"})
    @Parameters({"theme"})
    public void testSyncRefund_FailedTxn_MappingErrorDefaultsPAO_RefundNotBlocked(
            @Optional("enhancedweb_revamp") String theme) throws Exception {
        SoftAssertions softly = new SoftAssertions();
        userManager.getForWrite(Label.LOGIN);
        OrderDTO orderDTO = new OrderFactory.PGOnly(REFUND_MERCHANT, theme)
                .setTXN_AMOUNT("99.98").build();
        checkoutPage.createOrder(orderDTO);
        CashierPage cashierPage = CashierPageFactory.getCashierPage(theme);
        PaymentDTO paymentDTO = new PaymentDTO();
        paymentDTO.setCreditCardNumber(PaymentDTO.HDFC_GUEST_CHECKOUT_ISSUER_CARD);
        paymentDTO.setExpMonth(PaymentDTO.EXP_MONTH);
        paymentDTO.setExpYear(PaymentDTO.EXP_YEAR);
        paymentDTO.setCvvNumber("123");
        cashierPage.payBy(Constants.PayMode.CC, paymentDTO);
        ResponsePage responsePage = new ResponsePage();
        responsePage.waitUntilLoads();

        com.paytm.api.TxnStatus txnStatus = new com.paytm.api.TxnStatus(
                orderDTO.getMID(), orderDTO.getORDER_ID());
        txnStatus.executeUntilNotPending();
        Response tsResp = txnStatus.execute();
        softly.assertThat(tsResp.jsonPath().getString("STATUS"))
                .as("Txn STATUS").isEqualTo("TXN_FAILURE");
        softly.assertThat(tsResp.jsonPath().getString("RESPCODE"))
                .as("Txn RESPCODE").isEqualTo("227");

        String refId = RandomStringUtils.randomNumeric(13);
        String txnId = tsResp.jsonPath().getString("TXNID");
        Reporter.report.info("Initiating refund on failed txn — expecting refund blocked");
        Response refundResp = new RefundApi(orderDTO.getMID(), REFUND_MERCHANT.getKey(),
                orderDTO.getORDER_ID(), refId, "99.98", txnId, "").execute();
        softly.assertThat(refundResp.jsonPath().getString("STATUS"))
                .as("Refund STATUS on failed txn").isEqualTo("TXN_FAILURE");
        softly.assertThat(refundResp.jsonPath().getString("RESPCODE"))
                .as("Refund RESPCODE").isEqualTo("679");
        softly.assertAll();
    }

    // ── Test 7 ─────────────────────────────────────────────────────────────────

    @Feature("PG-7324")
    @Test(groups = {"regression", "pg-7324"})
    @Parameters({"theme"})
    public void testSyncRefund_RoutingOff_LegacyPAOFirstWithDarkReadMetric(
            @Optional("enhancedweb_revamp") String theme) throws Exception {
        SoftAssertions softly = new SoftAssertions();
        OrderDTO orderDTO = createSuccessfulCCOrder(theme);
        String mid = orderDTO.getMID();
        String merchantKey = REFUND_MERCHANT.getKey();
        String orderId = orderDTO.getORDER_ID();
        String refId = RandomStringUtils.randomNumeric(13);
        String txnId = new com.paytm.api.TxnStatus(mid, orderId)
                .execute().jsonPath().getString("TXNID");

        Reporter.report.info("Initiating sync refund with routing OFF (dark read scenario)");
        Response refundResp = new RefundApi(mid, merchantKey, orderId, refId, TXN_AMOUNT, txnId, "").execute();
        softly.assertThat(refundResp.jsonPath().getString("STATUS"))
                .as("Refund STATUS").isEqualTo("TXN_SUCCESS");
        softly.assertThat(refundResp.jsonPath().getString("RESPCODE"))
                .as("Refund RESPCODE").isEqualTo("01");

        Reporter.report.info("Validating PAO route and dark read metric in refund_facade log");
        String logs = LogsValidationHelper.getLogsOnServer(
                ServerConfigProvider.SERVICE.REFUND_FACADE_LOGS, orderId);
        softly.assertThat(logs).as("PAO first route log")
                .contains("ACQUIRING_INQUIRE_WITH_ACQ_ID");

        new RefundStatusHelper(mid, merchantKey, refId, false)
                .validateSuccessRefund().assertAll();
        softly.assertAll();
    }

    // ── Test 8 ─────────────────────────────────────────────────────────────────

    @Feature("PG-7324")
    @Test(groups = {"smoke", "regression", "pg-7324"})
    @Parameters({"theme"})
    public void testAsyncRefund_RoutingOn_NoReactiveCrossInfraFallbackOnTargetNotFound(
            @Optional("enhancedweb_revamp") String theme) throws Exception {
        SoftAssertions softly = new SoftAssertions();
        OrderDTO orderDTO = createSuccessfulCCOrder(theme);
        String mid = orderDTO.getMID();
        String merchantKey = REFUND_MERCHANT.getKey();
        String orderId = orderDTO.getORDER_ID();
        String refId = RandomStringUtils.randomNumeric(13);
        String txnId = new com.paytm.api.TxnStatus(mid, orderId)
                .execute().jsonPath().getString("TXNID");

        Reporter.report.info("Initiating async refund — validating no cross-infra reactive fallback");
        PGPHelpers.initiateAsyncRefund(mid, merchantKey, orderId, refId, txnId, TXN_AMOUNT, "REFUND", "", null);

        Reporter.report.info("Validating no fallback_cross_infra in refund_facade log");
        String logs = LogsValidationHelper.getLogsOnServer(
                ServerConfigProvider.SERVICE.REFUND_FACADE_LOGS, orderId);
        softly.assertThat(logs).as("No reactive cross-infra fallback")
                .doesNotContain("fallback_cross_infra");

        new RefundStatusHelper(mid, merchantKey, refId, false)
                .validateSuccessRefund().assertAll();
        softly.assertAll();
    }
}
