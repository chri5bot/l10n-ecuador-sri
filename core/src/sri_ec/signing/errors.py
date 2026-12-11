"""Exceptions raised by the signing package. Messages never contain secrets."""

from __future__ import annotations


class SigningError(ValueError):
    """A document cannot be signed or a signing identity cannot be used."""


class InvalidP12Error(SigningError):
    """The .p12 bundle cannot be read: wrong password, corrupt or without a key."""


class CertificateError(SigningError):
    """The signing certificate or its key is not acceptable for SRI documents."""


class SigningWarning(UserWarning):
    """A non-fatal problem with the signing certificate (e.g. no RUC in the subject)."""
