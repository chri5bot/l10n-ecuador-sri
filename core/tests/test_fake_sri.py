import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta

import pytest
import requests

import certs
import factories as f
from conftest import KEY, signed_xml
from sri_ec import fake_sri, ride
from sri_ec.catalogs import DocumentType
from sri_ec.fake_sri import FakeSriServer
from sri_ec.flow import (
    FlowState,
    StepKind,
    mark_signed,
    next_action,
    on_query_result,
    on_send_result,
)
from sri_ec.signing import load_p12, sign_xml
from sri_ec.sri_client import (
    AuthorizationState,
    ReceptionState,
    SriUnavailable,
)
from sri_ec.xml import build_withholding
from sri_ec.xsd.validate import validate

S = FlowState


@pytest.fixture
def server():
    with FakeSriServer() as srv:
        yield srv


@pytest.fixture
def client(server, make_client):
    return make_client(server.url, timeout=(1, 0.4))


def drive(client, xml, key, state=S.SIGNED, *, max_steps=20):
    """Run the pure flow against the client with a fake clock (no sleeping)."""
    now = datetime(2026, 10, 12, 10, 0)
    since = None
    attempts = 0
    last_attempt = None
    last = None
    trail = [state]
    for _ in range(max_steps):
        step = next_action(
            state, last, attempts, now, since=since, last_attempt_at=last_attempt
        )
        if step.kind is StepKind.WAIT_UNTIL:
            now = step.run_at
            continue
        if step.kind in (StepKind.NEEDS_FIX, StepKind.STOP, StepKind.DONE):
            return state, step, trail
        if step.kind is StepKind.SEND:
            try:
                last = client.send(xml)
            except SriUnavailable as exc:
                last = exc
            state = on_send_result(state, last)
            since = since or now
            attempts = 0
        else:
            try:
                last = client.authorize(key)
            except SriUnavailable as exc:
                last = exc
            state = on_query_result(state, last)
            attempts += 1
        last_attempt = now
        trail.append(state)
    raise AssertionError(f"flow did not settle: {trail}")


def post_raw(server, path, data, content_type="text/xml"):
    req = urllib.request.Request(
        server.url + path, data=data, headers={"Content-Type": content_type}
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


RECEPTION = "/comprobantes-electronicos-ws/RecepcionComprobantesOffline"
AUTHORIZATION = "/comprobantes-electronicos-ws/AutorizacionComprobantesOffline"


# --- default behavior ----------------------------------------------------------


def test_default_authorizes_like_the_sri_pruebas(server, client):
    assert not client.authorize(KEY).found
    result = client.send(signed_xml())
    assert result.state is ReceptionState.RECIBIDA
    assert server.received[KEY] == signed_xml()

    auth = client.authorize(KEY).latest
    assert auth.state is AuthorizationState.AUTORIZADO
    assert auth.authorization_number == KEY
    assert auth.environment == "PRUEBAS"
    assert auth.authorized_at.tzinfo is not None
    assert abs(
        auth.authorized_at - datetime.now(auth.authorized_at.tzinfo)
    ) < timedelta(seconds=30)
    assert auth.voucher_xml == signed_xml().decode()
    assert [m.identifier for m in auth.messages] == ["60"]


def test_default_flow_reaches_authorized(client):
    state, step, _ = drive(client, signed_xml(), KEY)
    assert state is S.AUTHORIZED
    assert step.kind is StepKind.DONE


def test_signed_withholding_goes_through_the_fake_sri(server, client):
    pki = certs.Pki.create()
    key, cert = pki.leaf()
    identity = load_p12(certs.p12(key, cert), certs.PASSWORD, now=certs.NOW)
    xml = build_withholding(f.withholding(), f.ENVIRONMENT, numeric_code=f.NUMERIC_CODE)
    signed = sign_xml(xml, identity)
    validate(signed, DocumentType.COMPROBANTE_RETENCION, "2.0.0")
    access_key = f.withholding().access_key(f.ENVIRONMENT, f.NUMERIC_CODE)

    assert client.send(signed).state is ReceptionState.RECIBIDA
    auth = client.authorize(access_key).latest
    assert auth.state is AuthorizationState.AUTORIZADO
    assert b"comprobanteRetencion" in server.received[access_key]
    assert ride.ride_values(auth.voucher_xml.encode())["title"].startswith(
        "COMPROBANTE"
    )


def test_wsdl_is_served_for_both_services(server):
    for path in (RECEPTION, AUTHORIZATION):
        resp = requests.get(server.url + path + "?wsdl", timeout=3)
        assert resp.status_code == 200
        assert "wsdl:definitions" in resp.text
        assert f"{server.url}{path}" in resp.text


def test_unknown_paths_and_methods(server):
    assert requests.get(server.url + "/nope", timeout=3).status_code == 404
    assert requests.get(server.url + RECEPTION, timeout=3).status_code == 405
    assert requests.post(server.url + "/nope", data=b"x", timeout=3).status_code == 404


# --- scenarios -----------------------------------------------------------------


def test_returned_35_then_fix_and_resend_same_key(server, client):
    server.set_scenario(KEY, "returned_35")
    result = client.send(signed_xml())
    assert result.state is ReceptionState.DEVUELTA
    assert result.messages[0].identifier == "35"
    assert result.messages[0].additional_info
    assert KEY not in server.received

    state, step, _ = drive(client, signed_xml(), KEY)
    assert (state, step.kind) == (S.REJECTED, StepKind.NEEDS_FIX)

    server.set_scenario(KEY, "authorized")
    state, step, _ = drive(client, signed_xml(), KEY, mark_signed(state))
    assert state is S.AUTHORIZED


def test_returned_43_goes_pending_and_query_authorizes(server, client):
    requests.post(server.url + "/__scenario", json={"*": "returned_43"}, timeout=3)
    first = client.send(signed_xml())
    assert first.messages[0].identifier == "43"
    server.reset()
    server.set_scenario("*", "returned_43")
    state, step, trail = drive(client, signed_xml(), KEY)
    assert trail[:2] == [S.SIGNED, S.PENDING]
    assert state is S.AUTHORIZED


def test_not_authorized_39(server, client):
    server.set_scenario("*", "not_authorized_39")
    state, step, _ = drive(client, signed_xml(), KEY)
    assert state is S.NOT_AUTHORIZED
    assert step.kind is StepKind.NEEDS_FIX
    assert [e.code for e in step.errors] == [39]


def test_processing_70_waits_n_queries_then_authorizes(server, client):
    server.set_scenario(KEY, "processing_70", queries=2)
    client.send(signed_xml())
    # a resend while processing is refused with 70
    dup = client.send(signed_xml())
    assert dup.messages[0].identifier == "70"
    states = [client.authorize(KEY).latest.state for _ in range(3)]
    assert states == [
        AuthorizationState.EN_PROCESO,
        AuthorizationState.EN_PROCESO,
        AuthorizationState.AUTORIZADO,
    ]


def test_processing_70_flow_backs_off_then_authorizes(server, client):
    server.set_scenario("*", "processing_70", queries=3)
    state, _, trail = drive(client, signed_xml(), KEY)
    assert state is S.AUTHORIZED
    assert S.PENDING in trail


def test_timeout_then_query_finds_the_document(server, client):
    server.set_scenario(KEY, "timeout", times=1, delay=1.0)
    with pytest.raises(SriUnavailable) as info:
        client.send(signed_xml())
    assert info.value.kind == "timeout"
    assert KEY in server.received  # the SRI did get it: resending blindly would be 43

    server.set_scenario(KEY, "timeout", times=1, delay=1.0)
    state, step, trail = drive(client, signed_xml(), KEY)
    assert trail[1] is S.ERROR_TRANSIENT  # timeout on send
    assert state is S.AUTHORIZED  # found by the query, never resent blindly


def test_server_error_500_then_resend_is_safe(server, client):
    server.set_scenario(KEY, "server_error_500", times=1)
    with pytest.raises(SriUnavailable) as info:
        client.send(signed_xml())
    assert info.value.kind == "http"
    server.set_scenario(KEY, "server_error_500", times=1)
    state, _, trail = drive(client, signed_xml(), KEY)
    assert trail[:3] == [
        S.SIGNED,
        S.ERROR_TRANSIENT,
        S.SIGNED,
    ]  # 500 -> query -> resend
    assert state is S.AUTHORIZED


def test_per_key_scenario_beats_wildcard(server, client):
    server.set_scenario("*", "returned_35")
    server.set_scenario(KEY, "authorized")
    assert client.send(signed_xml()).received
    other = "1" * 49
    assert not client.send(signed_xml(other)).received


# --- input validation ----------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        b"<soapenv:Envelope xmlns:soapenv='http://schemas.xmlsoap.org/soap/envelope/'>"
        b"<soapenv:Body><ec:validarComprobante xmlns:ec='x'><xml>***not base64***</xml>"
        b"</ec:validarComprobante></soapenv:Body></soapenv:Envelope>",
        b"<soapenv:Envelope xmlns:soapenv='http://schemas.xmlsoap.org/soap/envelope/'>"
        b"<soapenv:Body><ec:validarComprobante xmlns:ec='x'><xml>bm90IHhtbA==</xml>"
        b"</ec:validarComprobante></soapenv:Body></soapenv:Envelope>",
        b"<soapenv:Envelope xmlns:soapenv='http://schemas.xmlsoap.org/soap/envelope/'>"
        b"<soapenv:Body><ec:validarComprobante xmlns:ec='x'/></soapenv:Body>"
        b"</soapenv:Envelope>",
    ],
)
def test_invalid_payloads_are_devuelta_35(server, payload):
    status, body = post_raw(server, RECEPTION, payload)
    assert status == 200
    assert b"DEVUELTA" in body and b"<identificador>35</identificador>" in body


def test_garbage_request_body_is_devuelta_35(server):
    status, body = post_raw(server, RECEPTION, b"not xml at all")
    assert status == 200 and b"DEVUELTA" in body


def test_xml_without_access_key_is_devuelta_35(client):
    result = client.send(b"<factura><infoTributaria/></factura>")
    assert result.messages[0].identifier == "35"


def test_oversized_document_is_devuelta_26(client):
    big = signed_xml().replace(
        b"</factura>", b"<x>" + b"a" * 330_000 + b"</x></factura>"
    )
    assert client.send(big).messages[0].identifier == "26"


def test_missing_signature_is_not_authorized_39(client):
    assert client.send(signed_xml(signature=False)).received
    auth = client.authorize(KEY).latest
    assert auth.state is AuthorizationState.NO_AUTORIZADO
    assert auth.messages[0].identifier == "39"


def test_authorize_with_garbage_returns_not_found(server):
    status, body = post_raw(server, AUTHORIZATION, b"garbage")
    assert status == 200 and b"<numeroComprobantes>0</numeroComprobantes>" in body


# --- control endpoint ----------------------------------------------------------


def test_control_endpoint_sets_scenarios_and_reports_state(server):
    resp = requests.post(
        server.url + "/__scenario",
        json={KEY: {"scenario": "processing_70", "queries": 1}, "*": "authorized"},
        timeout=3,
    )
    assert resp.status_code == 200
    assert resp.json()["scenarios"][KEY]["scenario"] == "processing_70"
    state = requests.get(server.url + "/__state", timeout=3).json()
    assert state["scenarios"]["*"]["scenario"] == "authorized"
    assert state["received"] == []

    requests.post(server.url + "/__reset", timeout=3)
    assert requests.get(server.url + "/__state", timeout=3).json()["scenarios"] == {}


@pytest.mark.parametrize(
    "body",
    [b"not json", b"[]", b'{"*": "bogus"}', b'{"*": 5}', b'{"*": {"queries": 1}}'],
)
def test_control_endpoint_rejects_bad_input(server, body):
    status, _ = post_raw(server, "/__scenario", body, "application/json")
    assert status == 400


def test_control_endpoint_wrong_method_and_path(server):
    assert requests.get(server.url + "/__scenario", timeout=3).status_code == 405
    assert requests.get(server.url + "/__other", timeout=3).status_code == 404


def test_default_scenario_from_environment(monkeypatch, make_client):
    monkeypatch.setenv("FAKE_SRI_SCENARIO", "returned_35")
    with FakeSriServer() as srv:
        assert make_client(srv.url).send(signed_xml()).messages[0].identifier == "35"


def test_invalid_environment_scenario_is_rejected(monkeypatch):
    monkeypatch.setenv("FAKE_SRI_SCENARIO", "bogus")
    with pytest.raises(ValueError):
        FakeSriServer()


def test_scenario_times_reverts_to_authorized(server, client):
    server.set_scenario("*", "returned_35", times=1)
    assert not client.send(signed_xml()).received
    assert client.send(signed_xml()).received


def test_set_scenario_validates(server):
    with pytest.raises(ValueError):
        server.set_scenario("*", "bogus")


def test_concurrent_requests_are_served(server, make_client):
    errors = []

    def worker(i):
        try:
            key = f"{i:049d}"
            c = make_client(server.url)
            assert c.send(signed_xml(key)).received
            assert c.authorize(key).latest.state is AuthorizationState.AUTORIZADO
        except Exception as exc:  # pragma: no cover - failure path
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    assert len(server.received) == 8


# --- entry point ---------------------------------------------------------------


def test_main_parses_port_and_serves(monkeypatch):
    seen = {}

    def fake_serve(self):
        seen["port"] = self.port
        seen["host"] = self.host
        raise KeyboardInterrupt

    monkeypatch.setattr(FakeSriServer, "serve_forever", fake_serve)
    assert fake_sri.main(["--port", "8099", "--host", "0.0.0.0"]) == 0
    assert seen == {"port": 8099, "host": "0.0.0.0"}  # noqa: S104


def test_timeout_and_500_also_apply_to_authorize(server, make_client):
    quick = make_client(server.url, timeout=(1, 0.3))
    server.set_scenario("*", "timeout", times=1, delay=0.8)
    with pytest.raises(SriUnavailable) as info:
        quick.authorize(KEY)
    assert info.value.kind == "timeout"
    server.set_scenario("*", "server_error_500", times=1)
    with pytest.raises(SriUnavailable) as info:
        quick.authorize(KEY)
    assert info.value.kind == "http"


def test_control_method_checks(server):
    assert requests.post(server.url + "/__state", timeout=3).status_code == 405
    assert requests.get(server.url + "/__reset", timeout=3).status_code == 405


def test_missing_content_length_is_an_empty_body(server):
    status, body = post_raw(server, RECEPTION, b"")
    assert status == 200 and b"DEVUELTA" in body


@pytest.mark.parametrize("bad", [-1, True, "3", 0.5])
def test_times_must_be_a_positive_integer(server, bad):
    with pytest.raises(ValueError):
        server.set_scenario("*", "processing_70", times=bad)


def test_serve_forever_blocks_until_shutdown():
    srv = FakeSriServer()
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    for _ in range(100):
        if srv._httpd is not None:
            break
        threading.Event().wait(0.02)
    assert requests.get(srv.url + "/nope", timeout=3).status_code == 404
    srv._httpd.shutdown()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_python_dash_m_entry_point(monkeypatch):
    import runpy
    import sys

    monkeypatch.setattr(sys, "argv", ["fake_sri"])
    monkeypatch.setattr(FakeSriServer, "serve_forever", lambda self: None)
    with pytest.raises(SystemExit) as info:
        runpy.run_module("sri_ec.fake_sri", run_name="__main__")
    assert info.value.code == 0
