"""Golden scenarios for the form 104 engine: expected values computed by hand."""

from decimal import Decimal as D

import pytest

from sri_ec.tax_forms import FORM_104, Kind, TaxFormError, TaxFormLine, compute_form

JAN_2026 = (2026, 1)


def inv(key, base, tax="0", ref="INV", doc="01"):
    return TaxFormLine.of(key, D(base), D(tax), doc_type=doc, move_ref=ref)


def nc(key, base, tax="0", ref="NC"):
    return TaxFormLine.of(key, D(base), D(tax), doc_type="04", move_ref=ref)


def run(lines, manual=None, period=JAN_2026):
    return compute_form(FORM_104, *period, lines, manual)


def values(result, *codes):
    return {code: result.value(code) for code in codes}


# --- sales ---------------------------------------------------------------------------


def test_local_sales_15_percent_net_of_a_credit_note():
    result = run(
        [
            inv("401", "1000", "150", "F-1"),
            inv("401", "500", "75", "F-2"),
            nc("401", "100", "15", "NC-1"),
        ]
    )
    assert values(result, "401", "411", "421") == {
        "401": D("1500.00"),  # gross: the credit note is not in it
        "411": D("1400.00"),
        "421": D("210.00"),
    }
    assert values(result, "409", "419", "429", "482", "484", "485", "499") == {
        "409": D("1500.00"),
        "419": D("1400.00"),
        "429": D("210.00"),
        "482": D("210.00"),
        "484": D("210.00"),  # nothing deferred: all liquidated this month
        "485": D("0.00"),
        "499": D("210.00"),
    }


def test_debit_notes_add_like_invoices():
    result = run([inv("401", "100", "15", "F-1"), inv("401", "20", "3", "ND-1", "05")])
    assert values(result, "401", "411", "421") == {
        "401": D("120.00"),
        "411": D("120.00"),
        "421": D("18.00"),
    }


def test_sales_mix_5_percent_zero_rate_fixed_assets_exports_and_not_subject():
    lines = [
        inv("401", "1000", "150"),
        inv("402", "800", "120"),  # fixed assets
        inv("425", "200", "10"),  # 5 % construction materials
        inv("403", "100"),  # 0 % without tax credit
        inv("405", "300"),  # 0 % with tax credit
        nc("405", "50"),
        inv("407", "1000"),  # exports of goods
        inv("408", "400"),  # exports of services
        inv("431", "70"),  # not subject / exempt: outside the totals
    ]
    result = run(lines)
    assert values(result, "412", "422", "435", "445", "415", "441") == {
        "412": D("800.00"),
        "422": D("120.00"),
        "435": D("200.00"),
        "445": D("10.00"),
        "415": D("250.00"),
        "441": D("70.00"),
    }
    assert result.value("409") == D("3800.00")  # 1000+800+200+100+300+1000+400
    assert result.value("419") == D("3750.00")  # the credit note: -50
    assert result.value("429") == D("280.00")  # 150+120+10
    # 563 follows the official form (FORM-104 I62), which counts 435 too
    assert result.value("563") == D("0.9733")  # (1000+800+200+250+1000+400)/3750


def test_adjustments_for_a_rate_difference_enter_429():
    result = run(
        [inv("401", "3900", "468")],
        {"423": D("40"), "424": D("10")},  # instructivo 2017: 468 + 40 = 508
    )
    assert result.value("429") == D("498.00")


def test_manual_values_and_carry_overs():
    result = run(
        [inv("401", "1000", "150")],
        {"483": D("25"), "484": D("100"), "480": D("500")},
    )
    assert values(result, "482", "484", "485", "499") == {
        "482": D("150.00"),
        "484": D("100.00"),
        "485": D("50.00"),  # 482 - 484, goes to 483 of next month
        "499": D("125.00"),  # 483 + 484
    }
    assert result.entry("484").typed_in
    assert not result.entry("482").typed_in


# --- purchases -----------------------------------------------------------------------


def test_purchases_goods_services_assets_imports_and_credit_notes():
    lines = [
        inv("500", "400", "60", "C-1"),  # goods, with tax credit
        nc("500", "100", "15", "C-NC"),
        inv("501", "1000", "150", "C-2"),  # fixed assets
        inv("502", "100", "15", "C-3"),  # no tax credit
        inv("503", "200", "30", "LIQ-1"),  # imported services
        inv("504", "300", "45", "DAI-1"),  # imported goods
        inv("507", "80", ref="C-4"),  # 0 %
        inv("508", "40", ref="NV-1"),  # RISE / negocio popular
        inv("531", "25", ref="C-5"),  # not subject
    ]
    result = run(lines)
    assert values(result, "500", "510", "520") == {
        "500": D("400.00"),
        "510": D("300.00"),
        "520": D("45.00"),
    }
    assert result.value("509") == D("2120.00")  # 400+1000+100+200+300+80+40
    assert result.value("519") == D("2020.00")  # the credit note: -100
    # tax with credit: 520 + 521 + 523 + 524 = 45 + 150 + 30 + 45; 522 is not credit
    assert result.value("529") == D("270.00")
    assert result.value("522") == D("15.00")


def test_purchase_rate_difference_adjustments_enter_529():
    # instructivo 2017: 520 = 120, adjustment 527 = 40 -> 529 = 80
    result = run([inv("500", "1000", "120")], {"527": D("40")})
    assert result.value("529") == D("80.00")
    assert run([inv("500", "1000", "120")], {"526": D("40")}).value("529") == D(
        "160.00"
    )


# --- IVA withheld --------------------------------------------------------------------


def test_iva_withheld_to_suppliers_by_percentage():
    lines = [
        inv("721", "0", "5", "RET-1"),
        inv("723", "0", "7", "RET-2"),
        inv("725", "0", "12", "RET-3"),
        inv("727", "0", "20", "RET-4"),
        inv("729", "0", "9", "RET-5"),
        inv("731", "0", "30", "RET-6"),
        inv("731", "0", "10", "RET-7"),
    ]
    result = run(lines)
    assert result.value("731") == D("40.00")
    assert result.value("799") == D("93.00")
    assert result.value("801") == D("93.00")
    assert run(lines, {"800": D("3"), "802": D("10")}).value("801") == D("80.00")


def test_iva_withheld_by_customers_feeds_609():
    result = run([inv("609", "0", "42.50", "RET-C-1")])
    assert result.value("609") == D("42.50")


# --- traceability, rounding, dates ---------------------------------------------------


def test_every_value_lists_the_lines_that_fed_it():
    a = inv("401", "1000", "150", "F-1")
    b = nc("401", "100", "15", "NC-1")
    result = run([a, b])
    gross = result.entry("401").contributions
    assert [(c.line.move_ref, c.value) for c in gross] == [("F-1", D("1000"))]
    net = result.entry("411").contributions
    assert [(c.line.move_ref, c.value) for c in net] == [
        ("F-1", D("1000")),
        ("NC-1", D("-100")),
    ]
    assert all(c.role is Kind.NET for c in net)
    tax = result.entry("421").contributions
    assert [c.value for c in tax] == [D("150"), D("-15")]
    assert result.entry("429").contributions == ()  # a total has no lines of its own
    assert result.entry("429").casillero.kind is Kind.TOTAL


def test_values_are_rounded_half_up_to_cents_after_summing():
    result = run([inv("401", "10.004", "1.5"), inv("401", "10.004", "1.5")])
    assert result.value("411") == D("20.01")  # 20.008, not 10.00 + 10.00
    assert run([inv("401", "100.005", "0")]).value("411") == D("100.01")


def test_casilleros_without_data_are_present_with_zero():
    result = run([])
    assert result.value("411") == D("0.00")
    assert result.value("429") == D("0.00")
    assert result.value("563") == D("0")


def test_five_percent_exists_from_april_2024_only():
    line = inv("425", "100", "5")
    assert run([line], period=(2024, 4)).value("435") == D("100.00")
    with pytest.raises(TaxFormError, match="425.*2024-03"):
        run([line], period=(2024, 3))
    with pytest.raises(TaxFormError, match="560"):
        run([], {"560": D("1")}, period=(2024, 3))


def test_inferred_totals_are_reported_as_unverified():
    result = run([])
    assert result.unverified == ("602",)  # the only formula no document states
    assert "429" not in result.unverified  # backed by the instructivo examples
    assert "563" not in result.unverified


def test_the_result_names_its_period():
    result = run([], period=(2026, 2))
    assert (result.form, result.year, result.month) == ("104", 2026, 2)


# --- invalid input -------------------------------------------------------------------


def test_lines_are_validated():
    with pytest.raises(TaxFormError, match="negative"):
        TaxFormLine.of("401", D("-1"), D("0"))
    with pytest.raises(TaxFormError, match="sign"):
        TaxFormLine("401", D("1"), D("0"), sign=2)
    with pytest.raises(TaxFormError, match="credit note"):
        TaxFormLine("401", D("1"), D("0"), doc_type="04", sign=1)
    with pytest.raises(TaxFormError, match="credit note"):
        TaxFormLine("401", D("1"), D("0"), doc_type="01", sign=-1)
    with pytest.raises(TaxFormError, match="finite"):
        TaxFormLine.of("401", D("NaN"), D("0"))


def test_unknown_group_or_misrouted_amounts_are_rejected():
    with pytest.raises(TaxFormError, match="no line group 999"):
        run([inv("999", "1")])
    with pytest.raises(TaxFormError, match="403.*no tax casillero"):
        run([inv("403", "100", "12")])
    with pytest.raises(TaxFormError, match="721.*no base casillero"):
        run([inv("721", "10", "1")])


def test_manual_values_may_only_fill_manual_casilleros():
    with pytest.raises(TaxFormError, match="409.*computed"):
        run([], {"409": D("1")})
    with pytest.raises(TaxFormError, match="411.*document lines"):
        run([], {"411": D("1")})
    with pytest.raises(TaxFormError, match="no casillero 1"):
        run([], {"1": D("1")})


def test_totals_ignore_casilleros_that_do_not_exist_yet():
    result = run([inv("401", "100", "12")], period=(2024, 3))  # no 5 % before April
    assert result.value("429") == D("12.00")
    assert result.value("409") == D("100.00")
    with pytest.raises(TaxFormError, match="has no casillero 445 in 2024-03"):
        result.entry("445")


def test_a_manual_casillero_outside_its_validity_is_rejected():
    from datetime import date

    from sri_ec.tax_forms import Casillero, FormCatalog

    catalog = FormCatalog(
        "t",
        (Casillero("100", "x", None, Kind.MANUAL, valid_from=date(2025, 1, 1)),),
        (),
    )
    assert compute_form(catalog, 2025, 1, [], {"100": D("3")}).value("100") == D("3.00")
    with pytest.raises(TaxFormError, match="100 does not exist on 2024-12"):
        compute_form(catalog, 2024, 12, [], {"100": D("3")})
