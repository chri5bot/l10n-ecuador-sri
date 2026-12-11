"""Anexo Transaccional Simplificado (ATS): the monthly XML for the SRI DIMM.

Pure data and a deterministic builder, no host imports. Sources: Ficha Técnica ATS
(07/02/2025), Catálogo ATS (06/08/2026; see ``docs/research/SOURCES.md``) and the
official ``ats.xsd`` bundled in ``sri_ec/xsd``. The XSD fixes the
element order; the ficha and the catálogo fix which values go where.

The caller maps its records to the dataclasses below (documents of the period, already
filtered: voided and unauthorized documents never reach the core) and gets the XML.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from lxml import etree

from sri_ec.catalogs import (
    ATS_PURCHASE_DOC_TYPES,
    ATS_REIMBURSED_DOC_TYPES,
    ATS_REIMBURSEMENT_DOC_TYPES,
    PAYMENT_FORMS,
    SUPPORT_CODE_DOC_TYPES,
    SUPPORT_CODES,
)
from sri_ec.xml._common import fmt_date, fmt_decimal, fmt_money

ZERO = Decimal("0.00")


class AtsError(ValueError):
    """The data cannot be reported in an ATS."""


def ats_text(value: str, *, name: str = "text", minimum: int = 1) -> str:
    """Fold ``value`` to what the schema patterns accept: letters, digits and spaces.

    Accents are removed and any other character becomes a space (the catálogo: "sin
    puntos ni caracteres especiales").
    """
    folded = unicodedata.normalize("NFKD", value or "")
    ascii_only = folded.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9]", " ", ascii_only)).strip()
    if len(cleaned) < minimum:
        raise AtsError(f"{name} needs at least {minimum} letters or digits: {value!r}")
    return cleaned[:500]


def ats_identification(value: str) -> str:
    """A passport or foreign tax id as the schema wants it: letters and digits only,
    at most 13 (the ficha: "ingresar los 13 primeros caracteres")."""
    cleaned = re.sub(r"[^0-9A-Za-z]", "", value or "")[:13]
    if len(cleaned) < 3:
        raise AtsError(f"identification needs 3 to 13 letters or digits: {value!r}")
    return cleaned


def _digits(name: str, value: str, length: int) -> None:
    if not (isinstance(value, str) and value.isascii() and value.isdigit()):
        raise AtsError(f"{name} must be {length} digits: {value!r}")
    if len(value) != length:
        raise AtsError(f"{name} must be {length} digits: {value!r}")


def _money(name: str, value: Decimal) -> None:
    if not isinstance(value, Decimal) or value < 0 or value > MAX_MONEY:
        raise AtsError(f"{name} must be a Decimal from 0 to {MAX_MONEY}: {value!r}")


def _payment_forms(forms: tuple[str, ...]) -> None:
    for form in forms:
        if form not in PAYMENT_FORMS:
            raise AtsError(f"payment form {form!r} is not in Tabla 13")


MAX_MONEY = Decimal("999999999999.99")
# Tabla 4 codes this builder reports in ventas: 18 stands for every sales document
# except credit and debit notes; 41 is the comprobante emitido por reembolso.
SALE_DOC_TYPES = ("04", "05", "18", "41")
CREDIT_NOTE = "04"
REIMBURSEMENT_SALE = "41"
PHYSICAL = "F"
# Tabla 2, venta: RUC, cédula, pasaporte, consumidor final, placa / RAMV / CPN.
SALE_ID_TYPES = ("04", "05", "06", "07", "19")
CONSUMER_FINAL = "9999999999999"
_ID_PATTERN = re.compile(r"[0-9a-zA-Z]{3,13}")


@dataclass(frozen=True)
class AtsSale:
    """One sales document; the builder aggregates them per customer (ficha 2.3)."""

    customer_id_type: str
    customer_id: str
    doc_type: str
    emission: str  # Tabla 20: E electronic, F physical
    establishment: str
    base_taxed: Decimal
    iva: Decimal
    base_zero: Decimal = ZERO
    base_not_subject: Decimal = ZERO
    ice: Decimal = ZERO
    valor_ret_iva: Decimal = ZERO
    valor_ret_renta: Decimal = ZERO
    payment_forms: tuple[str, ...] = ()
    customer_name: str | None = None

    def __post_init__(self) -> None:
        if self.customer_id_type not in SALE_ID_TYPES:
            raise AtsError(f"customer_id_type {self.customer_id_type!r} is not a sale")
        if not _ID_PATTERN.fullmatch(self.customer_id):
            raise AtsError(
                f"customer_id must be 3 to 13 characters: {self.customer_id!r}"
            )
        if (self.customer_id_type == "07") != (self.customer_id == CONSUMER_FINAL):
            raise AtsError("consumidor final (07) is exactly identification 13 nines")
        if self.customer_id_type == "06":
            ats_text(self.customer_name or "", name="customer_name")
        if self.doc_type not in SALE_DOC_TYPES:
            raise AtsError(f"doc_type {self.doc_type!r} is not reported in ventas")
        if self.emission not in ("E", "F"):
            raise AtsError(f"emission must be E or F: {self.emission!r}")
        _digits("establishment", self.establishment, 3)
        for name in (
            "base_taxed",
            "iva",
            "base_zero",
            "base_not_subject",
            "ice",
            "valor_ret_iva",
            "valor_ret_renta",
        ):
            _money(name, getattr(self, name))
        _payment_forms(self.payment_forms)

    @property
    def net(self) -> Decimal:
        """The three bases, negative for a credit note (it reduces the sales)."""
        total = self.base_taxed + self.base_zero + self.base_not_subject
        return -total if self.doc_type == CREDIT_NOTE else total

    @property
    def counted_net(self) -> Decimal:
        """What the document adds to ``totalVentas`` and ``ventasEstab``.

        The catálogo (``totalVentas``: "Solo Facturación Física F") and the DIMM sum
        only physical documents, and never the reimbursement invoice (41): electronic
        documents and type 41 count as zero, credit notes subtract.
        """
        if self.emission != PHYSICAL or self.doc_type == REIMBURSEMENT_SALE:
            return ZERO
        return self.net


# Tabla 2, compra: RUC, cédula, pasaporte / identificación tributaria del exterior.
PURCHASE_ID_TYPES = ("01", "02", "03")
# Tabla 11: IVA withholding percentage -> the field of the compras record.
VAT_FIELDS = {
    Decimal("10"): "valRetBien10",
    Decimal("20"): "valRetServ20",
    Decimal("30"): "valorRetBienes",
    Decimal("50"): "valRetServ50",
    Decimal("70"): "valorRetServicios",
    Decimal("100"): "valRetServ100",
}
PAYMENT_FORM_THRESHOLD = Decimal("1000.00")
MODIFIED_REQUIRED = ("04", "05", "47", "48")
NO_WITHHOLDING = ("04", "47", "48")  # catálogo: a credit note is not withheld
_AUTHORIZATION = re.compile(r"[0-9]{3,49}")


def _sequential(name: str, value: str) -> str:
    if not (isinstance(value, str) and value.isascii() and value.isdigit()):
        raise AtsError(f"{name} must be digits: {value!r}")
    number = int(value)
    if not 1 <= number <= 999_999_999:
        raise AtsError(f"{name} must be 1 to 999999999: {value!r}")
    return str(number)


def _authorization(name: str, value: str) -> None:
    if not _AUTHORIZATION.fullmatch(value or ""):
        raise AtsError(f"{name} must be 3 to 49 digits: {value!r}")


@dataclass(frozen=True)
class AtsVatWithholding:
    """IVA withheld to the supplier at one Tabla 11 percentage."""

    percentage: Decimal
    amount: Decimal

    def __post_init__(self) -> None:
        if self.percentage not in VAT_FIELDS:
            raise AtsError(f"no IVA withholding at {self.percentage}%")
        _money("amount", self.amount)


@dataclass(frozen=True)
class AtsIncomeWithholding:
    """Income tax withheld (``detalleAir``): concept code, base, percentage, amount."""

    code: str
    base: Decimal
    rate: Decimal
    amount: Decimal

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9]{3,5}", self.code):
            raise AtsError(
                f"income withholding code must have 3 to 5 characters: {self.code!r}"
            )
        _money("base", self.base)
        _money("amount", self.amount)
        if not Decimal(0) <= self.rate <= Decimal(100):
            raise AtsError(f"income withholding rate out of range: {self.rate!r}")


@dataclass(frozen=True)
class AtsWithholdingDocument:
    """The comprobante de retención the informant issued for a purchase."""

    establishment: str
    emission_point: str
    sequential: str
    authorization: str
    issue_date: date

    def __post_init__(self) -> None:
        _digits("establishment", self.establishment, 3)
        _digits("emission_point", self.emission_point, 3)
        _sequential("sequential", self.sequential)
        _authorization("authorization", self.authorization)


@dataclass(frozen=True)
class AtsModifiedDocument:
    """The document a credit or debit note modifies."""

    doc_type: str
    establishment: str
    emission_point: str
    sequential: str
    authorization: str

    def __post_init__(self) -> None:
        if self.doc_type not in ATS_PURCHASE_DOC_TYPES:
            raise AtsError(
                f"modified document type {self.doc_type!r} is not in Tabla 4"
            )
        _digits("establishment", self.establishment, 3)
        _digits("emission_point", self.emission_point, 3)
        _sequential("sequential", self.sequential)
        _authorization("authorization", self.authorization)


@dataclass(frozen=True)
class AtsReimbursement:
    """A supplier document paid on behalf of a customer (``reembolso``)."""

    doc_type: str
    supplier_id_type: str
    supplier_id: str
    establishment: str
    emission_point: str
    sequential: str
    issue_date: date
    authorization: str
    base_taxed: Decimal
    iva: Decimal
    base_zero: Decimal = ZERO
    base_not_subject: Decimal = ZERO
    base_exempt: Decimal = ZERO
    ice: Decimal = ZERO

    def __post_init__(self) -> None:
        if self.doc_type not in ATS_REIMBURSED_DOC_TYPES:
            raise AtsError(
                f"reimbursed document type {self.doc_type!r} is not in the catálogo"
            )
        if self.supplier_id_type not in PURCHASE_ID_TYPES:
            raise AtsError(
                f"supplier_id_type {self.supplier_id_type!r} is not a purchase"
            )
        if not _ID_PATTERN.fullmatch(self.supplier_id):
            raise AtsError(
                f"supplier_id must be 3 to 13 characters: {self.supplier_id!r}"
            )
        _digits("establishment", self.establishment, 3)
        _digits("emission_point", self.emission_point, 3)
        _sequential("sequential", self.sequential)
        _authorization("authorization", self.authorization)
        for name in (
            "base_taxed",
            "iva",
            "base_zero",
            "base_not_subject",
            "base_exempt",
            "ice",
        ):
            _money(name, getattr(self, name))
        if self.bases <= 0:
            raise AtsError("a reimbursement needs a base greater than zero")

    @property
    def bases(self) -> Decimal:
        return (
            self.base_taxed + self.base_zero + self.base_not_subject + self.base_exempt
        )


@dataclass(frozen=True)
class AtsPurchase:
    """One purchase document (``detalleCompras``) with its withholding."""

    support_code: str
    supplier_id_type: str
    supplier_id: str
    doc_type: str
    accounting_date: date
    establishment: str
    emission_point: str
    sequential: str
    issue_date: date
    authorization: str
    base_taxed: Decimal
    iva: Decimal
    base_zero: Decimal = ZERO
    base_not_subject: Decimal = ZERO
    base_exempt: Decimal = ZERO
    ice: Decimal = ZERO
    vat_withheld: tuple[AtsVatWithholding, ...] = ()
    income_withheld: tuple[AtsIncomeWithholding, ...] = ()
    withholding: AtsWithholdingDocument | None = None
    payment_forms: tuple[str, ...] = ()
    modified: AtsModifiedDocument | None = None
    reimbursements: tuple[AtsReimbursement, ...] = ()
    supplier_name: str | None = None
    supplier_kind: str = "01"

    def __post_init__(self) -> None:
        if self.support_code not in SUPPORT_CODES:
            raise AtsError(f"support_code {self.support_code!r} is not in Tabla 5")
        if self.supplier_id_type not in PURCHASE_ID_TYPES:
            raise AtsError(
                f"supplier_id_type {self.supplier_id_type!r} is not a purchase"
            )
        if not _ID_PATTERN.fullmatch(self.supplier_id):
            raise AtsError(
                f"supplier_id must be 3 to 13 characters: {self.supplier_id!r}"
            )
        if self.supplier_id_type == "03":
            ats_text(self.supplier_name or "", name="supplier_name")
            if self.supplier_kind not in ("01", "02"):
                raise AtsError(
                    f"supplier_kind must be 01 or 02: {self.supplier_kind!r}"
                )
        if self.doc_type not in ATS_PURCHASE_DOC_TYPES:
            raise AtsError(f"doc_type {self.doc_type!r} is not reported in compras")
        if self.doc_type not in SUPPORT_CODE_DOC_TYPES[self.support_code]:
            raise AtsError(
                f"support_code {self.support_code!r} is not allowed for document "
                f"type {self.doc_type!r} (Tabla 5)"
            )
        _digits("establishment", self.establishment, 3)
        _digits("emission_point", self.emission_point, 3)
        _sequential("sequential", self.sequential)
        _authorization("authorization", self.authorization)
        if self.issue_date > self.accounting_date:
            raise AtsError(
                f"issue date {self.issue_date} is after the accounting date "
                f"{self.accounting_date}"
            )
        for name in (
            "base_taxed",
            "iva",
            "base_zero",
            "base_not_subject",
            "base_exempt",
            "ice",
        ):
            _money(name, getattr(self, name))
        if self.bases <= 0:
            raise AtsError("a purchase needs a base greater than zero")
        self._check_withholding()
        self._check_extras()

    @property
    def bases(self) -> Decimal:
        return (
            self.base_taxed + self.base_zero + self.base_not_subject + self.base_exempt
        )

    def _check_withholding(self) -> None:
        withheld = self.vat_withheld or self.income_withheld
        if self.doc_type in NO_WITHHOLDING and (withheld or self.withholding):
            raise AtsError(f"a document of type {self.doc_type} carries no withholding")
        if withheld and not self.withholding:
            raise AtsError("a withheld purchase needs its withholding document")
        if self.withholding and self.withholding.issue_date < self.accounting_date:
            raise AtsError("the withholding is issued before the purchase is booked")
        percentages = [w.percentage for w in self.vat_withheld]
        if len(set(percentages)) != len(percentages):
            raise AtsError("IVA withholding percentages are repeated")

    def _check_extras(self) -> None:
        _payment_forms(self.payment_forms)
        total = self.bases + self.iva + self.ice
        if (
            total > PAYMENT_FORM_THRESHOLD
            and self.doc_type != "04"
            and not self.payment_forms
        ):
            raise AtsError("a payment form is required above 1000.00")
        if self.doc_type in MODIFIED_REQUIRED and self.modified is None:
            raise AtsError(
                f"a document of type {self.doc_type} needs the modified document"
            )
        is_reimbursement = self.doc_type in ATS_REIMBURSEMENT_DOC_TYPES
        if is_reimbursement != bool(self.reimbursements):
            raise AtsError(
                "reimbursements are required for types 41, 47 and 48 and only for them"
            )
        reimbursed = sum((r.bases for r in self.reimbursements), ZERO)
        if reimbursed > self.bases:
            raise AtsError(
                f"reimbursed bases {reimbursed} exceed the invoice bases {self.bases}"
            )


@dataclass(frozen=True)
class AtsVoided:
    """A numbered document that was annulled and never reached the SRI as a sale.

    The ficha (2.5) excludes the documents "dados de baja" in the SRI portal: those
    never come here.
    """

    doc_type: str
    establishment: str
    emission_point: str
    sequential: str
    authorization: str

    def __post_init__(self) -> None:
        _digits("doc_type", self.doc_type, 2)
        _digits("establishment", self.establishment, 3)
        _digits("emission_point", self.emission_point, 3)
        _sequential("sequential", self.sequential)
        _authorization("authorization", self.authorization)


@dataclass(frozen=True)
class Ats:
    """One month of the informant: the header and the sections that follow."""

    ruc: str
    legal_name: str
    year: int
    month: int
    establishments: tuple[str, ...]
    sales: tuple[AtsSale, ...] = ()
    purchases: tuple[AtsPurchase, ...] = ()
    voided: tuple[AtsVoided, ...] = ()

    def __post_init__(self) -> None:
        _digits("ruc", self.ruc, 13)
        if not self.ruc.endswith("001"):
            raise AtsError(f"ruc must end in 001: {self.ruc!r}")
        ats_text(self.legal_name, name="legal_name", minimum=5)
        if not 2000 <= self.year <= 9999:
            raise AtsError(f"year must be 2000 or later: {self.year!r}")
        if not 1 <= self.month <= 12:
            raise AtsError(f"month must be 1 to 12: {self.month!r}")
        if not self.establishments:
            raise AtsError("establishments needs at least one code")
        for code in self.establishments:
            _digits("establishment", code, 3)
        if len(set(self.establishments)) != len(self.establishments):
            raise AtsError(f"establishments are repeated: {self.establishments!r}")
        for bought in self.purchases:
            if (bought.accounting_date.year, bought.accounting_date.month) != (
                self.year,
                self.month,
            ):
                raise AtsError(
                    f"a purchase is booked on {bought.accounting_date}, outside "
                    f"{self.year}-{self.month:02d}"
                )
        for item in self.sales:
            if item.establishment not in self.establishments:
                raise AtsError(
                    f"a sale belongs to establishment {item.establishment}, which is "
                    f"not in {self.establishments!r}"
                )


def _sub(parent, tag: str, value: str) -> etree._Element:
    node = etree.SubElement(parent, tag)
    node.text = value
    return node


def _sales_rows(iva, sales: tuple[AtsSale, ...]) -> None:
    groups: dict[tuple, list[AtsSale]] = defaultdict(list)
    for item in sales:
        key = (item.customer_id, item.customer_id_type, item.doc_type, item.emission)
        groups[key].append(item)
    if not groups:
        return
    section = etree.SubElement(iva, "ventas")
    for key in sorted(groups):
        items = groups[key]
        first = items[0]
        row = etree.SubElement(section, "detalleVentas")
        _sub(row, "tpIdCliente", first.customer_id_type)
        _sub(row, "idCliente", first.customer_id)
        if first.customer_id_type != "07":
            _sub(row, "parteRelVtas", "NO")
        if first.customer_id_type == "06":
            _sub(row, "tipoCliente", "01")
            _sub(row, "denoCli", ats_text(first.customer_name or "", name="name"))
        _sub(row, "tipoComprobante", first.doc_type)
        _sub(row, "tipoEmision", first.emission)
        _sub(row, "numeroComprobantes", str(len(items)))
        _sub(
            row,
            "baseNoGraIva",
            fmt_money(sum((i.base_not_subject for i in items), ZERO)),
        )
        _sub(row, "baseImponible", fmt_money(sum((i.base_zero for i in items), ZERO)))
        _sub(row, "baseImpGrav", fmt_money(sum((i.base_taxed for i in items), ZERO)))
        _sub(row, "montoIva", fmt_money(sum((i.iva for i in items), ZERO)))
        _sub(row, "montoIce", fmt_money(sum((i.ice for i in items), ZERO)))
        _sub(row, "valorRetIva", fmt_money(sum((i.valor_ret_iva for i in items), ZERO)))
        _sub(
            row,
            "valorRetRenta",
            fmt_money(sum((i.valor_ret_renta for i in items), ZERO)),
        )
        forms = sorted({f for i in items for f in i.payment_forms})
        if forms and first.doc_type != CREDIT_NOTE:
            holder = etree.SubElement(row, "formasDePago")
            for form in forms:
                _sub(holder, "formaPago", form)


def _purchase_row(section, bought: AtsPurchase) -> None:
    row = etree.SubElement(section, "detalleCompras")
    _sub(row, "codSustento", bought.support_code)
    _sub(row, "tpIdProv", bought.supplier_id_type)
    _sub(row, "idProv", bought.supplier_id)
    _sub(row, "tipoComprobante", bought.doc_type)
    if bought.supplier_id_type == "03":
        _sub(row, "tipoProv", bought.supplier_kind)
        _sub(row, "denoProv", ats_text(bought.supplier_name or "", name="name"))
    _sub(row, "parteRel", "NO")
    _sub(row, "fechaRegistro", fmt_date(bought.accounting_date))
    _sub(row, "establecimiento", bought.establishment)
    _sub(row, "puntoEmision", bought.emission_point)
    _sub(row, "secuencial", _sequential("sequential", bought.sequential))
    _sub(row, "fechaEmision", fmt_date(bought.issue_date))
    _sub(row, "autorizacion", bought.authorization)
    _sub(row, "baseNoGraIva", fmt_money(bought.base_not_subject))
    _sub(row, "baseImponible", fmt_money(bought.base_zero))
    _sub(row, "baseImpGrav", fmt_money(bought.base_taxed))
    _sub(row, "baseImpExe", fmt_money(bought.base_exempt))
    _sub(row, "montoIce", fmt_money(bought.ice))
    _sub(row, "montoIva", fmt_money(bought.iva))
    withheld = {w.percentage: w.amount for w in bought.vat_withheld}
    for percentage, tag in VAT_FIELDS.items():
        _sub(row, tag, fmt_money(withheld.get(percentage, ZERO)))
    _sub(
        row,
        "totbasesImpReemb",
        fmt_money(sum((r.bases for r in bought.reimbursements), ZERO)),
    )
    paid = etree.SubElement(row, "pagoExterior")
    _sub(paid, "pagoLocExt", "01")
    _sub(paid, "paisEfecPago", "NA")
    _sub(paid, "aplicConvDobTrib", "NA")
    _sub(paid, "pagExtSujRetNorLeg", "NA")
    if bought.payment_forms:
        forms = etree.SubElement(row, "formasDePago")
        for form in bought.payment_forms:
            _sub(forms, "formaPago", form)
    if bought.income_withheld:
        air = etree.SubElement(row, "air")
        for item in bought.income_withheld:
            detail = etree.SubElement(air, "detalleAir")
            _sub(detail, "codRetAir", item.code)
            _sub(detail, "baseImpAir", fmt_money(item.base))
            _sub(detail, "porcentajeAir", fmt_decimal(item.rate, 2))
            _sub(detail, "valRetAir", fmt_money(item.amount))
    if bought.withholding:
        w = bought.withholding
        _sub(row, "estabRetencion1", w.establishment)
        _sub(row, "ptoEmiRetencion1", w.emission_point)
        _sub(row, "secRetencion1", _sequential("sequential", w.sequential))
        _sub(row, "autRetencion1", w.authorization)
        _sub(row, "fechaEmiRet1", fmt_date(w.issue_date))
    if bought.modified:
        m = bought.modified
        _sub(row, "docModificado", m.doc_type)
        _sub(row, "estabModificado", m.establishment)
        _sub(row, "ptoEmiModificado", m.emission_point)
        _sub(row, "secModificado", _sequential("sequential", m.sequential))
        _sub(row, "autModificado", m.authorization)
    if bought.reimbursements:
        holder = etree.SubElement(row, "reembolsos")
        for item in bought.reimbursements:
            _reimbursement_row(holder, item)


def _reimbursement_row(holder, item: AtsReimbursement) -> None:
    row = etree.SubElement(holder, "reembolso")
    _sub(row, "tipoComprobanteReemb", item.doc_type)
    _sub(row, "tpIdProvReemb", item.supplier_id_type)
    _sub(row, "idProvReemb", item.supplier_id)
    _sub(row, "establecimientoReemb", item.establishment)
    _sub(row, "puntoEmisionReemb", item.emission_point)
    _sub(row, "secuencialReemb", _sequential("sequential", item.sequential))
    _sub(row, "fechaEmisionReemb", fmt_date(item.issue_date))
    _sub(row, "autorizacionReemb", item.authorization)
    _sub(row, "baseImponibleReemb", fmt_money(item.base_zero))
    _sub(row, "baseImpGravReemb", fmt_money(item.base_taxed))
    _sub(row, "baseNoGraIvaReemb", fmt_money(item.base_not_subject))
    _sub(row, "baseImpExeReemb", fmt_money(item.base_exempt))
    _sub(row, "montoIceRemb", fmt_money(item.ice))
    _sub(row, "montoIvaRemb", fmt_money(item.iva))


def build_ats(data: Ats) -> bytes:
    """The ATS XML (UTF-8) in the element order of ``at.xsd``."""
    iva = etree.Element("iva")
    _sub(iva, "TipoIDInformante", "R")
    _sub(iva, "IdInformante", data.ruc)
    _sub(iva, "razonSocial", ats_text(data.legal_name, minimum=5))
    _sub(iva, "Anio", str(data.year))
    _sub(iva, "Mes", f"{data.month:02d}")
    _sub(iva, "numEstabRuc", f"{len(data.establishments):03d}")
    _sub(iva, "totalVentas", fmt_money(sum((s.counted_net for s in data.sales), ZERO)))
    _sub(iva, "codigoOperativo", "IVA")
    if data.purchases:
        section = etree.SubElement(iva, "compras")
        for bought in data.purchases:
            _purchase_row(section, bought)
    _sales_rows(iva, data.sales)
    est = etree.SubElement(iva, "ventasEstablecimiento")
    for code in data.establishments:
        item = etree.SubElement(est, "ventaEst")
        _sub(item, "codEstab", code)
        net = sum((s.counted_net for s in data.sales if s.establishment == code), ZERO)
        _sub(item, "ventasEstab", fmt_money(net))
    if data.voided:
        section = etree.SubElement(iva, "anulados")
        for item in data.voided:
            row = etree.SubElement(section, "detalleAnulados")
            number = _sequential("sequential", item.sequential)
            _sub(row, "tipoComprobante", item.doc_type)
            _sub(row, "establecimiento", item.establishment)
            _sub(row, "puntoEmision", item.emission_point)
            _sub(row, "secuencialInicio", number)
            _sub(row, "secuencialFin", number)
            _sub(row, "autorizacion", item.authorization)
    return etree.tostring(
        iva, encoding="UTF-8", xml_declaration=True, pretty_print=True
    )


def ats_filename(year: int, month: int) -> str:
    """``ATmmaaaa``: the name of the XML and of its zip (ficha 1.2)."""
    return f"AT{month:02d}{year:04d}"


def ats_zip(xml: bytes, year: int, month: int) -> tuple[str, bytes]:
    """``(ATmmaaaa.zip, bytes)``: the only file the DIMM accepts is the zipped XML."""
    stem = ats_filename(year, month)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        info = zipfile.ZipInfo(f"{stem}.xml", date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(info, xml)
    return f"{stem}.zip", buffer.getvalue()
