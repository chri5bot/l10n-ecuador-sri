"""XAdES-BES signing for SRI comprobantes."""

from sri_ec.signing.errors import (
    CertificateError,
    InvalidP12Error,
    SigningError,
    SigningWarning,
)
from sri_ec.signing.p12 import SigningIdentity, load_p12
from sri_ec.signing.xades import VerificationResult, sign_xml, verify_xml

__all__ = [
    "CertificateError",
    "InvalidP12Error",
    "SigningError",
    "SigningIdentity",
    "SigningWarning",
    "VerificationResult",
    "load_p12",
    "sign_xml",
    "verify_xml",
]
