"""Monthly Ecuador payslip calculation (worked examples in comments)."""

from decimal import Decimal

import pytest

from sri_ec.payroll.monthly import (
    LineCategory,
    MonthlyInput,
    compute_monthly,
    line_amount,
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
        "personal_expense_max_ratio_or_amounts": {},
        "personal_expense_dependent_multipliers": ((0, D("7")),),
        "personal_expense_catastrophic_multiplier": D("100"),
        "sources": {},
        "to_verify": True,
    }
    defaults.update(overrides)
    return PayrollParameters(**defaults)


def _input(**overrides) -> MonthlyInput:
    defaults = {
        "wage": D("1200"),
        "worked_days": 30,
        "overtime_50_hours": D("0"),
        "overtime_100_hours": D("0"),
        "other_taxable": D("0"),
        "non_taxable": D("0"),
        "other_deductions": D("0"),
        "thirteenth_monthly": False,
        "fourteenth_monthly": False,
        "reserve_fund_monthly": False,
        "reserve_fund_days": 0,
        "days_in_period": 30,
        "parameters": _params(),
    }
    defaults.update(overrides)
    return MonthlyInput(**defaults)


class TestMonthlyInputValidation:
    def test_worked_days_above_30_raises(self):
        with pytest.raises(ValueError, match="worked_days"):
            _input(worked_days=31)

    def test_worked_days_below_zero_raises(self):
        with pytest.raises(ValueError, match="worked_days"):
            _input(worked_days=-1)


class TestFullMonthWithOvertimeMonthlyDecimos:
    """
    wage=1200, worked_days=30, OT50=10h, OT100=5h, other_taxable=100,
    non_taxable=50, other_deductions=25, all décimos and reserve fund monthly,
    reserve_fund_days=30.

    basic = 1200/30*30 = 1200.00
    hourly = 1200/240 = 5.00
    ot50 = 5*1.5*10 = 75.00; ot100 = 5*2*5 = 50.00
    iess_base = 1425.00
    iess_personal = 1425*0.0945 = 134.66
    iess_employer = 158.89; iece = 7.13; secap = 7.13
    thirteenth = 1425/12 = 118.75; fourteenth = 482/12 = 40.17
    reserve_fund = 1425*0.0833 = 118.70
    vacation_provision = 1425/24 = 59.38
    net = 1425+50+118.75+40.17+118.70-134.66-25 = 1592.96
    """

    def test_all_lines(self):
        inp = _input(
            overtime_50_hours=D("10"),
            overtime_100_hours=D("5"),
            other_taxable=D("100"),
            non_taxable=D("50"),
            other_deductions=D("25"),
            thirteenth_monthly=True,
            fourteenth_monthly=True,
            reserve_fund_monthly=True,
            reserve_fund_days=30,
        )
        result = compute_monthly(inp)
        assert line_amount(result, "BASIC") == D("1200.00")
        assert line_amount(result, "OT50") == D("75.00")
        assert line_amount(result, "OT100") == D("50.00")
        assert line_amount(result, "OTHER_TAX") == D("100.00")
        assert line_amount(result, "NON_TAX") == D("50.00")
        assert line_amount(result, "IESS_BASE") == D("1425.00")
        assert line_amount(result, "IESS_PER") == D("134.66")
        assert line_amount(result, "IESS_ER") == D("158.89")
        assert line_amount(result, "IECE") == D("7.13")
        assert line_amount(result, "SECAP") == D("7.13")
        assert line_amount(result, "D13") == D("118.75")
        assert line_amount(result, "D14") == D("40.17")
        assert line_amount(result, "RF") == D("118.70")
        assert line_amount(result, "VAC_PROV") == D("59.38")
        assert line_amount(result, "INC_TAX") == D("0.00")
        assert line_amount(result, "OTHER_DED") == D("25.00")
        assert result.net_pay == D("1592.96")
        assert result.lines_by_code["D13"].category == LineCategory.EARNING
        assert result.lines_by_code["RF"].category == LineCategory.EARNING
        assert "D13_PROV" not in result.lines_by_code


class TestHalfMonthAccumulatedDecimos:
    """
    wage=1200, worked_days=15, no overtime, décimos accumulated, reserve_fund_days=0.

    basic = 600.00; iess_base = 600.00
    iess_personal = 56.70
    thirteenth provision = 50.00; fourteenth provision = 482/12/30*15 = 20.08
    net = 600.00 - 56.70 = 543.30
    """

    def test_provisions_not_in_net(self):
        inp = _input(worked_days=15)
        result = compute_monthly(inp)
        assert line_amount(result, "BASIC") == D("600.00")
        assert line_amount(result, "IESS_BASE") == D("600.00")
        assert line_amount(result, "IESS_PER") == D("56.70")
        assert line_amount(result, "D13_PROV") == D("50.00")
        assert line_amount(result, "D14_PROV") == D("20.08")
        assert "RF" not in result.lines_by_code
        assert "RF_EMP" not in result.lines_by_code
        assert "D13" not in result.lines_by_code
        assert result.lines_by_code["D13_PROV"].category == LineCategory.PROVISION
        assert result.net_pay == D("543.30")


class TestReserveFundScenarios:
    def test_zero_reserve_fund_days_no_line(self):
        inp = _input(reserve_fund_days=0)
        result = compute_monthly(inp)
        assert "RF" not in result.lines_by_code
        assert "RF_EMP" not in result.lines_by_code
        assert "RF_PROV" not in result.lines_by_code

    def test_partial_reserve_fund_days_employer_deposit(self):
        """
        Anniversary mid-month: 16 reserve fund days in a 30-day period.
        iess_base=1200, RF = 1200*0.0833*16/30 = 53.31 (employer / IESS, not net).
        """
        inp = _input(
            worked_days=30,
            reserve_fund_days=16,
            reserve_fund_monthly=False,
        )
        result = compute_monthly(inp)
        assert line_amount(result, "RF_EMP") == D("53.31")
        assert result.lines_by_code["RF_EMP"].category == LineCategory.EMPLOYER
        assert result.net_pay == D("1086.60")  # 1200 - 113.40 IESS personal

    def test_full_month_reserve_fund_paid_monthly(self):
        inp = _input(
            reserve_fund_days=30,
            reserve_fund_monthly=True,
        )
        result = compute_monthly(inp)
        assert line_amount(result, "RF") == D("99.96")  # 1200*0.0833
        assert "RF_EMP" not in result.lines_by_code


class TestWageAtSbu:
    """Minimum wage full month, no extras."""

    def test_sbu_month(self):
        inp = _input(wage=D("482"), worked_days=30)
        result = compute_monthly(inp)
        assert line_amount(result, "BASIC") == D("482.00")
        assert line_amount(result, "IESS_PER") == D("45.55")
        assert line_amount(result, "D13_PROV") == D("40.17")
        assert line_amount(result, "D14_PROV") == D("40.17")
        assert result.net_pay == D("436.45")
