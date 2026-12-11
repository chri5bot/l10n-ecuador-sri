"""XAdES-BES enveloped signatures for SRI comprobantes, with lxml and cryptography.

Layout and algorithms follow the Ficha técnica v2.34, section 6 and Annex 14:
inclusive C14N 1.0 (``xml-c14n-20010315``), RSA-SHA1 and SHA1 digests, three references
(SignedProperties, KeyInfo and the ``#comprobante`` element with the enveloped-signature
transform) and the ``ds:Signature`` as the last child of the root.
"""

from __future__ import annotations

import base64
import copy
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding
from lxml import etree

from sri_ec.signing.errors import SigningError
from sri_ec.signing.p12 import SigningIdentity

DS = "http://www.w3.org/2000/09/xmldsig#"
ETSI = "http://uri.etsi.org/01903/v1.3.2#"
NSMAP = {"ds": DS, "etsi": ETSI}
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
RSA_SHA1 = "http://www.w3.org/2000/09/xmldsig#rsa-sha1"
SHA1 = "http://www.w3.org/2000/09/xmldsig#sha1"
ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"
SIGNED_PROPERTIES_TYPE = "http://uri.etsi.org/01903#SignedProperties"
COMPROBANTE_ID = "comprobante"
ECUADOR = timezone(timedelta(hours=-5))


def _q(prefix: str, name: str) -> str:
    return f"{{{NSMAP[prefix]}}}{name}"


# --- primitives -----------------------------------------------------------------------


def _c14n(node: Any) -> bytes:
    """Inclusive C14N 1.0 without comments, including the in-scope namespaces."""
    return etree.tostring(node, method="c14n", exclusive=False, with_comments=False)


def _sha1_b64(data: bytes) -> str:
    return base64.b64encode(hashlib.sha1(data).digest()).decode("ascii")


def _parse(xml_bytes: bytes) -> Any:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        return etree.fromstring(xml_bytes, parser)
    except etree.XMLSyntaxError as exc:
        raise SigningError(f"XML is not well-formed: {exc.msg}") from None


def _serialize(root: Any) -> bytes:
    body = etree.tostring(root, encoding="UTF-8")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + body


def _ecuador_time(value: datetime | None) -> datetime:
    if value is None:
        value = datetime.now(ECUADOR)
    elif value.tzinfo is None:
        value = value.replace(tzinfo=ECUADOR)
    return value.astimezone(ECUADOR).replace(microsecond=0)


# --- ids ------------------------------------------------------------------------------


@dataclass(frozen=True)
class SignatureIds:
    """The ``Id`` attributes of the signature parts (Ficha técnica Annex 14 style)."""

    signature: str
    signed_info: str
    signature_value: str
    key_info: str
    signed_properties: str
    object: str
    reference: str
    signed_properties_reference: str

    @classmethod
    def derive(cls, seed: bytes) -> SignatureIds:
        """Deterministic ids: the same seed always yields the same numbers."""

        def number(label: str) -> str:
            digest = hashlib.sha1(seed + label.encode("ascii")).digest()
            return str(int.from_bytes(digest[:4], "big") % 900_000 + 100_000)

        signature = f"Signature{number('signature')}"
        return cls(
            signature=signature,
            signed_info=f"Signature-SignedInfo{number('signed-info')}",
            signature_value=f"SignatureValue{number('signature-value')}",
            key_info=f"Certificate{number('key-info')}",
            signed_properties=f"{signature}-SignedProperties{number('properties')}",
            object=f"{signature}-Object{number('object')}",
            reference=f"Reference-ID-{number('reference')}",
            signed_properties_reference=f"SignedPropertiesID{number('props-ref')}",
        )


# --- signing --------------------------------------------------------------------------


def _text(parent: Any, tag: str, value: str) -> Any:
    node = etree.SubElement(parent, tag)
    node.text = value
    return node


def _reference(info: Any, uri: str, *, id: str | None = None, type: str | None = None):
    ref = etree.SubElement(info, _q("ds", "Reference"))
    if id:
        ref.set("Id", id)
    if type:
        ref.set("Type", type)
    ref.set("URI", uri)
    return ref


def _digest_children(ref: Any) -> Any:
    etree.SubElement(ref, _q("ds", "DigestMethod")).set("Algorithm", SHA1)
    return etree.SubElement(ref, _q("ds", "DigestValue"))


def _int_b64(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.b64encode(raw).decode("ascii")


def _key_info(sig: Any, cert: x509.Certificate, ids: SignatureIds) -> Any:
    info = etree.SubElement(sig, _q("ds", "KeyInfo"), Id=ids.key_info)
    der = cert.public_bytes(Encoding.DER)
    data = etree.SubElement(info, _q("ds", "X509Data"))
    _text(data, _q("ds", "X509Certificate"), base64.b64encode(der).decode("ascii"))
    numbers = cert.public_key().public_numbers()
    rsa_value = etree.SubElement(
        etree.SubElement(info, _q("ds", "KeyValue")), _q("ds", "RSAKeyValue")
    )
    _text(rsa_value, _q("ds", "Modulus"), _int_b64(numbers.n))
    _text(rsa_value, _q("ds", "Exponent"), _int_b64(numbers.e))
    return info


def _qualifying_properties(
    sig: Any, cert: x509.Certificate, signing_time: datetime, ids: SignatureIds
) -> Any:
    obj = etree.SubElement(sig, _q("ds", "Object"), Id=ids.object)
    qualifying = etree.SubElement(
        obj, _q("etsi", "QualifyingProperties"), Target=f"#{ids.signature}"
    )
    props = etree.SubElement(
        qualifying, _q("etsi", "SignedProperties"), Id=ids.signed_properties
    )
    signed = etree.SubElement(props, _q("etsi", "SignedSignatureProperties"))
    _text(signed, _q("etsi", "SigningTime"), signing_time.isoformat())
    entry = etree.SubElement(
        etree.SubElement(signed, _q("etsi", "SigningCertificate")), _q("etsi", "Cert")
    )
    digest = etree.SubElement(entry, _q("etsi", "CertDigest"))
    etree.SubElement(digest, _q("ds", "DigestMethod")).set("Algorithm", SHA1)
    _text(digest, _q("ds", "DigestValue"), _sha1_b64(cert.public_bytes(Encoding.DER)))
    serial = etree.SubElement(entry, _q("etsi", "IssuerSerial"))
    _text(serial, _q("ds", "X509IssuerName"), cert.issuer.rfc4514_string())
    _text(serial, _q("ds", "X509SerialNumber"), str(cert.serial_number))
    data_objects = etree.SubElement(props, _q("etsi", "SignedDataObjectProperties"))
    fmt = etree.SubElement(
        data_objects,
        _q("etsi", "DataObjectFormat"),
        ObjectReference=f"#{ids.reference}",
    )
    _text(fmt, _q("etsi", "Description"), "contenido comprobante")
    _text(fmt, _q("etsi", "MimeType"), "text/xml")
    return props


def sign_xml(
    xml_bytes: bytes,
    identity: SigningIdentity,
    signing_time: datetime | None = None,
    *,
    ids: SignatureIds | None = None,
) -> bytes:
    """Sign a comprobante (root ``id="comprobante"``) and return the signed XML.

    ``signing_time`` is converted to Ecuador time (-05:00); a naive value is taken as
    Ecuador time already and ``None`` means now. The same input, identity and time
    always produce the same bytes (RSA PKCS#1 v1.5 is deterministic), and ``ids``
    overrides the derived signature ids.
    """
    root = _parse(xml_bytes)
    if root.get("id") != COMPROBANTE_ID:
        raise SigningError('the root element must have id="comprobante"')
    if any(True for _ in root.iter(_q("ds", "Signature"))):
        raise SigningError("the document is already signed")

    cert = identity.certificate
    when = _ecuador_time(signing_time)
    document_digest = _sha1_b64(_c14n(root))
    ids = ids or SignatureIds.derive(f"{document_digest}{when.isoformat()}".encode())

    sig = etree.SubElement(root, _q("ds", "Signature"), nsmap=NSMAP, Id=ids.signature)
    info = etree.SubElement(sig, _q("ds", "SignedInfo"), Id=ids.signed_info)
    etree.SubElement(info, _q("ds", "CanonicalizationMethod")).set("Algorithm", C14N)
    etree.SubElement(info, _q("ds", "SignatureMethod")).set("Algorithm", RSA_SHA1)
    props_ref = _reference(
        info,
        f"#{ids.signed_properties}",
        id=ids.signed_properties_reference,
        type=SIGNED_PROPERTIES_TYPE,
    )
    props_digest = _digest_children(props_ref)
    key_digest = _digest_children(_reference(info, f"#{ids.key_info}"))
    doc_ref = _reference(info, f"#{COMPROBANTE_ID}", id=ids.reference)
    transform = etree.SubElement(
        etree.SubElement(doc_ref, _q("ds", "Transforms")), _q("ds", "Transform")
    )
    transform.set("Algorithm", ENVELOPED)
    doc_digest = _digest_children(doc_ref)
    value = etree.SubElement(sig, _q("ds", "SignatureValue"), Id=ids.signature_value)
    key_info = _key_info(sig, cert, ids)
    props = _qualifying_properties(sig, cert, when, ids)

    props_digest.text = _sha1_b64(_c14n(props))
    key_digest.text = _sha1_b64(_c14n(key_info))
    doc_digest.text = document_digest
    signature = identity.private_key.sign(
        _c14n(info),
        padding.PKCS1v15(),
        hashes.SHA1(),
    )
    value.text = base64.b64encode(signature).decode("ascii")
    return _serialize(root)


# --- verification ---------------------------------------------------------------------


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of :func:`verify_xml`; truthy when the signature is valid."""

    valid: bool
    errors: tuple[str, ...] = ()
    certificate: x509.Certificate | None = None
    signing_time: datetime | None = None

    def __bool__(self) -> bool:
        return self.valid


class _Invalid(Exception):
    """Stops the verification when nothing else can be checked."""


def _remove_keeping_tail(node: Any) -> None:
    """Drop ``node`` but keep the text that follows it (lxml would delete the tail)."""
    parent = node.getparent()
    tail = node.tail
    if tail:
        previous = node.getprevious()
        if previous is not None:
            previous.tail = (previous.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail
    parent.remove(node)


class _Verifier:
    def __init__(self, root: Any) -> None:
        self.root = root
        self.errors: list[str] = []
        self.sig = self._find_signature()

    def _find_signature(self) -> Any:
        found = list(self.root.iter(_q("ds", "Signature")))
        if not found:
            raise _Invalid("no ds:Signature found")
        if len(found) > 1:
            raise _Invalid(f"expected exactly one ds:Signature, found {len(found)}")
        if self.root[-1] is not found[0]:
            raise _Invalid("the ds:Signature must be the last child of the root")
        return found[0]

    def _child(self, parent: Any, path: str) -> Any:
        found = parent.find(path, NSMAP)
        if found is None:
            raise _Invalid(f"missing {path}")
        return found

    # references -------------------------------------------------------------------

    def _resolve(self, tree: Any, uri: str) -> Any:
        if not uri.startswith("#") or len(uri) < 2:
            raise ValueError(f"unsupported reference URI {uri!r}")
        found = tree.xpath("//*[@Id=$v or @id=$v]", v=uri[1:])
        if len(found) != 1:
            raise ValueError(
                f"reference {uri} must resolve to exactly one element, found "
                f"{len(found)}"
            )
        return found[0]

    def _referenced_bytes(self, ref: Any, uri: str) -> bytes:
        enveloped = False
        for transform in ref.findall("ds:Transforms/ds:Transform", NSMAP):
            if transform.get("Algorithm") != ENVELOPED:
                raise ValueError(
                    f"unsupported transform {transform.get('Algorithm')!r} in {uri}"
                )
            enveloped = True
        tree = self.root
        if enveloped:
            tree = copy.deepcopy(self.root)
            _remove_keeping_tail(tree[-1])
        return _c14n(self._resolve(tree, uri))

    def _check_reference(self, ref: Any) -> Any:
        uri = ref.get("URI") or ""
        method = ref.find("ds:DigestMethod", NSMAP)
        if method is None or method.get("Algorithm") != SHA1:
            raise ValueError(f"unsupported DigestMethod in reference {uri}")
        target = self._resolve(self.root, uri)
        label = (
            "the comprobante" if target is self.root else etree.QName(target).localname
        )
        expected = ref.findtext("ds:DigestValue", namespaces=NSMAP)
        if _sha1_b64(self._referenced_bytes(ref, uri)) != (expected or "").strip():
            raise ValueError(f"digest mismatch for {label} (reference {uri})")
        return target

    def check_references(self, info: Any) -> None:
        covered = []
        for ref in info.findall("ds:Reference", NSMAP):
            try:
                covered.append(self._check_reference(ref))
            except ValueError as exc:
                self.errors.append(str(exc))
        kinds = [
            (self.root, "the signature does not cover the comprobante"),
            (
                self.sig.find(".//etsi:SignedProperties", NSMAP),
                "the signature does not cover etsi:SignedProperties",
            ),
            (
                self.sig.find("ds:KeyInfo", NSMAP),
                "the signature does not cover ds:KeyInfo",
            ),
        ]
        for node, message in kinds:
            if node is not None and not any(node is c for c in covered):
                self.errors.append(message)

    # certificate and signature ----------------------------------------------------

    def certificate(self) -> x509.Certificate:
        path = "ds:KeyInfo/ds:X509Data/ds:X509Certificate"
        text = self._child(self.sig, path).text or ""
        try:
            return x509.load_der_x509_certificate(base64.b64decode(text))
        except ValueError:
            raise _Invalid(
                "the embedded X509Certificate is not a valid certificate"
            ) from None

    def check_key_value(self, cert: x509.Certificate) -> None:
        modulus = self.sig.findtext(".//ds:RSAKeyValue/ds:Modulus", namespaces=NSMAP)
        public = cert.public_key()
        if modulus is not None and isinstance(public, rsa.RSAPublicKey):
            number = int.from_bytes(base64.b64decode(modulus), "big")
            if number != public.public_numbers().n:
                self.errors.append("RSAKeyValue does not match the X509Certificate")

    def check_signature_value(self, info: Any, cert: x509.Certificate) -> None:
        method = self._child(info, "ds:SignatureMethod").get("Algorithm")
        c14n = self._child(info, "ds:CanonicalizationMethod").get("Algorithm")
        if method != RSA_SHA1:
            self.errors.append(f"unsupported SignatureMethod {method!r}")
        if c14n != C14N:
            self.errors.append(f"unsupported CanonicalizationMethod {c14n!r}")
        if method != RSA_SHA1 or c14n != C14N:
            return
        text = "".join((self._child(self.sig, "ds:SignatureValue").text or "").split())
        public = cert.public_key()
        try:
            public.verify(  # type: ignore[union-attr]
                base64.b64decode(text),
                _c14n(info),
                padding.PKCS1v15(),
                hashes.SHA1(),
            )
        except (InvalidSignature, ValueError, TypeError):
            self.errors.append(
                "SignatureValue does not match SignedInfo and the embedded certificate"
            )

    def check_qualifying(self, cert: x509.Certificate) -> datetime | None:
        props = self._child(self.sig, "ds:Object/etsi:QualifyingProperties")
        props = self._child(
            props, "etsi:SignedProperties/etsi:SignedSignatureProperties"
        )
        digest = props.findtext(
            "etsi:SigningCertificate/etsi:Cert/etsi:CertDigest/ds:DigestValue",
            namespaces=NSMAP,
        )
        if (digest or "").strip() != _sha1_b64(cert.public_bytes(Encoding.DER)):
            self.errors.append("CertDigest does not match the embedded certificate")
        try:
            return datetime.fromisoformat(
                self._child(props, "etsi:SigningTime").text or ""
            )
        except ValueError:
            self.errors.append("SigningTime is not an ISO 8601 timestamp")
            return None


def verify_xml(signed_bytes: bytes) -> VerificationResult:
    """Recompute every digest and verify the RSA signature with the embedded cert.

    Never raises for a bad document: problems are listed in ``errors``.
    """
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(signed_bytes, parser)
    except etree.XMLSyntaxError as exc:
        return VerificationResult(False, (f"XML is not well-formed: {exc.msg}",))
    cert = None
    when = None
    try:
        verifier = _Verifier(root)
        info = verifier._child(verifier.sig, "ds:SignedInfo")
        verifier.check_references(info)
        cert = verifier.certificate()
        verifier.check_key_value(cert)
        verifier.check_signature_value(info, cert)
        when = verifier.check_qualifying(cert)
        errors = verifier.errors
    except _Invalid as exc:
        errors = [*getattr(locals().get("verifier"), "errors", []), str(exc)]
    return VerificationResult(not errors, tuple(errors), cert, when)
