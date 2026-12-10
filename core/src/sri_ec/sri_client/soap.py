"""Hand-built SOAP 1.1 envelopes and namespace-agnostic response parsing."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

from lxml import etree

from .models import (
    Authorization,
    AuthorizationResult,
    AuthorizationState,
    Message,
    ReceptionResult,
    ReceptionState,
    ReceptionVoucher,
    SriUnavailable,
)

NS_RECEPTION = "http://ec.gob.sri.ws.recepcion"
NS_AUTHORIZATION = "http://ec.gob.sri.ws.autorizacion"
GUAYAQUIL = timezone(timedelta(hours=-5))

_ENVELOPE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
    'xmlns:ec="{ns}"><soapenv:Header/><soapenv:Body>{body}</soapenv:Body>'
    "</soapenv:Envelope>"
)

_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False
)

_AUTH_STATES = {
    "AUTORIZADO": AuthorizationState.AUTORIZADO,
    "NO AUTORIZADO": AuthorizationState.NO_AUTORIZADO,
    # The ficha's own example uses RECHAZADO for a non-authorized voucher.
    "RECHAZADO": AuthorizationState.NO_AUTORIZADO,
    "RECHAZADA": AuthorizationState.NO_AUTORIZADO,
    "EN PROCESO": AuthorizationState.EN_PROCESO,
    "EN PROCESAMIENTO": AuthorizationState.EN_PROCESO,
}


def reception_envelope(signed_xml: bytes) -> bytes:
    payload = base64.b64encode(signed_xml).decode("ascii")
    body = f"<ec:validarComprobante><xml>{payload}</xml></ec:validarComprobante>"
    return _ENVELOPE.format(ns=NS_RECEPTION, body=body).encode("utf-8")


def authorization_envelope(access_key: str) -> bytes:
    key = access_key.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    body = (
        "<ec:autorizacionComprobante>"
        f"<claveAccesoComprobante>{key}</claveAccesoComprobante>"
        "</ec:autorizacionComprobante>"
    )
    return _ENVELOPE.format(ns=NS_AUTHORIZATION, body=body).encode("utf-8")


def _malformed(reason: str) -> SriUnavailable:
    return SriUnavailable(f"Unusable SRI response: {reason}", kind="malformed")


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _children(el, name: str) -> Iterator:
    return (c for c in el if _local(c) == name)


def _first(el, name: str):
    return next(_children(el, name), None)


def _text(el, name: str) -> str | None:
    child = _first(el, name) if el is not None else None
    if child is None or child.text is None:
        return None
    return child.text.strip()


def _find_descendant(root, name: str):
    for el in root.iter():
        if _local(el) == name:
            return el
    return None


def _parse(body: bytes):
    try:
        return etree.fromstring(body, _PARSER)
    except etree.XMLSyntaxError as exc:
        raise _malformed(str(exc)) from exc


def _messages(parent) -> tuple:
    container = _first(parent, "mensajes") if parent is not None else None
    if container is None:
        return ()
    return tuple(
        Message(
            identifier=_text(m, "identificador") or "",
            message=_text(m, "mensaje") or "",
            additional_info=_text(m, "informacionAdicional"),
            type=(_text(m, "tipo") or "ERROR").upper(),
        )
        for m in _children(container, "mensaje")
    )


def parse_reception(body: bytes) -> ReceptionResult:
    root = _parse(body)
    resp = _find_descendant(root, "RespuestaRecepcionComprobante")
    if resp is None:
        raise _malformed("RespuestaRecepcionComprobante not found")
    raw_state = _text(resp, "estado")
    try:
        state = ReceptionState(raw_state)
    except ValueError:
        raise _malformed(f"unknown reception state {raw_state!r}") from None
    container = _first(resp, "comprobantes")
    vouchers = tuple(
        ReceptionVoucher(_text(c, "claveAcceso") or "", _messages(c))
        for c in (_children(container, "comprobante") if container is not None else ())
    )
    return ReceptionResult(state, vouchers)


def _parse_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        raise _malformed(f"bad fechaAutorizacion {raw!r}") from None
    if value.tzinfo is None:
        value = value.replace(tzinfo=GUAYAQUIL)
    return value


def parse_authorization(body: bytes, requested_key: str) -> AuthorizationResult:
    root = _parse(body)
    resp = _find_descendant(root, "RespuestaAutorizacionComprobante")
    if resp is None:
        raise _malformed("RespuestaAutorizacionComprobante not found")
    key = _text(resp, "claveAccesoConsultada") or requested_key
    try:
        count = int(_text(resp, "numeroComprobantes") or "0")
    except ValueError:
        raise _malformed("bad numeroComprobantes") from None
    container = _first(resp, "autorizaciones")
    auths = []
    for node in _children(container, "autorizacion") if container is not None else ():
        raw_state = (_text(node, "estado") or "").upper()
        if raw_state not in _AUTH_STATES:
            raise _malformed(f"unknown authorization state {raw_state!r}")
        auths.append(
            Authorization(
                state=_AUTH_STATES[raw_state],
                authorization_number=_text(node, "numeroAutorizacion"),
                authorized_at=_parse_datetime(_text(node, "fechaAutorizacion")),
                environment=_text(node, "ambiente"),
                voucher_xml=_text(node, "comprobante"),
                messages=_messages(node),
            )
        )
    return AuthorizationResult(key, count, tuple(auths))
