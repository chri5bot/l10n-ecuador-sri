import re
from decimal import Decimal
from pathlib import Path

import pytest

from official_texts import needs_official_text
from sri_ec import catalogs as c


def test_document_types_match_table_3():
    assert {d.name: d.value for d in c.DocumentType} == {
        "FACTURA": "01",
        "LIQUIDACION_COMPRA": "03",
        "NOTA_CREDITO": "04",
        "NOTA_DEBITO": "05",
        "GUIA_REMISION": "06",
        "COMPROBANTE_RETENCION": "07",
    }


def test_buyer_id_types_match_table_6():
    assert {d.name: d.value for d in c.BuyerIdType} == {
        "RUC": "04",
        "CEDULA": "05",
        "PASAPORTE": "06",
        "CONSUMIDOR_FINAL": "07",
        "EXTERIOR": "08",
    }


def test_environment_and_emission_type_match_tables_2_and_4():
    assert (c.Environment.PRUEBAS.value, c.Environment.PRODUCCION.value) == ("1", "2")
    assert [e.value for e in c.EmissionType] == ["1"]


def test_tax_codes_match_table_16():
    assert {t.name: t.value for t in c.TaxCode} == {
        "IVA": "2",
        "ICE": "3",
        "IRBPNR": "5",
    }


@pytest.mark.parametrize(
    ("code", "rate"),
    [
        ("0", Decimal("0")),
        ("2", Decimal("12")),
        ("3", Decimal("14")),
        ("4", Decimal("15")),
        ("5", Decimal("5")),
        ("6", Decimal("0")),
        ("7", Decimal("0")),
        ("8", None),
        ("10", Decimal("13")),
    ],
)
def test_iva_tariffs_match_table_17(code, rate):
    assert c.IVA_TARIFFS[code].rate == rate


def test_iva_tariffs_have_exactly_the_table_17_codes():
    assert set(c.IVA_TARIFFS) == {"0", "2", "3", "4", "5", "6", "7", "8", "10"}


def test_retention_tax_codes_match_table_19():
    assert {t.name: t.value for t in c.RetentionTax} == {
        "RENTA": "1",
        "IVA": "2",
        "ISD": "6",
    }


def test_iva_retention_percentages_match_table_20():
    assert c.IVA_RETENTION_PERCENTAGES == {
        "9": Decimal("10"),
        "10": Decimal("20"),
        "1": Decimal("30"),
        "11": Decimal("50"),
        "2": Decimal("70"),
        "3": Decimal("100"),
        "7": Decimal("0"),
        "8": Decimal("0"),
    }


def test_payment_forms_match_table_24():
    assert set(c.PAYMENT_FORMS) == {"01", "15", "16", "17", "18", "19", "20", "21"}
    assert c.PAYMENT_FORMS["19"] == "TARJETA DE CRÉDITO"
    assert c.PAYMENT_FORMS["01"] == "SIN UTILIZACION DEL SISTEMA FINANCIERO"


def test_consumidor_final_constants():
    assert c.CONSUMIDOR_FINAL_ID == "9999999999999"
    assert c.CONSUMIDOR_FINAL_MAX_TOTAL == Decimal("50")


def test_rimpe_legends_match_annex_22():
    assert c.RimpeLegend.EMPRENDEDOR.value == "CONTRIBUYENTE RÉGIMEN RIMPE"
    assert len(c.RimpeLegend.EMPRENDEDOR.value) == 27
    assert c.RimpeLegend.NEGOCIO_POPULAR.value == (
        "CONTRIBUYENTE NEGOCIO POPULAR - RÉGIMEN RIMPE"
    )
    assert len(c.RimpeLegend.NEGOCIO_POPULAR.value) == 45


@pytest.mark.parametrize(
    "rate,code",
    [("10", "9"), ("20", "10"), ("30", "1"), ("50", "11"), ("70", "2"), ("100", "3")]
    + [("0", "7"), ("30.00", "1")],
)
def test_iva_retention_code_by_percentage(rate, code):
    assert c.iva_retention_code(Decimal(rate)) == code


def test_iva_retention_code_rejects_unknown_percentages():
    with pytest.raises(ValueError, match="percentage"):
        c.iva_retention_code(Decimal("25"))


def test_support_codes_cover_00_to_15_with_00_first():
    codes = list(c.SUPPORT_CODES)
    assert codes == [f"{n:02d}" for n in range(16)]
    assert c.SUPPORT_CODES["00"] == "Not applicable"
    assert c.SUPPORT_CODES["01"].startswith("VAT tax credit for purchases of goods")
    assert c.SUPPORT_CODES["13"].startswith("Amounts recognised by public sector")
    assert all(label.strip() for label in c.SUPPORT_CODES.values())


def test_support_code_choices_prefix_the_code():
    choices = c.support_code_choices()
    assert choices[0] == ("00", "00 - Not applicable")
    assert [code for code, _ in choices] == list(c.SUPPORT_CODES)
    assert c.DEFAULT_SUPPORT_CODE == "01"


def test_withholding_code_constants():
    assert c.DocumentType.COMPROBANTE_RETENCION.value == "07"
    assert c.RetentionTax.RENTA.value == "1"
    assert c.RetentionTax.IVA.value == "2"


def test_income_withholding_rates_cover_the_live_verified_codes():
    rates = c.INCOME_WITHHOLDING_RATES
    assert rates == {
        "303": Decimal("10"),
        "307": Decimal("3"),
        "308": Decimal("10"),
        "309": Decimal("3"),
        "310": Decimal("1"),
        "311": Decimal("3"),
        "312": Decimal("2"),
        "319": Decimal("2"),
        "322": Decimal("2"),
        "3440": Decimal("3"),
        "346": Decimal("1.75"),
    }


def test_every_income_withholding_row_cites_its_source():
    assert c.INCOME_WITHHOLDING_SOURCE.startswith("NAC-DGERCGC26-00000009")
    for row in c.INCOME_WITHHOLDING_TABLE:
        assert row.concept and row.article
        assert c.INCOME_WITHHOLDING_RATES[row.code] == row.rate


def test_validate_income_withholding_accepts_the_table_rate():
    c.validate_income_withholding("312", Decimal("2"))
    c.validate_income_withholding("312", Decimal("2.00"))


def test_validate_income_withholding_names_expected_and_given_rates():
    with pytest.raises(ValueError) as error:
        c.validate_income_withholding("312", Decimal("1.75"))
    message = str(error.value)
    assert "312" in message and "1.75%" in message and "2.00%" in message


def test_validate_income_withholding_lets_unknown_codes_through():
    c.validate_income_withholding("999", Decimal("7"))
    assert c.expected_income_withholding_rate("999") is None
    assert c.expected_income_withholding_rate("307") == Decimal("3")


# --- ATS tables, checked against the primary source (docs/research/SOURCES.md) -----

CATALOGO = Path(__file__).parents[2] / "docs/research/ats/catalogo.txt"


def _sheet_rows(start: str, end: str) -> list[list[str]]:
    """Rows of the text dump of the catálogo between two markers."""
    lines = CATALOGO.read_text(encoding="utf-8").splitlines()
    first = next(i for i, line in enumerate(lines) if start in line)
    last = next(i for i, line in enumerate(lines) if i > first and end in line)
    return [[c.strip() for c in line.split("|")] for line in lines[first + 1 : last]]


def _code(cell: str) -> str:
    """``1.0`` / ``294.0`` / ``08`` as the code the XML uses (two digits at least)."""
    return cell[:-2].zfill(2) if cell.endswith(".0") else cell.zfill(2)


@needs_official_text("ats/catalogo.txt")
def test_support_codes_match_ats_table_5():
    rows = _sheet_rows("Tabla 5:", "Tabla 6:")
    codes = {
        _code(r[1]) for r in rows if len(r) > 2 and re.fullmatch(r"\d+(\.0)?", r[1])
    }
    assert set(c.SUPPORT_CODES) == codes == {f"{n:02d}" for n in range(16)}


@needs_official_text("ats/catalogo.txt")
def test_purchase_document_types_match_ats_table_4():
    rows = _sheet_rows("Tabla 4:", "Tabla 5:")
    expected = set()
    for row in rows:
        if len(row) > 3 and re.fullmatch(r"\d+(\.0)?", row[1]):
            sequences = {s.strip() for s in row[3].split(",")}
            if sequences & {"01", "02", "03"}:
                expected.add(_code(row[1]))
    assert set(c.ATS_PURCHASE_DOC_TYPES) == expected


@needs_official_text("ats/catalogo.txt")
def test_reimbursed_document_types_match_the_ats_reimbursement_sheet():
    rows = _sheet_rows("SHEET REEMBOLSO DE GASTOS", "SHEET CLAVE PRIMARIA")
    expected = {
        _code(r[0]) for r in rows if re.fullmatch(r"\d+(\.0)?", r[0]) and len(r) > 2
    }
    assert set(c.ATS_REIMBURSED_DOC_TYPES) == expected
    assert set(c.ATS_REIMBURSEMENT_DOC_TYPES) <= set(c.ATS_PURCHASE_DOC_TYPES)
