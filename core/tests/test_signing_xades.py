import base64
import hashlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.serialization import Encoding
from lxml import etree

import certs
from sri_ec.catalogs import DocumentType
from sri_ec.signing import SigningError, SigningIdentity, load_p12, sign_xml, verify_xml
from sri_ec.signing import p12 as p12_module
from sri_ec.signing.xades import SignatureIds, _remove_keeping_tail
from sri_ec.xsd.validate import validate

FIXTURES = Path(__file__).parent / "fixtures" / "xml"
DS = "http://www.w3.org/2000/09/xmldsig#"
ETSI = "http://uri.etsi.org/01903/v1.3.2#"
NS = {"ds": DS, "etsi": ETSI}
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
SIGNING_TIME = datetime(2026, 10, 12, 16, 57, 32, tzinfo=timezone(timedelta(hours=-5)))
GOLDEN = {
    "invoice_1_1_0.xml": (DocumentType.FACTURA, "1.1.0"),
    "invoice_1_0_0.xml": (DocumentType.FACTURA, "1.0.0"),
    "invoice_consumidor_final_1_1_0.xml": (DocumentType.FACTURA, "1.1.0"),
    "credit_note_1_1_0.xml": (DocumentType.NOTA_CREDITO, "1.1.0"),
    "debit_note_1_0_0.xml": (DocumentType.NOTA_DEBITO, "1.0.0"),
    "withholding_2_0_0.xml": (DocumentType.COMPROBANTE_RETENCION, "2.0.0"),
    "purchase_settlement_1_1_0.xml": (DocumentType.LIQUIDACION_COMPRA, "1.1.0"),
    "dispatch_guide_1_1_0.xml": (DocumentType.GUIA_REMISION, "1.1.0"),
}


@pytest.fixture(scope="module")
def pki():
    return certs.Pki.create()


@pytest.fixture(scope="module")
def identity(pki) -> SigningIdentity:
    key, cert = pki.leaf()
    return load_p12(certs.p12(key, cert, [pki.ca_cert]), certs.PASSWORD, now=certs.NOW)


@pytest.fixture(scope="module")
def other_identity(pki) -> SigningIdentity:
    key, cert = pki.leaf(common_name="OTRA PERSONA", serial=77)
    return load_p12(certs.p12(key, cert), certs.PASSWORD, now=certs.NOW)


def golden(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture(scope="module")
def invoice() -> bytes:
    return golden("invoice_1_1_0.xml")


@pytest.fixture(scope="module")
def signed(invoice, identity) -> bytes:
    return sign_xml(invoice, identity, SIGNING_TIME)


@pytest.fixture(scope="module")
def root(signed):
    return etree.fromstring(signed)


@pytest.fixture(scope="module")
def sig(root):
    return root[-1]


def xp(root, path):
    return root.xpath(path, namespaces=NS)


def c14n(node) -> bytes:
    return etree.tostring(node, method="c14n")


def sha1_b64(data: bytes) -> str:
    return base64.b64encode(hashlib.sha1(data).digest()).decode()


def tamper(signed_bytes: bytes, fn) -> bytes:
    root = etree.fromstring(signed_bytes)
    fn(root)
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True)


# --- every golden document ------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_signs_verifies_and_still_validates_against_the_xsd(name, identity):
    original = golden(name)
    result = verify_xml(sign_xml(original, identity, SIGNING_TIME))
    assert result.valid, result.errors
    signed = sign_xml(original, identity, SIGNING_TIME)
    validate(signed, *GOLDEN[name])


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_signing_leaves_the_comprobante_untouched(name, identity):
    original = etree.fromstring(golden(name))
    signed = etree.fromstring(sign_xml(golden(name), identity, SIGNING_TIME))
    sig = signed[-1]
    assert sig.tag == f"{{{DS}}}Signature"
    signed.remove(sig)
    assert c14n(signed) == c14n(original)


# --- structure ------------------------------------------------------------------------


class TestStructure:
    def test_declaration_and_encoding(self, signed):
        assert signed.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
        signed.decode("utf-8")

    def test_signature_is_the_last_child_of_the_root(self, root, sig):
        assert sig.tag == f"{{{DS}}}Signature"
        assert len(xp(root, "ds:Signature")) == 1
        assert root.get("id") == "comprobante"

    def test_namespaces_on_the_signature(self, sig):
        assert sig.nsmap == {"ds": DS, "etsi": ETSI}
        assert re.fullmatch(r"Signature\d+", sig.get("Id"))

    def test_children_order(self, sig):
        assert [etree.QName(c).localname for c in sig] == [
            "SignedInfo",
            "SignatureValue",
            "KeyInfo",
            "Object",
        ]

    def test_signed_info_algorithms(self, sig):
        info = xp(sig, "ds:SignedInfo")[0]
        assert xp(info, "ds:CanonicalizationMethod/@Algorithm") == [C14N]
        assert xp(info, "ds:SignatureMethod/@Algorithm") == [
            "http://www.w3.org/2000/09/xmldsig#rsa-sha1"
        ]
        assert (
            xp(info, "ds:Reference/ds:DigestMethod/@Algorithm")
            == ["http://www.w3.org/2000/09/xmldsig#sha1"] * 3
        )

    def test_three_references(self, root, sig):
        refs = xp(sig, "ds:SignedInfo/ds:Reference")
        assert len(refs) == 3
        props, keyinfo, doc = refs
        assert props.get("Type") == "http://uri.etsi.org/01903#SignedProperties"
        assert props.get("URI") == "#" + xp(sig, "//etsi:SignedProperties/@Id")[0]
        assert keyinfo.get("URI") == "#" + xp(sig, "ds:KeyInfo/@Id")[0]
        assert xp(keyinfo, "ds:Transforms") == []
        assert doc.get("URI") == "#comprobante"
        assert xp(doc, "ds:Transforms/ds:Transform/@Algorithm") == [
            "http://www.w3.org/2000/09/xmldsig#enveloped-signature"
        ]

    def test_every_reference_digest_is_correct(self, root, sig):
        props, keyinfo, doc = xp(sig, "ds:SignedInfo/ds:Reference")
        sp = xp(sig, "//etsi:SignedProperties")[0]
        ki = xp(sig, "ds:KeyInfo")[0]
        assert props.findtext(f"{{{DS}}}DigestValue") == sha1_b64(c14n(sp))
        assert keyinfo.findtext(f"{{{DS}}}DigestValue") == sha1_b64(c14n(ki))
        stripped = etree.fromstring(etree.tostring(root))
        stripped.remove(stripped[-1])
        assert doc.findtext(f"{{{DS}}}DigestValue") == sha1_b64(c14n(stripped))

    def test_signature_value_is_the_rsa_sha1_of_signed_info(self, sig, identity):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        info = xp(sig, "ds:SignedInfo")[0]
        value = base64.b64decode(sig.findtext(f"{{{DS}}}SignatureValue"))
        identity.certificate.public_key().verify(
            value,
            c14n(info),
            padding.PKCS1v15(),
            hashes.SHA1(),
        )

    def test_key_info_has_certificate_and_rsa_key_value(self, sig, identity):
        cert = identity.certificate
        der = cert.public_bytes(Encoding.DER)
        ki = xp(sig, "ds:KeyInfo")[0]
        assert re.fullmatch(r"Certificate\d+", ki.get("Id"))
        assert base64.b64decode(xp(ki, "ds:X509Data/ds:X509Certificate")[0].text) == der
        numbers = cert.public_key().public_numbers()
        modulus = base64.b64decode(
            xp(ki, "ds:KeyValue/ds:RSAKeyValue/ds:Modulus")[0].text
        )
        assert int.from_bytes(modulus, "big") == numbers.n
        assert modulus[0] != 0
        assert xp(ki, "ds:KeyValue/ds:RSAKeyValue/ds:Exponent")[0].text == "AQAB"

    def test_qualifying_properties(self, sig, identity):
        sig_id = sig.get("Id")
        qp = xp(sig, "ds:Object/etsi:QualifyingProperties")[0]
        assert qp.get("Target") == "#" + sig_id
        sp = xp(qp, "etsi:SignedProperties")[0]
        assert sp.get("Id").startswith(sig_id + "-SignedProperties")
        ssp = "etsi:SignedSignatureProperties"
        assert xp(sp, f"{ssp}/etsi:SigningTime")[0].text == "2026-10-12T16:57:32-05:00"
        cert = xp(sp, f"{ssp}/etsi:SigningCertificate/etsi:Cert")[0]
        der = identity.certificate.public_bytes(Encoding.DER)
        assert xp(cert, "etsi:CertDigest/ds:DigestMethod/@Algorithm") == [
            "http://www.w3.org/2000/09/xmldsig#sha1"
        ]
        assert xp(cert, "etsi:CertDigest/ds:DigestValue")[0].text == sha1_b64(der)
        assert xp(cert, "etsi:IssuerSerial/ds:X509IssuerName")[0].text == (
            identity.issuer
        )
        assert xp(cert, "etsi:IssuerSerial/ds:X509SerialNumber")[0].text == "1312833444"

    def test_data_object_format_points_to_the_comprobante_reference(self, sig):
        doc_ref = xp(sig, "ds:SignedInfo/ds:Reference")[2]
        fmt = xp(sig, "//etsi:SignedDataObjectProperties/etsi:DataObjectFormat")[0]
        assert fmt.get("ObjectReference") == "#" + doc_ref.get("Id")
        assert fmt.findtext(f"{{{ETSI}}}MimeType") == "text/xml"

    def test_ids_are_unique_and_resolvable(self, root, sig):
        ids = xp(root, "//@Id")
        assert len(ids) == len(set(ids))
        uris = xp(sig, "ds:SignedInfo/ds:Reference/@URI")
        for uri in uris:
            assert uri.startswith("#")


# --- determinism, time and ids --------------------------------------------------------


class TestDeterminism:
    def test_same_input_and_time_give_identical_bytes(self, invoice, identity, signed):
        assert sign_xml(invoice, identity, SIGNING_TIME) == signed

    def test_a_different_time_changes_the_signature(self, invoice, identity, signed):
        later = SIGNING_TIME + timedelta(seconds=1)
        assert sign_xml(invoice, identity, later) != signed

    def test_injected_ids_are_used(self, invoice, identity):
        ids = SignatureIds(
            signature="Signature1",
            signed_info="Signature-SignedInfo2",
            signature_value="SignatureValue3",
            key_info="Certificate4",
            signed_properties="Signature1-SignedProperties5",
            object="Signature1-Object6",
            reference="Reference-ID-7",
            signed_properties_reference="SignedPropertiesID8",
        )
        root = etree.fromstring(sign_xml(invoice, identity, SIGNING_TIME, ids=ids))
        sig = root[-1]
        assert sig.get("Id") == "Signature1"
        assert xp(sig, "//etsi:SignedProperties/@Id") == [
            "Signature1-SignedProperties5"
        ]
        assert xp(sig, "ds:KeyInfo/@Id") == ["Certificate4"]
        assert xp(sig, "ds:SignedInfo/ds:Reference/@Id")[1] == "Reference-ID-7"
        assert verify_xml(etree.tostring(root)).valid

    def test_utc_time_is_converted_to_ecuador_time(self, invoice, identity):
        utc = datetime(2026, 10, 12, 21, 57, 32, tzinfo=timezone.utc)
        root = etree.fromstring(sign_xml(invoice, identity, utc))
        assert xp(root, "//etsi:SigningTime")[0].text == "2026-10-12T16:57:32-05:00"

    def test_naive_time_is_taken_as_ecuador_time(self, invoice, identity):
        naive = datetime(2026, 10, 12, 16, 57, 32, 999)
        root = etree.fromstring(sign_xml(invoice, identity, naive))
        assert xp(root, "//etsi:SigningTime")[0].text == "2026-10-12T16:57:32-05:00"

    def test_default_time_is_now_in_ecuador(self, invoice, identity):
        root = etree.fromstring(sign_xml(invoice, identity))
        text = xp(root, "//etsi:SigningTime")[0].text
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d-05:00", text)


# --- input handling -------------------------------------------------------------------


class TestSignInput:
    def test_survives_a_parse_serialize_round_trip(self, signed):
        again = etree.tostring(etree.fromstring(signed), encoding="UTF-8")
        assert verify_xml(again).valid

    def test_works_on_compact_xml(self, invoice, identity):
        compact = etree.tostring(
            etree.fromstring(invoice, etree.XMLParser(remove_blank_text=True)),
            encoding="UTF-8",
            xml_declaration=True,
        )
        assert verify_xml(sign_xml(compact, identity, SIGNING_TIME)).valid

    def test_malformed_xml(self, identity):
        with pytest.raises(SigningError, match="well-formed"):
            sign_xml(b"<factura><oops>", identity)

    def test_root_without_comprobante_id(self, identity):
        with pytest.raises(SigningError, match="comprobante"):
            sign_xml(b"<factura id='otro'/>", identity)

    def test_already_signed(self, signed, identity):
        with pytest.raises(SigningError, match="already signed"):
            sign_xml(signed, identity)


# --- verification ---------------------------------------------------------------------


class TestVerify:
    def test_valid_result_exposes_the_signer(self, signed, identity):
        result = verify_xml(signed)
        assert result
        assert result.valid and result.errors == ()
        assert result.certificate == identity.certificate
        assert result.signing_time == SIGNING_TIME

    def test_changing_the_comprobante_invalidates(self, signed):
        def edit(root):
            root.find("infoFactura/importeTotal").text = "1.00"

        result = verify_xml(tamper(signed, edit))
        assert not result
        assert any("comprobante" in e for e in result.errors)

    def test_flipping_a_single_byte_of_the_comprobante_invalidates(self, signed):
        index = signed.index(b"893.21")
        broken = signed[:index] + b"8" + b"9" + b"4" + signed[index + 3 :]
        assert not verify_xml(broken).valid

    def test_changing_the_signing_time_invalidates(self, signed):
        def edit(root):
            xp(root, "//etsi:SigningTime")[0].text = "2026-10-13T00:00:00-05:00"

        result = verify_xml(tamper(signed, edit))
        assert any("SignedProperties" in e for e in result.errors)

    def test_replacing_the_certificate_invalidates(self, signed, other_identity):
        other = base64.b64encode(
            other_identity.certificate.public_bytes(Encoding.DER)
        ).decode()

        def edit(root):
            xp(root, "//ds:X509Certificate")[0].text = other

        assert not verify_xml(tamper(signed, edit)).valid

    def test_signature_by_another_key_is_detected(
        self, invoice, identity, other_identity
    ):
        """Sign with one key while embedding another identity's certificate."""
        forged = SigningIdentity(
            private_key=other_identity.private_key,
            certificate=identity.certificate,
        )
        result = verify_xml(sign_xml(invoice, forged, SIGNING_TIME))
        assert not result
        assert any("SignatureValue" in e for e in result.errors)

    def test_corrupt_signature_value(self, signed):
        def edit(root):
            node = xp(root, "//ds:SignatureValue")[0]
            raw = bytearray(base64.b64decode(node.text))
            raw[0] ^= 0xFF
            node.text = base64.b64encode(bytes(raw)).decode()

        assert any(
            "SignatureValue" in e for e in verify_xml(tamper(signed, edit)).errors
        )

    def test_missing_signature(self, invoice):
        result = verify_xml(invoice)
        assert not result and "no ds:Signature" in result.errors[0]

    def test_signature_not_at_the_end_is_rejected(self, signed):
        def edit(root):
            sig = root[-1]
            root.remove(sig)
            root.insert(0, sig)

        result = verify_xml(tamper(signed, edit))
        assert not result and any("last child" in e for e in result.errors)

    def test_second_signature_is_rejected(self, signed):
        def edit(root):
            root.append(etree.fromstring(etree.tostring(root[-1])))

        assert not verify_xml(tamper(signed, edit)).valid

    def test_comprobante_must_be_covered(self, signed):
        def edit(root):
            info = xp(root, "//ds:SignedInfo")[0]
            info.remove(xp(info, "ds:Reference")[2])

        result = verify_xml(tamper(signed, edit))
        assert any("does not cover" in e for e in result.errors)

    def test_duplicate_ids_are_rejected(self, signed):
        """Signature-wrapping defense: a reference must resolve to one element."""

        def edit(root):
            decoy = etree.SubElement(root.find("infoFactura"), "decoy")
            decoy.set("id", "comprobante")

        result = verify_xml(tamper(signed, edit))
        assert any("exactly one" in e for e in result.errors)

    def test_dangling_reference(self, signed):
        def edit(root):
            xp(root, "//ds:Reference")[1].set("URI", "#nowhere")

        assert any("nowhere" in e for e in verify_xml(tamper(signed, edit)).errors)

    def test_unsupported_algorithms(self, signed):
        def edit(root):
            xp(root, "//ds:SignatureMethod")[0].set("Algorithm", "urn:other")
            xp(root, "//ds:DigestMethod")[0].set("Algorithm", "urn:other")
            xp(root, "//ds:CanonicalizationMethod")[0].set("Algorithm", "urn:other")
            xp(root, "//ds:Transform")[0].set("Algorithm", "urn:other")

        errors = verify_xml(tamper(signed, edit)).errors
        for what in (
            "SignatureMethod",
            "DigestMethod",
            "Canonicalization",
            "transform",
        ):
            assert any(what in e for e in errors), what

    def test_cert_digest_in_signed_properties_must_match(self, signed):
        def edit(root):
            node = xp(root, "//etsi:CertDigest/ds:DigestValue")[0]
            node.text = sha1_b64(b"other")

        errors = verify_xml(tamper(signed, edit)).errors
        assert any("CertDigest" in e for e in errors)

    def test_malformed_xml(self):
        result = verify_xml(b"<a><b>")
        assert not result and "well-formed" in result.errors[0]

    def test_missing_pieces_are_reported_not_raised(self, signed):
        def edit(root):
            sig = root[-1]
            for name in ("SignatureValue", "KeyInfo", "Object"):
                sig.remove(xp(sig, f"ds:{name}")[0])

        result = verify_xml(tamper(signed, edit))
        assert not result and result.errors

    def test_unsupported_reference_uri(self, signed):
        def edit(root):
            xp(root, "//ds:Reference")[1].set("URI", "http://example.com/x")

        errors = verify_xml(tamper(signed, edit)).errors
        assert any("unsupported reference URI" in e for e in errors)

    def test_invalid_embedded_certificate(self, signed):
        def edit(root):
            xp(root, "//ds:X509Certificate")[0].text = "AAAA"

        assert any(
            "X509Certificate" in e for e in verify_xml(tamper(signed, edit)).errors
        )

    def test_rsa_key_value_must_match_the_certificate(self, signed):
        def edit(root):
            xp(root, "//ds:Modulus")[0].text = "AQAB"

        assert any("RSAKeyValue" in e for e in verify_xml(tamper(signed, edit)).errors)

    def test_key_value_is_optional(self, signed):
        def edit(root):
            kv = xp(root, "//ds:KeyValue")[0]
            kv.getparent().remove(kv)

        # KeyInfo is signed, so removing it breaks the digest, but nothing crashes.
        result = verify_xml(tamper(signed, edit))
        assert any("KeyInfo" in e for e in result.errors)

    def test_signing_time_must_be_iso_8601(self, signed):
        def edit(root):
            xp(root, "//etsi:SigningTime")[0].text = "yesterday"

        result = verify_xml(tamper(signed, edit))
        assert any("SigningTime" in e for e in result.errors)
        assert result.signing_time is None

    def test_whitespace_after_the_signature_is_part_of_the_document(self, signed):
        """The enveloped transform removes the Signature node, not its neighbours."""

        def edit(root):
            root[-1].tail = "\n"

        assert not verify_xml(tamper(signed, edit)).valid


class TestRemoveKeepingTail:
    def test_tail_moves_to_the_previous_sibling(self):
        root = etree.fromstring("<r><a/>x<b/>y</r>")
        _remove_keeping_tail(root[1])
        assert etree.tostring(root) == b"<r><a/>xy</r>"

    def test_tail_moves_to_the_parent_text_without_a_previous_sibling(self):
        root = etree.fromstring("<r>x<b/>y</r>")
        _remove_keeping_tail(root[0])
        assert etree.tostring(root) == b"<r>xy</r>"

    def test_no_tail(self):
        root = etree.fromstring("<r><a/><b/></r>")
        _remove_keeping_tail(root[1])
        assert etree.tostring(root) == b"<r><a/></r>"


def test_utcnow_is_timezone_aware():
    assert p12_module._utcnow().utcoffset() == timedelta(0)
