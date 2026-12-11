"""Tests for yearly Ecuador payroll legal parameters and income tax brackets."""

from decimal import Decimal

import pytest

from sri_ec.payroll.parameters import (
    PayrollParameters,
    TaxBracket,
    income_tax_for,
)

D = Decimal


def _brackets_2026() -> tuple[TaxBracket, ...]:
    """SRI NAC-DGERCGC25-00000043 table for fiscal year 2026."""
    return (
        TaxBracket(D("0"), D("12208"), D("0"), D("0")),
        TaxBracket(D("12208"), D("15549"), D("0"), D("0.05")),
        TaxBracket(D("15549"), D("20188"), D("167"), D("0.10")),
        TaxBracket(D("20188"), D("26700"), D("631"), D("0.12")),
        TaxBracket(D("26700"), D("35136"), D("1412"), D("0.15")),
        TaxBracket(D("35136"), D("46575"), D("2678"), D("0.20")),
        TaxBracket(D("46575"), D("62005"), D("4965"), D("0.25")),
        TaxBracket(D("62005"), D("82679"), D("8823"), D("0.30")),
        TaxBracket(D("82679"), D("109956"), D("15025"), D("0.35")),
        TaxBracket(D("109956"), None, D("24572"), D("0.37")),
    )


def _sample_parameters(**overrides) -> PayrollParameters:
    defaults = {
        "year": 2026,
        "sbu": D("482"),
        "iess_personal_rate": D("0.0945"),
        "iess_employer_rate": D("0.1115"),
        "iece_rate": D("0.005"),
        "secap_rate": D("0.005"),
        "reserve_fund_rate": D("0.0833"),
        "income_tax_brackets": _brackets_2026(),
        "personal_expense_max_ratio_or_amounts": {
            "rebate_rate": D("0.18"),
            "basic_family_basket": D("821.80"),
            "max_expenses_0_dependents": D("5752.60"),
        },
        "personal_expense_dependent_multipliers": (
            (0, D("7")),
            (1, D("9")),
            (2, D("11")),
            (3, D("14")),
            (4, D("17")),
            (5, D("20")),
        ),
        "personal_expense_catastrophic_multiplier": D("100"),
        "sources": {"sbu": "https://example.com/sbu"},
        "to_verify": True,
    }
    defaults.update(overrides)
    return PayrollParameters(**defaults)


class TestTaxBracketValidation:
    def test_rate_outside_zero_one_raises(self):
        with pytest.raises(ValueError, match="rate"):
            TaxBracket(D("0"), D("100"), D("0"), D("1.01"))

    def test_upper_not_greater_than_lower_raises(self):
        with pytest.raises(ValueError, match="upper"):
            TaxBracket(D("100"), D("50"), D("0"), D("0.10"))


class TestPayrollParametersValidation:
    def test_year_before_2020_raises(self):
        with pytest.raises(ValueError, match="year"):
            _sample_parameters(year=2019)

    def test_rate_out_of_range_raises(self):
        with pytest.raises(ValueError, match="iess_personal_rate"):
            _sample_parameters(iess_personal_rate=D("1.5"))

    def test_brackets_must_start_at_zero(self):
        bad = (
            TaxBracket(D("1"), D("12208"), D("0"), D("0")),
            *_brackets_2026()[1:],
        )
        with pytest.raises(ValueError, match="first bracket lower"):
            _sample_parameters(income_tax_brackets=bad)

    def test_brackets_must_end_with_open_upper(self):
        bad = tuple(_brackets_2026()[:-1]) + (
            TaxBracket(D("109956"), D("200000"), D("24572"), D("0.37")),
        )
        with pytest.raises(ValueError, match="last bracket upper"):
            _sample_parameters(income_tax_brackets=bad)

    def test_brackets_must_be_contiguous(self):
        brackets = list(_brackets_2026())
        brackets[2] = TaxBracket(D("15550"), D("20188"), D("167"), D("0.10"))
        with pytest.raises(ValueError, match="contiguous"):
            _sample_parameters(income_tax_brackets=tuple(brackets))

    def test_brackets_must_be_ascending(self):
        brackets = (
            TaxBracket(D("0"), D("100"), D("0"), D("0")),
            TaxBracket(D("200"), None, D("0"), D("0.05")),
        )
        with pytest.raises(ValueError, match="contiguous"):
            _sample_parameters(income_tax_brackets=brackets)

    def test_empty_dependent_multipliers_allowed(self):
        params = _sample_parameters(personal_expense_dependent_multipliers=())
        assert params.personal_expense_dependent_multipliers == ()


class TestIncomeTaxFor:
    def test_zero_income(self):
        assert income_tax_for(D("0"), _brackets_2026()) == D("0.00")

    def test_negative_income_treated_as_zero(self):
        assert income_tax_for(D("-100"), _brackets_2026()) == D("0.00")

    def test_below_basic_fraction_not_taxed(self):
        assert income_tax_for(D("12208"), _brackets_2026()) == D("0.00")

    def test_one_cent_above_basic_fraction(self):
        assert income_tax_for(D("12208.01"), _brackets_2026()) == D("0.00")

    def test_at_second_bracket_upper_boundary(self):
        assert income_tax_for(D("15548.99"), _brackets_2026()) == D("167.05")

    def test_one_cent_above_second_bracket_boundary(self):
        assert income_tax_for(D("15549"), _brackets_2026()) == D("167.00")

    def test_at_third_bracket_upper_boundary(self):
        assert income_tax_for(D("20187.99"), _brackets_2026()) == D("630.90")

    def test_one_cent_above_third_bracket_boundary(self):
        assert income_tax_for(D("20188"), _brackets_2026()) == D("631.00")

    def test_high_income_top_bracket(self):
        tax = income_tax_for(D("150000"), _brackets_2026())
        expected = D("24572") + (D("150000") - D("109956")) * D("0.37")
        assert tax == expected.quantize(D("0.01"))
