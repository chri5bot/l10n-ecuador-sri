"""SRI code tables kept as data.

Every table cites its source: "Ficha técnica de comprobantes electrónicos esquema
offline" v2.34 (27/07/2026). When the SRI publishes a new version, update the data here
and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


class DocumentType(str, Enum):
    """Tipo de comprobante (Ficha técnica v2.34, Tabla 3)."""

    FACTURA = "01"
    LIQUIDACION_COMPRA = "03"
    NOTA_CREDITO = "04"
    NOTA_DEBITO = "05"
    GUIA_REMISION = "06"
    COMPROBANTE_RETENCION = "07"


class BuyerIdType(str, Enum):
    """Tipo de identificación del comprador/sujeto retenido (Tabla 6)."""

    RUC = "04"
    CEDULA = "05"
    PASAPORTE = "06"
    CONSUMIDOR_FINAL = "07"
    EXTERIOR = "08"


# Identification types a guía de remisión accepts for the transportista (Tabla 6 and
# the XSD pattern 04-08); venta a consumidor final (07) is meaningless for a carrier.
CARRIER_ID_TYPES: tuple[BuyerIdType, ...] = (
    BuyerIdType.RUC,
    BuyerIdType.CEDULA,
    BuyerIdType.PASAPORTE,
    BuyerIdType.EXTERIOR,
)


class Environment(str, Enum):
    """Tipo de ambiente (Tabla 4)."""

    PRUEBAS = "1"
    PRODUCCION = "2"


class EmissionType(str, Enum):
    """Tipo de emisión (Tabla 2). Offline authorization only has normal emission."""

    NORMAL = "1"


class SupplierType(str, Enum):
    """Tipo de proveedor de reembolso (Tabla 26)."""

    PERSONA_NATURAL = "01"
    SOCIEDAD = "02"


# codDocReembolso of a factura or liquidación that carries reimbursed expenses.
REIMBURSEMENT_DOC_CODE = "41"


class TaxCode(str, Enum):
    """Código de impuesto (Tabla 16)."""

    IVA = "2"
    ICE = "3"
    IRBPNR = "5"


class RetentionTax(str, Enum):
    """Impuesto a retener (Tabla 19)."""

    RENTA = "1"
    IVA = "2"
    ISD = "6"


class RimpeLegend(str, Enum):
    """Mandatory RIMPE legend, <contribuyenteRimpe> (Anexo 22)."""

    EMPRENDEDOR = "CONTRIBUYENTE RÉGIMEN RIMPE"
    NEGOCIO_POPULAR = "CONTRIBUYENTE NEGOCIO POPULAR - RÉGIMEN RIMPE"


@dataclass(frozen=True)
class IvaTariff:
    """One row of the IVA tariff table. ``rate`` is a percentage, or None when free."""

    code: str
    label: str
    rate: Decimal | None


# Tarifa del IVA, <codigoPorcentaje> (Tabla 17). "No objeto" and "Exento" carry a 0
# rate; "IVA diferenciado" (8) has no fixed rate.
IVA_TARIFFS: dict[str, IvaTariff] = {
    t.code: t
    for t in (
        IvaTariff("0", "0%", Decimal("0")),
        IvaTariff("2", "12%", Decimal("12")),
        IvaTariff("3", "14%", Decimal("14")),
        IvaTariff("4", "15%", Decimal("15")),
        IvaTariff("5", "5%", Decimal("5")),
        IvaTariff("6", "No Objeto de Impuesto", Decimal("0")),
        IvaTariff("7", "Exento de IVA", Decimal("0")),
        IvaTariff("8", "IVA diferenciado", None),
        IvaTariff("10", "13%", Decimal("13")),
    )
}

# Retención del IVA: percentage by code (Tabla 20). 7 = retención en cero,
# 8 = no procede retención.
IVA_RETENTION_PERCENTAGES: dict[str, Decimal] = {
    "9": Decimal("10"),
    "10": Decimal("20"),
    "1": Decimal("30"),
    "11": Decimal("50"),
    "2": Decimal("70"),
    "3": Decimal("100"),
    "7": Decimal("0"),
    "8": Decimal("0"),
}


def iva_retention_code(percentage: Decimal) -> str:
    """The Tabla 20 code of an IVA retention percentage (0 maps to 7, "en cero")."""
    for code, rate in IVA_RETENTION_PERCENTAGES.items():
        if rate == percentage and code != "8":
            return code
    raise ValueError(f"no IVA retention code for the percentage {percentage}")


@dataclass(frozen=True)
class IncomeWithholdingRate:
    """One income-tax withholding code with the rate the SRI validates it against."""

    code: str
    rate: Decimal
    concept: str
    article: str


# Source of the rates below: SRI Resolución NAC-DGERCGC26-00000009 (signed 27/02/2026,
# applicable from 01/03/2026; derogates NAC-DGERCGC24-00000008),
# https://www.sri.gob.ec/o/sri-portlet-biblioteca-alfresco-internet/descargar?id=76ba02f0-718a-41b7-a54a-7e0f5615808a&nombre=NAC-DGERCGC26-00000009.pdf
INCOME_WITHHOLDING_SOURCE = (
    "NAC-DGERCGC26-00000009 (27/02/2026, applicable from 01/03/2026)"
)

# The resolution lists concepts, not codes. A code is listed only when its rate is
# confirmed: the SRI rejects a mismatch with message 52. The concept of each code is
# the ATS/Formulario 103 one and its rate agrees with the cited article of the
# resolution. Codes missing here
# (304, 320, 323, 343, 344...) are unverified and not validated: add them with evidence.
INCOME_WITHHOLDING_TABLE: tuple[IncomeWithholdingRate, ...] = (
    IncomeWithholdingRate(
        "303",
        Decimal("10"),
        "Fees and payments to natural persons for intellect-based services",
        "art. 2 num. 7 lit. a",
    ),
    IncomeWithholdingRate(
        "307",
        Decimal("3"),
        "Services by natural persons where manual labour prevails",
        "art. 2 num. 5 lit. a",
    ),
    IncomeWithholdingRate(
        "308",
        Decimal("10"),
        "Use or exploitation of image or renown",
        "art. 2 num. 7 lit. b",
    ),
    IncomeWithholdingRate(
        "309",
        Decimal("3"),
        "Advertising agencies and media invoices",
        "art. 2 num. 5 lit. c",
    ),
    IncomeWithholdingRate(
        "310",
        Decimal("1"),
        "Private passenger transport and cargo transport",
        "art. 2 num. 2 lit. a",
    ),
    IncomeWithholdingRate(
        "311",
        Decimal("3"),
        "Purchase settlements (liquidaciones de compra)",
        "art. 2 num. 5 lit. f",
    ),
    IncomeWithholdingRate(
        "312",
        Decimal("2"),
        "Transfer of tangible movable goods",
        "art. 2 num. 4 lit. i",
    ),
    IncomeWithholdingRate(
        "319",
        Decimal("2"),
        "Leasing companies (arrendamiento mercantil)",
        "art. 2 num. 4 lit. g",
    ),
    IncomeWithholdingRate(
        "322",
        Decimal("2"),
        "Insurance and reinsurance premiums",
        "art. 2 num. 4 lit. c",
    ),
    IncomeWithholdingRate(
        "3440",
        Decimal("3"),
        "Other payments without a specific percentage",
        "art. 3",
    ),
    IncomeWithholdingRate(
        "346",
        Decimal("1.75"),
        "Agricultural goods from non-producer distributors (other 1.75 %)",
        "art. 2 num. 3 lit. a",
    ),
)

INCOME_WITHHOLDING_RATES: dict[str, Decimal] = {
    row.code: row.rate for row in INCOME_WITHHOLDING_TABLE
}


def expected_income_withholding_rate(code: str) -> Decimal | None:
    """The SRI rate of an income withholding code, or None when it is not listed."""
    return INCOME_WITHHOLDING_RATES.get(code)


def validate_income_withholding(code: str, rate: Decimal) -> None:
    """Raise ``ValueError`` when ``rate`` differs from the SRI rate of ``code``.

    Codes absent from ``INCOME_WITHHOLDING_RATES`` pass: the table is not exhaustive.
    """
    expected = INCOME_WITHHOLDING_RATES.get(code)
    if expected is not None and Decimal(rate) != expected:
        raise ValueError(
            f"Withholding code {code} uses {Decimal(rate):.2f}%, but the SRI expects "
            f"{expected:.2f}%. Update the tax rate before issuing."
        )


# Formas de pago (Tabla 24).
PAYMENT_FORMS: dict[str, str] = {
    "01": "SIN UTILIZACION DEL SISTEMA FINANCIERO",
    "15": "COMPENSACIÓN DE DEUDAS",
    "16": "TARJETA DE DÉBITO",
    "17": "DINERO ELECTRÓNICO",
    "18": "TARJETA PREPAGO",
    "19": "TARJETA DE CRÉDITO",
    "20": "OTROS CON UTILIZACIÓN DEL SISTEMA FINANCIERO",
    "21": "ENDOSO DE TÍTULOS",
}

# Venta a consumidor final: 13 nines as identification (Tabla 6 note) and invoices above
# 50 USD must identify the buyer (Ficha técnica, Anexo 9.10).
CONSUMIDOR_FINAL_ID = "9999999999999"
CONSUMIDOR_FINAL_MAX_TOTAL = Decimal("50")


# Tipo de sustento tributario, <codSustento> (ATS Tabla 5), codes 00-15.
# Source: the TAX_SUPPORT list of OCA/l10n-ecuador ``l10n_ec_withhold`` (AGPL-3.0,
# listed in docs/CREDITS.md), confirmed against Tabla 5 of the SRI Catálogo ATS
# (06/08/2026; see docs/research/SOURCES.md), which also lists 14 and 15. The
# default for a withholding is "01".
SUPPORT_CODES: dict[str, str] = {
    "00": "Not applicable",
    "01": (
        "VAT tax credit for purchases of goods and services other than inventory "
        "and fixed assets"
    ),
    "02": (
        "Cost or expense for income tax for purchases of goods and services other "
        "than inventory and fixed assets"
    ),
    "03": "Fixed assets - VAT tax credit",
    "04": "Fixed assets - cost or expense for income tax",
    "05": (
        "Settlement of travel, lodging and food expenses for income tax (in the "
        "name of employees, not the company)"
    ),
    "06": "Inventory - VAT tax credit",
    "07": "Inventory - cost or expense for income tax",
    "08": "Amount paid to request an expense reimbursement (intermediary)",
    "09": "Reimbursement for insurance claims",
    "10": "Distribution of dividends, benefits or profits",
    "11": "Debit or collection agreements for financial institutions",
    "12": "Presumptive taxes and withholdings",
    "13": "Amounts recognised by public sector entities in favour of taxpayers",
    "14": (
        "Amounts invoiced by partners to transport operators (not an operator expense)"
    ),
    "15": "Payments for own and third-party consumption of digital services",
}
DEFAULT_SUPPORT_CODE = "01"

# ATS Tabla 5, column "Código Tipo Comprobante": the Tabla 4 document types each
# support code may be reported with (Catálogo ATS 06/08/2026; see
# docs/research/SOURCES.md).
# The DIMM rejects any other pair: "El CODIGO DE SUSTENTO TRIBUTARIO reportado [08] no
# es permitido para COMPRAS con comprobantes de TIPO [41]". Code 00 ended on
# 2015-02-28 in the table but is kept: the core does not date-check it.
SUPPORT_CODE_DOC_TYPES: dict[str, tuple[str, ...]] = {
    "00": ("01", "02", "04", "05", "19", "42"),
    "01": (
        "01", "03", "04", "05", "11", "12", "21", "41", "43", "47", "48", "294", "344",
    ),
    "02": (
        "01", "02", "03", "04", "05", "09", "11", "12", "15", "19", "20", "21", "41",
        "43", "47", "48", "294", "344", "364",
    ),
    "03": ("01", "03", "04", "05", "41", "47", "48", "294", "344"),
    "04": ("01", "02", "03", "04", "05", "15", "41", "47", "48", "294", "344"),
    "05": ("01", "02", "03", "04", "05", "11", "15", "41", "294", "344"),
    "06": ("01", "03", "04", "05", "41", "43", "47", "48", "294", "344"),
    "07": (
        "01", "02", "03", "04", "05", "15", "41", "43", "47", "48", "294", "344", "364",
    ),
    "08": ("01", "02", "03", "04", "05", "21", "294", "344"),
    "09": ("01", "04", "05", "45"),
    "10": ("19",),
    "11": ("12",),
    "12": ("42",),
    "13": ("19",),
    "14": ("01", "02", "03", "04", "05"),
    "15": ("01", "02", "03", "04", "05", "12", "15"),
}  # fmt: skip


def support_code_choices() -> list[tuple[str, str]]:
    """``SUPPORT_CODES`` as ``(code, "NN - label")`` pairs for a selection field."""
    return [(code, f"{code} - {label}") for code, label in SUPPORT_CODES.items()]


# ATS Tabla 4 (Catálogo ATS 06/08/2026): the tipo de comprobante codes a purchase
# (compra) record accepts, i.e. those whose transaction sequence includes 01, 02 or 03.
ATS_PURCHASE_DOC_TYPES: tuple[str, ...] = (
    "01", "02", "03", "04", "05", "08", "09", "11", "12", "15", "19", "20", "21",
    "41", "42", "43", "45", "47", "48", "294", "344", "364", "375",
)  # fmt: skip

# ATS sheet "REEMBOLSO DE GASTOS": the document types a reimbursed expense can be.
ATS_REIMBURSED_DOC_TYPES: tuple[str, ...] = (
    "01", "02", "03", "04", "05", "08", "09", "11", "12", "13", "14", "15", "19",
    "20", "21", "41", "42", "43", "45", "47", "48", "294", "344", "364",
)  # fmt: skip

# ATS Tabla 4 codes of a reimbursement invoice and its credit and debit notes: the
# purchase records that carry a ``reembolsos`` block.
ATS_REIMBURSEMENT_DOC_TYPES: tuple[str, ...] = ("41", "47", "48")
