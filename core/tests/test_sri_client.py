import base64
from datetime import datetime, timedelta, timezone

import pytest
import requests
from lxml import etree

from conftest import KEY, signed_xml, soap_fixture
from sri_ec.catalogs import Environment
from sri_ec.sri_client import (
    AuthorizationState,
    ReceptionState,
    SriClient,
    SriUnavailable,
)


class CannedAdapter(requests.adapters.BaseAdapter):
    """Returns a canned response (or raises) and records the prepared request."""

    def __init__(self, body=b"", status=200, exc=None):
        super().__init__()
        self.body, self.status, self.exc = body, status, exc
        self.requests = []

    def send(self, request, **kwargs):
        self.requests.append((request, kwargs))
        if self.exc:
            raise self.exc
        resp = requests.Response()
        resp.status_code = self.status
        resp._content = self.body
        resp.url = request.url
        resp.request = request
        return resp

    def close(self):  # pragma: no cover - protocol requirement
        pass


def make(adapter, **kwargs):
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    env = kwargs.pop("environment", Environment.PRUEBAS)
    return SriClient(env, session=session, **kwargs)


def test_default_endpoints_follow_the_ficha():
    pruebas = SriClient(Environment.PRUEBAS)
    prod = SriClient(Environment.PRODUCCION)
    assert pruebas.reception_url == (
        "https://celcer.sri.gob.ec/comprobantes-electronicos-ws/"
        "RecepcionComprobantesOffline"
    )
    assert pruebas.authorization_url == (
        "https://celcer.sri.gob.ec/comprobantes-electronicos-ws/"
        "AutorizacionComprobantesOffline"
    )
    assert prod.reception_url.startswith("https://cel.sri.gob.ec/")
    assert prod.authorization_url.startswith("https://cel.sri.gob.ec/")


def test_endpoints_are_overridable():
    c = SriClient(Environment.PRUEBAS, base_url="http://fake-sri:8090/")
    assert c.reception_url == (
        "http://fake-sri:8090/comprobantes-electronicos-ws/RecepcionComprobantesOffline"
    )
    c = SriClient(
        Environment.PRUEBAS, reception_url="http://a/r", authorization_url="http://a/a"
    )
    assert (c.reception_url, c.authorization_url) == ("http://a/r", "http://a/a")


def test_default_timeout_is_5_connect_30_read():
    assert SriClient(Environment.PRUEBAS).timeout == (5, 30)


def test_send_builds_soap_envelope_with_base64_xml():
    adapter = CannedAdapter(soap_fixture("reception_recibida"))
    client = make(adapter, timeout=(1, 2))
    xml = signed_xml()
    client.send(xml)

    request, kwargs = adapter.requests[0]
    assert request.method == "POST"
    assert request.url == client.reception_url
    assert request.headers["Content-Type"].startswith("text/xml")
    assert kwargs["timeout"] == (1, 2)
    root = etree.fromstring(request.body)
    node = root.find(".//{http://ec.gob.sri.ws.recepcion}validarComprobante")
    assert node is not None
    assert base64.b64decode(node.findtext("xml")) == xml


def test_send_parses_recibida():
    result = make(CannedAdapter(soap_fixture("reception_recibida"))).send(signed_xml())
    assert result.state is ReceptionState.RECIBIDA
    assert result.vouchers == ()
    assert result.messages == ()
    assert result.received


def test_send_parses_devuelta_with_messages():
    result = make(CannedAdapter(soap_fixture("reception_devuelta_35"))).send(
        signed_xml()
    )
    assert result.state is ReceptionState.DEVUELTA
    assert not result.received
    [voucher] = result.vouchers
    assert voucher.access_key == "1702201205176099992000110010030001000011234567810"
    [msg] = result.messages
    assert msg.identifier == "35"
    assert msg.message == "DOCUMENTO INVÁLIDO"
    assert "totalSinImpuestos" in msg.additional_info
    assert msg.type == "ERROR"
    assert msg.is_error


def test_authorize_builds_soap_envelope_with_access_key():
    adapter = CannedAdapter(soap_fixture("authorization_not_found"))
    client = make(adapter)
    client.authorize(KEY)
    request, _ = adapter.requests[0]
    assert request.url == client.authorization_url
    root = etree.fromstring(request.body)
    node = root.find(".//{http://ec.gob.sri.ws.autorizacion}autorizacionComprobante")
    assert node.findtext("claveAccesoComprobante") == KEY


def test_authorize_parses_autorizado():
    result = make(CannedAdapter(soap_fixture("authorization_autorizado"))).authorize(
        KEY
    )
    assert result.found
    assert result.access_key == KEY
    auth = result.latest
    assert auth.state is AuthorizationState.AUTORIZADO
    assert auth.authorization_number == KEY
    assert auth.authorized_at == datetime(
        2012, 3, 5, 16, 57, 34, 997000, tzinfo=timezone(timedelta(hours=-5))
    )
    assert auth.authorized_at.tzinfo is not None
    assert auth.environment == "PRUEBAS"
    assert auth.voucher_xml.startswith("<?xml")
    [msg] = auth.messages
    assert (msg.identifier, msg.type) == ("60", "ADVERTENCIA")
    assert not msg.is_error


@pytest.mark.parametrize(
    "fixture", ["authorization_no_autorizado", "authorization_rechazado_ficha"]
)
def test_authorize_parses_no_autorizado(fixture):
    result = make(CannedAdapter(soap_fixture(fixture))).authorize(KEY)
    auth = result.latest
    assert auth.state is AuthorizationState.NO_AUTORIZADO
    assert auth.authorization_number is None
    assert auth.messages[0].identifier == "46"
    assert auth.messages[0].message == "RUC no existe"


def test_authorize_parses_en_proceso_without_other_fields():
    auth = (
        make(CannedAdapter(soap_fixture("authorization_en_proceso")))
        .authorize(KEY)
        .latest
    )
    assert auth.state is AuthorizationState.EN_PROCESO
    assert auth.authorized_at is None
    assert auth.messages == ()


def test_authorize_zero_comprobantes_means_not_found_yet():
    result = make(CannedAdapter(soap_fixture("authorization_not_found"))).authorize(KEY)
    assert not result.found
    assert result.latest is None
    assert result.authorizations == ()


def test_naive_authorization_date_is_assumed_guayaquil_time():
    body = soap_fixture("authorization_autorizado").replace(
        b"2012-03-05T16:57:34.997-05:00", b"2012-03-05T16:57:34"
    )
    auth = make(CannedAdapter(body)).authorize(KEY).latest
    assert auth.authorized_at.utcoffset() == timedelta(hours=-5)


def test_autorizado_wins_over_earlier_states_in_latest():
    body = soap_fixture("authorization_autorizado")
    extra = soap_fixture("authorization_no_autorizado")
    # Two autorizacion nodes: NO AUTORIZADO first, AUTORIZADO second.
    nat = extra.split(b"<autorizaciones>")[1].split(b"</autorizaciones>")[0]
    body = body.replace(b"<autorizaciones>", b"<autorizaciones>" + nat)
    result = make(CannedAdapter(body)).authorize(KEY)
    assert len(result.authorizations) == 2
    assert result.latest.state is AuthorizationState.AUTORIZADO


@pytest.mark.parametrize(
    "exc",
    [
        requests.exceptions.ConnectTimeout("t"),
        requests.exceptions.ReadTimeout("t"),
        requests.exceptions.ConnectionError("c"),
        requests.exceptions.SSLError("s"),
    ],
)
@pytest.mark.parametrize("op", ["send", "authorize"])
def test_network_errors_become_sri_unavailable(exc, op):
    client = make(CannedAdapter(exc=exc))
    arg = signed_xml() if op == "send" else KEY
    with pytest.raises(SriUnavailable) as info:
        getattr(client, op)(arg)
    assert info.value.__cause__ is exc


def test_timeouts_are_flagged():
    client = make(CannedAdapter(exc=requests.exceptions.ReadTimeout("t")))
    with pytest.raises(SriUnavailable) as info:
        client.send(signed_xml())
    assert info.value.kind == "timeout"


@pytest.mark.parametrize(
    ("body", "status", "kind"),
    [
        (soap_fixture("soap_fault"), 500, "http"),
        (b"Bad gateway", 502, "http"),
        (b"<not-closed", 200, "malformed"),
        (b"<a/>", 200, "malformed"),
        (
            soap_fixture("reception_recibida").replace(b"RECIBIDA", b"RARA"),
            200,
            "malformed",
        ),
        (soap_fixture("soap_fault"), 200, "malformed"),
    ],
)
def test_unusable_responses_become_sri_unavailable(body, status, kind):
    with pytest.raises(SriUnavailable) as info:
        make(CannedAdapter(body, status)).send(signed_xml())
    assert info.value.kind == kind


def test_unknown_authorization_state_is_unavailable_not_guessed():
    body = soap_fixture("authorization_en_proceso").replace(b"EN PROCESO", b"MISTERIO")
    with pytest.raises(SriUnavailable):
        make(CannedAdapter(body)).authorize(KEY)


def test_xml_with_entities_is_not_expanded():
    body = b"""<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e "boom">]>
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>
    <r><RespuestaRecepcionComprobante><estado>&e;</estado></RespuestaRecepcionComprobante></r>
    </soap:Body></soap:Envelope>"""
    with pytest.raises(SriUnavailable):
        make(CannedAdapter(body)).send(signed_xml())


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"<numeroComprobantes>1<", b"<numeroComprobantes>x<"),
        (b"2012-03-05T16:57:34.997-05:00", b"not-a-date"),
        (b"RespuestaAutorizacionComprobante", b"Otra"),
    ],
)
def test_malformed_authorization_fields_are_unavailable(old, new):
    body = soap_fixture("authorization_autorizado").replace(old, new)
    with pytest.raises(SriUnavailable) as info:
        make(CannedAdapter(body)).authorize(KEY)
    assert info.value.kind == "malformed"
