"""Frozen dataclasses describing SRI documents, with the SRI validation rules.

Money is ``decimal.Decimal``: totals and tax amounts take at most 2 decimals, quantity
and unit price up to 6 (schema versions 1.1.0, Ficha técnica 9.17). Floats are rejected.
Violations raise ``ValueError`` naming the offending field.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sri_ec.access_key import build_access_key, format_sequential, numeric_code_for
from sri_ec.catalogs import (
    ATS_REIMBURSED_DOC_TYPES,
    CARRIER_ID_TYPES,
    CONSUMIDOR_FINAL_ID,
    CONSUMIDOR_FINAL_MAX_TOTAL,
    IVA_RETENTION_PERCENTAGES,
    IVA_TARIFFS,
    PAYMENT_FORMS,
    BuyerIdType,
    DocumentType,
    Environment,
    RetentionTax,
    RimpeLegend,
    SupplierType,
    TaxCode,
    validate_income_withholding,
)

ZERO = Decimal("0.00")
MAX_TEXT = 300
MAX_ADDITIONAL_FIELDS = 15  # Ficha técnica 9.11
_DOC_NUMBER = re.compile(r"\d{3}-\d{3}-\d{9}")
_SUPPORT_NUMBER = re.compile(r"(\d{3})-?(\d{3})-?(\d{9})")
_REIMBURSED_DOC_TYPE = re.compile(r"[0-9]{2,3}")
_AUTHORIZATION = re.compile(r"[0-9]{10,49}")


# --- validation helpers ---------------------------------------------------------------


def _set(obj: Any, name: str, value: Any) -> None:
    object.__setattr__(obj, name, value)


def _text(name: str, value: Any, *, required: bool = True, max_len: int = MAX_TEXT):
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string: {value!r}")
    if len(value) > max_len:
        raise ValueError(f"{name} must have at most {max_len} characters")
    return value


def _decimal(
    name: str, value: Any, *, places: int = 2, positive: bool = False
) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise ValueError(f"{name} must be a Decimal: {value!r}")
    if not value.is_finite():
        raise ValueError(f"{name} must be finite: {value!r}")
    if value.normalize().as_tuple().exponent < -places:
        raise ValueError(f"{name} must have at most {places} decimals: {value}")
    if value < 0 or (positive and value == 0):
        bound = "greater than zero" if positive else "not negative"
        raise ValueError(f"{name} must be {bound}: {value}")
    return value


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def normalize_rate(value: Any) -> Decimal:
    """A withholding percentage as the SRI document carries it: 2 decimals, half up.

    Accepts a ``Decimal``, ``int``, ``str`` or ``float`` (floats go through their
    shortest repr, so 2.675 is 2.68 and not the binary 2.67499...). Every place that
    computes ``withheld_amount`` must normalize the rate first, so the entry, its rows
    and the XML always agree.
    """
    if isinstance(value, bool):
        raise ValueError(f"rate must be a number: {value!r}")
    number = Decimal(repr(value) if isinstance(value, float) else value)
    return number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def withheld_amount(base: Decimal, rate: Decimal) -> Decimal:
    """``base x rate / 100`` rounded half up to cents (valorRetenido)."""
    return _money(base * rate / _ONE_HUNDRED)


def _plain_date(name: str, value: Any) -> date:
    """A ``date``; a ``datetime`` is refused (it is a date subclass, but not a date)."""
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f"{name} must be a date: {value!r}")
    return value


def _digits(name: str, value: Any, length: int) -> str:
    if not (
        isinstance(value, str)
        and value.isascii()
        and value.isdigit()
        and len(value) == length
    ):
        raise ValueError(f"{name} must be exactly {length} digits: {value!r}")
    return value


def _tuple_of(name: str, items: Any, kind: type, *, minimum: int = 0, maximum=None):
    items = tuple(items)
    if len(items) < minimum:
        raise ValueError(f"{name} needs at least {minimum} item(s)")
    if maximum is not None and len(items) > maximum:
        raise ValueError(f"{name} accepts at most {maximum} item(s)")
    if not all(isinstance(i, kind) for i in items):
        raise ValueError(f"{name} items must be {kind.__name__} instances")
    return items


def _check_identification(id_type: BuyerIdType, ident: Any) -> None:
    """Shape of an identification for its Tabla 6 type (buyer or supplier)."""
    if not isinstance(ident, str):
        raise ValueError(f"identification must be a string: {ident!r}")
    is_cf_id = ident == CONSUMIDOR_FINAL_ID
    if id_type is BuyerIdType.CONSUMIDOR_FINAL and not is_cf_id:
        raise ValueError(
            f"consumidor final requires identification {CONSUMIDOR_FINAL_ID}"
        )
    if is_cf_id and id_type is not BuyerIdType.CONSUMIDOR_FINAL:
        raise ValueError(
            f"identification {CONSUMIDOR_FINAL_ID} is only valid with id_type 07"
        )
    expected = {BuyerIdType.RUC: 13, BuyerIdType.CEDULA: 10}.get(id_type)
    if expected is not None:
        if not (ident.isascii() and ident.isdigit() and len(ident) == expected):
            raise ValueError(
                f"identification must be exactly {expected} digits for "
                f"{id_type.name}: {ident!r}"
            )
    elif not 1 <= len(ident) <= 20 or not ident.strip():
        raise ValueError("identification must have 1 to 20 characters")


# --- parties --------------------------------------------------------------------------


@dataclass(frozen=True)
class Issuer:
    """The emitting company (infoTributaria and legends)."""

    ruc: str
    legal_name: str
    main_address: str
    trade_name: str | None = None
    establishment_address: str | None = None
    obligado_contabilidad: bool = False
    contribuyente_especial: str | None = None
    agente_retencion: str | None = None
    rimpe: RimpeLegend | None = None
    provider_ruc: str | None = None  # Annex 26 "RUC Proveedor"

    def __post_init__(self) -> None:
        _digits("ruc", self.ruc, 13)
        _text("legal_name", self.legal_name)
        _text("main_address", self.main_address)
        _text("trade_name", self.trade_name, required=False)
        _text("establishment_address", self.establishment_address, required=False)
        if self.contribuyente_especial is not None:
            value = _text("contribuyente_especial", self.contribuyente_especial)
            if not 3 <= len(value) <= 13:
                raise ValueError("contribuyente_especial must have 3 to 13 characters")
        _text("agente_retencion", self.agente_retencion, required=False)
        if self.provider_ruc is not None:
            _digits("provider_ruc", self.provider_ruc, 13)
        if self.rimpe is not None and not isinstance(self.rimpe, RimpeLegend):
            raise ValueError(f"rimpe must be a RimpeLegend: {self.rimpe!r}")


@dataclass(frozen=True)
class Buyer:
    """The customer / receptor."""

    id_type: BuyerIdType
    identification: str
    name: str
    address: str | None = None
    email: str | None = None
    phone: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id_type, BuyerIdType):
            raise ValueError(f"id_type must be a BuyerIdType: {self.id_type!r}")
        _check_identification(self.id_type, self.identification)
        _text("name", self.name)
        _text("address", self.address, required=False)
        _text("email", self.email, required=False)
        _text("phone", self.phone, required=False)

    @property
    def is_consumidor_final(self) -> bool:
        return self.id_type is BuyerIdType.CONSUMIDOR_FINAL


# --- amounts --------------------------------------------------------------------------


@dataclass(frozen=True)
class TaxDetail:
    """One tax applied to a base: IVA (Tabla 17), ICE or IRBPNR."""

    code: str
    percentage_code: str
    rate: Decimal
    taxable_base: Decimal
    amount: Decimal

    def __post_init__(self) -> None:
        code = self.code.value if isinstance(self.code, TaxCode) else self.code
        if code not in {t.value for t in TaxCode}:
            raise ValueError(f"code is not a valid tax code: {self.code!r}")
        _set(self, "code", code)
        _text("percentage_code", self.percentage_code, max_len=4)
        _decimal("rate", self.rate)
        _decimal("taxable_base", self.taxable_base)
        _decimal("amount", self.amount)
        if code == TaxCode.IVA.value:
            tariff = IVA_TARIFFS.get(self.percentage_code)
            if tariff is None:
                raise ValueError(
                    f"percentage_code is not an IVA tariff: {self.percentage_code!r}"
                )
            if tariff.rate is not None and self.rate != tariff.rate:
                raise ValueError(
                    f"rate {self.rate} does not match IVA code {self.percentage_code} "
                    f"({tariff.rate})"
                )


@dataclass(frozen=True)
class TaxTotal:
    """Taxes of the same code and percentage code, summed (totalImpuesto)."""

    code: str
    percentage_code: str
    taxable_base: Decimal
    amount: Decimal


def _group_taxes(taxes: Any) -> tuple[TaxTotal, ...]:
    groups: dict[tuple[str, str], list[Decimal]] = {}
    for tax in taxes:
        base, amount = groups.setdefault((tax.code, tax.percentage_code), [ZERO, ZERO])
        groups[(tax.code, tax.percentage_code)] = [
            base + tax.taxable_base,
            amount + tax.amount,
        ]
    return tuple(TaxTotal(c, p, b, a) for (c, p), (b, a) in groups.items())


@dataclass(frozen=True)
class InvoiceLine:
    """A detalle line: quantity and unit price take up to 6 decimals (v1.1.0)."""

    main_code: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    taxes: tuple[TaxDetail, ...]
    discount: Decimal = ZERO
    aux_code: str | None = None

    def __post_init__(self) -> None:
        _text("main_code", self.main_code, max_len=25)
        _text("aux_code", self.aux_code, required=False, max_len=25)
        _text("description", self.description)
        _decimal("quantity", self.quantity, places=6, positive=True)
        _decimal("unit_price", self.unit_price, places=6)
        _decimal("discount", self.discount)
        _set(self, "taxes", _tuple_of("taxes", self.taxes, TaxDetail, minimum=1))
        if self.discount > self.gross:
            raise ValueError(
                f"discount {self.discount} exceeds the line amount {self.gross}"
            )

    @property
    def gross(self) -> Decimal:
        return _money(self.quantity * self.unit_price)

    @property
    def net(self) -> Decimal:
        """precioTotalSinImpuesto."""
        return self.gross - self.discount


@dataclass(frozen=True)
class Payment:
    """A payment entry (Tabla 24); ``term`` and ``time_unit`` come together."""

    method: str
    total: Decimal
    term: int | None = None
    time_unit: str | None = None

    def __post_init__(self) -> None:
        if self.method not in PAYMENT_FORMS:
            raise ValueError(f"method is not a valid payment form: {self.method!r}")
        _decimal("total", self.total)
        if (self.term is None) != (self.time_unit is None):
            raise ValueError("term and time_unit must be given together")
        if self.term is not None:
            if isinstance(self.term, bool) or not isinstance(self.term, int):
                raise ValueError(f"term must be an integer: {self.term!r}")
            if self.term < 0:
                raise ValueError(f"term must not be negative: {self.term}")
            _text("time_unit", self.time_unit, max_len=10)


@dataclass(frozen=True)
class AdditionalField:
    """campoAdicional: name attribute and text, both up to 300 characters."""

    name: str
    value: str

    def __post_init__(self) -> None:
        _text("name", self.name)
        _text("value", self.value)


@dataclass(frozen=True)
class DebitMotive:
    """A nota de débito motive: reason and amount without taxes."""

    reason: str
    amount: Decimal

    def __post_init__(self) -> None:
        _text("reason", self.reason)
        _decimal("amount", self.amount)


@dataclass(frozen=True)
class Reimbursement:
    """One supplier document paid on behalf of the customer (reembolsoDetalle).

    Valid on a factura or liquidación de compra whose ``codDocReembolso`` is 41. The
    schema (``reembolsos``) is the source of truth for every field format: the
    authorization number takes 10 to 49 digits, the document type 2 or 3 digits and
    the taxes IVA, ICE or IRBPNR rows.
    """

    supplier_id_type: BuyerIdType
    supplier_identification: str
    supplier_type: SupplierType
    document_type: str
    establishment: str
    emission_point: str
    sequential: str
    issue_date: date
    authorization_number: str
    taxes: tuple[TaxDetail, ...]
    country_code: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.supplier_id_type, BuyerIdType):
            raise ValueError(
                f"supplier_id_type must be a BuyerIdType: {self.supplier_id_type!r}"
            )
        if self.supplier_id_type is BuyerIdType.CONSUMIDOR_FINAL:
            raise ValueError(
                "supplier_id_type cannot be consumidor final: the ATS has no such "
                "supplier (Tabla 2, compra)"
            )
        try:
            _check_identification(self.supplier_id_type, self.supplier_identification)
        except ValueError as error:
            raise ValueError(f"supplier_identification: {error}") from None
        if not isinstance(self.supplier_type, SupplierType):
            raise ValueError(
                f"supplier_type must be a SupplierType: {self.supplier_type!r}"
            )
        if not _REIMBURSED_DOC_TYPE.fullmatch(str(self.document_type)):
            raise ValueError(
                f"document_type must be 2 or 3 digits: {self.document_type!r}"
            )
        if self.document_type not in ATS_REIMBURSED_DOC_TYPES:
            raise ValueError(
                "document_type is not a reimbursable document of the ATS catálogo: "
                f"{self.document_type!r}"
            )
        _digits("establishment", self.establishment, 3)
        _digits("emission_point", self.emission_point, 3)
        _digits("sequential", self.sequential, 9)
        _plain_date("issue_date", self.issue_date)
        if not _AUTHORIZATION.fullmatch(str(self.authorization_number)):
            raise ValueError(
                "authorization_number must be 10 to 49 digits: "
                f"{self.authorization_number!r}"
            )
        if self.country_code is not None:
            _digits("country_code", self.country_code, 3)
        _set(self, "taxes", _tuple_of("taxes", self.taxes, TaxDetail, minimum=1))

    @property
    def taxable_base(self) -> Decimal:
        """Sum of ``baseImponibleReembolso``."""
        return sum((t.taxable_base for t in self.taxes), ZERO)

    @property
    def tax_amount(self) -> Decimal:
        """Sum of ``impuestoReembolso``."""
        return sum((t.amount for t in self.taxes), ZERO)


class _ReimbursementMixin:
    """Reimbursed expenses of a factura or liquidación (codDocReembolso 41)."""

    reimbursements: tuple[Reimbursement, ...]
    issue_date: date

    def _validate_reimbursements(self) -> None:
        items = _tuple_of("reimbursements", self.reimbursements, Reimbursement)
        for item in items:
            if item.issue_date > self.issue_date:
                raise ValueError(
                    "reimbursements: a reimbursed document cannot be issued after "
                    f"the document that reimburses it ({item.issue_date})"
                )
        _set(self, "reimbursements", items)

    @property
    def reimbursement_base(self) -> Decimal:
        """totalBaseImponibleReembolso."""
        return sum((r.taxable_base for r in self.reimbursements), ZERO)

    @property
    def reimbursement_tax(self) -> Decimal:
        """totalImpuestoReembolso."""
        return sum((r.tax_amount for r in self.reimbursements), ZERO)

    @property
    def reimbursement_total(self) -> Decimal:
        """totalComprobantesReembolso: base plus tax of every reimbursed document."""
        return self.reimbursement_base + self.reimbursement_tax


# --- documents ------------------------------------------------------------------------


class _Document:
    """Shared header validation and access key helpers."""

    doc_type: DocumentType
    issuer: Issuer
    buyer: Buyer
    issue_date: date
    establishment: str
    emission_point: str
    sequential: int | str
    additional: tuple[AdditionalField, ...]
    payments: tuple[Payment, ...]
    modified_doc_type: DocumentType
    modified_doc_number: str
    modified_doc_date: date

    def _validate_header(self, *, forbid_consumidor_final: bool = False) -> None:
        self._validate_series()
        if not isinstance(self.buyer, Buyer):
            raise ValueError("buyer must be a Buyer")
        if forbid_consumidor_final and self.buyer.is_consumidor_final:
            raise ValueError(
                "a consumidor final cannot be the receptor of this document: "
                "identify the buyer (RUC, cédula, pasaporte or exterior)"
            )

    def _validate_series(self) -> None:
        """Issuer, date, series and additional fields: what every comprobante has."""
        if not isinstance(self.issuer, Issuer):
            raise ValueError("issuer must be an Issuer")
        _plain_date("issue_date", self.issue_date)
        _digits("establishment", self.establishment, 3)
        _digits("emission_point", self.emission_point, 3)
        _set(self, "sequential", format_sequential(self.sequential))
        additional = _tuple_of(
            "additional",
            self.additional,
            AdditionalField,
            maximum=MAX_ADDITIONAL_FIELDS,
        )
        _set(self, "additional", additional)

    def _validate_reference(self) -> None:
        if not isinstance(self.modified_doc_type, DocumentType):
            raise ValueError(
                f"modified_doc_type must be a DocumentType: {self.modified_doc_type!r}"
            )
        if not (
            isinstance(self.modified_doc_number, str)
            and _DOC_NUMBER.fullmatch(self.modified_doc_number)
        ):
            raise ValueError(
                "modified_doc_number must look like 001-001-000000001: "
                f"{self.modified_doc_number!r}"
            )
        if not isinstance(self.modified_doc_date, date):
            raise ValueError("modified_doc_date must be a date")
        if self.modified_doc_date > self.issue_date:
            raise ValueError("modified_doc_date cannot be after issue_date")

    def _validate_payments(self, total: Decimal) -> None:
        payments = _tuple_of("payments", self.payments, Payment, minimum=1)
        _set(self, "payments", payments)
        paid = sum((p.total for p in payments), ZERO)
        if paid != total:
            raise ValueError(f"payments add up to {paid} but the total is {total}")

    def access_key(
        self,
        environment: Environment | str,
        numeric_code: str | None = None,
    ) -> str:
        """49-digit access key; the código numérico is derived unless provided."""
        series = (self.establishment, self.emission_point, self.sequential)
        ruc = self.issuer.ruc
        code = numeric_code or numeric_code_for(ruc, self.doc_type, *series)
        return build_access_key(
            self.issue_date, self.doc_type, ruc, environment, *series, code
        )


class _LinesMixin:
    """Totals computed from ``lines`` (invoice and credit note)."""

    lines: tuple[InvoiceLine, ...]

    @property
    def total_without_taxes(self) -> Decimal:
        return sum((line.net for line in self.lines), ZERO)

    @property
    def total_discount(self) -> Decimal:
        return sum((line.discount for line in self.lines), ZERO)

    @property
    def tax_totals(self) -> tuple[TaxTotal, ...]:
        return _group_taxes(t for line in self.lines for t in line.taxes)


@dataclass(frozen=True)
class Invoice(_ReimbursementMixin, _LinesMixin, _Document):
    """Factura (codDoc 01)."""

    issuer: Issuer
    buyer: Buyer
    issue_date: date
    establishment: str
    emission_point: str
    sequential: int | str
    lines: tuple[InvoiceLine, ...]
    payments: tuple[Payment, ...]
    tip: Decimal = ZERO
    additional: tuple[AdditionalField, ...] = ()
    currency: str = "DOLAR"
    reimbursements: tuple[Reimbursement, ...] = ()
    doc_type: DocumentType = field(default=DocumentType.FACTURA, init=False)

    def __post_init__(self) -> None:
        self._validate_header()
        _set(self, "lines", _tuple_of("lines", self.lines, InvoiceLine, minimum=1))
        _decimal("tip", self.tip)
        _text("currency", self.currency, max_len=15)
        self._validate_reimbursements()
        total = self.grand_total
        if self.buyer.is_consumidor_final and total > CONSUMIDOR_FINAL_MAX_TOTAL:
            raise ValueError(
                f"total {total} exceeds {CONSUMIDOR_FINAL_MAX_TOTAL} USD: "
                "identify the buyer instead of using consumidor final"
            )
        self._validate_payments(total)

    @property
    def grand_total(self) -> Decimal:
        """importeTotal."""
        taxes = sum((t.amount for t in self.tax_totals), ZERO)
        return self.total_without_taxes + taxes + self.tip


@dataclass(frozen=True)
class CreditNote(_LinesMixin, _Document):
    """Nota de crédito (codDoc 04)."""

    issuer: Issuer
    buyer: Buyer
    issue_date: date
    establishment: str
    emission_point: str
    sequential: int | str
    lines: tuple[InvoiceLine, ...]
    modified_doc_number: str
    modified_doc_date: date
    reason: str
    modified_doc_type: DocumentType = DocumentType.FACTURA
    additional: tuple[AdditionalField, ...] = ()
    doc_type: DocumentType = field(default=DocumentType.NOTA_CREDITO, init=False)

    def __post_init__(self) -> None:
        self._validate_header(forbid_consumidor_final=True)
        _set(self, "lines", _tuple_of("lines", self.lines, InvoiceLine, minimum=1))
        self._validate_reference()
        _text("reason", self.reason)

    @property
    def grand_total(self) -> Decimal:
        """valorModificacion."""
        taxes = sum((t.amount for t in self.tax_totals), ZERO)
        return self.total_without_taxes + taxes


@dataclass(frozen=True)
class DebitNote(_Document):
    """Nota de débito (codDoc 05)."""

    issuer: Issuer
    buyer: Buyer
    issue_date: date
    establishment: str
    emission_point: str
    sequential: int | str
    modified_doc_number: str
    modified_doc_date: date
    motives: tuple[DebitMotive, ...]
    taxes: tuple[TaxDetail, ...]
    payments: tuple[Payment, ...]
    modified_doc_type: DocumentType = DocumentType.FACTURA
    additional: tuple[AdditionalField, ...] = ()
    doc_type: DocumentType = field(default=DocumentType.NOTA_DEBITO, init=False)

    def __post_init__(self) -> None:
        self._validate_header(forbid_consumidor_final=True)
        self._validate_reference()
        _set(
            self, "motives", _tuple_of("motives", self.motives, DebitMotive, minimum=1)
        )
        _set(self, "taxes", _tuple_of("taxes", self.taxes, TaxDetail))
        self._validate_payments(self.grand_total)

    @property
    def total_without_taxes(self) -> Decimal:
        return sum((m.amount for m in self.motives), ZERO)

    @property
    def tax_totals(self) -> tuple[TaxTotal, ...]:
        return _group_taxes(self.taxes)

    @property
    def grand_total(self) -> Decimal:
        """valorTotal."""
        return self.total_without_taxes + sum((t.amount for t in self.tax_totals), ZERO)


# --- liquidación de compra 1.1.0 ------------------------------------------------------


@dataclass(frozen=True)
class PurchaseSettlement(_ReimbursementMixin, _LinesMixin, _Document):
    """Liquidación de compra de bienes y prestación de servicios (codDoc 03).

    The issuer buys from a ``supplier`` who cannot issue a factura. The schema allows
    only IVA (code 2) on a settlement and the ficha disables the consumidor final id.
    """

    issuer: Issuer
    supplier: Buyer
    issue_date: date
    establishment: str
    emission_point: str
    sequential: int | str
    lines: tuple[InvoiceLine, ...]
    payments: tuple[Payment, ...]
    additional: tuple[AdditionalField, ...] = ()
    currency: str = "DOLAR"
    reimbursements: tuple[Reimbursement, ...] = ()
    doc_type: DocumentType = field(default=DocumentType.LIQUIDACION_COMPRA, init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.supplier, Buyer):
            raise ValueError("supplier must be a Buyer")
        self._validate_header(forbid_consumidor_final=True)
        _set(self, "lines", _tuple_of("lines", self.lines, InvoiceLine, minimum=1))
        for line in self.lines:
            for tax in line.taxes:
                if tax.code != TaxCode.IVA.value:
                    raise ValueError(
                        "a liquidación de compra accepts only IVA taxes (code 2): "
                        f"{tax.code!r} on {line.main_code!r}"
                    )
        _text("currency", self.currency, max_len=15)
        self._validate_reimbursements()
        self._validate_payments(self.grand_total)

    @property
    def buyer(self) -> Buyer:  # type: ignore[override]
        """The supplier, under the name the shared header checks use."""
        return self.supplier

    @property
    def grand_total(self) -> Decimal:
        """importeTotal."""
        taxes = sum((t.amount for t in self.tax_totals), ZERO)
        return self.total_without_taxes + taxes


# --- guía de remisión 1.1.0 -----------------------------------------------------------

MAX_ITEM_DETAILS = 3  # detAdicional per detalle (schema)


@dataclass(frozen=True)
class Carrier:
    """The transportista (or the remitente moving its own goods)."""

    id_type: BuyerIdType
    identification: str
    name: str
    rise: str | None = None  # Contribuyente Régimen Simplificado RISE legend

    def __post_init__(self) -> None:
        if self.id_type not in CARRIER_ID_TYPES:
            raise ValueError(
                "id_type must be a RUC, cédula, pasaporte or exterior "
                f"BuyerIdType: {self.id_type!r}"
            )
        # The same checks as any receptor identification.
        Buyer(self.id_type, self.identification, self.name)
        _text("rise", self.rise, required=False, max_len=40)


@dataclass(frozen=True)
class DispatchItem:
    """A guía detalle: goods carried, quantity up to 6 decimals."""

    description: str
    quantity: Decimal
    internal_code: str | None = None
    additional_code: str | None = None
    details: tuple[AdditionalField, ...] = ()

    def __post_init__(self) -> None:
        _text("description", self.description)
        _decimal("quantity", self.quantity, places=6, positive=True)
        _text("internal_code", self.internal_code, required=False, max_len=25)
        _text("additional_code", self.additional_code, required=False, max_len=25)
        _set(
            self,
            "details",
            _tuple_of(
                "details", self.details, AdditionalField, maximum=MAX_ITEM_DETAILS
            ),
        )


@dataclass(frozen=True)
class Recipient:
    """A destinatario with the goods sent to it and, optionally, the sale behind them.

    ``support_doc_*`` describe the comprobante de venta that supports the transfer; the
    code, number and date come together and the authorization number is optional.
    """

    identification: str
    name: str
    address: str
    transfer_reason: str
    items: tuple[DispatchItem, ...]
    customs_document: str | None = None  # docAduaneroUnico
    destination_establishment: str | None = None  # codEstabDestino
    route: str | None = None
    support_doc_code: str | None = None  # codDocSustento (Tabla 3)
    support_doc_number: str | None = None  # "001-002-000000015" or 15 digits
    support_doc_date: date | None = None
    support_authorization: str | None = None

    def __post_init__(self) -> None:
        _text("identification", self.identification, max_len=20)
        _text("name", self.name)
        _text("address", self.address)
        _text("transfer_reason", self.transfer_reason)
        _set(self, "items", _tuple_of("items", self.items, DispatchItem, minimum=1))
        _text("customs_document", self.customs_document, required=False, max_len=20)
        if self.destination_establishment is not None:
            _digits("destination_establishment", self.destination_establishment, 3)
        _text("route", self.route, required=False)
        self._validate_support_document()

    def _validate_support_document(self) -> None:
        required = (
            self.support_doc_code,
            self.support_doc_number,
            self.support_doc_date,
        )
        if self.support_authorization is None and all(v is None for v in required):
            return
        if any(v is None for v in required):
            raise ValueError(
                "a support document needs support_doc_code, support_doc_number and "
                "support_doc_date together (and support_authorization needs them)"
            )
        _digits("support_doc_code", self.support_doc_code, 2)
        match = (
            _SUPPORT_NUMBER.fullmatch(self.support_doc_number)
            if isinstance(self.support_doc_number, str)
            else None
        )
        if match is None:
            raise ValueError(
                "support_doc_number must look like 001-002-000000015 or have 15 "
                f"digits: {self.support_doc_number!r}"
            )
        _set(self, "support_doc_number", "-".join(match.groups()))
        _plain_date("support_doc_date", self.support_doc_date)
        auth = self.support_authorization
        if auth is not None and not (
            isinstance(auth, str)
            and auth.isascii()
            and auth.isdigit()
            and 10 <= len(auth) <= 49
        ):
            raise ValueError(
                f"support_authorization must have 10 to 49 digits: {auth!r}"
            )


@dataclass(frozen=True)
class DispatchGuide(_Document):
    """Guía de remisión (codDoc 06).

    The SRI rejects a guide whose transport starts before the issue date (message 82),
    so the dataclass refuses it too. ``obligado_contabilidad`` and
    ``contribuyente_especial`` come from the issuer.
    """

    issuer: Issuer
    carrier: Carrier
    departure_address: str
    plate: str
    transport_start: date
    transport_end: date
    recipients: tuple[Recipient, ...]
    issue_date: date
    establishment: str
    emission_point: str
    sequential: int | str
    additional: tuple[AdditionalField, ...] = ()
    doc_type: DocumentType = field(default=DocumentType.GUIA_REMISION, init=False)

    def __post_init__(self) -> None:
        self._validate_series()
        if not isinstance(self.carrier, Carrier):
            raise ValueError("carrier must be a Carrier")
        _text("departure_address", self.departure_address)
        _text("plate", self.plate, max_len=20)
        _plain_date("transport_start", self.transport_start)
        _plain_date("transport_end", self.transport_end)
        if self.transport_start < self.issue_date:
            raise ValueError("transport_start cannot be before the issue_date")
        if self.transport_end < self.transport_start:
            raise ValueError("transport_end cannot be before transport_start")
        _set(
            self,
            "recipients",
            _tuple_of("recipients", self.recipients, Recipient, minimum=1),
        )
        for recipient in self.recipients:
            if (
                recipient.support_doc_date is not None
                and recipient.support_doc_date > self.issue_date
            ):
                raise ValueError(
                    f"support_doc_date of {recipient.identification} cannot be "
                    "after the issue_date"
                )


# --- comprobante de retención 2.0.0 ---------------------------------------------------

_RETENTION_CODE = re.compile(r"[0-9A-Za-z]{1,5}")
_ONE_HUNDRED = Decimal("100")


def _choice(name: str, value: Any, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ValueError(f"{name} must be one of {', '.join(allowed)}: {value!r}")
    return value


@dataclass(frozen=True)
class WithheldTax:
    """One retención row: impuesto (Tabla 19), código (Tabla 20), base, rate, amount.

    ``amount`` must equal ``base * rate / 100`` rounded half up to cents. IVA rows must
    use a code of the IVA retention table with its percentage.
    """

    tax: RetentionTax | str
    code: str
    base: Decimal
    rate: Decimal
    amount: Decimal

    def __post_init__(self) -> None:
        try:
            _set(self, "tax", RetentionTax(self.tax))
        except ValueError:
            raise ValueError(
                f"tax must be 1 (renta), 2 (IVA) or 6 (ISD): {self.tax!r}"
            ) from None
        if not (isinstance(self.code, str) and _RETENTION_CODE.fullmatch(self.code)):
            raise ValueError(f"code must have 1 to 5 letters or digits: {self.code!r}")
        _decimal("base", self.base)
        _decimal("rate", self.rate)
        _decimal("amount", self.amount)
        if self.rate > _ONE_HUNDRED:
            raise ValueError(f"rate must be at most 100: {self.rate}")
        if self.tax is RetentionTax.IVA:
            expected_rate = IVA_RETENTION_PERCENTAGES.get(self.code)
            if expected_rate is None:
                raise ValueError(f"unknown IVA retention code: {self.code!r}")
            if self.rate != expected_rate:
                raise ValueError(
                    f"percentage {self.rate} does not match IVA retention code "
                    f"{self.code} ({expected_rate})"
                )
        if self.tax is RetentionTax.RENTA:
            validate_income_withholding(self.code, self.rate)
        expected = withheld_amount(self.base, self.rate)
        if self.amount != expected:
            raise ValueError(
                f"amount {self.amount} does not match base {self.base} x rate "
                f"{self.rate}% ({expected})"
            )


@dataclass(frozen=True)
class SupportingDocument:
    """A docSustento: the purchase document that originates the retenciones.

    Foreign payment fields (``payment_location`` 02) follow Annex 10 of the ficha.
    """

    support_code: str  # codSustento: tax-credit sustento (ATS table 5)
    doc_code: str  # codDocSustento: type of the supporting document (ATS table 4)
    number: str  # numDocSustento, "001-002-000000015" or 15 digits
    issue_date: date
    total_without_taxes: Decimal
    total: Decimal  # importeTotal
    taxes: tuple[TaxDetail, ...]
    withholdings: tuple[WithheldTax, ...]
    payments: tuple[Payment, ...]
    accounting_date: date | None = None
    authorization_number: str | None = None
    payment_location: str = "01"  # 01 local, 02 exterior (ATS table 15)
    regime_type: str | None = None
    payment_country: str | None = None
    double_taxation: str | None = None
    legal_norm_payment: str | None = None
    fiscal_regime_payment: str | None = None

    def __post_init__(self) -> None:
        _digits("support_code", self.support_code, 2)
        if not (
            isinstance(self.doc_code, str)
            and self.doc_code.isascii()
            and self.doc_code.isdigit()
            and 1 <= len(self.doc_code) <= 3
        ):
            raise ValueError(f"doc_code must have 1 to 3 digits: {self.doc_code!r}")
        match = (
            _SUPPORT_NUMBER.fullmatch(self.number)
            if isinstance(self.number, str)
            else None
        )
        if match is None:
            raise ValueError(
                "number must look like 001-002-000000015 or have 15 digits: "
                f"{self.number!r}"
            )
        _set(self, "number", "-".join(match.groups()))
        _plain_date("issue_date", self.issue_date)
        if self.accounting_date is not None:
            _plain_date("accounting_date", self.accounting_date)
        auth = self.authorization_number
        if auth is not None and not (
            isinstance(auth, str)
            and auth.isascii()
            and auth.isdigit()
            and 10 <= len(auth) <= 49
        ):
            raise ValueError(
                f"authorization_number must have 10 to 49 digits: {auth!r}"
            )
        _decimal("total_without_taxes", self.total_without_taxes)
        _decimal("total", self.total)
        _set(self, "taxes", _tuple_of("taxes", self.taxes, TaxDetail, minimum=1))
        _set(
            self,
            "withholdings",
            _tuple_of("withholdings", self.withholdings, WithheldTax, minimum=1),
        )
        _set(self, "payments", _tuple_of("payments", self.payments, Payment, minimum=1))
        expected = self.total_without_taxes + sum((t.amount for t in self.taxes), ZERO)
        if self.total != expected:
            raise ValueError(
                f"total {self.total} must be total_without_taxes plus taxes "
                f"({expected})"
            )
        paid = sum((p.total for p in self.payments), ZERO)
        if paid != self.total:
            raise ValueError(f"payments add up to {paid} but the total is {self.total}")
        if any(p.term is not None for p in self.payments):
            raise ValueError("payments of a retención cannot carry a term")
        for w in self.withholdings:
            if w.base > self.total:
                raise ValueError(
                    f"withheld base {w.base} exceeds the total {self.total}"
                )
        self._validate_payment_location()

    def _validate_payment_location(self) -> None:
        _choice("payment_location", self.payment_location, ("01", "02"))
        extras = {
            "regime_type": self.regime_type,
            "payment_country": self.payment_country,
            "double_taxation": self.double_taxation,
            "legal_norm_payment": self.legal_norm_payment,
            "fiscal_regime_payment": self.fiscal_regime_payment,
        }
        if self.payment_location == "01":
            if any(v is not None for v in extras.values()):
                raise ValueError(
                    "foreign payment fields require payment_location 02: "
                    + ", ".join(k for k, v in extras.items() if v is not None)
                )
            return
        _digits("regime_type", self.regime_type, 2)
        if self.payment_country is not None and not (
            isinstance(self.payment_country, str)
            and self.payment_country.isascii()
            and self.payment_country.isdigit()
            and len(self.payment_country) in (3, 4)
        ):
            raise ValueError(
                f"payment_country must have 3 or 4 digits: {self.payment_country!r}"
            )
        _choice("double_taxation", self.double_taxation, ("SI", "NO"))
        _choice("fiscal_regime_payment", self.fiscal_regime_payment, ("SI", "NO"))
        if self.double_taxation == "NO" or self.legal_norm_payment is not None:
            _choice("legal_norm_payment", self.legal_norm_payment, ("SI", "NO"))

    @property
    def number_digits(self) -> str:
        """numDocSustento as the schema wants it: 15 digits, no dashes."""
        return self.number.replace("-", "")

    @property
    def total_withheld(self) -> Decimal:
        return sum((w.amount for w in self.withholdings), ZERO)


@dataclass(frozen=True)
class Withholding(_Document):
    """Comprobante de retención 2.0.0 (codDoc 07).

    ``subject`` is the supplier being withheld. ``fiscal_period`` is the month the
    withholding belongs to (periodoFiscal); it defaults to the issue month.
    """

    issuer: Issuer
    subject: Buyer
    issue_date: date
    establishment: str
    emission_point: str
    sequential: int | str
    documents: tuple[SupportingDocument, ...]
    fiscal_period: date | None = None
    related_party: bool = False
    subject_type: str | None = None  # tipoSujetoRetenido, required for exterior ids
    additional: tuple[AdditionalField, ...] = ()
    doc_type: DocumentType = field(
        default=DocumentType.COMPROBANTE_RETENCION, init=False
    )

    def __post_init__(self) -> None:
        self._validate_header(forbid_consumidor_final=True)
        issuer = self.issuer
        if issuer.contribuyente_especial and len(issuer.contribuyente_especial) > 5:
            raise ValueError(
                "contribuyente_especial must have at most 5 characters in a retención"
            )
        _set(
            self,
            "documents",
            _tuple_of("documents", self.documents, SupportingDocument, minimum=1),
        )
        period = (
            self.fiscal_period if self.fiscal_period is not None else self.issue_date
        )
        _plain_date("fiscal_period", period)
        _set(self, "fiscal_period", period.replace(day=1))
        if not isinstance(self.related_party, bool):
            raise ValueError(f"related_party must be a bool: {self.related_party!r}")
        if self.subject_type is not None:
            _choice("subject_type", self.subject_type, ("01", "02"))
        elif self.subject.id_type is BuyerIdType.EXTERIOR:
            raise ValueError("subject_type is required for an exterior subject")
        for doc in self.documents:
            if doc.issue_date > self.issue_date:
                raise ValueError(
                    f"issue_date of document {doc.number} cannot be after the "
                    "retención issue_date"
                )

    @property
    def buyer(self) -> Buyer:  # type: ignore[override]
        """The retained subject, under the name the shared header checks use."""
        return self.subject

    @property
    def total_withheld(self) -> Decimal:
        return sum((d.total_withheld for d in self.documents), ZERO)
