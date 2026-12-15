"""Cross-check our signatures with xmlsec1 (skipped when the CLI is not installed)."""

import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

import certs
from sri_ec.signing import load_p12, sign_xml

XMLSEC1 = shutil.which("xmlsec1")
FIXTURES = Path(__file__).parent / "fixtures" / "xml"
ROOTS = {
    "invoice_1_1_0.xml": "factura",
    "invoice_1_0_0.xml": "factura",
    "credit_note_1_1_0.xml": "notaCredito",
    "debit_note_1_0_0.xml": "notaDebito",
    "purchase_settlement_1_1_0.xml": "liquidacionCompra",
    "dispatch_guide_1_1_0.xml": "guiaRemision",
}

pytestmark = pytest.mark.skipif(XMLSEC1 is None, reason="xmlsec1 is not installed")


@pytest.fixture(scope="module")
def identity():
    pki = certs.Pki.create()
    key, cert = pki.leaf()
    return load_p12(certs.p12(key, cert), certs.PASSWORD, now=certs.NOW)


def verify(path: Path, root: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            XMLSEC1,
            "--verify",
            "--insecure",  # the test CA is not trusted; only the signature is checked
            "--id-attr:id",
            root,
            "--id-attr:Id",
            "http://uri.etsi.org/01903/v1.3.2#:SignedProperties",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("name", sorted(ROOTS))
def test_xmlsec1_accepts_our_signature(name, identity, tmp_path):
    signed = sign_xml((FIXTURES / name).read_bytes(), identity, datetime(2026, 10, 12))
    path = tmp_path / name
    path.write_bytes(signed)
    result = verify(path, ROOTS[name])
    assert result.returncode == 0, result.stderr + result.stdout
    # xmlsec1 1.2 prints "OK", 1.3 prints "Verification status: OK".
    assert re.search(r"^(Verification status: )?OK$", result.stderr, re.MULTILINE)


def test_xmlsec1_rejects_a_tampered_document(identity, tmp_path):
    signed = sign_xml(
        (FIXTURES / "invoice_1_1_0.xml").read_bytes(), identity, datetime(2026, 10, 12)
    )
    path = tmp_path / "bad.xml"
    path.write_bytes(signed.replace(b"893.21", b"893.22"))
    assert verify(path, "factura").returncode != 0


def test_xmlsec1_agrees_that_whitespace_after_the_signature_changes_the_document(
    identity, tmp_path
):
    from lxml import etree

    from sri_ec.signing import verify_xml

    signed = sign_xml(
        (FIXTURES / "invoice_1_1_0.xml").read_bytes(), identity, datetime(2026, 10, 12)
    )
    root = etree.fromstring(signed)
    root[-1].tail = "\n"
    changed = etree.tostring(root, encoding="UTF-8")
    path = tmp_path / "changed.xml"
    path.write_bytes(changed)
    assert not verify_xml(changed).valid
    assert verify(path, "factura").returncode != 0
