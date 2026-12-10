"""Cross-check of the 104 / 103 results against the ATS of the same period."""

from datetime import date
from decimal import Decimal as D

from sri_ec.ats import (
    Ats,
    AtsIncomeWithholding,
    AtsModifiedDocument,
    AtsPurchase,
    AtsSale,
    AtsVatWithholding,
    AtsWithholdingDocument,
)
from sri_ec.tax_forms import (
    FORM_103,
    FORM_104,
    TaxFormLine,
    compute_form,
)
from sri_ec.tax_forms.catalog_103 import withholding_line
from sri_ec.tax_forms.crosscheck import (
    TOLERANCE,
    Discrepancy,
    DiscrepancyKind,
    cross_check,
)

PERIOD = (2026, 9)


def line(key, base, tax="0", ref="X", doc="01"):
    return TaxFormLine.of(key, D(base), D(tax), doc_type=doc, move_ref=ref)


def sale(**kw):
    values = {
        "customer_id_type": "05",
        "customer_id": "1712345678",
        "doc_type": "18",
        "emission": "E",
        "establishment": "001",
        "base_taxed": D("0"),
        "iva": D("0"),
    }
    values.update(kw)
    return AtsSale(**values)


def purchase(**kw):
    values = {
        "support_code": "01",
        "supplier_id_type": "01",
        "supplier_id": "1799004018001",
        "doc_type": "01",
        "accounting_date": date(2026, 9, 10),
        "establishment": "001",
        "emission_point": "002",
        "sequential": "000000123",
        "issue_date": date(2026, 9, 8),
        "authorization": "0809202601179900401800120010020000001231234567818",
        "base_taxed": D("100.00"),
        "iva": D("15.00"),
    }
    values.update(kw)
    return AtsPurchase(**values)


WITHHOLDING_DOC = AtsWithholdingDocument(
    "001",
    "001",
    "000000045",
    "1109202607179001234500120010010000000451234567811",
    date(2026, 9, 11),
)


def withheld_purchase(**over):
    values = {
        "base_taxed": D("400"),
        "iva": D("60"),
        "vat_withheld": (AtsVatWithholding(D("30"), D("18")),),
        "income_withheld": (
            AtsIncomeWithholding("303", D("400"), D("10"), D("40")),
            AtsIncomeWithholding("304A", D("100"), D("8"), D("8")),
        ),
        "withholding": WITHHOLDING_DOC,
    }
    values.update(over)
    return purchase(**values)


def make_ats(sales=(), purchases=(), year=2026, month=9):
    return Ats(
        ruc="1790012345001",
        legal_name="Empresa de Pruebas SA",
        year=year,
        month=month,
        establishments=("001",),
        sales=tuple(sales),
        purchases=tuple(purchases),
    )


def consistent():
    """Books and ATS of one month that agree."""
    sales = [
        sale(base_taxed=D("1000"), iva=D("150"), valor_ret_iva=D("30")),
        sale(base_taxed=D("500"), iva=D("75"), base_zero=D("100")),
        sale(doc_type="04", base_taxed=D("100"), iva=D("15")),
        sale(doc_type="41", base_taxed=D("999"), iva=D("1")),  # reimbursement: apart
    ]
    credit_note = purchase(
        doc_type="04",
        sequential="000000124",
        base_taxed=D("50"),
        iva=D("7.5"),
        modified=AtsModifiedDocument(
            "01",
            "001",
            "002",
            "000000123",
            "0809202601179900401800120010020000001231234567818",
        ),
    )
    purchases = [
        withheld_purchase(),
        purchase(
            sequential="000000125", base_taxed=D("0"), base_zero=D("80"), iva=D("0")
        ),
        credit_note,
    ]
    lines_104 = [
        line("401", "1000", "150", "F1"),
        line("401", "500", "75", "F2"),
        line("403", "100", ref="F2"),
        line("401", "100", "15", "NC1", "04"),
        line("609", "0", "30", "RET-C"),
        line("500", "400", "60", "C1"),
        line("507", "80", ref="C2"),
        line("500", "50", "7.5", "CNC", "04"),
        line("725", "0", "18", "RET-1"),
    ]
    lines_103 = [
        withholding_line("303", D("400"), D("40"), "RET-1"),
        withholding_line("304A", D("100"), D("8"), "RET-1"),
    ]
    return (
        compute_form(FORM_104, *PERIOD, lines_104),
        compute_form(FORM_103, *PERIOD, lines_103),
        make_ats(sales, purchases),
    )


def kinds(found):
    return [d.kind for d in found]


def test_books_and_ats_that_agree_have_no_discrepancy():
    f104, f103, ats = consistent()
    assert cross_check(f104, f103, ats) == []
    assert cross_check(f104, None, ats) == []
    assert cross_check(None, f103, ats) == []


def test_a_difference_within_the_tolerance_is_not_reported_and_one_cent_more_is():
    f104, f103, _ = consistent()
    _, _, ats = consistent()
    tweaked = make_ats(
        [
            sale(base_taxed=D("1000.01"), iva=D("150"), valor_ret_iva=D("30")),
            *ats.sales[1:],
        ],
        ats.purchases,
    )
    assert TOLERANCE == D("0.01")
    assert cross_check(f104, f103, tweaked) == []
    off = make_ats(
        [
            sale(base_taxed=D("1000.02"), iva=D("150"), valor_ret_iva=D("30")),
            *ats.sales[1:],
        ],
        ats.purchases,
    )
    found = cross_check(f104, f103, off)
    assert kinds(found) == [DiscrepancyKind.SALES_TAXED_BASE]
    assert found[0] == Discrepancy(
        DiscrepancyKind.SALES_TAXED_BASE,
        "104",
        ("411", "412", "420", "435"),
        D("1400.00"),
        D("1400.02"),
        D("-0.02"),
    )


def test_a_custom_tolerance_is_honoured():
    f104, f103, ats = consistent()
    off = make_ats(
        [
            sale(base_taxed=D("1000.50"), iva=D("150"), valor_ret_iva=D("30")),
            *ats.sales[1:],
        ],
        ats.purchases,
    )
    assert cross_check(f104, f103, off, tolerance=D("1")) == []
    assert cross_check(f104, f103, off) != []


def test_a_sale_missing_from_the_books_is_reported_for_base_iva_and_zero_rate():
    f104, f103, ats = consistent()
    extra = make_ats(
        [*ats.sales, sale(base_taxed=D("200"), iva=D("30"), base_zero=D("5"))],
        ats.purchases,
    )
    assert kinds(cross_check(f104, f103, extra)) == [
        DiscrepancyKind.SALES_TAXED_BASE,
        DiscrepancyKind.SALES_IVA,
        DiscrepancyKind.SALES_ZERO_BASE,
    ]


def test_sales_not_subject_and_iva_withheld_by_customers():
    f104, f103, ats = consistent()
    changed = make_ats(
        [
            sale(base_taxed=D("1000"), iva=D("150"), valor_ret_iva=D("25")),
            *ats.sales[1:],
            sale(base_not_subject=D("60")),
        ],
        ats.purchases,
    )
    found = cross_check(f104, f103, changed)
    assert kinds(found) == [
        DiscrepancyKind.SALES_NOT_SUBJECT,
        DiscrepancyKind.IVA_WITHHELD_BY_CUSTOMERS,
    ]
    assert found[0].form_value == D("0.00")
    assert found[0].ats_value == D("60.00")
    assert found[1].casilleros == ("609",)


def test_purchases_are_compared_by_taxed_base_iva_zero_rate_and_exempt():
    f104, f103, ats = consistent()
    changed = make_ats(
        ats.sales,
        [
            *ats.purchases,
            purchase(
                sequential="000000130",
                base_taxed=D("10"),
                iva=D("1.5"),
                base_zero=D("2"),
                base_not_subject=D("3"),
                base_exempt=D("4"),
            ),
        ],
    )
    assert kinds(cross_check(f104, f103, changed)) == [
        DiscrepancyKind.PURCHASES_TAXED_BASE,
        DiscrepancyKind.PURCHASES_IVA,
        DiscrepancyKind.PURCHASES_ZERO_BASE,
        DiscrepancyKind.PURCHASES_NOT_SUBJECT,
        DiscrepancyKind.PURCHASES_EXEMPT,
    ]


def test_iva_withheld_to_suppliers_is_compared_per_percentage():
    f104, f103, ats = consistent()
    bad = withheld_purchase(
        vat_withheld=(
            AtsVatWithholding(D("30"), D("18")),
            AtsVatWithholding(D("100"), D("5")),
        )
    )
    found = cross_check(f104, f103, make_ats(ats.sales, [bad, *ats.purchases[1:]]))
    assert [(d.kind, d.casilleros, d.form_value, d.ats_value) for d in found] == [
        (DiscrepancyKind.IVA_WITHHELD, ("731",), D("0.00"), D("5.00"))
    ]


def test_income_withheld_is_compared_per_casillero_through_the_code_map():
    f104, f103, ats = consistent()
    other = withheld_purchase(
        income_withheld=(
            AtsIncomeWithholding("303", D("400"), D("10"), D("41")),
            AtsIncomeWithholding("304A", D("120"), D("8"), D("9.6")),
        )
    )
    found = cross_check(f104, f103, make_ats(ats.sales, [other, *ats.purchases[1:]]))
    assert [(d.kind, d.casilleros) for d in found] == [
        (DiscrepancyKind.INCOME_WITHHELD, ("353",)),
        (DiscrepancyKind.INCOME_BASE, ("304",)),
        (DiscrepancyKind.INCOME_WITHHELD, ("354",)),
    ]


def test_a_retention_in_the_books_but_not_in_the_ats_is_reported_as_zero_there():
    f104, _, ats = consistent()
    f103 = compute_form(
        FORM_103,
        *PERIOD,
        [
            withholding_line("303", D("400"), D("40")),
            withholding_line("304A", D("100"), D("8")),
            withholding_line("307", D("100"), D("3")),
        ],
    )
    found = cross_check(f104, f103, ats)
    assert [(d.kind, d.casilleros, d.ats_value) for d in found] == [
        (DiscrepancyKind.INCOME_BASE, ("307",), D("0.00")),
        (DiscrepancyKind.INCOME_WITHHELD, ("357",), D("0.00")),
    ]


def test_an_ats_income_code_without_a_casillero_is_reported_not_guessed():
    f104, f103, ats = consistent()
    odd = withheld_purchase(
        income_withheld=(
            AtsIncomeWithholding("303", D("400"), D("10"), D("40")),
            AtsIncomeWithholding("304A", D("100"), D("8"), D("8")),
            AtsIncomeWithholding("340", D("50"), D("2"), D("1")),
            AtsIncomeWithholding("ZZZ", D("10"), D("1"), D("0.10")),
        )
    )
    found = cross_check(f104, f103, make_ats(ats.sales, [odd, *ats.purchases[1:]]))
    assert [(d.kind, d.detail) for d in found] == [
        (DiscrepancyKind.UNMAPPED_CODE, "340"),
        (DiscrepancyKind.UNMAPPED_CODE, "ZZZ"),
    ]
    assert found[0].ats_value == D("1.00")


def test_a_period_that_differs_is_the_only_finding_for_that_form():
    f104, f103, ats = consistent()
    august = make_ats(ats.sales[:1], (), month=8)
    found = cross_check(f104, f103, august)
    assert [(d.kind, d.form) for d in found] == [
        (DiscrepancyKind.PERIOD, "104"),
        (DiscrepancyKind.PERIOD, "103"),
    ]
    assert "2026-09" in found[0].detail and "2026-08" in found[0].detail


def test_the_result_is_deterministic_and_typed():
    f104, f103, ats = consistent()
    changed = make_ats([], [])
    first = cross_check(f104, f103, changed)
    assert first == cross_check(f104, f103, changed)
    assert all(isinstance(d, Discrepancy) for d in first)
    assert all(abs(d.difference) > TOLERANCE for d in first)
    assert all(d.difference == d.form_value - d.ats_value for d in first)
