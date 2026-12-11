"""Form 103: catalog integrity against the SRI guides and Odoo, and golden scenarios."""

from __future__ import annotations

import csv
import re
from decimal import Decimal as D
from pathlib import Path

import pytest
from lxml import etree

from official_texts import needs_official_text
from sri_ec.tax_forms import FORM_103, Kind, TaxFormError, compute_form
from sri_ec.tax_forms.catalog_103 import (
    AMBIGUOUS_CODES,
    INCOME_CODE_CASILLERO,
    NO_CONCEPT_YET,
    casillero_for_code,
    withholding_line,
)

FORMS = Path(__file__).parents[2] / "docs/research/forms"
ODOO = Path(__file__).parent / "fixtures/odoo"
PAIR = re.compile(r"(\d{3,4})\s+(\d{2,4}),00\s*$")


def guide_pairs() -> dict[str, str]:
    text = (FORMS / "Guia_XML_JSON_Retenciones_103.txt").read_text(encoding="utf-8")
    text = text.split("DETALLE DE PAGOS", 1)[1].split("Glosario", 1)[0]
    pairs = {}
    for line in text.splitlines():
        found = PAIR.search(line)
        if found:
            pairs[found.group(1)] = found.group(2)
    return pairs


def odoo_tags(path: str) -> set[str]:
    tags = set()
    for record in etree.parse(str(ODOO / path)).iter("record"):
        if (
            record.get("model") != "account.report"
            or record.findtext("field[@name='name']") != "103"
        ):
            continue
        for expr in record.iter("record"):
            found = re.match(
                r"-?(\d+) \(Reporte 103\)$",
                expr.findtext("field[@name='formula']") or "",
            )
            if found:
                tags.add(found.group(1))
    return tags


# --- integrity -----------------------------------------------------------------------


@needs_official_text("forms/Guia_XML_JSON_Retenciones_103.txt")
def test_103_catalog_is_table_1_of_the_guide_plus_the_filing_guide_extras():
    pairs = guide_pairs()
    assert len(pairs) == 184
    ours = {c.code: c.concept for c in FORM_103.casilleros if c.concept}
    assert ours == pairs
    extra = {c.code for c in FORM_103.casilleros if not c.concept}
    assert extra == set(NO_CONCEPT_YET) | {"500", "501"}  # nov 2025 sheet


@needs_official_text("forms/Guia_formulario_103.txt")
def test_extras_without_a_concept_are_described_in_the_2026_filing_guide():
    text = (FORMS / "Guia_formulario_103.txt").read_text(encoding="utf-8")
    for code in NO_CONCEPT_YET:
        assert re.search(rf"(?<!\d){code}(?!\d)", text), code


# Odoo Community tags with no row in Table 1 nor in the filing guide (487 sits next to
# 433 where Table 1 has no valor retenido: it is a leftover of the Odoo report).
ODOO_ONLY_103 = {"487"}


@pytest.mark.parametrize("version", ["16", "19"])
def test_103_catalog_covers_every_odoo_tag(version):
    tags = odoo_tags(f"l10n_ec_{version}_account_tax_report_data.xml")
    assert len(tags) == 143
    assert tags - set(FORM_103.by_code) == ODOO_ONLY_103


def test_every_group_has_the_matching_kinds_and_no_casillero_in_two_groups():
    seen = set()
    for group in FORM_103.groups:
        assert group.gross is None
        assert FORM_103.casillero(group.net).kind is Kind.NET
        if group.tax:
            assert FORM_103.casillero(group.tax).kind is Kind.TAX
        for code in (group.net, group.tax):
            if code:
                assert code not in seen
                seen.add(code)


def test_boxes_subtotals_and_payment_rows_are_not_filled_from_lines():
    for code in ("5100", "5300", "510", "520", "530", "540", "550"):
        assert FORM_103.casillero(code).kind is Kind.MANUAL
    for code in ("349", "399", "497", "498", "499"):
        assert FORM_103.casillero(code).kind is Kind.TOTAL
    for code in ("890", "897", "898", "899", "880", "903", "904", "999"):
        assert FORM_103.casillero(code).kind is Kind.MANUAL


# Odoo 19 tags the retained half of 323O with 372 (insurance) instead of 373.
ODOO_DEFECTS = {"tax_withhold_profit_323O"}


def test_odoo_19_withholding_taxes_tag_exactly_what_our_groups_feed():
    rows = list(csv.DictReader((ODOO / "l10n_ec_19_account.tax-ec.csv").open()))
    by_tax, current = {}, None
    for row in rows:
        if row["id"]:
            current = row["id"]
        if row["repartition_line_ids/document_type"] != "invoice":
            continue
        numbers = [
            t.split(" ")[0]
            for t in row["repartition_line_ids/tag_ids"].split("||")
            if "(Reporte 103)" in t
        ]
        if numbers:
            by_tax.setdefault(current, {})[
                row["repartition_line_ids/repartition_type"]
            ] = frozenset(numbers)
    assert len(by_tax) > 30
    by_base = {g.net: g for g in FORM_103.groups}
    for tax, parts in by_tax.items():
        if tax in ODOO_DEFECTS:
            continue
        base = parts.get("base")
        assert base is not None and len(base) == 1, (tax, parts)
        group = by_base[next(iter(base))]
        assert parts.get("tax", frozenset()) == (
            frozenset([group.tax]) if group.tax else frozenset()
        ), (tax, parts)


# --- retention code -> casillero -----------------------------------------------------

# Odoo Community 16 still maps these two to their pre-2026 casilleros; the 2026 filing
# guide (Resolución NAC-DGERCGC26-00000009) moved them to 3430 and 3230.
ODOO_OLDER_THAN_THE_GUIDE = {"343B": "343", "323O": "323"}


def test_the_code_map_agrees_with_odoo_community_where_odoo_has_the_code():
    odoo = {}
    tree = etree.parse(
        str(ODOO / "l10n_ec_16_account_tax_template_withhold_profit_data.xml")
    )
    for record in tree.iter("record"):
        fields = {f.get("name"): f.text or "" for f in record.findall("field")}
        if fields.get("l10n_ec_code_ats") and fields.get("l10n_ec_code_applied"):
            odoo[fields["l10n_ec_code_ats"]] = fields["l10n_ec_code_base"]
    compared = 0
    for code, base in odoo.items():
        if code in INCOME_CODE_CASILLERO:
            compared += 1
            if code in ODOO_OLDER_THAN_THE_GUIDE:
                assert base == ODOO_OLDER_THAN_THE_GUIDE[code]
                assert INCOME_CODE_CASILLERO[code] != base
            else:
                assert INCOME_CODE_CASILLERO[code] == base, code
    assert compared > 25


def test_every_mapped_casillero_is_a_domestic_group():
    for code, casillero in INCOME_CODE_CASILLERO.items():
        assert casillero in FORM_103.group_by_key, code


def test_casillero_for_code_and_its_failures():
    assert casillero_for_code("304B") == "304"
    assert casillero_for_code("323O") == "3230"
    with pytest.raises(TaxFormError, match="340.*ambiguous"):
        casillero_for_code("340")
    assert "340" in AMBIGUOUS_CODES
    with pytest.raises(TaxFormError, match="no casillero.*ZZZ"):
        casillero_for_code("ZZZ")


# --- scenarios -----------------------------------------------------------------------


def run(lines, manual=None, period=(2026, 4)):
    return compute_form(FORM_103, *period, lines, manual)


def test_one_retention_fills_its_base_and_valor_retenido_pair():
    result = run([withholding_line("303", D("1000"), D("100"), "RET-1")])
    assert (result.value("303"), result.value("353")) == (D("1000.00"), D("100.00"))
    assert (result.value("349"), result.value("399")) == (D("1000.00"), D("100.00"))
    assert result.value("499") == D("100.00")


def test_codes_sharing_a_casillero_are_summed_and_listed_by_code():
    result = run(
        [
            withholding_line("304", D("800"), D("64"), "RET-1"),
            withholding_line("304A", D("200"), D("16"), "RET-2"),
            withholding_line("304", D("100"), D("8"), "RET-3"),
        ]
    )
    assert (result.value("304"), result.value("354")) == (D("1100.00"), D("88.00"))
    assert {
        code: (row.base, row.withheld, row.casillero)
        for code, row in result.by_code.items()
    } == {
        "304": (D("900.00"), D("72.00"), "304"),
        "304A": (D("200.00"), D("16.00"), "304"),
    }
    assert [c.line.move_ref for c in result.entry("354").contributions] == [
        "RET-1",
        "RET-2",
        "RET-3",
    ]


def test_several_casilleros_and_the_domestic_and_foreign_subtotals():
    result = run(
        [
            withholding_line("303", D("1000"), D("100"), "R1"),
            withholding_line("307", D("500"), D("15"), "R2"),
            withholding_line("312", D("2000"), D("40"), "R3"),
            withholding_line("322", D("300"), D("6"), "R4"),
            withholding_line("343", D("100"), D("1"), "R5"),
            withholding_line("344A", D("100"), D("2"), "R6"),
            # base without retention: 332 pagos no sujetos a retención
            withholding_line("332", D("300"), D("0"), "R7"),
        ]
    )
    assert result.value("349") == D("4300.00")
    assert result.value("399") == D("164.00")
    assert result.value("497") == D("0.00")
    assert result.value("499") == D("164.00")


def test_foreign_payments_are_keyed_by_casillero_because_the_regime_decides_it():
    from sri_ec.tax_forms import TaxFormLine

    result = run(
        [
            TaxFormLine.of("413", D("5000"), D("500"), move_ref="R1", code="505D"),
            TaxFormLine.of("412", D("700"), D("0"), move_ref="R2"),
        ]
    )
    assert (result.value("413"), result.value("463")) == (D("5000.00"), D("500.00"))
    assert result.value("497") == D("5700.00")
    assert result.value("498") == D("500.00")
    assert result.value("499") == D("500.00")


def test_guide_only_casilleros_work_without_a_concept_number():
    result = run([withholding_line("343B", D("1000"), D("10"), "R1")])
    assert (result.value("3430"), result.value("3450")) == (D("1000.00"), D("10.00"))
    assert result.entry("3430").casillero.concept is None


def test_manual_boxes_and_payment_rows():
    result = run([], {"5100": D("150"), "898": D("0"), "890": D("5")})
    assert result.value("5100") == D("150.00")
    assert result.entry("890").typed_in


def test_the_unverified_totals_of_the_103_say_so():
    subtotals = {"349", "399", "497", "498"}  # 499 is printed in the form
    assert set(compute_form(FORM_103, 2025, 10, []).unverified) == subtotals
    # from November 2025 the compensation chain (501, 902) is inferred
    april = compute_form(FORM_103, 2026, 4, [])
    assert set(april.unverified) == subtotals | {"501", "902"}
