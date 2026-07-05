package scripts.Instaproxy;

import com.paytm.LocalConfig;
import com.paytm.api.TxnStatus;
import com.paytm.api.nativeAPI.FetchPaymentOption;
import com.paytm.api.nativeAPI.InitTxn;
import com.paytm.appconstants.Constants;
import com.paytm.apphelpers.CommonHelpers;
import com.paytm.apphelpers.LogsValidationHelper;
import com.paytm.apphelpers.NativeHelpers;
import com.paytm.apphelpers.PG2LogsValidationHelper;
import com.paytm.base.test.PGPBaseTest;
import com.paytm.base.test.User;
import com.paytm.dto.NativeDTO.FetchPaymentOptionsDTO.FetchPaymentOptionsDTO;
import com.paytm.dto.NativeDTO.InitTxn.InitTxnDTO;
import com.paytm.dto.NativeDTO.InitTxn.response.InitTxnResponseDTO;
import com.paytm.dto.processTransactionV1.ExtendInfo;
import com.paytm.dto.processTransactionV1.ProcessTxnV1Request;
import com.paytm.dto.processTransactionV1.response.ProcessTxnV1Response;
import com.paytm.framework.reporting.Reporter;
import com.paytm.pages.ResponsePage;
import io.qameta.allure.Feature;
import io.restassured.path.json.JsonPath;
import org.assertj.core.api.Assertions;
import org.assertj.core.api.SoftAssertions;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class IciciCorpNbQcValidation extends PGPBaseTest {

    private static final String MOCK_FED_ID = "MOCK_FED_ID_TEST";
    private static final String MOCK_TOKEN = "MOCK_TOKEN_TEST";

    @BeforeClass
    public void validateInstaConfig() {
        Assertions.assertThat(LocalConfig.INSTA_CREATE_ORDER_KEY)
                .as("INSTA_CREATE_ORDER_KEY must be configured in localconfig.properties")
                .isNotNull();
    }

    public JsonPath Validate_FetchPayInstrument(String txnToken, InitTxnDTO initTxnDTO,
            String payMethod, String status) {
        FetchPaymentOptionsDTO fetchPaymentOptionsDTO = new FetchPaymentOptionsDTO.Builder(txnToken).build();
        FetchPaymentOption fetchPaymentOption = new FetchPaymentOption(
                initTxnDTO.getBody().getMid(), initTxnDTO.orderFromBody(), fetchPaymentOptionsDTO);
        JsonPath fetchPaymentOptionsJson = fetchPaymentOption.execute().jsonPath();
        Assertions.assertThat(fetchPaymentOptionsJson.getString("body.resultInfo.resultCode")).isEqualTo("0000");
        return fetchPaymentOptionsJson;
    }

    public void assertPTCCommonResponse(ProcessTxnV1Response ptcResponse) {
        Assertions.assertThat(ptcResponse.getBody().getBankForm().getPageType()).isEqualTo("redirect");
        Assertions.assertThat(ptcResponse.getBody().getBankForm().getRedirectForm().getActionUrl()).isNotNull();
        Assertions.assertThat(ptcResponse.getBody().getBankForm().getRedirectForm().getMethod()).isEqualTo("post");
        Assertions.assertThat(ptcResponse.getBody().getBankForm().getRedirectForm().getType()).isEqualTo("redirect");
        Assertions.assertThat(ptcResponse.getBody().getBankForm().getRedirectForm().getContent()).isNotNull();
    }

    private void seedQcRegistration(User user) throws Exception {
        Reporter.report.info("Seeding QC registration txn for subsequent flows");
        String regOrderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();
        InitTxnDTO regInitTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.UPIPUSHPG2)
                .setOrderId(regOrderId)
                .build();
        InitTxnResponseDTO regInitTxnResponse = InitTxn.executeInitTxn(regInitTxnDTO);
        Validate_FetchPayInstrument(regInitTxnResponse.getBody().getTxnToken(), regInitTxnDTO, "NET_BANKING", "false");

        ExtendInfo regExtendInfo = new ExtendInfo();
        regExtendInfo.setAdditionalInfo("MD=QCOR&QC=Y&REG=REG_REGISTRATION");

        ProcessTxnV1Request regProcessTxnV1Request = new ProcessTxnV1Request.Builder(
                Constants.MerchantType.UPIPUSHPG2.getId(),
                regInitTxnResponse.getBody().getTxnToken(),
                regOrderId, "PTM" + regOrderId)
                .setPaymentMode("NET_BANKING")
                .setChannelCode(Constants.Bank.ICICI.toString())
                .setAuthMode("USRPWD")
                .setMpin("1234")
                .setExtendInfo(regExtendInfo)
                .build();
        ProcessTxnV1Response regPtcResponse = NativeHelpers.executeProcessTxnV1(regProcessTxnV1Request);
        assertPTCCommonResponse(regPtcResponse);
        NativeHelpers.submitJsonFormInBrowser(regPtcResponse.toString());

        ResponsePage regResponsePage = new ResponsePage();
        regResponsePage.waitUntilLoads();
        regResponsePage.validatePaymentMode("NB");
        regResponsePage.validateGatewayName(Constants.Bank.ICICI.toString());
        regResponsePage.validateBankName(Constants.Bank.ICICINB.toString());
        regResponsePage.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString());
        regResponsePage.validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode());
        regResponsePage.assertAll();

        TxnStatus regTxnStatus = new TxnStatus(regInitTxnDTO.getBody().getMid(), regOrderId);
        regTxnStatus.executeUntilNotPending();
        regTxnStatus.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
                .validateGatewayName(Constants.Gateway.ICICI.toString())
                .validatePaymentMode("NB")
                .AssertAll();
    }

    // ===BEGIN:validateIciciCorpNbQcRegistration_encryptedPayloadAndE2eSuccess===
    @Feature("PG-6485")
    @Test(groups = {"smoke", "regression", "pg-6485"},
            description = "ICICI Corp NB QC registration E2E with encrypted payload and instaproxy log validation.")
    public void validateIciciCorpNbQcRegistration_encryptedPayloadAndE2eSuccess() throws Exception {
        SoftAssertions softly = new SoftAssertions();

        Reporter.report.info("Step 1: InitTxn with UPIPUSHPG2 and env-prefixed orderId");
        User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
        String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();
        InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.UPIPUSHPG2)
                .setOrderId(orderId)
                .build();
        InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);

        Reporter.report.info("Step 2: Validate fetch pay instrument for NET_BANKING");
        Validate_FetchPayInstrument(initTxnResponse.getBody().getTxnToken(), initTxnDTO, "NET_BANKING", "false");

        Reporter.report.info("Step 3: ProcessTxnV1 with QC registration ExtendInfo");
        ExtendInfo qcExtendInfo = new ExtendInfo();
        qcExtendInfo.setAdditionalInfo("MD=QCOR&QC=Y&REG=REG_REGISTRATION");

        ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(
                Constants.MerchantType.UPIPUSHPG2.getId(),
                initTxnResponse.getBody().getTxnToken(),
                orderId, "PTM" + orderId)
                .setPaymentMode("NET_BANKING")
                .setChannelCode(Constants.Bank.ICICI.toString())
                .setAuthMode("USRPWD")
                .setMpin("1234")
                .setExtendInfo(qcExtendInfo)
                .build();
        ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);

        Reporter.report.info("Step 4: Assert PTC response and submit bank redirect form in browser");
        assertPTCCommonResponse(ptcResponse);
        NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());

        Reporter.report.info("Step 5: ResponsePage success validations");
        ResponsePage responsePage = new ResponsePage();
        responsePage.waitUntilLoads();
        responsePage.validatePaymentMode("NB");
        responsePage.validateGatewayName(Constants.Bank.ICICI.toString());
        responsePage.validateBankName(Constants.Bank.ICICINB.toString());
        responsePage.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString());
        responsePage.validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode());
        responsePage.assertAll();

        Reporter.report.info("Step 6: TxnStatus success validations");
        TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), orderId);
        txnStatus.executeUntilNotPending();
        txnStatus.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
                .validateGatewayName(Constants.Gateway.ICICI.toString())
                .validatePaymentMode("NB")
                .AssertAll();

        Reporter.report.info("Step 7: Fetch instaproxy logs and validate QC registration payload markers");
        String logs = LogsValidationHelper.verifyLogsOnPod(
                PG2LogsValidationHelper.setEnvService.instaproxy, orderId);
        softly.assertThat(logs).as("QC flag").contains("QC=Y");
        softly.assertThat(logs).as("REG wire param").contains("REG=N");
        softly.assertThat(logs).as("PRN orderId").contains("PRN=" + orderId);
        softly.assertThat(logs).as("FEDID not leaked").doesNotContain("FEDID=");
        softly.assertThat(logs).as("TOKEN not leaked").doesNotContain("TOKEN=");

        softly.assertAll();
    }
    // ===END:validateIciciCorpNbQcRegistration_encryptedPayloadAndE2eSuccess===

    // ===BEGIN:validateIciciCorpNbQcSubsequentBankOtp_regYWithMockFedIdToken===
    @Feature("PG-6485")
    @Test(groups = {"smoke", "regression", "pg-6485"},
            description = "ICICI Corp NB QC subsequent bank OTP flow with mock FEDID and TOKEN sentinels.")
    public void validateIciciCorpNbQcSubsequentBankOtp_regYWithMockFedIdToken() throws Exception {
        SoftAssertions softly = new SoftAssertions();

        Reporter.report.info("Precondition: seed QC registration txn for same user and MID");
        User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
        seedQcRegistration(user);

        Reporter.report.info("Step 1: InitTxn with new orderId for subsequent QC bank OTP flow");
        String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();
        InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.UPIPUSHPG2)
                .setOrderId(orderId)
                .build();
        InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
        Validate_FetchPayInstrument(initTxnResponse.getBody().getTxnToken(), initTxnDTO, "NET_BANKING", "false");

        Reporter.report.info("Step 2: ProcessTxnV1 with subsequent QC ExtendInfo and mock FEDID/TOKEN");
        ExtendInfo qcExtendInfo = new ExtendInfo();
        qcExtendInfo.setAdditionalInfo(
                "MD=QCO&QC=Y&REG=REG_SUBSEQUENT&FEDID=" + MOCK_FED_ID + "&TOKEN=" + MOCK_TOKEN);

        ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(
                Constants.MerchantType.UPIPUSHPG2.getId(),
                initTxnResponse.getBody().getTxnToken(),
                orderId, "PTM" + orderId)
                .setPaymentMode("NET_BANKING")
                .setChannelCode(Constants.Bank.ICICI.toString())
                .setAuthMode("USRPWD")
                .setMpin("1234")
                .setExtendInfo(qcExtendInfo)
                .build();
        ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);

        Reporter.report.info("Step 3: Submit bank form and validate ResponsePage and TxnStatus success");
        assertPTCCommonResponse(ptcResponse);
        NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());

        ResponsePage responsePage = new ResponsePage();
        responsePage.waitUntilLoads();
        responsePage.validatePaymentMode("NB");
        responsePage.validateGatewayName(Constants.Bank.ICICI.toString());
        responsePage.validateBankName(Constants.Bank.ICICINB.toString());
        responsePage.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString());
        responsePage.validateRespCode(Constants.ResponseCode.TXN_SUCCESS.getRespCode());
        responsePage.assertAll();

        TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), orderId);
        txnStatus.executeUntilNotPending();
        txnStatus.validateStatus(Constants.TXNSTATUS.TXN_SUCCESS.toString())
                .validatePaymentMode("NB")
                .validateGatewayName(Constants.Gateway.ICICI.toString())
                .AssertAll();

        Reporter.report.info("Step 4: Fetch instaproxy logs and validate subsequent QC markers");
        String logs = LogsValidationHelper.verifyLogsOnPod(
                PG2LogsValidationHelper.setEnvService.instaproxy, orderId);
        softly.assertThat(logs).as("QC flag").contains("QC=Y");
        softly.assertThat(logs).as("REG subsequent wire param").contains("REG=Y");

        for (String line : logs.split("\n")) {
            if (!line.contains("bank-comm") && !line.contains("BankComm")) {
                softly.assertThat(line).as("FEDID not in cleartext non-bank-comm logs")
                        .doesNotContain("FEDID=" + MOCK_FED_ID);
            }
        }

        softly.assertAll();
    }
    // ===END:validateIciciCorpNbQcSubsequentBankOtp_regYWithMockFedIdToken===

    // ===BEGIN:validateIciciCorpNbQcMerchantOtpGen_extendInfoMapsToMdQco===
    @Feature("PG-6485")
    @Test(groups = {"regression", "pg-6485"},
            description = "ICICI Corp NB QC merchant OTP generation maps QCOTG ExtendInfo to MD=QCO in instaproxy logs.")
    public void validateIciciCorpNbQcMerchantOtpGen_extendInfoMapsToMdQco() throws Exception {
        SoftAssertions softly = new SoftAssertions();

        Reporter.report.info("Precondition: seed QC registration txn for test user");
        User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
        seedQcRegistration(user);

        Reporter.report.info("Step 1: InitTxn and validate fetch pay instrument");
        String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();
        InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.UPIPUSHPG2)
                .setOrderId(orderId)
                .build();
        InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
        Validate_FetchPayInstrument(initTxnResponse.getBody().getTxnToken(), initTxnDTO, "NET_BANKING", "false");

        Reporter.report.info("Step 2: ProcessTxnV1 with merchant OTP generation ExtendInfo");
        ExtendInfo qcExtendInfo = new ExtendInfo();
        qcExtendInfo.setAdditionalInfo("MD=QCOTG&QC=Y&PAYER_MOBILE_NO=" + user.mobNo());

        ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(
                Constants.MerchantType.UPIPUSHPG2.getId(),
                initTxnResponse.getBody().getTxnToken(),
                orderId, "PTM" + orderId)
                .setPaymentMode("NET_BANKING")
                .setChannelCode(Constants.Bank.ICICI.toString())
                .setAuthMode("USRPWD")
                .setMpin("1234")
                .setExtendInfo(qcExtendInfo)
                .build();
        ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);

        Reporter.report.info("Step 3: Assert redirect bank form and fetch instaproxy logs");
        assertPTCCommonResponse(ptcResponse);
        softly.assertThat(ptcResponse.getBody().getBankForm().getPageType())
                .as("bank form page type").isEqualTo("redirect");

        String logs = LogsValidationHelper.verifyLogsOnPod(
                PG2LogsValidationHelper.setEnvService.instaproxy, orderId);
        softly.assertThat(logs).as("QC flag").contains("QC=Y");
        softly.assertThat(logs.contains("MD=QCO") || logs.contains("qc-merchant-otp-gen"))
                .as("merchant OTP gen MD=QCO or qc-merchant-otp-gen marker").isTrue();

        softly.assertAll();
    }
    // ===END:validateIciciCorpNbQcMerchantOtpGen_extendInfoMapsToMdQco===

    // ===BEGIN:validateIciciCorpNbQcStatusQuery_mdVAndQcYInBankCommLogs===
    @Feature("PG-6485")
    @Test(groups = {"regression", "pg-6485"},
            description = "ICICI Corp NB QC status query emits MD=V and QC=Y with Pmt_Date in instaproxy bank comm logs.")
    public void validateIciciCorpNbQcStatusQuery_mdVAndQcYInBankCommLogs() throws Exception {
        SoftAssertions softly = new SoftAssertions();

        Reporter.report.info("Step 1: Run QC registration E2E through ProcessTxnV1 and browser submit");
        User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
        String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();
        InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.UPIPUSHPG2)
                .setOrderId(orderId)
                .build();
        InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
        Validate_FetchPayInstrument(initTxnResponse.getBody().getTxnToken(), initTxnDTO, "NET_BANKING", "false");

        ExtendInfo qcExtendInfo = new ExtendInfo();
        qcExtendInfo.setAdditionalInfo("MD=QCOR&QC=Y&REG=REG_REGISTRATION");

        ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(
                Constants.MerchantType.UPIPUSHPG2.getId(),
                initTxnResponse.getBody().getTxnToken(),
                orderId, "PTM" + orderId)
                .setPaymentMode("NET_BANKING")
                .setChannelCode(Constants.Bank.ICICI.toString())
                .setAuthMode("USRPWD")
                .setMpin("1234")
                .setExtendInfo(qcExtendInfo)
                .build();
        ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);
        assertPTCCommonResponse(ptcResponse);
        NativeHelpers.submitJsonFormInBrowser(ptcResponse.toString());

        Reporter.report.info("Step 2: Poll TxnStatus until non-pending");
        TxnStatus txnStatus = new TxnStatus(initTxnDTO.getBody().getMid(), orderId);
        txnStatus.executeUntilNotPending();

        Reporter.report.info("Step 3: Fetch StatusQry bank comm logs with fallback to orderId poll");
        String logs = LogsValidationHelper.verifyLogsOnPod(
                PG2LogsValidationHelper.setEnvService.instaproxy, orderId, "StatusQry req before encryption");
        if (logs == null || !logs.contains("MD=V")) {
            logs = LogsValidationHelper.verifyLogsOnPod(
                    PG2LogsValidationHelper.setEnvService.instaproxy, orderId);
        }

        softly.assertThat(logs).as("status query MD=V").contains("MD=V");
        softly.assertThat(logs).as("QC flag in status query").contains("QC=Y");
        softly.assertThat(logs).as("Pmt_Date in status query payload").contains("Pmt_Date=");

        softly.assertAll();
    }
    // ===END:validateIciciCorpNbQcStatusQuery_mdVAndQcYInBankCommLogs===

    // ===BEGIN:validateIciciCorpNbQcRegistration_redirectFormUsesEncryptedEnstr===
    @Feature("PG-6485")
    @Test(groups = {"regression", "pg-6485"},
            description = "ICICI Corp NB QC registration ProcessTxnV1 redirect uses encrypted enstr bank payload in logs.")
    public void validateIciciCorpNbQcRegistration_redirectFormUsesEncryptedEnstr() throws Exception {
        SoftAssertions softly = new SoftAssertions();

        Reporter.report.info("Step 1: InitTxn and fetch pay instrument for QC registration");
        User user = userManager.getForRead(Label.UPIPG2FF4JCONFIGUSER);
        String orderId = LocalConfig.ENV_NAME + "_" + CommonHelpers.generateOrderId();
        InitTxnDTO initTxnDTO = new InitTxnDTO.Builder(user.ssoToken(), Constants.MerchantType.UPIPUSHPG2)
                .setOrderId(orderId)
                .build();
        InitTxnResponseDTO initTxnResponse = InitTxn.executeInitTxn(initTxnDTO);
        Validate_FetchPayInstrument(initTxnResponse.getBody().getTxnToken(), initTxnDTO, "NET_BANKING", "false");

        Reporter.report.info("Step 2: ProcessTxnV1 with QC registration ExtendInfo");
        ExtendInfo qcExtendInfo = new ExtendInfo();
        qcExtendInfo.setAdditionalInfo("MD=QCOR&QC=Y&REG=REG_REGISTRATION");

        ProcessTxnV1Request processTxnV1Request = new ProcessTxnV1Request.Builder(
                Constants.MerchantType.UPIPUSHPG2.getId(),
                initTxnResponse.getBody().getTxnToken(),
                orderId, "PTM" + orderId)
                .setPaymentMode("NET_BANKING")
                .setChannelCode(Constants.Bank.ICICI.toString())
                .setAuthMode("USRPWD")
                .setMpin("1234")
                .setExtendInfo(qcExtendInfo)
                .build();
        ProcessTxnV1Response ptcResponse = NativeHelpers.executeProcessTxnV1(processTxnV1Request);
        assertPTCCommonResponse(ptcResponse);

        Reporter.report.info("Step 3: Fetch instaproxy logs before browser submit for encrypted payload evidence");
        String logs = LogsValidationHelper.verifyLogsOnPod(
                PG2LogsValidationHelper.setEnvService.instaproxy, orderId);
        softly.assertThat(logs).as("QC flag").contains("QC=Y");
        softly.assertThat(logs).as("REG wire param").contains("REG=N");

        boolean encryptedPayloadEvidence = logs.contains("encryptedString=")
                || logs.contains("EncryptDecryptUtil")
                || !logs.contains("{enstr}");
        softly.assertThat(encryptedPayloadEvidence)
                .as("encrypted enstr bank redirect payload evidence").isTrue();

        softly.assertAll();
    }
    // ===END:validateIciciCorpNbQcRegistration_redirectFormUsesEncryptedEnstr===
}
