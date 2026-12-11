"""The shared "CM SHORT" payment file of Banco Pichincha, Internacional and BGR.

Sources: the payment file guides of the three banks (field order and fixed values,
maximum lengths from Internacional's template). CRLF endings, ASCII output and the file
name are assumptions until a bank accepts a real file.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

ID_TYPES = ("C", "R", "P")  # cédula, RUC, passport
ACCOUNT_TYPES = ("AHO", "CTE")  # savings, checking

_MAX = {"value": 13, "account_number": 20, "reference": 40, "id_number": 14, "name": 41}
# Only the bank code length and the empty-code rule differ between banks.
_CODE_MAX = {"pichincha": 13, "internacional": 13, "bgr": 3}
_BLANK_CODE_OK = {"pichincha"}  # blank means "an account at Pichincha itself"

_STRIP = re.compile(r"[-./\t]")


@dataclass(frozen=True)
class PaymentLine:
    name: str
    id_type: str
    id_number: str
    account_type: str
    account_number: str
    bank_code: str
    amount: Decimal
    reference: str = ""


@dataclass(frozen=True)
class PaymentFileRequest:
    bank: str  # issuing bank: pichincha, internacional or bgr
    lines: tuple[PaymentLine, ...]
    date: date


@dataclass(frozen=True)
class LineError:
    line: int  # 1-based, the contrapartida
    field: str
    reason: str  # English, for logs and tests
    code: str  # stable key adapters translate
    limit: int | None = None  # the maximum length the code refers to, if any


class BankPaymentError(ValueError):
    """The payment file cannot be written; ``errors`` lists every offending line."""

    def __init__(self, errors: list[LineError]):
        self.errors = errors
        super().__init__(
            "; ".join(f"line {e.line}: {e.field}: {e.reason}" for e in errors)
        )


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    # Accents fall off as combining marks; anything still outside ASCII is dropped.
    text = "".join(c for c in text if c.isascii() and not unicodedata.combining(c))
    return " ".join(_STRIP.sub("", text).upper().split())


def _digits(errs, n, field, text, max_len):
    value = _normalise(text)
    if not value.isdigit():
        errs.append(LineError(n, field, "must contain digits only", "not_digits"))
    elif len(value) > max_len:
        errs.append(
            LineError(n, field, f"longer than {max_len} digits", "too_long", max_len)
        )
    return value


def _row(n: int, bank: str, p: PaymentLine, errs: list[LineError]) -> list[str]:
    finite = p.amount.is_finite()
    cents = p.amount * 100 if finite else p.amount
    if not finite or p.amount <= 0 or cents != cents.to_integral_value():
        errs.append(
            LineError(
                n,
                "amount",
                "must be positive with at most 2 decimals",
                "amount_invalid",
            )
        )
        value = ""
    else:
        value = str(int(cents))
        if len(value) > _MAX["value"]:
            errs.append(
                LineError(
                    n,
                    "amount",
                    f"value has more than {_MAX['value']} digits",
                    "value_too_long",
                    _MAX["value"],
                )
            )
    account = _digits(
        errs, n, "account_number", p.account_number, _MAX["account_number"]
    )
    if p.id_type == "P":  # passports carry letters; cédula and RUC are digits
        ident = _normalise(p.id_number)
        if not ident.isalnum() or len(ident) > _MAX["id_number"]:
            errs.append(
                LineError(
                    n,
                    "id_number",
                    f"must be at most {_MAX['id_number']} letters or digits",
                    "passport_invalid",
                    _MAX["id_number"],
                )
            )
    else:
        ident = _digits(errs, n, "id_number", p.id_number, _MAX["id_number"])
    if p.id_type not in ID_TYPES:
        errs.append(
            LineError(n, "id_type", f"unknown ID type {p.id_type!r}", "id_type_unknown")
        )
    if p.account_type not in ACCOUNT_TYPES:
        errs.append(
            LineError(
                n,
                "account_type",
                f"unknown account type {p.account_type!r}",
                "account_type_unknown",
            )
        )
    code = _normalise(p.bank_code)
    if not code and bank not in _BLANK_CODE_OK:
        errs.append(
            LineError(
                n,
                "bank_code",
                "required for a beneficiary at another bank",
                "bank_code_missing",
            )
        )
    elif code and (not code.isdigit() or len(code) > _CODE_MAX[bank]):
        errs.append(
            LineError(
                n,
                "bank_code",
                f"must be at most {_CODE_MAX[bank]} digits",
                "bank_code_invalid",
                _CODE_MAX[bank],
            )
        )
    reference = _normalise(p.reference)[: _MAX["reference"]]
    name = _normalise(p.name)[: _MAX["name"]]
    if not name:
        errs.append(LineError(n, "name", "is empty", "name_empty"))
    return [
        "PA", str(n), "USD", value, "CTA", p.account_type, account, reference,
        p.id_type, ident, name, code,
    ]  # fmt: skip


def write_payment_file(request: PaymentFileRequest) -> bytes:
    """Return the file bytes, or raise ``BankPaymentError`` listing every bad line."""
    if request.bank not in _CODE_MAX:
        raise ValueError(f"unsupported bank {request.bank!r}")
    errs: list[LineError] = []
    rows = [_row(n, request.bank, p, errs) for n, p in enumerate(request.lines, 1)]
    if errs:
        raise BankPaymentError(errs)
    return "\r\n".join("\t".join(r) for r in rows).encode("ascii")


def payment_file_name(bank: str, day: date, sequence: int) -> str:
    return f"PAGOS_{bank.upper()}_{day:%Y%m%d}_{sequence:02d}.txt"
