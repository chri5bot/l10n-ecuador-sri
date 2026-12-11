"""Load a PKCS#12 (.p12) bundle into a :class:`SigningIdentity`.

Only ``cryptography`` is used. The private key and the password never reach a log,
a message or a ``repr``.
"""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, field
from datetime import datetime, timezone

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from sri_ec.signing.errors import (
    CertificateError,
    InvalidP12Error,
    SigningWarning,
)

MIN_KEY_BITS = 2048  # Ficha técnica 6.8
# A RUC (13 digits ending in 001) or a cédula (10 digits) inside a subject value.
_RUC = re.compile(r"(?<!\d)(\d{10}001)(?!\d)")
_CEDULA = re.compile(r"(?<!\d)(\d{10})(?!\d)")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True, repr=False)
class SigningIdentity:
    """Everything needed to sign: the key, its certificate and the issuing chain."""

    private_key: rsa.RSAPrivateKey = field(repr=False)
    certificate: x509.Certificate
    chain: tuple[x509.Certificate, ...] = ()
    ruc: str | None = None
    warnings: tuple[str, ...] = ()

    @property
    def subject(self) -> str:
        return self.certificate.subject.rfc4514_string()

    @property
    def issuer(self) -> str:
        return self.certificate.issuer.rfc4514_string()

    @property
    def serial_number(self) -> int:
        return self.certificate.serial_number

    @property
    def not_after(self) -> datetime:
        return self.certificate.not_valid_after_utc

    def __repr__(self) -> str:
        return (
            f"SigningIdentity(subject={self.subject!r}, ruc={self.ruc!r}, "
            f"serial={self.serial_number}, not_after={self.not_after.isoformat()}, "
            "private_key=<redacted>)"
        )

    __str__ = __repr__


def _read_bundle(data: bytes, password: str):
    try:
        return pkcs12.load_key_and_certificates(data, password.encode("utf-8"))
    except (ValueError, TypeError):
        # cryptography raises the same ValueError for a bad password and for corrupt
        # or legacy-encrypted (e.g. RC2) bundles; do not echo anything from the input.
        raise InvalidP12Error(
            "could not open the .p12: wrong password, corrupt file or unsupported "
            "encryption"
        ) from None


def _check_validity(cert: x509.Certificate, now: datetime) -> None:
    if cert.not_valid_after_utc < now:
        raise CertificateError(
            f"the signing certificate expired on {cert.not_valid_after_utc:%Y-%m-%d}"
        )
    if cert.not_valid_before_utc > now:
        raise CertificateError(
            "the signing certificate is not valid before "
            f"{cert.not_valid_before_utc:%Y-%m-%d}"
        )


def _check_key_usage(cert: x509.Certificate) -> None:
    try:
        usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        return  # no restriction declared
    if not (usage.digital_signature or usage.content_commitment):
        raise CertificateError(
            "the certificate key usage allows neither digitalSignature nor "
            "nonRepudiation (contentCommitment)"
        )


def extract_ruc(cert: x509.Certificate) -> str | None:
    """RUC (or cédula) found in the certificate subject, if any."""
    values = [
        str(attr.value) for attr in cert.subject if attr.oid == NameOID.SERIAL_NUMBER
    ] + [str(attr.value) for attr in cert.subject if attr.oid != NameOID.SERIAL_NUMBER]
    for pattern in (_RUC, _CEDULA):
        for value in values:
            found = pattern.search(value)
            if found:
                return found.group(1)
    return None


def load_p12(
    data: bytes, password: str, *, now: datetime | None = None
) -> SigningIdentity:
    """Open ``data`` with ``password`` and validate the signing certificate.

    Raises :class:`InvalidP12Error` or :class:`CertificateError`. A missing RUC or a
    key shorter than 2048 bits only emits a :class:`SigningWarning` (also kept in
    ``identity.warnings``).
    """
    key, cert, extra = _read_bundle(data, password)
    if key is None or cert is None:
        raise InvalidP12Error("the .p12 does not contain a private key and certificate")
    if not isinstance(key, rsa.RSAPrivateKey):
        raise CertificateError("the signing key must be RSA (RSA-SHA1 signatures)")
    _check_validity(cert, now or _utcnow())
    _check_key_usage(cert)

    notes: list[str] = []
    if key.key_size < MIN_KEY_BITS:
        notes.append(f"the RSA key has {key.key_size} bits; the SRI expects 2048")
    ruc = extract_ruc(cert)
    if ruc is None:
        notes.append("no RUC or cédula found in the certificate subject")
    for note in notes:
        warnings.warn(note, SigningWarning, stacklevel=2)
    return SigningIdentity(
        private_key=key,
        certificate=cert,
        chain=tuple(extra or ()),
        ruc=ruc,
        warnings=tuple(notes),
    )
