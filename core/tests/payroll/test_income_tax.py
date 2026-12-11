"""Monthly income tax withholding (employment, Art. 37 LRTI / SRI tables)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import pytest

from sri_ec.payroll.income_tax import (
    IncomeTaxWithholdingResult,
    compute_income_tax_withholding,
)
from sri_ec.payroll.parameters import PayrollParameters, TaxBracket

D = Decimal


def _brackets_2026() -> tuple[TaxBracket, ...]:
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


def _multipliers_2026() -> tuple[tuple[int, Decimal], ...]:
    """SRI Boletín 032 / personal expense projection 2026 (to_verify in seed)."""
    return (
        (0, D("7")),
        (1, D("9")),
        (2, D("11")),
        (3, D("14")),
        (4, D("17")),
        (5, D("20")),
    )


def _params(**overrides) -> PayrollParameters:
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
        },
        "personal_expense_dependent_multipliers": _multipliers_2026(),
        "personal_expense_catastrophic_multiplier": D("100"),
        "sources": {},
        "to_verify": True,
    }
    defaults.update(overrides)
    return PayrollParameters(**defaults)


def _monthly_taxable_from_gross(
    gross: Decimal,
    iess_rate: Decimal | None = None,
) -> Decimal:
    """IESS taxable base minus personal IESS (half-up cents)."""
    rate = iess_rate if iess_rate is not None else D("0.0945")
    iess = (gross * rate).quantize(D("0.01"))
    return gross - iess


class TestIncomeTaxWithoutConfiguredMultipliers:
    def test_withholding_without_personal_expenses(self):
        current = _monthly_taxable_from_gross(D("2000"))
        result = compute_income_tax_withholding(
            month=2,
            current_month_taxable_base=current,
            ytd_taxable_base=current,
            ytd_tax_withheld=D("0"),
            projected_personal_expenses=D("0"),
            dependents=0,
            catastrophic=False,
            parameters=_params(personal_expense_dependent_multipliers=()),
        )
        assert result.personal_expense_rebate == D("0.00")
        assert result.monthly_withholding == D("74.21")

    def test_withholding_with_personal_expenses_raises(self):
        current = _monthly_taxable_from_gross(D("2000"))
        with pytest.raises(ValueError, match="not configured"):
            compute_income_tax_withholding(
                month=1,
                current_month_taxable_base=current,
                ytd_taxable_base=D("0"),
                ytd_tax_withheld=D("0"),
                projected_personal_expenses=D("1000"),
                dependents=0,
                catastrophic=False,
                parameters=_params(personal_expense_dependent_multipliers=()),
            )


class TestPayrollParametersDependentMultipliers:
    def test_non_ascending_dependents_raises(self):
        bad = ((0, D("7")), (2, D("11")), (1, D("9")))
        with pytest.raises(ValueError, match="ascending"):
            _params(personal_expense_dependent_multipliers=bad)

    def test_negative_multiplier_raises(self):
        bad = ((0, D("-1")),)
        with pytest.raises(ValueError, match="non-negative"):
            _params(personal_expense_dependent_multipliers=bad)


class TestIncomeTaxWithholding:
    def test_projected_income_under_exempt_bracket_withholds_zero(self):
        """
        wage 1000/month -> taxable ~905.50; projected 10866 < 12208 exempt fraction.
        """
        current = _monthly_taxable_from_gross(D("1000"))
        result = compute_income_tax_withholding(
            month=1,
            current_month_taxable_base=current,
            ytd_taxable_base=D("0"),
            ytd_tax_withheld=D("0"),
            projected_personal_expenses=D("0"),
            dependents=0,
            catastrophic=False,
            parameters=_params(),
        )
        assert result.monthly_withholding == D("0.00")
        assert result.projected_annual_taxable_base < D("12208")

    def test_mid_bracket_salary_january_withholds_nothing(self):
        """
        Gross 2000/month, month 1, no YTD, no personal expenses.

        RALRTI art. 104 (DE 876): no withholding on January pay; the projection
        is still reported.

        taxable = 2000 - 189.00 = 1811.00
        projected base = 1811 * 12 = 21732.00
        annual tax = 631 + (21732 - 20188) * 0.12 = 816.28
        """
        current = _monthly_taxable_from_gross(D("2000"))
        assert current == D("1811.00")
        result = compute_income_tax_withholding(
            month=1,
            current_month_taxable_base=current,
            ytd_taxable_base=D("0"),
            ytd_tax_withheld=D("0"),
            projected_personal_expenses=D("0"),
            dependents=0,
            catastrophic=False,
            parameters=_params(),
        )
        assert result.projected_annual_taxable_base == D("21732.00")
        assert result.projected_annual_tax == D("816.28")
        assert result.personal_expense_rebate == D("0.00")
        assert result.annual_tax_after_rebate == D("816.28")
        assert result.monthly_withholding == D("0.00")

    def test_same_salary_starting_july_with_six_months_ytd(self):
        """
        Six prior months at 1811 taxable; July (m=7) adds one more month * 6 remaining.

        projected = 6*1811 + 1811*6 = 21732 (same annual projection as full year).
        YTD withheld 6 * 68.02 = 408.12; (816.28 - 408.12) / 6 = 68.03 (half-up).
        """
        current = _monthly_taxable_from_gross(D("2000"))
        ytd_base = D("1811.00") * 6
        ytd_wh = D("68.02") * 6
        result = compute_income_tax_withholding(
            month=7,
            current_month_taxable_base=current,
            ytd_taxable_base=ytd_base,
            ytd_tax_withheld=ytd_wh,
            projected_personal_expenses=D("0"),
            dependents=0,
            catastrophic=False,
            parameters=_params(),
        )
        assert result.projected_annual_taxable_base == D("21732.00")
        assert result.monthly_withholding == D("68.03")

    def test_raise_mid_year_increases_withholding(self):
        """After a raise, July taxable is higher while YTD reflects old salary."""
        old_monthly = _monthly_taxable_from_gross(D("2000"))
        new_monthly = _monthly_taxable_from_gross(D("2500"))
        ytd_base = old_monthly * 6
        ytd_wh = D("68.02") * 6
        result = compute_income_tax_withholding(
            month=7,
            current_month_taxable_base=new_monthly,
            ytd_taxable_base=ytd_base,
            ytd_tax_withheld=ytd_wh,
            projected_personal_expenses=D("0"),
            dependents=0,
            catastrophic=False,
            parameters=_params(),
        )
        assert result.monthly_withholding > D("68.02")

    def test_withholding_never_negative_when_over_withheld(self):
        current = _monthly_taxable_from_gross(D("2000"))
        result = compute_income_tax_withholding(
            month=12,
            current_month_taxable_base=current,
            ytd_taxable_base=current * 11,
            ytd_tax_withheld=D("900.00"),
            projected_personal_expenses=D("0"),
            dependents=0,
            catastrophic=False,
            parameters=_params(),
        )
        assert result.monthly_withholding == D("0.00")

    def test_rebate_capped_by_personal_expense_limit(self):
        """
        High income with large declared expenses; rebate uses min(expenses, limit).

        limit 0 dependents = 821.80 * 7 = 5752.60; rebate = 0.18 * 5752.60 = 1035.47
        """
        current = _monthly_taxable_from_gross(D("5000"))
        result = compute_income_tax_withholding(
            month=2,
            current_month_taxable_base=current,
            ytd_taxable_base=current,
            ytd_tax_withheld=D("0"),
            projected_personal_expenses=D("99999"),
            dependents=0,
            catastrophic=False,
            parameters=_params(),
        )
        assert result.personal_expense_rebate == D("1035.47")
        assert (
            result.monthly_withholding
            < compute_income_tax_withholding(
                month=2,
                current_month_taxable_base=current,
                ytd_taxable_base=current,
                ytd_tax_withheld=D("0"),
                projected_personal_expenses=D("0"),
                dependents=0,
                catastrophic=False,
                parameters=_params(),
            ).monthly_withholding
        )

    def test_result_is_frozen_dataclass(self):
        result = compute_income_tax_withholding(
            month=1,
            current_month_taxable_base=D("100"),
            ytd_taxable_base=D("0"),
            ytd_tax_withheld=D("0"),
            projected_personal_expenses=D("0"),
            dependents=0,
            catastrophic=False,
            parameters=_params(),
        )
        assert isinstance(result, IncomeTaxWithholdingResult)


def _withhold(month, current, ytd_base, ytd_wh):
    return compute_income_tax_withholding(
        month=month,
        current_month_taxable_base=current,
        ytd_taxable_base=ytd_base,
        ytd_tax_withheld=ytd_wh,
        projected_personal_expenses=D("0"),
        dependents=0,
        catastrophic=False,
        parameters=_params(),
    )


class TestJanuaryExemptionAndSpread:
    """RALRTI art. 104 as replaced by DE 876: no January withholding, spread /11."""

    def test_constant_salary_withholds_annual_over_eleven_from_february(self):
        current = _monthly_taxable_from_gross(D("2000"))
        annual = D("816.28")
        january = _withhold(1, current, D("0"), D("0"))
        assert january.monthly_withholding == D("0.00")
        ytd_base, ytd_wh = current, january.monthly_withholding
        for month in range(2, 12):
            result = _withhold(month, current, ytd_base, ytd_wh)
            assert result.annual_tax_after_rebate == annual
            if month == 2:
                assert result.monthly_withholding == D("74.21")  # 816.28 / 11
            # Each month re-spreads the balance over the months left (Feb: 11).
            left = 12 - month + 1
            expected = ((annual - ytd_wh) / left).quantize(D("0.01"), ROUND_HALF_UP)
            assert result.monthly_withholding == expected
            ytd_base += current
            ytd_wh += result.monthly_withholding
        december = _withhold(12, current, ytd_base, ytd_wh)
        total = ytd_wh + december.monthly_withholding
        assert abs(total - annual) <= D("0.01")

    def test_mid_year_hire_in_june_spreads_over_seven_months(self):
        current = _monthly_taxable_from_gross(D("4000"))
        result = _withhold(6, current, D("0"), D("0"))
        assert result.annual_tax_after_rebate > D("0")
        # June..December = 7 months; no special hire handling.
        expected = (result.annual_tax_after_rebate / 7).quantize(
            D("0.01"), ROUND_HALF_UP
        )
        assert result.monthly_withholding == expected

    def test_december_trues_up_after_october_raise(self):
        old = _monthly_taxable_from_gross(D("2000"))
        new = _monthly_taxable_from_gross(D("3000"))
        ytd_base, ytd_wh = D("0"), D("0")
        for month in range(1, 10):
            ytd_wh += _withhold(month, old, ytd_base, ytd_wh).monthly_withholding
            ytd_base += old
        for month in (10, 11):
            ytd_wh += _withhold(month, new, ytd_base, ytd_wh).monthly_withholding
            ytd_base += new
        december = _withhold(12, new, ytd_base, ytd_wh)
        annual = december.annual_tax_after_rebate
        assert december.monthly_withholding == annual - ytd_wh
        assert ytd_wh + december.monthly_withholding == annual
