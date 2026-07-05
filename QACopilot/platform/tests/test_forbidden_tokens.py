"""Unit tests for global/service forbidden-token scanning and code validation."""
from __future__ import annotations

from qacopilot.agents.test_impl_agent import (
    _ensure_test_annotations,
    _scan_forbidden,
)
from qacopilot.core.code_validator import validate_code

_CALLBACK_SNIPPET = """
import java.util.HashMap;
import com.paytm.api.Instaproxy.BankResponseServiceAPI;
import io.restassured.response.Response;

public class Example {
    public void testCallback() {
        Map<String, String> params = new HashMap<>();
        params.put("QCSTATUS", "SUCCESS");
        Response resp = BankResponseServiceAPI.postBankResponseGenericBankCode("ICICI", params);
    }
}
"""

_PAYMENT_HASHMAP_SNIPPET = """
public class Example {
    public void testBad() {
        Map<String, String> m = new HashMap<>();
        OrderDTO dto = new OrderFactory.PGOnly(merchant, theme).build();
    }
}
"""


def test_hashmap_allowed_for_bank_response_callback():
    assert _scan_forbidden(_CALLBACK_SNIPPET, service="insta") == []


def test_hashmap_still_forbidden_without_bank_response_context():
    hits = _scan_forbidden(_PAYMENT_HASHMAP_SNIPPET, service="insta")
    assert "new HashMap<" in hits


def test_other_global_forbidden_still_apply():
    src = 'softAssert.get("x");'
    assert "softAssert.get(" in _scan_forbidden(src, service="")


def test_paymentmode_allowed_for_bank_callback_with_net_banking_fetch():
    """QC E2E: FetchPayInstrument uses NET_BANKING; callback map uses PAYMENTMODE NB."""
    src = """
    Validate_FetchPayInstrument(txnToken, initTxnDTO, "NET_BANKING", "false");
    Map<String, String> params = new HashMap<>();
    params.put("PAYMENTMODE", "NB");
    Response resp = BankResponseServiceAPI.postBankResponseGenericBankCode("ICICI", params);
    softly.assertThat(resp.getStatusCode()).isIn(200, 302, 500);
    """
    assert _scan_forbidden(src, service="insta") == []


def test_paymentmode_still_forbidden_in_callback_map_value():
    src = 'params.put("PAYMENTMODE", "NET_BANKING");'
    assert "PAYMENTMODE" in _scan_forbidden(src, service="insta")


def test_ensure_test_annotations_injects_when_missing():
    body = "public void myTest() throws Exception { assertTrue(true); }"
    out = _ensure_test_annotations(body, "myTest", "PG-5931", "P1")
    assert "@Test" in out
    assert '@Feature("PG-5931")' in out


def test_callback_body_passes_validation_with_txn_status_jsonpath():
    method = """
@Feature("PG-5931")
@Test(groups = {"regression", "pg-5931"})
public void testIciciCorpNbQcBankResponseCallback_Failure() throws Exception {
    SoftAssertions softly = new SoftAssertions();
    Map<String, String> params = new HashMap<>();
    params.put("PAYMENTMODE", "NB");
    Response resp = BankResponseServiceAPI.postBankResponseGenericBankCode("ICICI", params);
    softly.assertThat(resp.getStatusCode()).isIn(200, 302, 500);
    TxnStatus txnStatus = new TxnStatus(mid, orderId);
    txnStatus.executeUntilNotPending();
    softly.assertThat(txnStatus.getResponse().jsonPath().getString("body.resultInfo.resultStatus"))
        .isEqualToIgnoringCase("TXN_FAILURE");
    softly.assertAll();
}
""" + "x" * 200
    result = validate_code("testIciciCorpNbQcBankResponseCallback_Failure", method, service="insta")
    assert result.ok, result.summary()
