"""S5: fetch a received voucher by access key, against the fake SRI."""

from pathlib import Path

import pytest
import requests

from sri_ec.fake_sri import FakeSriServer
from sri_ec.received import (
    FetchStatus,
    MalformedVoucherError,
    fetch_received,
)
from sri_ec.sri_client import AuthorizationState

FIXTURES = Path(__file__).parent / "fixtures" / "received"
KEY = "1210202601179001234500110010020000000121234567813"
OTHER_KEY = "1210202601179001234500110010020000000111234567818"


def voucher_xml(name="invoice_1_1_0") -> str:
    return (FIXTURES / f"{name}.xml").read_text(encoding="utf-8")


@pytest.fixture
def server():
    with FakeSriServer() as srv:
        yield srv


@pytest.fixture
def client(server, make_client):
    return make_client(server.url, timeout=(1, 0.4))


def test_authorized_voucher_is_fetched_and_parsed(server, client):
    server.register_voucher(KEY, voucher_xml())
    result = fetch_received(client, KEY)
    assert result.status is FetchStatus.AUTHORIZED
    assert not result.retryable
    assert result.voucher.access_key == KEY
    assert result.voucher.number == "001-002-000000012"
    assert result.voucher.is_consistent
    assert result.error is None


def test_not_authorized_carries_the_sri_messages(server, client):
    server.register_voucher(KEY, voucher_xml(), authorized=False)
    result = fetch_received(client, KEY)
    assert result.status is FetchStatus.NOT_AUTHORIZED
    assert result.voucher is None
    assert [m.identifier for m in result.messages] == ["39"]
    assert not result.retryable


def test_unknown_key_is_not_found(client):
    result = fetch_received(client, KEY)
    assert result.status is FetchStatus.NOT_FOUND
    assert result.voucher is None
    assert not result.retryable


def test_sri_server_error_is_unavailable_and_retryable(server, client):
    server.set_scenario("*", "server_error_500")
    result = fetch_received(client, KEY)
    assert result.status is FetchStatus.UNAVAILABLE
    assert result.retryable
    assert "500" in result.error


def test_sri_timeout_is_unavailable_and_retryable(server, client):
    server.register_voucher(KEY, voucher_xml())
    server.set_scenario("*", "timeout", delay=1.0, times=1)
    result = fetch_received(client, KEY)
    assert result.status is FetchStatus.UNAVAILABLE
    assert result.retryable


def test_voucher_still_in_process_is_retryable(client):
    class Processing:
        def authorize(self, key):
            from sri_ec.sri_client import Authorization, AuthorizationResult

            return AuthorizationResult(
                key, 1, (Authorization(AuthorizationState.EN_PROCESO),)
            )

    result = fetch_received(Processing(), KEY)
    assert result.status is FetchStatus.UNAVAILABLE
    assert result.retryable


def test_malformed_key_is_rejected_before_any_request():
    class Boom:
        def authorize(self, key):
            raise AssertionError("must not call the SRI")

    with pytest.raises(ValueError, match="access key"):
        fetch_received(Boom(), "123")


def test_voucher_stored_under_another_key_is_an_error(server, client):
    server.register_voucher(OTHER_KEY, voucher_xml())  # voucher of KEY
    with pytest.raises(MalformedVoucherError, match="not"):
        fetch_received(client, OTHER_KEY)


def test_authorized_answer_without_voucher_is_an_error():
    class Empty:
        def authorize(self, key):
            from sri_ec.sri_client import Authorization, AuthorizationResult

            return AuthorizationResult(
                key, 1, (Authorization(AuthorizationState.AUTORIZADO),)
            )

    with pytest.raises(MalformedVoucherError, match="no voucher"):
        fetch_received(Empty(), KEY)


def test_unparseable_authorized_voucher_is_an_error(server, client):
    server.register_voucher(KEY, "<factura version='9.9.9'/>")
    with pytest.raises(MalformedVoucherError.__mro__[1]):
        fetch_received(client, KEY)


@pytest.mark.parametrize(
    "name", ["invoice_2_1_0", "credit_note_1_0_0", "debit_note_1_0_0"]
)
def test_other_document_types_round_trip(server, client, name):
    xml = voucher_xml(name)
    key = xml.split("<claveAcceso>")[1].split("</claveAcceso>")[0]
    server.register_voucher(key, xml)
    result = fetch_received(client, key)
    assert result.status is FetchStatus.AUTHORIZED
    assert result.voucher.access_key == key


# -- the fake SRI itself ---------------------------------------------------------


def test_registered_voucher_is_listed_in_received_state(server):
    server.register_voucher(KEY, voucher_xml())
    assert server.received[KEY] == voucher_xml().encode("utf-8")


def test_reset_forgets_registered_vouchers(server, client):
    server.register_voucher(KEY, voucher_xml())
    server.reset()
    assert fetch_received(client, KEY).status is FetchStatus.NOT_FOUND


def test_register_voucher_rejects_a_malformed_key(server):
    with pytest.raises(ValueError, match="access key"):
        server.register_voucher("123", voucher_xml())


def test_voucher_control_endpoint_registers_a_voucher(server, client):
    reply = requests.post(
        server.url + "/__voucher",
        json={"access_key": KEY, "xml": voucher_xml()},
        timeout=2,
    )
    assert reply.status_code == 200
    assert fetch_received(client, KEY).status is FetchStatus.AUTHORIZED
    requests.post(
        server.url + "/__voucher",
        json={"access_key": OTHER_KEY, "xml": voucher_xml(), "authorized": False},
        timeout=2,
    )
    assert fetch_received(client, OTHER_KEY).status is FetchStatus.NOT_AUTHORIZED


@pytest.mark.parametrize(
    "payload",
    [
        {"xml": "<a/>"},
        {"access_key": KEY},
        {"access_key": "1", "xml": "<a/>"},
        {"access_key": KEY, "xml": "<a/>", "authorized": "yes"},
        [1],
    ],
)
def test_voucher_control_endpoint_rejects_bad_payloads(server, payload):
    reply = requests.post(server.url + "/__voucher", json=payload, timeout=2)
    assert reply.status_code == 400
    assert "error" in reply.json()


def test_voucher_control_endpoint_rejects_non_json_and_wrong_method(server):
    bad = requests.post(server.url + "/__voucher", data=b"\xff", timeout=2)
    assert bad.status_code == 400
    assert requests.get(server.url + "/__voucher", timeout=2).status_code == 405
