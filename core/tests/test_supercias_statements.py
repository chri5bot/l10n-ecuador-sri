"""ESF and ERI computed from account balances, checked and rendered as Supercias TXT."""

from __future__ import annotations

from decimal import Decimal

import pytest

from sri_ec.supercias.plan import Statement, plan
from sri_ec.supercias.statements import (
    INFERRED_TOTALS,
    AccountBalance,
    ResultEntry,
    accumulate_earlier_results,
    compute_eri,
    compute_esf,
    render_txt,
)

D = Decimal


def bal(code, balance, supercias, ref=""):
    """``balance`` is debit minus credit, as Odoo stores it."""
    return AccountBalance(code, supercias, D(balance), name=code, ref=ref or code)


def test_esf_signs_by_section_and_rolls_up():
    result = compute_esf(
        2025,
        [
            bal("11010101", "1000.00", "1010101"),  # caja
            bal("11010201", "2500.50", "1010103"),  # bancos privados
            bal("12010501", "-300.00", "1020112"),  # depreciación acumulada
            bal("21030101", "-1200.00", "201030102"),  # proveedores locales
            bal("31010101", "-800.00", "30101"),  # capital
        ],
    )
    assert result.value("1010101") == D("1000.00")
    assert result.value("10101") == D("3500.50")
    assert result.value("1020112") == D("-300.00")
    assert result.value("201030102") == D("1200.00")
    assert result.value("30101") == D("800.00")
    assert result.value("1") == D("3200.50")
    assert result.value("2") == D("1200.00")


def test_esf_period_results_split_by_sign():
    gain = compute_esf(2025, [], current_result=D("150.25"), prior_result=D("-40"))
    assert gain.value("30701") == D("150.25")
    assert gain.value("30702") == D("0.00")
    assert gain.value("30601") == D("0.00")
    assert gain.value("30602") == D("-40.00")
    loss = compute_esf(2025, [], current_result=D("-10"), prior_result=D("5"))
    assert loss.value("30701") == D("0.00")
    assert loss.value("30702") == D("-10.00")
    assert loss.value("30601") == D("5.00")
    assert loss.value("3") == D("-5.00")


def test_esf_cuadre_check():
    balanced = compute_esf(
        2025,
        [bal("1101", "100", "1010101"), bal("2101", "-60", "201030102")],
        current_result=D("40"),
    )
    assert balanced.cuadre_difference == D("0.00")
    assert "cuadre" not in {w.kind for w in balanced.warnings}
    unbalanced = compute_esf(2025, [bal("1101", "100", "1010101")])
    assert unbalanced.cuadre_difference == D("100.00")
    assert [w.kind for w in unbalanced.warnings] == ["cuadre"]


def test_eri_signs_and_inferred_totals():
    result = compute_eri(
        2025,
        [
            bal("410101", "-10000", "40101"),  # venta de bienes
            bal("4111", "500", "40112"),  # descuento en ventas
            bal("4303", "-200", "40303"),  # otros ingresos
            bal("510102", "6000", "5010102"),  # compras netas locales
            bal("520201", "1500", "5020201"),  # sueldos administrativos
            bal("520310", "100", "5020301"),  # intereses (non-leaf: rejected)
            bal("ptu", "330", "601"),  # 15 % trabajadores
            bal("ir", "467.50", "603"),  # impuesto a la renta
        ],
    )
    assert result.value("40112") == D("-500.00")
    assert result.value("401") == D("9500.00")
    assert result.value("501") == D("6000.00")
    assert result.value("402") == D("3500.00")
    assert result.value("600") == D("2200.00")
    assert result.value("602") == D("1870.00")
    assert result.value("604") == D("1402.50")
    assert result.value("607") == D("1402.50")
    assert result.value("707") == D("1402.50")
    assert result.value("801") == D("1402.50")
    assert set(result.inferred) == set(INFERRED_TOTALS)
    kinds = [(w.kind, w.ref) for w in result.warnings]
    assert ("not_leaf", "520310") in kinds


def test_rounding_after_summing():
    result = compute_esf(
        2025,
        [bal("a", "0.004", "1010101"), bal("b", "0.004", "1010101")],
    )
    assert result.value("1010101") == D("0.01")


def test_unmapped_and_unknown_codes_are_warned_and_left_out():
    result = compute_esf(
        2025,
        [
            bal("1199", "50", None),
            bal("1198", "0", None),
            bal("1197", "70", "999999"),
            bal("4101", "-5", "40101"),  # an ERI code in the ESF
        ],
    )
    kinds = [(w.kind, w.ref) for w in result.warnings if w.kind != "cuadre"]
    assert kinds == [
        ("unmapped", "1199"),
        ("unknown_code", "1197"),
        ("unknown_code", "4101"),
    ]
    assert result.value("1") == D("0.00")


def test_sign_mismatch_is_warned():
    result = compute_esf(
        2025,
        [bal("1201", "20", "1020112"), bal("2101", "-20", "201030102")],
    )
    assert [(w.kind, w.code) for w in result.warnings] == [("sign", "1020112")]


def test_drill_down_keeps_the_sources():
    result = compute_esf(
        2025, [bal("1", "5", "1010101", "acc-1"), bal("2", "6", "1010101", "acc-2")]
    )
    assert [b.ref for b in result.row("1010101").sources] == ["acc-1", "acc-2"]
    assert result.row("10101").sources == ()


def test_txt_lists_every_row_with_supercias_format():
    result = compute_esf(
        2025,
        [bal("1", "1234567.5", "1010101"), bal("2", "-0.004", "1020112")],
    )
    text = render_txt(result)
    lines = text.splitlines()
    assert len(lines) == len(plan(Statement.ESF))
    assert lines[0] == "1 1234567.50"
    assert "1010101 1234567.50" in lines
    assert "1010102 0.00" in lines
    assert "1020112 0.00" in lines  # -0.00 is written 0.00
    assert all(line.count(" ") == 1 for line in lines)
    assert "," not in text
    assert text.endswith("\n")
    negative = render_txt(compute_esf(2025, [bal("1", "-3", "1010101")]))
    assert "1010101 -3.00" in negative.splitlines()


def test_unknown_row_lookup():
    result = compute_eri(2025, [])
    with pytest.raises(KeyError):
        result.value("1")


def test_deferred_tax_income_adds_to_continuing_operations():
    result = compute_eri(
        2025,
        [
            bal("410101", "-1000", "40101"),
            bal("diferido-gasto", "30", "605"),
            bal("diferido-ingreso", "-50", "606"),  # credit balance: income
        ],
    )
    assert result.value("606") == D("50.00")
    assert result.value("607") == D("1020.00")
    assert result.value("707") == D("1020.00")


def test_booked_results_are_split_by_sign_with_the_unclosed_ones():
    booked_loss = compute_esf(2025, [bal("3701", "100", "30701")])
    assert booked_loss.value("30701") == D("0.00")
    assert booked_loss.value("30702") == D("-100.00")
    netted = compute_esf(
        2025,
        [bal("3701", "-300", "30701"), bal("3602", "80", "30602")],
        current_result=D("-500"),
        prior_result=D("200"),
    )
    assert netted.value("30701") == D("0.00")
    assert netted.value("30702") == D("-200.00")
    assert netted.value("30601") == D("120.00")
    assert netted.value("30602") == D("0.00")
    assert [b.ref for b in netted.row("30702").sources] == ["3701"]


def _with_allocation(results, entries):
    """The ESF of 2025 with ``results`` per year and ``entries`` on account 3701."""
    results = {year: D(amount) for year, amount in results.items()}
    entries = [
        ResultEntry("3701", year, D(amount), closing)
        for year, amount, *rest in entries
        for closing in (rest[0] if rest else False,)
    ]
    balance = sum((entry.amount for entry in entries), D("0"))
    balances = [bal("3701", balance, "30701"), bal("1101", "0", "1010101")]
    prior = sum((amount for year, amount in results.items() if year < 2025), D("0"))
    current = results.get(2025, D("0"))
    balances = accumulate_earlier_results(2025, balances, results, entries)
    return compute_esf(2025, balances, current_result=current, prior_result=prior)


@pytest.mark.parametrize(
    ("results", "entries", "expected"),
    [
        # Existing cases (2025 earns 1200; earlier results and entries in 2024):
        ({2024: "500", 2025: "1200"}, [(2024, "500")], ("0", "0", "1200", "0")),
        ({2024: "500", 2025: "1200"}, [(2025, "500")], ("0", "0", "1200", "0")),
        ({2024: "500", 2025: "1200"}, [(2025, "800")], ("0", "0", "900", "0")),
        (
            {2024: "0", 2025: "1200"},
            [(2024, "-500", True), (2025, "500")],
            ("0", "0", "1200", "0"),
        ),
        # An imported opening balance:
        ({2025: "1200"}, [(2024, "-500"), (2025, "500")], ("0", "0", "1200", "0")),
        ({2024: "500", 2025: "1200"}, [], ("500", "0", "1200", "0")),
        ({2024: "-500", 2025: "1200"}, [(2025, "-500")], ("0", "0", "1200", "0")),
        ({2025: "1200"}, [(2025, "300")], ("0", "0", "900", "0")),
        (
            {2024: "-500", 2025: "1200"},
            [(2025, "-500"), (2025, "1200")],
            ("0", "0", "0", "0"),
        ),
        # Mixed earlier years and closing entries:
        (
            {2023: "-300", 2024: "500", 2025: "1200"},
            [(2025, "500")],
            ("0", "-300", "1200", "0"),
        ),
        (
            {2023: "500", 2024: "-300", 2025: "1200"},
            [(2025, "-300")],
            ("500", "0", "1200", "0"),
        ),
        (
            {2023: "500", 2024: "-300", 2025: "1200"},
            [(2025, "200")],
            ("0", "0", "1200", "0"),
        ),
        (
            {2023: "500", 2024: "-300", 2025: "1200"},
            [(2024, "200"), (2025, "1200")],
            ("0", "0", "0", "0"),
        ),
        (
            {2023: "500", 2024: "-300", 2025: "1200"},
            [(2025, "1400")],
            ("0", "0", "0", "0"),
        ),
        (
            {},
            [(2024, "500", True), (2025, "-1200", True)],
            ("0", "-500", "1200", "0"),
        ),
        (
            {2024: "500", 2025: "-300"},
            [(2025, "200")],
            ("300", "0", "0", "-300"),
        ),
    ],
)
def test_allocations_settle_the_earlier_results_first(results, entries, expected):
    result = _with_allocation(results, entries)
    assert tuple(
        result.value(code) for code in ("30601", "30602", "30701", "30702")
    ) == tuple(D(value) for value in expected)


def test_comprehensive_income_booked_in_equity_is_warned():
    movements = [
        bal("3502", "-1000", "30502"),
        bal("3503", "0", "30503"),  # revalued and realized in the same year
        bal("3101", "-50", "30101"),
        bal("3999", "-50", None),
    ]
    result = compute_eri(2025, [], equity_movements=movements)
    assert [(w.kind, w.ref, w.code) for w in result.warnings] == [
        ("oci", "3502", "800"),
        ("oci", "3503", "800"),
    ]
    assert "check them" in result.warnings[0].message
    assert result.value("800") == D("0.00")
    assert result.value("801") == D("0.00")


def test_year_end_closing_entries_are_warned():
    result = compute_eri(
        2025,
        [],
        closing=["MISC/2025/12/0001"],
        mixed=["MISC/2025/12/0002"],
    )
    assert [(w.kind, w.message) for w in result.warnings] == [
        (
            "closing",
            "entry MISC/2025/12/0001 closes income and expenses into equity: "
            "the ERI does not include it",
        ),
        (
            "closing",
            "entry MISC/2025/12/0002 closes income and expenses together with other "
            "accounts: the ERI includes it, check the rows",
        ),
    ]
