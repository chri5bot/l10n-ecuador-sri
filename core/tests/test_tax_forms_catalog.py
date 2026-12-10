"""Table integrity of the form catalogs against the primary sources.

Sources: the SRI XML/JSON guides (``docs/research/SOURCES.md``) and the Odoo Community
``l10n_ec`` data copied under ``tests/fixtures/odoo`` (LGPL-3).
"""

from __future__ import annotations

import csv
import re
from datetime import date
from pathlib import Path

import pytest
from lxml import etree

from official_texts import needs_official_text
from sri_ec.tax_forms import FORM_104
from sri_ec.tax_forms.formula import references
from sri_ec.tax_forms.model import Kind, Source

FORMS = Path(__file__).parents[2] / "docs/research/forms"
ODOO = Path(__file__).parent / "fixtures/odoo"
PAIR = re.compile(r"(?<![\d,.])(\d{3,4})\s+(\d{2,4})\s*$")


def table_1_pairs(name: str, start: str, end: str) -> dict[str, str]:
    """(casillero -> concept) read straight from the guide text."""
    text = (FORMS / name).read_text(encoding="utf-8")
    text = text.split(start, 1)[1].split(end, 1)[0]
    pairs = {}
    for line in text.splitlines():
        found = PAIR.search(line)
        if found:
            pairs[found.group(1)] = found.group(2)
    return pairs


def odoo_tags(path: str, report: str) -> set[str]:
    tree = etree.parse(str(ODOO / path))
    tags = set()
    for record in tree.iter("record"):
        if record.get("model") != "account.report":
            continue
        if record.findtext("field[@name='name']") != report:
            continue
        for expr in record.iter("record"):
            formula = expr.findtext("field[@name='formula']") or ""
            found = re.match(r"-?(\d+) \(Reporte \d+\)$", formula)
            if found:
                tags.add(found.group(1))
    return tags


@pytest.fixture(scope="module")
def guide_104():
    return table_1_pairs(
        "Guia_XML_JSON_IVA_104.txt", "CASILLERO CONCEPTO", "3. Glosario"
    )


@needs_official_text("forms/Guia_XML_JSON_IVA_104.txt")
def test_104_catalog_is_exactly_table_1_of_the_guide(guide_104):
    assert len(guide_104) == 148
    ours = {c.code: c.concept for c in FORM_104.casilleros if c.concept}
    assert ours == guide_104
    # casilleros of the 2026 official form that Table 1 does not list
    assert {c.code for c in FORM_104.casilleros if not c.concept} == {
        "492",
        "623",
        "624",
        "625",
    }


@needs_official_text("forms/Guia_XML_JSON_IVA_104.txt")
def test_104_labels_are_the_guides_spanish_text():
    text = (FORMS / "Guia_XML_JSON_IVA_104.txt").read_text(encoding="utf-8")
    flat = re.sub(r"\s+", " ", text)
    for code in ("401", "429", "519", "731", "859"):
        label = FORM_104.casillero(code).label
        first_words = " ".join(label.split()[:4])
        assert first_words in flat


# Odoo tags with no row in Table 1: none for the 104.
ODOO_ONLY_104: set[str] = {"495"}


@pytest.mark.parametrize("version", ["16", "19"])
def test_104_catalog_covers_the_odoo_tags(version):
    tags = odoo_tags(f"l10n_ec_{version}_account_tax_report_data.xml", "104")
    assert len(tags) == 111
    missing = {t for t in tags if t not in FORM_104.by_code} - ODOO_ONLY_104
    assert not missing
    assert ODOO_ONLY_104 <= tags


def test_odoo_16_and_19_define_the_same_104_tags():
    assert odoo_tags("l10n_ec_16_account_tax_report_data.xml", "104") == odoo_tags(
        "l10n_ec_19_account_tax_report_data.xml", "104"
    )


def test_every_group_member_exists_with_the_matching_kind():
    for group in FORM_104.groups:
        for code, kind in (
            (group.gross, Kind.GROSS),
            (group.net, Kind.NET),
            (group.tax, Kind.TAX),
        ):
            if code is not None:
                assert FORM_104.casillero(code).kind is kind, (group.key, code)


def test_a_casillero_belongs_to_at_most_one_group():
    seen = {}
    for group in FORM_104.groups:
        for code in (group.gross, group.net, group.tax):
            if code is not None:
                assert code not in seen, (code, group.key, seen[code])
                seen[code] = group.key


def test_odoo_19_vat_taxes_tag_exactly_what_our_groups_feed():
    """Base tags (gross+net) and tax tags of every VAT tax match one of our groups."""
    rows = list(csv.DictReader((ODOO / "l10n_ec_19_account.tax-ec.csv").open()))
    by_tax, current = {}, None
    for row in rows:
        if row["id"]:
            current = row["id"]
        tags = [t for t in row["repartition_line_ids/tag_ids"].split("||") if t]
        if row["repartition_line_ids/document_type"] != "invoice" or not tags:
            continue
        numbers = [t.split(" ")[0] for t in tags if "(Reporte 104)" in t]
        if numbers:
            by_tax.setdefault(current, {})[
                row["repartition_line_ids/repartition_type"]
            ] = frozenset(numbers)
    assert len(by_tax) > 40
    known_base = {
        frozenset(c for c in (g.gross, g.net) if c): g for g in FORM_104.groups
    }
    for tax, parts in by_tax.items():
        if "base" not in parts:
            continue
        group = known_base.get(parts["base"])
        assert group is not None, (tax, parts)
        expected_tax = frozenset([group.tax]) if group.tax else frozenset()
        assert parts.get("tax", frozenset()) == expected_tax, (tax, parts)


def test_formulas_only_reference_catalog_casilleros_and_have_evidence():
    totals = [c for c in FORM_104.casilleros if c.kind is Kind.TOTAL]
    assert {c.code for c in totals} >= {"409", "419", "429", "509", "519", "529"}
    for casillero in totals:
        assert casillero.source in set(Source)
        for ref in references(casillero.formula):
            assert ref in FORM_104.by_code, (casillero.code, ref)
    for casillero in FORM_104.casilleros:
        if casillero.default:
            for ref in references(casillero.default):
                assert ref in FORM_104.by_code


def test_guide_backed_formulas_are_the_ones_the_sri_documents_state():
    assert FORM_104.casillero("563").source is Source.FORM_FORMULA
    assert FORM_104.casillero("429").source is Source.GUIDE
    assert FORM_104.casillero("485").source is Source.FORM_FORMULA
    assert FORM_104.casillero("409").source is Source.FORM_LAYOUT
    assert FORM_104.casillero("602").source is Source.INFERRED


def test_the_payment_chain_suggests_values_the_taxpayer_can_type_over():
    for code in ("564", "601", "602", "620"):
        casillero = FORM_104.casillero(code)
        assert casillero.kind is Kind.MANUAL and casillero.default, code
    for code in ("699", "859", "902"):
        assert FORM_104.casillero(code).kind is Kind.TOTAL


def test_five_percent_casilleros_exist_from_april_2024_only():
    before = {c.code for c in FORM_104.at(date(2024, 3, 1))}
    after = {c.code for c in FORM_104.at(date(2024, 4, 1))}
    five = {"425", "435", "445", "540", "550", "560"}
    assert not five & before
    assert five <= after
    assert before < after
