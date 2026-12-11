"""Form 103 (retenciones en la fuente del impuesto a la renta) catalog.

Rows come from Table 1 of the SRI guide "Elaboración archivo XML o JSON ...
Retenciones en la Fuente"; every payment row is a pair (base imponible, valor
retenido), some only a base, the banano rows also a number of boxes (typed in).
The 2026 filing guide describes a few casilleros that Table 1 does not list
yet (``NO_CONCEPT_YET``): they are in the catalog without a concept number.

The official SRI Excel form for retentions (formulario 103)
prints 499 = 399 + 498 (``FORM-103 R123``) and 902 = 499 - 898 before November 2025.
The subtotals 349, 399, 497 and 498 are sums by the labels of Table 1; no SRI document
states them, so they are marked inferred. From November 2025 the form has the
compensation row 500 (typed in) and 501 = 499 - 500, and 902 = 501 - 898; those two
formulas are inferred from the labels. The rebate rows 3901/3904/3903/3991/3994/3993
are not in the catalog. Other payment rows (890 ... 999) are typed in.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from .model import (
    Casillero,
    FormCatalog,
    Kind,
    LineGroup,
    Source,
    TaxFormError,
    TaxFormLine,
)
from .table1_103 import TABLE_1

_COMPENSATION_FROM = date(2025, 11, 1)  # rows 500/501 appear in the November 2025 sheet
_RATE_3_FROM = date(2026, 6, 1)  # 3440: "Aplicables el 3%" from the June 2026 sheet
_RATE_2_75 = "Aplicables el 2,75%"
_RATE_3 = "Aplicables el 3% (Incluye pago utilidades a extrabajadores)"
_RATE_CASILLEROS = ("3440", "3940")
_ONE_DAY = timedelta(days=1)

_BASE = " - Base imponible"
_WITHHELD = " - Valor retenido"
_BOXES = " - No. de cajas facturadas"
_FOREIGN_FROM = "402"  # "Por pagos a no residentes" starts here

# Casilleros the 2026 filing guide (Guia_formulario_103) describes and Table 1 lacks:
# (code, label). 3030/3121/3140 (+ their retained half) are also Odoo Community tags.
_EXTRAS = (
    ("3030", "Servicios profesionales prestados por sociedades residentes" + _BASE),
    ("3530", "Servicios profesionales prestados por sociedades residentes" + _WITHHELD),
    (
        "3121",
        "Compras al comercializador de bienes de origen agrícola, avícola, pecuario, "
        "apícola, cunícola, bioacuático, forestal y carnes en estado natural" + _BASE,
    ),
    (
        "3621",
        "Compras al comercializador de bienes de origen agrícola, avícola, pecuario, "
        "apícola, cunícola, bioacuático, forestal y carnes en estado natural"
        + _WITHHELD,
    ),
    (
        "3140",
        "Comisiones pagadas a sociedades residentes y establecimientos permanentes"
        + _BASE,
    ),
    (
        "3640",
        "Comisiones pagadas a sociedades residentes y establecimientos permanentes"
        + _WITHHELD,
    ),
    (
        "3430",
        "Actividades de construcción de obra material inmueble, urbanización, "
        "lotización o actividades similares" + _BASE,
    ),
    (
        "3450",
        "Actividades de construcción de obra material inmueble, urbanización, "
        "lotización o actividades similares" + _WITHHELD,
    ),
    ("3230", "Otros rendimientos financieros 0%" + _BASE),
    (
        "3370",
        "Retención a cargo del propio sujeto pasivo por la comercialización de "
        "productos forestales" + _BASE,
    ),
    (
        "3870",
        "Retención a cargo del propio sujeto pasivo por la comercialización de "
        "productos forestales" + _WITHHELD,
    ),
)
NO_CONCEPT_YET = tuple(code for code, _ in _EXTRAS)

# SRI retention code -> casillero of the base, for payments to residents (2026 filing
# guide). Payments abroad are not here: the same code (504, 505...) lands in a different
# casillero by tax regime (convenio, sin convenio, paraíso), so the adapter names it.
# 340 is listed twice by the guide (3440 "otras 3 %" and 3400 banano exports).
AMBIGUOUS_CODES = ("340",)
INCOME_CODE_CASILLERO = {
    "302": "302",
    "303": "303",
    "303A": "3030",
    "304": "304",
    "304A": "304",
    "304B": "304",
    "304C": "304",
    "304D": "304",
    "304E": "304",
    "307": "307",
    "308": "308",
    "309": "309",
    "310": "310",
    "332E": "310",
    "311": "311",
    "312": "312",
    "312A": "3120",
    "312C": "3121",
    "314A": "314",
    "314B": "314",
    "314C": "314",
    "314D": "314",
    "3482": "3140",
    "319": "319",
    "320": "320",
    "322": "322",
    "323": "323",
    "323A": "323",
    "323B1": "323",
    "323E": "323",
    "323F": "323",
    "323G": "323",
    "323H": "323",
    "323I": "323",
    "323M": "323",
    "323P": "323",
    "323Q": "323",
    "323S": "323",
    "324A": "324",
    "324B": "324",
    "324C": "324",
    "323E2": "3230",
    "323N": "3230",
    "323O": "3230",
    "323R": "3230",
    "323T": "3230",
    "323U": "3230",
    "332F": "3230",
    "325": "325",
    "325A": "325",
    "326": "326",
    "327": "327",
    "328": "328",
    "329": "329",
    "330": "330",
    "331": "331",
    "332": "332",
    "332B": "332",
    "332C": "332",
    "332D": "332",
    "332G": "332",
    "332H": "332",
    "332I": "332",
    "333": "333",
    "335": "335",
    "336": "336",
    "337": "337",
    "346D": "3370",
    "350": "350",
    "3440": "3440",
    "346": "346",
    "346B": "346",
    "343": "343",
    "343A": "343",
    "343B": "3430",
    "344A": "344",
    "344B": "344",
    "344C": "344",
    "3480": "3480",
}


def casillero_label(code: str, on: date) -> str:
    """The label of a casillero on a date (3440/3940 changed from 2,75 % to 3 %)."""
    label = FORM_103.casillero(code).label
    if code in _RATE_CASILLEROS and on < _RATE_3_FROM:
        return label.replace(_RATE_3, _RATE_2_75)
    return label


def casillero_for_code(code: str) -> str:
    """The casillero (group key) of the base for a retention code paid to a resident."""
    if code in AMBIGUOUS_CODES:
        raise TaxFormError(
            f"retention code {code} is ambiguous in the 2026 guide: name the casillero"
        )
    try:
        return INCOME_CODE_CASILLERO[code]
    except KeyError:
        raise TaxFormError(f"no casillero known for retention code {code}") from None


def withholding_line(
    code: str, base: Decimal, withheld: Decimal, move_ref: str = ""
) -> TaxFormLine:
    """A line for one retention code paid to a resident."""
    return TaxFormLine.of(
        casillero_for_code(code), base, withheld, move_ref=move_ref, code=code
    )


def _pairs(rows) -> list[tuple[str, str | None]]:
    """(base, valor retenido or None) pairs, read from the row labels."""
    keys: dict[str, str] = {}  # label without its role -> base casillero
    pairs: dict[str, str | None] = {}
    for code, *_concept, label in rows:
        if label.endswith(_BASE):
            keys[label[: -len(_BASE)]] = code
            pairs[code] = None
        elif label.endswith(_WITHHELD):
            pairs[keys[label[: -len(_WITHHELD)]]] = code
    return list(pairs.items())


def _build() -> FormCatalog:
    codes = [row[0] for row in TABLE_1]
    domestic_end, foreign_start = codes.index("349"), codes.index(_FOREIGN_FROM)
    foreign_end = codes.index("497")
    domestic = _pairs(TABLE_1[:domestic_end]) + _pairs(_EXTRAS)
    foreign = _pairs(TABLE_1[foreign_start:foreign_end])

    kinds: dict[str, Kind] = {}
    for base, withheld in domestic + foreign:
        kinds[base] = Kind.NET
        if withheld:
            kinds[withheld] = Kind.TAX

    def total(pairs, index):
        return "+".join(f"c{pair[index]}" for pair in pairs if pair[index])

    formulas = {
        "349": total(domestic, 0),
        "399": total(domestic, 1),
        "497": total(foreign, 0),
        "498": total(foreign, 1),
        "499": "c399+c498",
    }
    rows = [(code, concept, label) for code, concept, label in TABLE_1]
    rows += [(code, None, label) for code, label in _EXTRAS]
    casilleros = []
    for code, concept, label in rows:
        if code in _RATE_CASILLEROS:
            label = label.replace(_RATE_2_75, _RATE_3)
        formula = formulas.get(code)
        if code == "499":
            source = Source.FORM_FORMULA  # FORM-103 R123
        else:
            source = Source.INFERRED if formula else None
        if code == "902":  # FORM-103 R135 is printed up to October 2025 only
            casilleros.append(
                Casillero(
                    code,
                    label,
                    concept,
                    Kind.TOTAL,
                    formula="c499-c898",
                    source=Source.FORM_FORMULA,
                    valid_until=_COMPENSATION_FROM - _ONE_DAY,
                )
            )
            casilleros.append(
                Casillero(
                    code,
                    label,
                    concept,
                    Kind.TOTAL,
                    formula="c501-c898",
                    source=Source.INFERRED,
                    valid_from=_COMPENSATION_FROM,
                )
            )
            continue
        casilleros.append(
            Casillero(
                code,
                label,
                concept,
                Kind.TOTAL if formula else kinds.get(code, Kind.MANUAL),
                formula=formula,
                source=source,
            )
        )
    casilleros.append(
        Casillero(
            "500",
            "COMPENSACIÓN DE PAGO A CUENTA POR UTILIDADES NO DISTRIBUIDAS",
            None,
            Kind.MANUAL,
            valid_from=_COMPENSATION_FROM,
        )
    )
    casilleros.append(
        Casillero(
            "501",
            "TOTAL DE RETENCIÓN DE IMPUESTO A LA RENTA DESPUÉS DE COMPENSACIÓN",
            None,
            Kind.TOTAL,
            formula="c499-c500",
            source=Source.INFERRED,
            valid_from=_COMPENSATION_FROM,
        )
    )
    groups = tuple(
        LineGroup(base, net=base, tax=withheld) for base, withheld in domestic + foreign
    )
    return FormCatalog("103", tuple(casilleros), groups)


FORM_103 = _build()
