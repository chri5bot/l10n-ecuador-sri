"""WSGI application emulating the SRI offline reception/authorization services."""

from __future__ import annotations

import base64
import binascii
import json
import time
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from xml.sax.saxutils import escape

from lxml import etree

from sri_ec.access_key import is_valid_access_key

from . import scenarios as sc
from .scenarios import Record, State, parse_rule

RECEPTION_PATH = "/comprobantes-electronicos-ws/RecepcionComprobantesOffline"
AUTHORIZATION_PATH = "/comprobantes-electronicos-ws/AutorizacionComprobantesOffline"
MAX_DOCUMENT_BYTES = 320 * 1024  # ficha 7.5: individual vouchers up to 320 KB
GUAYAQUIL = timezone(timedelta(hours=-5))
DSIG = "http://www.w3.org/2000/09/xmldsig#"
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)

NS_RECEPTION = "http://ec.gob.sri.ws.recepcion"
NS_AUTHORIZATION = "http://ec.gob.sri.ws.autorizacion"

Response = tuple[str, list[tuple[str, str]], bytes]

_SOAP = (
    '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
    "<soap:Body>{}</soap:Body></soap:Envelope>"
)

_WSDL = """<?xml version="1.0" encoding="UTF-8"?>
<wsdl:definitions xmlns:wsdl="http://schemas.xmlsoap.org/wsdl/"
    xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/"
    xmlns:tns="{ns}" targetNamespace="{ns}" name="{name}">
  <wsdl:documentation>Minimal WSDL of the sri_ec fake SRI.</wsdl:documentation>
  <wsdl:message name="{op}"/>
  <wsdl:message name="{op}Response"/>
  <wsdl:portType name="{name}">
    <wsdl:operation name="{op}">
      <wsdl:input message="tns:{op}"/>
      <wsdl:output message="tns:{op}Response"/>
    </wsdl:operation>
  </wsdl:portType>
  <wsdl:binding name="{name}PortBinding" type="tns:{name}">
    <soap:binding transport="http://schemas.xmlsoap.org/soap/http" style="document"/>
    <wsdl:operation name="{op}">
      <soap:operation soapAction=""/>
      <wsdl:input><soap:body use="literal"/></wsdl:input>
      <wsdl:output><soap:body use="literal"/></wsdl:output>
    </wsdl:operation>
  </wsdl:binding>
  <wsdl:service name="{name}Service">
    <wsdl:port name="{name}Port" binding="tns:{name}PortBinding">
      <soap:address location="{location}"/>
    </wsdl:port>
  </wsdl:service>
</wsdl:definitions>
"""


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _find(root, name: str):
    for el in root.iter():
        if _local(el) == name:
            return el
    return None


def _message(code: int, text: str, extra: str | None, kind: str = "ERROR") -> str:
    info = (
        f"<informacionAdicional>{escape(extra)}</informacionAdicional>" if extra else ""
    )
    return (
        f"<mensaje><identificador>{code}</identificador>"
        f"<mensaje>{escape(text)}</mensaje>{info}<tipo>{kind}</tipo></mensaje>"
    )


def _reception_response(state: str, key: str = "", messages: str = "") -> bytes:
    if messages:
        vouchers = (
            f"<comprobantes><comprobante><claveAcceso>{escape(key)}</claveAcceso>"
            f"<mensajes>{messages}</mensajes></comprobante></comprobantes>"
        )
    else:
        vouchers = "<comprobantes/>"
    body = (
        f'<ns2:validarComprobanteResponse xmlns:ns2="{NS_RECEPTION}">'
        f"<RespuestaRecepcionComprobante><estado>{state}</estado>{vouchers}"
        "</RespuestaRecepcionComprobante></ns2:validarComprobanteResponse>"
    )
    return _SOAP.format(body).encode("utf-8")


def _devuelta(key: str, code: int, text: str, extra: str | None = None) -> bytes:
    return _reception_response("DEVUELTA", key, _message(code, text, extra))


def _cdata(text: str) -> str:
    return "<![CDATA[" + text.replace("]]>", "]]]]><![CDATA[>") + "]]>"


def _authorization_response(key: str, auth_xml: str = "") -> bytes:
    count = 1 if auth_xml else 0
    body = (
        f'<ns2:autorizacionComprobanteResponse xmlns:ns2="{NS_AUTHORIZATION}">'
        "<RespuestaAutorizacionComprobante>"
        f"<claveAccesoConsultada>{escape(key)}</claveAccesoConsultada>"
        f"<numeroComprobantes>{count}</numeroComprobantes>"
        f"<autorizaciones>{auth_xml}</autorizaciones>"
        "</RespuestaAutorizacionComprobante></ns2:autorizacionComprobanteResponse>"
    )
    return _SOAP.format(body).encode("utf-8")


def _now_iso() -> str:
    return datetime.now(GUAYAQUIL).isoformat(timespec="milliseconds")


def _fault() -> bytes:
    return _SOAP.format(
        "<soap:Fault><faultcode>soap:Server</faultcode>"
        "<faultstring>Fake SRI: simulated internal error</faultstring></soap:Fault>"
    ).encode("utf-8")


class FakeSriApp:
    """WSGI callable. All behavior lives in :class:`State` and the scenario rules."""

    def __init__(self, state: State | None = None):
        self.state = state or State()

    # -- WSGI entry --------------------------------------------------------------

    def __call__(
        self, environ: dict[str, Any], start_response: Callable
    ) -> Iterable[bytes]:
        status, headers, body = self.dispatch(environ)
        start_response(status, headers + [("Content-Length", str(len(body)))])
        return [body]

    def dispatch(self, environ: dict[str, Any]) -> Response:
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "")
        if path in (RECEPTION_PATH, AUTHORIZATION_PATH):
            if method == "GET" and environ.get("QUERY_STRING", "").lower() == "wsdl":
                return self._wsdl(environ, path)
            if method != "POST":
                return _plain("405 Method Not Allowed", "POST only")
            body = _read_body(environ)
            if path == RECEPTION_PATH:
                return self._reception(body)
            return self._authorization(body)
        if path.startswith("/__"):
            return self._control(method, path, environ)
        return _plain("404 Not Found", "not found")

    # -- SOAP services -----------------------------------------------------------

    def _wsdl(self, environ: dict[str, Any], path: str) -> Response:
        reception = path == RECEPTION_PATH
        host = environ.get("HTTP_HOST") or environ.get("SERVER_NAME", "localhost")
        location = f"{environ.get('wsgi.url_scheme', 'http')}://{host}{path}"
        text = _WSDL.format(
            ns=NS_RECEPTION if reception else NS_AUTHORIZATION,
            name="RecepcionComprobantesOffline"
            if reception
            else "AutorizacionComprobantesOffline",
            op="validarComprobante" if reception else "autorizacionComprobante",
            location=location,
        )
        return (
            "200 OK",
            [("Content-Type", "text/xml; charset=utf-8")],
            text.encode("utf-8"),
        )

    def _reception(self, body: bytes) -> Response:
        parsed = self._parse_reception(body)
        key = parsed[1] if parsed[0] is None else ""
        rule = self.state.take_rule(key)
        if rule.scenario == sc.SERVER_ERROR_500:
            return _soap("500 Internal Server Error", _fault())
        if isinstance(parsed[0], bytes):
            response = parsed[0]  # validation failure (DEVUELTA)
        else:
            response = self._register(parsed[1], parsed[2], parsed[3], rule)
        if rule.scenario == sc.TIMEOUT:
            time.sleep(rule.delay)
        return _soap("200 OK", response)

    @staticmethod
    def _parse_reception(body: bytes):
        """Return ``(error_response, ...)`` or ``(None, key, xml, signed)``."""

        def invalid(reason: str, key: str = ""):
            extra = (
                "Se encontró el siguiente error en la estructura del comprobante: "
                + reason
            )
            return _devuelta(key, 35, "DOCUMENTO INVÁLIDO", extra), key

        try:
            envelope = etree.fromstring(body, _PARSER)
        except etree.XMLSyntaxError as exc:
            return invalid(f"request is not well-formed XML: {exc}")
        node = _find(envelope, "xml")
        if node is None or not (node.text or "").strip():
            return invalid("missing xml parameter")
        try:
            xml = base64.b64decode(node.text.strip(), validate=True)
        except (binascii.Error, ValueError):
            return invalid("xml parameter is not valid base64")
        if len(xml) > MAX_DOCUMENT_BYTES:
            return _devuelta("", 26, "TAMAÑO MÁXIMO SUPERADO"), ""
        try:
            doc = etree.fromstring(xml, _PARSER)
        except etree.XMLSyntaxError as exc:
            return invalid(f"document is not well-formed XML: {exc}")
        key_node = _find(doc, "claveAcceso")
        key = (key_node.text or "").strip() if key_node is not None else ""
        if len(key) != 49 or not key.isdigit():
            return invalid("claveAcceso missing or malformed")
        signed = any(
            _local(el) == "Signature" and etree.QName(el).namespace == DSIG
            for el in doc.iter()
        )
        return None, key, xml, signed

    def _register(self, key: str, xml: bytes, signed: bool, rule) -> bytes:
        state = self.state
        with state.lock:
            existing = state.records.get(key)
            if existing is not None:
                if (
                    existing.scenario == sc.PROCESSING_70
                    and existing.queries_seen < existing.queries_needed
                ):
                    return _devuelta(key, 70, "CLAVE DE ACCESO EN PROCESAMIENTO")
                return _devuelta(key, 43, "CLAVE ACCESO REGISTRADA")
            if rule.scenario == sc.RETURNED_35:
                extra = (
                    "Se encontró el siguiente error en la estructura del comprobante: "
                    "cvc-complex-type.2.4.a: Invalid content was found starting with "
                    "element 'totalSinImpuestos'. One of '{fechaEmisionDocSustento}' "
                    "is expected."
                )
                return _devuelta(key, 35, "DOCUMENTO INVÁLIDO", extra)
            state.records[key] = Record(
                xml=xml,
                signed=signed and rule.scenario != sc.NOT_AUTHORIZED_39,
                scenario=rule.scenario,
                queries_needed=rule.queries if rule.scenario == sc.PROCESSING_70 else 0,
            )
            if rule.scenario == sc.RETURNED_43:
                return _devuelta(key, 43, "CLAVE ACCESO REGISTRADA")
            return _reception_response("RECIBIDA")

    def _authorization(self, body: bytes) -> Response:
        key = ""
        try:
            node = _find(etree.fromstring(body, _PARSER), "claveAccesoComprobante")
            key = (node.text or "").strip() if node is not None else ""
        except etree.XMLSyntaxError:
            pass
        rule = self.state.take_rule(key)
        if rule.scenario == sc.SERVER_ERROR_500:
            return _soap("500 Internal Server Error", _fault())
        if rule.scenario == sc.TIMEOUT:
            time.sleep(rule.delay)
        return _soap("200 OK", self._authorization_answer(key))

    def _authorization_answer(self, key: str) -> bytes:
        state = self.state
        with state.lock:
            record = state.records.get(key)
            if record is None:
                return _authorization_response(key)
            voucher = _cdata(record.xml.decode("utf-8", "replace"))
            comprobante = f"<comprobante>{voucher}</comprobante>"
            if not record.signed:
                message = _message(
                    39, "FIRMA INVALIDA", "Firma electrónica no válida", "ERROR"
                )
                return _authorization_response(
                    key,
                    "<autorizacion><estado>NO AUTORIZADO</estado>"
                    f"<fechaAutorizacion>{_now_iso()}</fechaAutorizacion>"
                    f"<ambiente>PRUEBAS</ambiente>{comprobante}"
                    f"<mensajes>{message}</mensajes></autorizacion>",
                )
            if record.queries_seen < record.queries_needed:
                record.queries_seen += 1
                return _authorization_response(
                    key, "<autorizacion><estado>EN PROCESO</estado></autorizacion>"
                )
            warning = _message(
                60,
                "ESTE PROCESO FUE REALIZADO EN EL AMBIENTE DE PRUEBAS",
                None,
                "ADVERTENCIA",
            )
            return _authorization_response(
                key,
                "<autorizacion><estado>AUTORIZADO</estado>"
                f"<numeroAutorizacion>{escape(key)}</numeroAutorizacion>"
                f"<fechaAutorizacion>{_now_iso()}</fechaAutorizacion>"
                f"<ambiente>PRUEBAS</ambiente>{comprobante}"
                f"<mensajes>{warning}</mensajes></autorizacion>",
            )

    # -- control endpoint ---------------------------------------------------------

    def _control(self, method: str, path: str, environ: dict[str, Any]) -> Response:
        if path == "/__scenario":
            if method != "POST":
                return _plain("405 Method Not Allowed", "POST only")
            return self._set_scenarios(_read_body(environ))
        if path == "/__state":
            if method != "GET":
                return _plain("405 Method Not Allowed", "GET only")
            return _json("200 OK", self._snapshot(received=True))
        if path == "/__voucher":
            if method != "POST":
                return _plain("405 Method Not Allowed", "POST only")
            return self._register_voucher(_read_body(environ))
        if path == "/__reset":
            if method != "POST":
                return _plain("405 Method Not Allowed", "POST only")
            self.state.reset()
            return _json("200 OK", {"scenarios": {}})
        return _plain("404 Not Found", "not found")

    def _register_voucher(self, body: bytes) -> Response:
        """Control endpoint: ``{"access_key", "xml", "authorized"?}``."""
        try:
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            key, xml = payload.get("access_key"), payload.get("xml")
            authorized = payload.get("authorized", True)
            if not is_valid_access_key(key):
                raise ValueError("access_key must be a valid access key")
            if not isinstance(xml, str) or not xml.strip():
                raise ValueError("xml must be a non-empty string")
            if not isinstance(authorized, bool):
                raise ValueError("authorized must be a boolean")
        except (ValueError, UnicodeDecodeError) as exc:
            return _json("400 Bad Request", {"error": str(exc)})
        self.state.register_voucher(key, xml.encode("utf-8"), authorized)
        return _json("200 OK", {"registered": key})

    def _set_scenarios(self, body: bytes) -> Response:
        try:
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict) or not payload:
                raise ValueError("body must be a non-empty JSON object")
            rules = {str(k): parse_rule(v) for k, v in payload.items()}
        except (ValueError, UnicodeDecodeError) as exc:
            return _json("400 Bad Request", {"error": str(exc)})
        with self.state.lock:
            self.state.rules.update(rules)
        return _json("200 OK", self._snapshot())

    def _snapshot(self, received: bool = False) -> dict[str, Any]:
        with self.state.lock:
            data: dict[str, Any] = {
                "scenarios": {k: r.as_dict() for k, r in self.state.rules.items()}
            }
            if received:
                data["received"] = sorted(self.state.records)
            return data


def _read_body(environ: dict[str, Any]) -> bytes:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    return environ["wsgi.input"].read(length) if length > 0 else b""


def _plain(status: str, text: str) -> Response:
    return status, [("Content-Type", "text/plain; charset=utf-8")], text.encode("utf-8")


def _soap(status: str, body: bytes) -> Response:
    return status, [("Content-Type", "text/xml; charset=utf-8")], body


def _json(status: str, data: dict[str, Any]) -> Response:
    return (
        status,
        [("Content-Type", "application/json")],
        json.dumps(data).encode("utf-8"),
    )
