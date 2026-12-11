"""Formulas confirmed against the official SRI Excel forms (docs/research/SOURCES.md).

Cell references (``FORM-104 I62``) point at the annotations extracted from
the official forms 104 and 103.
"""

from datetime import date
from decimal import Decimal as D

import pytest

from sri_ec.tax_forms import (
    FORM_103,
    FORM_104,
    Kind,
    Source,
    TaxFormError,
    TaxFormLine,
    compute_form,
    withholding_line,
)
from sri_ec.tax_forms.catalog_103 import AMBIGUOUS_CODES, casillero_label

JAN_2026 = (2026, 1)


def inv(key, base, tax="0", ref="INV", doc="01"):
    return TaxFormLine.of(key, D(base), D(tax), doc_type=doc, move_ref=ref)


def run(lines, manual=None, period=JAN_2026):
    return compute_form(FORM_104, *period, lines, manual)


def values(result, *codes):
    return {code: result.value(code) for code in codes}


# --- 104: factor 563 and the credit chain ---------------------------------------------


def test_563_counts_the_5_percent_net_row_435():  # FORM-104 I62
    result = run(
        [
            inv("401", "1000", "150"),
            inv("403", "1000"),
            inv("425", "1000", "50"),
            inv("500", "600", "90"),
        ],
    )
    assert values(result, "411", "435", "419") == {
        "411": D("1000.00"),
        "435": D("1000.00"),
        "419": D("3000.00"),
    }
    assert result.value("563") == D("0.6667")  # (411+435)/419; without 435 it is 0.3333
    assert result.value("564") == D("60.00")  # A63: c529 x c563


def test_564_is_suggested_and_the_taxpayer_can_override_it():
    lines = [inv("401", "1000", "150"), inv("500", "1000", "150")]
    assert run(lines).value("564") == D("150.00")
    typed = run(lines, {"564": D("90")})
    assert typed.value("564") == D("90.00")
    assert typed.entry("564").typed_in
    assert typed.value("601") == D("60.00")  # 499 - 564


def test_payment_when_the_tax_generated_exceeds_the_credit():  # G70, E96, I98
    result = run([inv("401", "1000", "150"), inv("500", "800", "120")])
    assert values(result, "499", "564", "601", "602", "620", "699") == {
        "499": D("150.00"),
        "564": D("120.00"),
        "601": D("30.00"),
        "602": D("0.00"),
        "620": D("30.00"),
        "699": D("30.00"),
    }


def test_credit_carried_over_when_the_credit_exceeds_the_tax_generated():  # G71
    result = run([inv("401", "1000", "150"), inv("500", "1200", "180")])
    assert values(result, "601", "602", "620", "699") == {
        "601": D("0.00"),
        "602": D("30.00"),
        "620": D("0.00"),  # max(601 - 602 ..., 0)
        "699": D("0.00"),
    }


def test_620_applies_the_credit_the_retentions_and_the_adjustments():  # E96
    result = run(
        [inv("401", "1000", "150"), inv("500", "800", "120"), inv("609", "0", "10")],
        {"610": D("5"), "621": D("4")},
    )
    assert values(result, "601", "609", "620", "621", "699") == {
        "601": D("30.00"),
        "609": D("10.00"),
        "620": D("25.00"),  # 30 - 10 + 5
        "621": D("4.00"),
        "699": D("29.00"),  # I98: 620 + 621
    }


def test_the_payment_totals_chain_to_902():  # I116, I118, I137
    result = run(
        [
            inv("401", "1000", "150"),
            inv("500", "800", "120"),
            inv("721", "0", "10"),
        ],
        {"800": D("3"), "802": D("2"), "898": D("9")},
    )
    assert values(result, "799", "801", "859", "902") == {
        "799": D("10.00"),
        "801": D("5.00"),  # 799 - 800 - 802
        "859": D("35.00"),  # 699 + 801
        "902": D("26.00"),  # 859 - 898
    }


def test_615_617_618_619_stay_manual():
    for code in ("615", "617", "618", "619"):
        assert FORM_104.casillero(code).kind is Kind.MANUAL
        assert FORM_104.casillero(code).default is None


def test_casilleros_of_the_2026_form_missing_from_table_1():
    for code in ("623", "624", "625", "492"):
        casillero = FORM_104.casillero(code)
        assert casillero.concept is None
        assert casillero.kind is Kind.MANUAL
    assert run([], {"623": D("12")}).value("623") == D("12.00")


# --- 104: formula provenance ----------------------------------------------------------

# FORM-104 rows 9-21 / 42-55: the rows above the total
LAYOUT = ("409", "419", "509", "519")
PRINTED = {
    "482": "c429",  # I30
    "485": "c482-c484",  # I33
    "499": "c483+c484",  # I36
    "529": "c520+c521+c534+c560+c523+c524+c525+c526-c527",  # A63
    "563": "ratio(c411+c412+c420+c435+c415+c416+c417+c418, c419)",  # I62
    "799": "c721+c723+c725+c727+c729+c731",  # I113
    "801": "c799-c800-c802",  # I116
    "699": "c620+c621",  # I98
    "859": "c699+c801",  # I118
    "902": "c859-c898",  # I137
}


def test_layout_confirmed_totals_have_their_own_source_marker():
    for code in LAYOUT:
        assert FORM_104.casillero(code).source is Source.FORM_LAYOUT, code


def test_printed_formulas_are_the_ones_of_the_official_form():
    for code, formula in PRINTED.items():
        casillero = FORM_104.casillero(code)
        assert casillero.source is Source.FORM_FORMULA, code
        assert (casillero.formula or casillero.default) == formula, code
    for code, formula in (
        ("564", "c529*c563"),  # A63 "Valor sugerido"
        ("601", "max(c499-c564, 0)"),  # G70
        (
            "620",
            "max(c601-c602-c603-c604-c605-c606-c607-c608-c609"
            "+c610+c611+c612+c613+c614, 0)",
        ),  # E96
    ):
        casillero = FORM_104.casillero(code)
        assert casillero.kind is Kind.MANUAL and casillero.default == formula
        assert casillero.source is Source.FORM_FORMULA, code


def test_429_keeps_a_confirmed_source():
    assert FORM_104.casillero("429").source in (Source.GUIDE, Source.FORM_FORMULA)


def test_only_602_stays_unverified_in_the_104():
    # 602 = max(c564 - c499, 0): the form prints only the condition (G71).
    assert run([]).unverified == ("602",)
    assert run([], {"602": D("1")}).unverified == ()  # typed in: the taxpayer's number


# --- 104: cross-check semantics -------------------------------------------------------


def test_518_rise_notes_are_in_509_and_519_and_give_no_credit():
    result = run([inv("508", "100"), inv("500", "200", "30")])
    assert values(result, "508", "518", "509", "519") == {
        "508": D("100.00"),
        "518": D("100.00"),
        "509": D("300.00"),
        "519": D("300.00"),
    }
    assert result.value("529") == D("30.00")  # nothing from 518


def test_reimbursement_sales_are_informative_and_outside_409_419_429():
    result = run([inv("434", "500", "60"), inv("401", "100", "15")])
    assert values(result, "434", "444", "454") == {
        "434": D("500.00"),
        "444": D("500.00"),
        "454": D("60.00"),
    }
    assert values(result, "409", "419", "429") == {
        "409": D("100.00"),
        "419": D("100.00"),
        "429": D("15.00"),
    }


# --- 103 ------------------------------------------------------------------------------


def test_103_499_is_printed_in_the_form():  # FORM-103 R123
    casillero = FORM_103.casillero("499")
    assert casillero.formula == "c399+c498"
    assert casillero.source is Source.FORM_FORMULA


def test_103_subtotals_stay_unverified():
    result = compute_form(FORM_103, 2025, 10, [])
    assert {"349", "399", "497", "498"} <= set(result.unverified)
    assert "499" not in result.unverified


def test_3440_is_3_percent_from_june_2026_and_2_75_before():
    label = casillero_label("3440", date(2026, 6, 1))
    assert "3%" in label and "Incluye pago utilidades a extrabajadores" in label
    assert "2,75%" in casillero_label("3440", date(2026, 5, 31))
    assert casillero_label("302", date(2026, 6, 1)) == FORM_103.casillero("302").label


def test_code_340_stays_ambiguous():
    assert "340" in AMBIGUOUS_CODES
    with pytest.raises(TaxFormError, match="ambiguous"):
        withholding_line("340", D("1"), D("1"))


def test_500_and_501_exist_from_november_2025_only():
    before, after = date(2025, 10, 1), date(2025, 11, 1)
    assert not {"500", "501"} & {c.code for c in FORM_103.at(before)}
    assert {"500", "501"} <= {c.code for c in FORM_103.at(after)}
    assert FORM_103.casillero("500").kind is Kind.MANUAL
    total = FORM_103.casillero("501")
    assert (total.formula, total.source) == ("c499-c500", Source.INFERRED)
    with pytest.raises(TaxFormError, match="500"):
        compute_form(FORM_103, 2025, 10, [], {"500": D("1")})


def test_902_before_november_2025_is_499_less_the_imputed_tax():  # FORM-103 R135
    result = compute_form(
        FORM_103,
        2025,
        10,
        [withholding_line("303", D("1000"), D("100"))],
        {"898": D("20")},
    )
    assert result.value("499") == D("100.00")
    assert result.value("902") == D("80.00")
    assert "902" not in result.unverified
    with pytest.raises(TaxFormError, match="computed"):
        compute_form(FORM_103, 2025, 10, [], {"902": D("1")})


def test_902_from_november_2025_goes_through_the_compensation_and_is_unverified():
    result = compute_form(
        FORM_103,
        2026,
        4,
        [withholding_line("303", D("1000"), D("100"))],
        {"500": D("30"), "898": D("20")},
    )
    assert values(result, "499", "501", "902") == {
        "499": D("100.00"),
        "501": D("70.00"),
        "902": D("50.00"),
    }
    assert {"501", "902"} <= set(result.unverified)
