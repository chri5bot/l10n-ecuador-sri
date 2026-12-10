"""Clave de acceso (49 digits): build, check digit, parse, validate.

Layout (Ficha técnica v2.34, Tabla 1)::

    ddmmaaaa tipo(2) RUC(13) ambiente(1) estab(3)+pto(3) secuencial(9) código(8)
    tipoEmisión(1) DV(1)
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from typing import Any

from sri_ec.catalogs import DocumentType, EmissionType, Environment

KEY_LENGTH = 49
_MAX_SEQUENTIAL = 999_999_999


def _is_digits(value: Any, length: int | None = None) -> bool:
    return (
        isinstance(value, str)
        and value.isascii()
        and value.isdigit()
        and (length is None or len(value) == length)
    )


def mod11_check_digit(digits: str) -> str:
    """Módulo 11 check digit with weights 2..7 applied from the right.

    A result of 11 becomes 0 and a result of 10 becomes 1 (Ficha técnica 5.2).
    """
    if not _is_digits(digits):
        raise ValueError(
            f"mod 11 input must be a non-empty string of digits: {digits!r}"
        )
    total = sum(int(d) * (2 + i % 6) for i, d in enumerate(reversed(digits)))
    result = 11 - total % 11
    if result == 11:
        return "0"
    if result == 10:
        return "1"
    return str(result)


def _fixed_digits(name: str, value: Any, length: int) -> str:
    if not _is_digits(value, length):
        raise ValueError(f"{name} must be exactly {length} digits: {value!r}")
    return value


def _code(name: str, enum_cls: type, value: Any) -> str:
    raw = value.value if isinstance(value, enum_cls) else value
    if raw not in {member.value for member in enum_cls}:
        raise ValueError(f"{name} is not a valid code: {value!r}")
    return raw


def format_sequential(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"sequential must be an int or a 9-digit string: {value!r}")
    if isinstance(value, int):
        if not 1 <= value <= _MAX_SEQUENTIAL:
            raise ValueError(f"sequential must be between 1 and 999999999: {value!r}")
        return f"{value:09d}"
    _fixed_digits("sequential", value, 9)
    if int(value) == 0:
        raise ValueError(f"sequential must be at least 1: {value!r}")
    return value


def build_access_key(
    issue_date: date,
    doc_type: DocumentType | str,
    ruc: str,
    environment: Environment | str,
    establishment: str,
    emission_point: str,
    sequential: int | str,
    numeric_code: str,
    emission_type: EmissionType | str = "1",
) -> str:
    """Build a 49-digit access key. Every component is validated strictly."""
    if not isinstance(issue_date, date):
        raise ValueError(f"issue_date must be a date: {issue_date!r}")
    parts = (
        issue_date.strftime("%d%m%Y"),
        _code("doc_type", DocumentType, doc_type),
        _fixed_digits("ruc", ruc, 13),
        _code("environment", Environment, environment),
        _fixed_digits("establishment", establishment, 3),
        _fixed_digits("emission_point", emission_point, 3),
        format_sequential(sequential),
        _fixed_digits("numeric_code", numeric_code, 8),
        _code("emission_type", EmissionType, emission_type),
    )
    body = "".join(parts)
    return body + mod11_check_digit(body)


def numeric_code_for(
    ruc: str,
    doc_type: DocumentType | str,
    establishment: str,
    emission_point: str,
    sequential: int | str,
) -> str:
    """Deterministic 8-digit código numérico for a document.

    The SRI leaves the algorithm to the issuer (Ficha técnica 5.2). Deriving it from the
    document identity keeps the access key identical when a document is resent.
    """
    identity = "|".join(
        (
            _fixed_digits("ruc", ruc, 13),
            _code("doc_type", DocumentType, doc_type),
            _fixed_digits("establishment", establishment, 3),
            _fixed_digits("emission_point", emission_point, 3),
            format_sequential(sequential),
        )
    )
    digest = hashlib.sha256(identity.encode("ascii")).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 10**8:08d}"


@dataclass(frozen=True)
class AccessKey:
    """A parsed access key."""

    issue_date: date
    doc_type: DocumentType
    ruc: str
    environment: Environment
    establishment: str
    emission_point: str
    sequential: str
    numeric_code: str
    emission_type: str
    check_digit: str

    @property
    def series(self) -> str:
        return self.establishment + self.emission_point

    def __str__(self) -> str:
        return (
            self.issue_date.strftime("%d%m%Y")
            + self.doc_type.value
            + self.ruc
            + self.environment.value
            + self.series
            + self.sequential
            + self.numeric_code
            + self.emission_type
            + self.check_digit
        )


def parse_access_key(key: str) -> AccessKey:
    """Parse and fully validate a 49-digit access key (raises ``ValueError``)."""
    if not isinstance(key, str):
        raise ValueError(f"access key must be a string: {key!r}")
    if len(key) != KEY_LENGTH:
        raise ValueError(f"access key must have {KEY_LENGTH} digits: {key!r}")
    if not _is_digits(key):
        raise ValueError(f"access key must contain only digits: {key!r}")
    if mod11_check_digit(key[:-1]) != key[-1]:
        raise ValueError(f"access key has an invalid check digit: {key!r}")
    try:
        issue_date = date(int(key[4:8]), int(key[2:4]), int(key[0:2]))
    except ValueError:
        raise ValueError(f"access key has an invalid issue date: {key[:8]!r}") from None
    try:
        doc_type = DocumentType(key[8:10])
    except ValueError:
        raise ValueError(
            f"access key has an unknown document type: {key[8:10]!r}"
        ) from None
    try:
        environment = Environment(key[23])
    except ValueError:
        raise ValueError(
            f"access key has an unknown environment: {key[23]!r}"
        ) from None
    if key[47] not in {e.value for e in EmissionType}:
        raise ValueError(f"access key has an unknown emission type: {key[47]!r}")
    return AccessKey(
        issue_date=issue_date,
        doc_type=doc_type,
        ruc=key[10:23],
        environment=environment,
        establishment=key[24:27],
        emission_point=key[27:30],
        sequential=key[30:39],
        numeric_code=key[39:47],
        emission_type=key[47],
        check_digit=key[48],
    )


def is_valid_access_key(key: Any) -> bool:
    """True when ``key`` is a well-formed access key with a correct check digit."""
    try:
        parse_access_key(key)
    except ValueError:
        return False
    return True
