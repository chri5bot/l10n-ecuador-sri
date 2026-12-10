from pathlib import Path

import pytest

SOAP_DIR = Path(__file__).parent / "fixtures" / "soap"
KEY = "0503201201176099992000110010030009900641234567819"


def soap_fixture(name: str) -> bytes:
    return (SOAP_DIR / f"{name}.xml").read_bytes()


def signed_xml(access_key: str = KEY, *, signature: bool = True) -> bytes:
    sig = '<ds:Signature xmlns:ds="http://www.w3.org/2000/09/xmldsig#"/>'
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<factura id="comprobante" version="1.1.0">'
        f"<infoTributaria><claveAcceso>{access_key}</claveAcceso></infoTributaria>"
        f"{sig if signature else ''}</factura>"
    )
    return body.encode("utf-8")


@pytest.fixture
def key():
    return KEY


@pytest.fixture
def make_client():
    def _make(base_url, **kwargs):
        from sri_ec.catalogs import Environment
        from sri_ec.sri_client import SriClient

        kwargs.setdefault("timeout", (2, 2))
        return SriClient(Environment.PRUEBAS, base_url=base_url, **kwargs)

    return _make
