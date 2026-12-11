from datetime import date

import pytest

from sri_ec.tax_forms import (
    FORM_104,
    Casillero,
    FormCatalog,
    Kind,
    LineGroup,
    Source,
    TaxFormError,
)


def total(code, formula):
    return Casillero(
        code, code, None, Kind.TOTAL, formula=formula, source=Source.INFERRED
    )


def manual(code, **kw):
    return Casillero(code, code, None, Kind.MANUAL, **kw)


def test_a_formula_belongs_to_totals_only_and_a_total_names_its_source():
    with pytest.raises(TaxFormError, match="only totals carry a formula"):
        Casillero("1", "x", None, Kind.NET, formula="c2")
    with pytest.raises(TaxFormError, match="only totals carry a formula"):
        Casillero("1", "x", None, Kind.TOTAL)
    with pytest.raises(TaxFormError, match="formula source"):
        Casillero("1", "x", None, Kind.TOTAL, formula="c2")
    with pytest.raises(TaxFormError, match="only manual casilleros"):
        Casillero("1", "x", None, Kind.NET, default="c2")


def test_validity_window_is_inclusive():
    c = manual("100", valid_from=date(2024, 4, 1), valid_until=date(2025, 1, 1))
    assert not c.valid_on(date(2024, 3, 31))
    assert c.valid_on(date(2024, 4, 1))
    assert c.valid_on(date(2025, 1, 1))
    assert not c.valid_on(date(2025, 1, 2))


def test_catalog_rejects_duplicates_and_unknown_references():
    with pytest.raises(TaxFormError, match="duplicate casillero"):
        FormCatalog("t", (manual("100"), manual("100")), ())
    with pytest.raises(TaxFormError, match="duplicate group"):
        FormCatalog("t", (manual("100"),), (LineGroup("100"), LineGroup("100")))
    with pytest.raises(TaxFormError, match="unknown casillero 999"):
        FormCatalog("t", (total("100", "c999"),), ())
    with pytest.raises(TaxFormError, match="unknown casillero 999"):
        FormCatalog("t", (manual("100", default="c999"),), ())


def test_catalog_rejects_formula_cycles():
    with pytest.raises(TaxFormError, match="cycle"):
        FormCatalog("t", (total("100", "c200"), total("200", "c100")), ())


def test_lookups_name_the_form_in_their_errors():
    with pytest.raises(TaxFormError, match="form 104 has no casillero 1"):
        FORM_104.casillero("1")
    with pytest.raises(TaxFormError, match="form 104 has no line group 1"):
        FORM_104.group("1")
    assert FORM_104.group("401").net == "411"


def test_a_code_may_repeat_only_with_disjoint_validity_windows():
    def variant(formula, **window):
        return Casillero(
            "902",
            "902",
            None,
            Kind.TOTAL,
            formula=formula,
            source=Source.INFERRED,
            **window,
        )

    old = variant("c1", valid_until=date(2025, 10, 31))
    new = variant("c2", valid_from=date(2025, 11, 1))
    catalog = FormCatalog("t", (manual("1"), manual("2"), old, new), ())
    assert catalog.casillero("902") is new
    assert catalog.casillero("902", date(2025, 10, 1)) is old
    assert catalog.casillero("902", date(2025, 11, 1)) is new
    with pytest.raises(TaxFormError, match="duplicate casillero"):
        FormCatalog("t", (manual("1"), old, old), ())
    with pytest.raises(TaxFormError, match="duplicate casillero"):
        FormCatalog("t", (manual("1"), manual("1", valid_from=date(2025, 1, 1))), ())
    with pytest.raises(TaxFormError, match="no casillero 902 on"):
        FormCatalog("t", (manual("1"), old), ()).casillero("902", date(2026, 1, 1))


def test_a_manual_default_may_name_its_source_and_nothing_else_may():
    ok = manual("1", default="c2", source=Source.FORM_FORMULA)
    assert ok.source is Source.FORM_FORMULA
    with pytest.raises(TaxFormError, match="source"):
        Casillero("1", "x", None, Kind.NET, source=Source.INFERRED)
    with pytest.raises(TaxFormError, match="source"):
        manual("1", source=Source.INFERRED)
