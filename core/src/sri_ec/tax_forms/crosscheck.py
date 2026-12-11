"""Cross-check the computed forms against the ATS of the same period.

The ATS and the forms are two reports of the same books. A mismatch above the
tolerance (0.01) points at a document booked in one and not in the other, or at a tax
configured differently from what the document says. Findings are typed values, never
exceptions, so an adapter can list them next to the form.

What is compared (and the assumptions behind it):

- Sales: net taxed base (411+412+420+435), IVA (421+422+430+445, the 423/424 rate
  adjustments are left out), 0 % bases (413-418) and not-subject (441) against the ATS
  sales, credit notes subtracting. Reimbursement sales (type 41) have their own
  informative casilleros (434...) and are left out.
- IVA withheld to the taxpayer by customers (609) against ``valorRetIva`` of the sales.
- Purchases: net taxed base, IVA (every IVA casillero, with and without tax credit),
  0 % bases (RISE notes, 518, count as 0 %), not subject (541) and exempt (542).
- IVA withheld to suppliers per percentage (721...731) against ``vat_withheld``.
- Income tax withheld (103) per casillero pair against ``income_withheld``, through the
  retention code map. Payments abroad, whose casillero depends on the tax regime, and
  casilleros the ATS does not carry (302 for employees, banano...) are out of reach of
  the code map and are not compared.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum

from sri_ec.ats import Ats, AtsPurchase, AtsSale

from .catalog_103 import FORM_103, INCOME_CODE_CASILLERO, casillero_for_code
from .engine import FormResult
from .model import CREDIT_NOTE_TYPES, TaxFormError

TOLERANCE = Decimal("0.01")
_CENTS = Decimal("0.01")
_REIMBURSEMENT_SALE = "41"
# Tabla 11 percentage -> casillero of the 104.
_VAT_WITHHELD_CASILLEROS = {
    Decimal("10"): "721",
    Decimal("20"): "723",
    Decimal("30"): "725",
    Decimal("50"): "727",
    Decimal("70"): "729",
    Decimal("100"): "731",
}


class DiscrepancyKind(str, Enum):
    PERIOD = "period"
    SALES_TAXED_BASE = "sales_taxed_base"
    SALES_IVA = "sales_iva"
    SALES_ZERO_BASE = "sales_zero_base"
    SALES_NOT_SUBJECT = "sales_not_subject"
    IVA_WITHHELD_BY_CUSTOMERS = "iva_withheld_by_customers"
    PURCHASES_TAXED_BASE = "purchases_taxed_base"
    PURCHASES_IVA = "purchases_iva"
    PURCHASES_ZERO_BASE = "purchases_zero_base"
    PURCHASES_NOT_SUBJECT = "purchases_not_subject"
    PURCHASES_EXEMPT = "purchases_exempt"
    IVA_WITHHELD = "iva_withheld"
    INCOME_BASE = "income_base"
    INCOME_WITHHELD = "income_withheld"
    UNMAPPED_CODE = "unmapped_code"


@dataclass(frozen=True)
class Discrepancy:
    kind: DiscrepancyKind
    form: str
    casilleros: tuple[str, ...]  # what the form side adds up
    form_value: Decimal
    ats_value: Decimal
    difference: Decimal  # form - ATS
    detail: str = ""


def _cents(value: Decimal) -> Decimal:
    return value.quantize(_CENTS, rounding=ROUND_HALF_UP)


def _compare(
    out: list,
    kind: DiscrepancyKind,
    result: FormResult,
    casilleros: tuple[str, ...],
    ats_value: Decimal,
    tolerance: Decimal,
) -> None:
    form_value = _cents(sum((result.value(c) for c in casilleros), Decimal(0)))
    ats_value = _cents(ats_value)
    difference = form_value - ats_value
    if abs(difference) > tolerance:
        out.append(
            Discrepancy(
                kind, result.form, casilleros, form_value, ats_value, difference
            )
        )


def _signed(rows: Iterable, field: str, credit: tuple[str, ...]) -> Decimal:
    return sum(
        ((-1 if row.doc_type in credit else 1) * getattr(row, field) for row in rows),
        Decimal(0),
    )


def _period_mismatch(result: FormResult, ats: Ats) -> Discrepancy | None:
    if (result.year, result.month) == (ats.year, ats.month):
        return None
    return Discrepancy(
        DiscrepancyKind.PERIOD,
        result.form,
        (),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        f"form {result.year}-{result.month:02}, ATS {ats.year}-{ats.month:02}",
    )


def _check_104(result: FormResult, ats: Ats, tolerance: Decimal) -> list[Discrepancy]:
    out: list[Discrepancy] = []
    sales: list[AtsSale] = [s for s in ats.sales if s.doc_type != _REIMBURSEMENT_SALE]
    purchases: list[AtsPurchase] = list(ats.purchases)
    credit = CREDIT_NOTE_TYPES
    rows = (
        (
            DiscrepancyKind.SALES_TAXED_BASE,
            ("411", "412", "420", "435"),
            sales,
            "base_taxed",
        ),
        (DiscrepancyKind.SALES_IVA, ("421", "422", "430", "445"), sales, "iva"),
        (
            DiscrepancyKind.SALES_ZERO_BASE,
            ("413", "414", "415", "416", "417", "418"),
            sales,
            "base_zero",
        ),
        (DiscrepancyKind.SALES_NOT_SUBJECT, ("441",), sales, "base_not_subject"),
        (DiscrepancyKind.IVA_WITHHELD_BY_CUSTOMERS, ("609",), sales, "valor_ret_iva"),
        (
            DiscrepancyKind.PURCHASES_TAXED_BASE,
            ("510", "511", "533", "550", "512", "513", "514", "515"),
            purchases,
            "base_taxed",
        ),
        (
            DiscrepancyKind.PURCHASES_IVA,
            ("520", "521", "534", "560", "522", "523", "524", "525"),
            purchases,
            "iva",
        ),
        (
            DiscrepancyKind.PURCHASES_ZERO_BASE,
            ("516", "517", "518"),
            purchases,
            "base_zero",
        ),
        (
            DiscrepancyKind.PURCHASES_NOT_SUBJECT,
            ("541",),
            purchases,
            "base_not_subject",
        ),
        (DiscrepancyKind.PURCHASES_EXEMPT, ("542",), purchases, "base_exempt"),
    )
    for kind, casilleros, source, field in rows:
        _compare(
            out, kind, result, casilleros, _signed(source, field, credit), tolerance
        )
    for percentage, casillero in _VAT_WITHHELD_CASILLEROS.items():
        withheld = sum(
            (
                w.amount
                for p in purchases
                for w in p.vat_withheld
                if w.percentage == percentage
            ),
            Decimal(0),
        )
        _compare(
            out, DiscrepancyKind.IVA_WITHHELD, result, (casillero,), withheld, tolerance
        )
    return out


def _check_103(result: FormResult, ats: Ats, tolerance: Decimal) -> list[Discrepancy]:
    out: list[Discrepancy] = []
    base: dict[str, Decimal] = {}
    withheld: dict[str, Decimal] = {}
    unmapped: dict[str, Decimal] = {}
    for bought in ats.purchases:
        for air in bought.income_withheld:
            try:
                key = casillero_for_code(air.code)
            except TaxFormError:
                unmapped[air.code] = unmapped.get(air.code, Decimal(0)) + air.amount
                continue
            base[key] = base.get(key, Decimal(0)) + air.base
            withheld[key] = withheld.get(key, Decimal(0)) + air.amount
    for code, amount in unmapped.items():
        out.append(
            Discrepancy(
                DiscrepancyKind.UNMAPPED_CODE,
                result.form,
                (),
                Decimal(0),
                _cents(amount),
                -_cents(amount),
                code,
            )
        )
    domain = set(INCOME_CODE_CASILLERO.values())
    for group in FORM_103.groups:
        if group.key not in domain:
            continue
        _compare(
            out,
            DiscrepancyKind.INCOME_BASE,
            result,
            (group.net,),
            base.get(group.key, Decimal(0)),
            tolerance,
        )
        if group.tax:
            _compare(
                out,
                DiscrepancyKind.INCOME_WITHHELD,
                result,
                (group.tax,),
                withheld.get(group.key, Decimal(0)),
                tolerance,
            )
    return out


def cross_check(
    form_104: FormResult | None,
    form_103: FormResult | None,
    ats: Ats,
    tolerance: Decimal = TOLERANCE,
) -> list[Discrepancy]:
    """Findings between the forms and the ATS of the same month, possibly none.

    A form of another month than the ATS yields a single ``PERIOD`` finding and is not
    compared further.
    """
    found: list[Discrepancy] = []
    for result, check in ((form_104, _check_104), (form_103, _check_103)):
        if result is None:
            continue
        mismatch = _period_mismatch(result, ats)
        if mismatch:
            found.append(mismatch)
        else:
            found.extend(check(result, ats, tolerance))
    return found
