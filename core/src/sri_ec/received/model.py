"""Frozen dataclasses and typed errors for received supplier vouchers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sri_ec.catalogs import DocumentType


class ReceivedVoucherError(ValueError):
    """A received voucher could not be read; never accompanied by a partial result."""


class UnsupportedVoucherError(ReceivedVoucherError):
    """Unknown root element or schema version."""


class MalformedVoucherError(ReceivedVoucherError):
    """Supported voucher whose content is missing, unreadable or inconsistent."""


@dataclass(frozen=True)
class ReceivedTax:
    """One tax of a line: SRI tax code, percentage code, rate, base and amount."""

    code: str
    percentage_code: str
    rate: Decimal | None
    base: Decimal
    amount: Decimal


@dataclass(frozen=True)
class ReceivedLine:
    """One ``detalle`` (a debit note reason becomes a line of quantity 1)."""

    main_code: str | None
    auxiliary_code: str | None
    description: str
    quantity: Decimal
    unit_price: Decimal
    discount: Decimal
    subtotal: Decimal
    taxes: tuple[ReceivedTax, ...] = ()


@dataclass(frozen=True)
class ReceivedTaxTotal:
    """Voucher-level tax total for one (tax code, percentage code)."""

    code: str
    percentage_code: str
    base: Decimal
    amount: Decimal


@dataclass(frozen=True)
class ModifiedDocument:
    """The voucher a credit or debit note modifies."""

    doc_type: DocumentType
    number: str
    issue_date: date


@dataclass(frozen=True)
class ReceivedVoucher:
    """A supplier voucher read from its XML.

    ``discrepancies`` lists the failed cross-checks (empty when consistent).
    """

    doc_type: DocumentType
    version: str
    access_key: str
    issuer_ruc: str
    issuer_name: str
    issuer_trade_name: str | None
    issuer_address: str
    establishment_address: str | None
    establishment: str
    emission_point: str
    sequential: str
    issue_date: date
    buyer_id_type: str | None
    buyer_identification: str
    buyer_name: str
    lines: tuple[ReceivedLine, ...]
    tax_totals: tuple[ReceivedTaxTotal, ...]
    total_without_taxes: Decimal
    total: Decimal
    modified_document: ModifiedDocument | None = None
    authorization_number: str | None = None
    discrepancies: tuple[str, ...] = ()
    iva_refund: Decimal = Decimal(0)

    @property
    def number(self) -> str:
        return f"{self.establishment}-{self.emission_point}-{self.sequential}"

    @property
    def is_consistent(self) -> bool:
        return not self.discrepancies
