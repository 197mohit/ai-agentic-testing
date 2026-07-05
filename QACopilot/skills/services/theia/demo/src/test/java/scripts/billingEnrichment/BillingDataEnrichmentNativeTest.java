package scripts.billingEnrichment;

import com.paytm.LocalConfig;
import com.paytm.api.TxnStatus;
import com.paytm.api.nativeAPI.InitTxn;
import com.paytm.apphelpers.CommonHelpers;
import com.paytm.apphelpers.LogsValidationHelper;
import com.paytm.apphelpers.NativeHelpers;
import com.paytm.apphelpers.PG2LogsValidationHelper;
import com.paytm.appconstants.Constants;
import com.paytm.base.test.PGPBaseTest;
import com.paytm.dto.NativeDTO.InitTxn.InitTxnDTO;
import com.paytm.dto.NativeDTO.InitTxn.response.InitTxnResponseDTO;
import com.paytm.dto.PaymentDTO;
import com.paytm.dto.processTransactionV1.ProcessTxnV1Request;
import com.paytm.dto.processTransactionV1.response.ProcessTxnV1Response;
import com.paytm.framework.reporting.Reporter;
import com.paytm.pages.CheckoutPage;
import com.paytm.pages.ResponsePage;
import com.paytm.utils.ff4j.FF4JFlags;
import io.qameta.allure.Feature;
import io.qameta.allure.Owner;
import org.assertj.core.api.SoftAssertions;
import org.testng.annotations.Test;

import java.util.HashMap;
import java.util.Map;

// AUTO-GENERATED | Ticket: PG-7627 | 2026-06-03
// Run: mvn clean test -DsuiteXmlFile=testsuite/temp/PG-7627.xml
@Owner("QA")
public class BillingDataEnrichmentNativeTest extends PGPBaseTest {

    private static final String BILLING_ENRICHMENT_FF4J = "theia.enableBillingDataEnrichment";

    private final CheckoutPage checkoutPage = new CheckoutPage();
    private final ResponsePage responsePage = new ResponsePage();

    @Feature("PG-7627")
    @Test(groups = {"smoke", "regression", "pg-7627"}, description = "CC native txn with partial billing zipcode 560001 succeeds when billing data enrichment FF4J is ON.")
    public void testCCTxn_FF4JOn_Pin560001_PartialBilling_TxnSucceeds() throws Exception {
    SoftAssertions softly = new SoftAssertions();
    Constants.MerchantType merchant = Constants.MerchantType.PGOnly;
    String mid = merchant.getId();

    Reporter.report.info("Step 1: Generate fresh orderId for native CC billing enrichment E2E");
    String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();

    Reporter.report.info("Step 2: Initiate transaction and capture fresh txnToken");
    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant)
    .setOrderId(orderId)
    .build();
    InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
    String txnToken = initTxnResponse.getBody().getTxnToken();
    softly.assertThat(txnToken).as("txnToken").isNotBlank();

    Reporter.report.info("Step 3: Build ProcessTxnV1 CC request with partial instrumentBillingInfo - zipcode only, omit city/state/country");
    ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(mid, txnToken, orderId)
    .setPaymentMode("CREDIT_CARD")
    .setCardInfo("|" + PaymentDTO.VISA_CREDIT_CARD_NUMBER + "|618|122024")
    .setAuthMode("otp")
    .build();
    java.util.Map<String, Object> billingInfo = new java.util.HashMap<>();
    billingInfo.put("zipcode", "560001");
    processTxnV1Request.getBody().setAdditionalProperty("instrumentBillingInfo", billingInfo);

    Reporter.report.info("Step 4: Execute ProcessTxnV1 and submit bank redirect form in browser");
    var ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);
    softly.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus()).as("ptc resultStatus").isEqualTo("S");
    softly.assertThat(ptcResponse.getBody().getResultInfo().getResultCode()).as("ptc resultCode").isEqualTo("0000");
    NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());

    Reporter.report.info("Step 5: Validate ResponsePage for TXN_SUCCESS");
    ResponsePage responsePage = new ResponsePage();
    responsePage.waitUntilLoads();
    responsePage.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString());
    responsePage.validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode());
    responsePage.validatePaymentMode("CC");
    responsePage.assertAll();

    Reporter.report.info("Step 6: Poll TxnStatus until not pending - enrichment must not block card txn (fail-open AC1)");
    TxnStatus txnStatus = new TxnStatus(mid, orderId);
    txnStatus.executeUntilNotPending();
    softly.assertThat(txnStatus.getResponse().getSTATUS()).as("txn status - enrichment fail-open").isEqualTo("TXN_SUCCESS");

    softly.assertAll();
    }

    @Feature("PG-7627")
    @Test(groups = {"smoke", "regression", "pg-7627"}, description = "Partial billing zipcode 560001 is enriched in ACQUIRING_PAY_ORDER request log when FF4J is ON.")
    public void testCCTxn_FF4JOn_Pin560001_PartialBilling_EnrichedInAcquiringLog() throws Exception {
    SoftAssertions softly = new SoftAssertions();
    Constants.MerchantType merchant = Constants.MerchantType.PGOnly;
    String mid = merchant.getId();

    Reporter.report.info("Step 1: Generate fresh orderId and initiate transaction");
    String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();
    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant)
    .setOrderId(orderId)
    .build();
    InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
    String txnToken = initTxnResponse.getBody().getTxnToken();
    softly.assertThat(txnToken).as("txnToken").isNotBlank();

    Reporter.report.info("Step 2: Build ProcessTxnV1 CC request with partial instrumentBillingInfo zipcode only");
    ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(mid, txnToken, orderId)
    .setPaymentMode("CREDIT_CARD")
    .setCardInfo("|" + PaymentDTO.VISA_CREDIT_CARD_NUMBER + "|618|122024")
    .setAuthMode("otp")
    .build();
    java.util.HashMap<String, String> instrumentBillingInfo = new java.util.HashMap<>();
    instrumentBillingInfo.put("zipcode", "560001");
    processTxnV1Request.getBody().setAdditionalProperty("instrumentBillingInfo", instrumentBillingInfo);

    Reporter.report.info("Step 3: Execute ProcessTxnV1");
    var ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);
    softly.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus()).as("ptc resultStatus").isEqualTo("S");
    softly.assertThat(ptcResponse.getBody().getResultInfo().getResultCode()).as("ptc resultCode").isEqualTo("0000");

    Reporter.report.info("Step 4: Fetch ACQUIRING_PAY_ORDER REQUEST log from theia_facade for orderId");
    String acquiringPayLog = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.theia_facade, orderId);

    Reporter.report.info("Step 5: Assert billing address enrichment from India Post PIN 560001 in acquirer payload");
    softly.assertThat(acquiringPayLog).as("acquiring pay log not blank").isNotBlank();
    softly.assertThat(acquiringPayLog).as("acquiring pay order request present").contains("ACQUIRING_PAY_ORDER");
    softly.assertThat(acquiringPayLog).as("enriched cityName").contains("\"cityName\":\"Bangalore\"");
    softly.assertThat(acquiringPayLog).as("enriched stateName").contains("\"stateName\":\"Karnataka\"");
    softly.assertThat(acquiringPayLog).as("enriched countryName").contains("\"countryName\":\"India\"");
    softly.assertThat(acquiringPayLog).as("enriched countryCode").contains("\"countryCode\":\"IN\"");

    softly.assertAll();
    }

    @Feature("PG-7627")
    @Test(groups = {"smoke", "regression", "pg-7627"}, description = "CC txn with FF4J OFF — billing enrichment skipped, no cityName in acquiring log (fail-open AC, flag early-return path).")
    public void testCCTxn_FF4JOff_Pin560001_PartialBilling_NoEnrichmentInLog() throws Exception {
        SoftAssertions softly = new SoftAssertions();
        Constants.MerchantType merchant = Constants.MerchantType.PGOnly;
        String mid = merchant.getId();

        FF4JFlags.disable(BILLING_ENRICHMENT_FF4J);
        try {
            Reporter.report.info("Step 1: Generate fresh orderId with billing enrichment FF4J disabled");
            String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();

            Reporter.report.info("Step 2: Initiate transaction and capture fresh txnToken");
            InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant)
                    .setOrderId(orderId)
                    .build();
            InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
            String txnToken = initTxnResponse.getBody().getTxnToken();
            softly.assertThat(txnToken).as("txnToken").isNotBlank();

            Reporter.report.info("Step 3: Build ProcessTxnV1 CC request with instrumentBillingInfo zipcode 560001");
            ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(mid, txnToken, orderId)
                    .setPaymentMode("CREDIT_CARD")
                    .setCardInfo("|" + PaymentDTO.VISA_CREDIT_CARD_NUMBER + "|618|122024")
                    .setAuthMode("otp")
                    .build();
            java.util.Map<String, String> instrumentBillingInfo = new java.util.HashMap<>();
            instrumentBillingInfo.put("zipcode", "560001");
            processTxnV1Request.getBody().setAdditionalProperty("instrumentBillingInfo", instrumentBillingInfo);

            Reporter.report.info("Step 4: Execute ProcessTxnV1");
            NativeHelpers.executeProcessTxnV1(processTxnV1Request);

            Reporter.report.info("Step 5: Fetch ACQUIRING_PAY_ORDER REQUEST log and assert no enrichment occurred");
            String acquiringPayLog = LogsValidationHelper.verifyLogsOnPod(
                    PG2LogsValidationHelper.setEnvService.theia_facade, orderId);
            softly.assertThat(acquiringPayLog).as("acquiring log not blank").isNotBlank();
            softly.assertThat(acquiringPayLog).as("no cityName enriched when FF4J OFF")
                    .doesNotContain("\"cityName\":\"Bangalore\"");
        } finally {
            FF4JFlags.enable(BILLING_ENRICHMENT_FF4J);
        }

        softly.assertAll();
    }

    @Feature("PG-7627")
    @Test(groups = {"regression", "pg-7627"}, description = "Merchant-supplied cityName preserved; state/country delta-filled from PIN 400001 (Mumbai) directory when FF4J ON.")
    public void testCCTxn_FF4JOn_Pin400001_MerchantCityMumbai_StateCountryEnriched_CityNotOverwritten() throws Exception {
        SoftAssertions softly = new SoftAssertions();
        Constants.MerchantType merchant = Constants.MerchantType.PGOnly;
        String mid = merchant.getId();

        Reporter.report.info("Step 1: Generate fresh orderId");
        String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();

        Reporter.report.info("Step 2: Initiate transaction and capture fresh txnToken");
        InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant)
                .setOrderId(orderId)
                .build();
        InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
        String txnToken = initTxnResponse.getBody().getTxnToken();
        softly.assertThat(txnToken).as("txnToken").isNotBlank();

        Reporter.report.info("Step 3: Build ProcessTxnV1 CC with instrumentBillingInfo zipcode=400001 + explicit cityName=Mumbai");
        ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(mid, txnToken, orderId)
                .setPaymentMode("CREDIT_CARD")
                .setCardInfo("|" + PaymentDTO.VISA_CREDIT_CARD_NUMBER + "|618|122024")
                .setAuthMode("otp")
                .build();
        java.util.Map<String, String> instrumentBillingInfo = new java.util.HashMap<>();
        instrumentBillingInfo.put("zipcode", "400001");
        instrumentBillingInfo.put("cityName", "Mumbai");
        processTxnV1Request.getBody().setAdditionalProperty("instrumentBillingInfo", instrumentBillingInfo);

        Reporter.report.info("Step 4: Execute ProcessTxnV1");
        NativeHelpers.executeProcessTxnV1(processTxnV1Request);

        Reporter.report.info("Step 5: Fetch ACQUIRING_PAY_ORDER log and assert city preserved, state/country enriched");
        String acquiringPayLog = LogsValidationHelper.verifyLogsOnPod(
                PG2LogsValidationHelper.setEnvService.theia_facade, orderId);
        softly.assertThat(acquiringPayLog).as("acquiring log not blank").isNotBlank();
        softly.assertThat(acquiringPayLog).as("merchant cityName Mumbai preserved").contains("\"cityName\":\"Mumbai\"");
        softly.assertThat(acquiringPayLog).as("stateName enriched from PIN 400001").contains("\"stateName\":\"Maharashtra\"");
        softly.assertThat(acquiringPayLog).as("countryName enriched").contains("\"countryName\":\"India\"");
        softly.assertThat(acquiringPayLog).as("countryCode enriched").contains("\"countryCode\":\"IN\"");

        softly.assertAll();
    }

    @Feature("PG-7627")
    @Test(groups = {"regression", "pg-7627"}, description = "Unknown PIN 999999 absent from directory — txn succeeds (fail-open), no cityName enriched in acquiring log.")
    public void testCCTxn_FF4JOn_Pin999999_LookupMiss_TxnSucceeds_NoCityEnriched() throws Exception {
        SoftAssertions softly = new SoftAssertions();
        Constants.MerchantType merchant = Constants.MerchantType.PGOnly;
        String mid = merchant.getId();

        Reporter.report.info("Step 1: Generate fresh orderId for unknown PIN lookup-miss test");
        String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();

        Reporter.report.info("Step 2: Initiate transaction and capture fresh txnToken");
        InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant)
                .setOrderId(orderId)
                .build();
        InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
        String txnToken = initTxnResponse.getBody().getTxnToken();
        softly.assertThat(txnToken).as("txnToken").isNotBlank();

        Reporter.report.info("Step 3: Build ProcessTxnV1 CC with instrumentBillingInfo zipcode=999999 (not in directory)");
        ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(mid, txnToken, orderId)
                .setPaymentMode("CREDIT_CARD")
                .setCardInfo("|" + PaymentDTO.VISA_CREDIT_CARD_NUMBER + "|618|122024")
                .setAuthMode("otp")
                .build();
        java.util.Map<String, String> instrumentBillingInfo = new java.util.HashMap<>();
        instrumentBillingInfo.put("zipcode", "999999");
        processTxnV1Request.getBody().setAdditionalProperty("instrumentBillingInfo", instrumentBillingInfo);

        Reporter.report.info("Step 4: Execute ProcessTxnV1 and complete E2E via browser form");
        var ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);
        softly.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus()).as("ptc resultStatus").isEqualTo("S");
        NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());

        Reporter.report.info("Step 5: Validate ResponsePage — txn must succeed (fail-open on PIN miss)");
        ResponsePage responsePage = new ResponsePage();
        responsePage.waitUntilLoads();
        responsePage.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString());
        responsePage.assertAll();

        Reporter.report.info("Step 6: Poll TxnStatus and assert no city enriched in acquiring log");
        TxnStatus txnStatus = new TxnStatus(mid, orderId);
        txnStatus.executeUntilNotPending();
        softly.assertThat(txnStatus.getResponse().getSTATUS()).as("txn status fail-open on PIN miss").isEqualTo("TXN_SUCCESS");

        String acquiringPayLog = LogsValidationHelper.verifyLogsOnPod(
                PG2LogsValidationHelper.setEnvService.theia_facade, orderId);
        softly.assertThat(acquiringPayLog).as("no cityName enriched for unknown PIN").doesNotContain("\"cityName\":");

        softly.assertAll();
    }

    @Feature("PG-7627")
    @Test(groups = {"regression", "pg-7627"}, description = "Email from InitTxn UserInfo propagated to acquiring log via propagateEmail() when no billing email explicitly set.")
    public void testCCTxn_FF4JOn_InitTxnEmailOnly_BillingEmailPropagatedInAcquiringLog() throws Exception {
        SoftAssertions softly = new SoftAssertions();
        Constants.MerchantType merchant = Constants.MerchantType.PGOnly;
        String mid = merchant.getId();

        Reporter.report.info("Step 1: Generate fresh orderId for email propagation test");
        String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();

        Reporter.report.info("Step 2: Initiate transaction with billing test email in UserInfo");
        InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant)
                .setOrderId(orderId)
                .setEmail("billing-enrichment-test@paytm.com")
                .build();
        InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
        String txnToken = initTxnResponse.getBody().getTxnToken();
        softly.assertThat(txnToken).as("txnToken").isNotBlank();

        Reporter.report.info("Step 3: Build ProcessTxnV1 CC with instrumentBillingInfo zipcode only — no billing email field");
        ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(mid, txnToken, orderId)
                .setPaymentMode("CREDIT_CARD")
                .setCardInfo("|" + PaymentDTO.VISA_CREDIT_CARD_NUMBER + "|618|122024")
                .setAuthMode("otp")
                .build();
        java.util.Map<String, String> instrumentBillingInfo = new java.util.HashMap<>();
        instrumentBillingInfo.put("zipcode", "560001");
        processTxnV1Request.getBody().setAdditionalProperty("instrumentBillingInfo", instrumentBillingInfo);

        Reporter.report.info("Step 4: Execute ProcessTxnV1");
        NativeHelpers.executeProcessTxnV1(processTxnV1Request);

        Reporter.report.info("Step 5: Fetch ACQUIRING_PAY_ORDER log and assert email propagated from UserInfo");
        String acquiringPayLog = LogsValidationHelper.verifyLogsOnPod(
                PG2LogsValidationHelper.setEnvService.theia_facade, orderId);
        softly.assertThat(acquiringPayLog).as("acquiring log not blank").isNotBlank();
        softly.assertThat(acquiringPayLog).as("email propagated from InitTxn UserInfo")
                .contains("\"email\":\"billing-enrichment-test@paytm.com\"");

        softly.assertAll();
    }

    @Feature("PG-7627")
    @Test(groups = {"regression", "pg-7627"}, description = "NB txn with partial billing zipcode 560001 skips enrichment - isCardPayment() gate in BillingDataEnrichmentService excludes NET_BANKING pay mode.")
    public void testNBTtxn_FF4JOn_Pin560001_PartialBilling_SkipsEnrichment() throws Exception {
    SoftAssertions softly = new SoftAssertions();
    Constants.MerchantType merchant = Constants.MerchantType.PGOnly;
    String mid = merchant.getId();

    Reporter.report.info("Step 1: Generate fresh orderId for NB billing enrichment skip test");
    String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();

    Reporter.report.info("Step 2: Initiate transaction and capture fresh txnToken");
    InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(null, merchant)
    .setOrderId(orderId)
    .build();
    InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
    String txnToken = initTxnResponse.getBody().getTxnToken();
    softly.assertThat(txnToken).as("txnToken must not be blank").isNotBlank();

    Reporter.report.info("Step 3: Build ProcessTxnV1 NB request with partial instrumentBillingInfo zipcode 560001");
    ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(mid, txnToken, orderId)
    .setPaymentMode("NET_BANKING")
    .setChannelCode(Constants.Bank.ICICI.toString())
    .setAuthMode("USRPWD")
    .setMpin("1234")
    .build();
    java.util.Map<String, String> instrumentBillingInfo = new java.util.HashMap<>();
    instrumentBillingInfo.put("zipcode", "560001");
    processTxnV1Request.getBody().setAdditionalProperty("instrumentBillingInfo", instrumentBillingInfo);

    Reporter.report.info("Step 4: Execute ProcessTxnV1 for NB and assert gateway accepted the request");
    ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);
    softly.assertThat(ptcResponse.getBody().getResultInfo().getResultStatus())
    .as("ptc resultStatus").isIn("S", "F");

    Reporter.report.info("Step 5: Grep acquiring log - enrichment must not run for non-card pay mode");
    String acquiringPayLog = LogsValidationHelper.verifyLogsOnPod(
    PG2LogsValidationHelper.setEnvService.instaproxy, orderId);
    softly.assertThat(acquiringPayLog)
    .as("BillingDataEnrichmentService must skip NB - cityName must not be enriched")
    .doesNotContain("\"cityName\":\"Bangalore\"");

    softly.assertAll();
    }
}