"""SOAP client for the SRI offline reception and authorization web services."""

from __future__ import annotations

import requests

from ..catalogs import Environment
from . import soap
from .models import AuthorizationResult, ReceptionResult, SriUnavailable

_HOSTS = {
    Environment.PRUEBAS: "https://celcer.sri.gob.ec",
    Environment.PRODUCCION: "https://cel.sri.gob.ec",
}
_BASE_PATH = "/comprobantes-electronicos-ws/"
_RECEPTION = "RecepcionComprobantesOffline"
_AUTHORIZATION = "AutorizacionComprobantesOffline"
_HEADERS = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '""'}


class SriClient:
    """Talks to the SRI (or a fake one) and returns typed results.

    Any network failure, timeout, HTTP error or unparseable answer raises
    :class:`SriUnavailable`; a result object always reflects a real SRI answer.
    """

    def __init__(
        self,
        environment: Environment,
        timeout: tuple[float, float] = (5, 30),
        session: requests.Session | None = None,
        *,
        base_url: str | None = None,
        reception_url: str | None = None,
        authorization_url: str | None = None,
    ):
        root = (base_url.rstrip("/") if base_url else _HOSTS[environment]) + _BASE_PATH
        self.environment = environment
        self.timeout = timeout
        self.session = session or requests.Session()
        self.reception_url = reception_url or root + _RECEPTION
        self.authorization_url = authorization_url or root + _AUTHORIZATION

    def send(self, signed_xml: bytes) -> ReceptionResult:
        body = self._post(self.reception_url, soap.reception_envelope(signed_xml))
        return soap.parse_reception(body)

    def authorize(self, access_key: str) -> AuthorizationResult:
        body = self._post(
            self.authorization_url, soap.authorization_envelope(access_key)
        )
        return soap.parse_authorization(body, access_key)

    def _post(self, url: str, envelope: bytes) -> bytes:
        try:
            response = self.session.post(
                url, data=envelope, headers=_HEADERS, timeout=self.timeout
            )
        except requests.exceptions.Timeout as exc:
            raise SriUnavailable(f"SRI timed out: {exc}", kind="timeout") from exc
        except requests.exceptions.RequestException as exc:
            raise SriUnavailable(f"SRI unreachable: {exc}", kind="connection") from exc
        if response.status_code != 200:
            raise SriUnavailable(
                f"SRI answered HTTP {response.status_code}", kind="http"
            )
        return response.content
