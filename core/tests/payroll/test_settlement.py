"""Liquidación de haberes (final settlement) worked examples."""

from datetime import date
from decimal import Decimal

from sri_ec.payroll.annual_bonus import AnnualDecimoParameters
from sri_ec.payroll.parameters import PayrollParameters, TaxBracket
from sri_ec.payroll.service import Region
from sri_ec.payroll.settlement import (
    ExitCause,
    SettlementInput,
    SettlementParameters,
    compute_settlement,
    line_amount,
)

D = Decimal


def _payroll_params() -> PayrollParameters:
    return PayrollParameters(
        year=2026,
        sbu=D("482"),
        iess_personal_rate=D("0.0945"),
        iess_employer_rate=D("0.1115"),
        iece_rate=D("0.005"),
        secap_rate=D("0.005"),
        reserve_fund_rate=D("0.0833"),
        income_tax_brackets=(
            TaxBracket(D("0"), D("11902"), D("0"), D("0")),
            TaxBracket(D("11902"), D("14905"), D("0"), D("0.05")),
            TaxBracket(D("14905"), D("19385"), D("150"), D("0.10")),
            TaxBracket(D("19385"), D("25638"), D("589"), D("0.15")),
            TaxBracket(D("25638"), D("33738"), D("1527"), D("0.20")),
            TaxBracket(D("33738"), D("44721"), D("3147"), D("0.25")),
            TaxBracket(D("44721"), D("59537"), D("5895"), D("0.30")),
            TaxBracket(D("59537"), D("79388"), D("10395"), D("0.35")),
            TaxBracket(D("79388"), None, D("17330"), D("0.37")),
        ),
        personal_expense_max_ratio_or_amounts={},
        personal_expense_dependent_multipliers=((0, D("7")),),
        personal_expense_catastrophic_multiplier=D("100"),
        sources={},
        to_verify=True,
    )


def _decimo_params() -> AnnualDecimoParameters:
    return AnnualDecimoParameters(
        thirteenth_accrual_start_month=12,
        thirteenth_accrual_start_day=1,
        thirteenth_accrual_end_month=11,
        thirteenth_accrual_end_day=30,
        thirteenth_payment_month=12,
        thirteenth_payment_day=24,
        fourteenth_sierra_accrual_start_month=8,
        fourteenth_sierra_accrual_start_day=1,
        fourteenth_sierra_accrual_end_month=7,
        fourteenth_sierra_accrual_end_day=31,
        fourteenth_sierra_payment_month=8,
        fourteenth_sierra_payment_day=15,
        fourteenth_costa_accrual_start_month=3,
        fourteenth_costa_accrual_start_day=1,
        fourteenth_costa_accrual_end_month=2,
        fourteenth_costa_accrual_end_day=28,
        fourteenth_costa_payment_month=3,
        fourteenth_costa_payment_day=15,
    )


def _settlement_params() -> SettlementParameters:
    return SettlementParameters(
        desahucio_rate=D("0.25"),
        dismissal_flat_service_years=3,
        dismissal_flat_months=3,
        dismissal_max_months=25,
        vacation_base_days_per_year=15,
        vacation_seniority_from_year=6,
        vacation_seniority_extra_cap=15,
        vacation_remuneration_divisor=24,
        vacation_days_per_period=15,
    )


def _base_input(**overrides):
    defaults = {
        "hire_date": date(2022, 1, 1),
        "exit_date": date(2024, 6, 15),
        "exit_cause": ExitCause.VOLUNTARY_RESIGNATION,
        "last_monthly_wage": D("1200"),
        "last_year_remuneration": D("14400"),
        "vacation_days_taken": D("0"),
        "worked_days_last_month": 15,
        "thirteenth_monthly": False,
        "fourteenth_monthly": False,
        "reserve_fund_monthly": False,
        "thirteenth_iess_accrual_total": D("7200"),
        "fourteenth_accrual_days": 180,
        "reserve_fund_days_in_exit_month": 0,
        "last_month_iess_taxable": D("600"),
        "income_tax_withheld": D("0"),
        "advances_and_loans": D("0"),
        "region": Region.SIERRA_AMAZONIA,
        "payroll_parameters": _payroll_params(),
        "decimo_parameters": _decimo_params(),
        "settlement_parameters": _settlement_params(),
    }
    defaults.update(overrides)
    return SettlementInput(**defaults)


class TestVoluntaryResignationTwoYears:
    """
    Hire 2022-01-01, exit 2024-06-15, wage 1200, 15 days last month.
    D13: 7200/12=600; D14: 482*180/360=241; vacation 2*15 + 15*165/360 days.
    Desahucio (arts. 184-185 CT): a resignation is the worker's desahucio, so
    25% x 1200 x 2 completed years = 600.
    """

    def test_earnings_and_net(self):
        inp = _base_input()
        result = compute_settlement(inp)
        assert line_amount(result, "PENDING_SAL") == D("600.00")
        assert line_amount(result, "D13_PROP") == D("600.00")
        assert line_amount(result, "D14_PROP") == D("241.00")
        assert line_amount(result, "VAC_COMP") == D("1475.00")
        assert line_amount(result, "DESAHUCIO") == D("600.00")
        assert line_amount(result, "DISMISSAL") == D("0.00")
        iess = line_amount(result, "IESS_PER")
        assert iess == D("56.70")
        assert result.net_pay == D("3459.30")
        assert result.total_earnings == D("3516.00")

    def test_resignation_pays_the_same_bonus_as_the_workers_desahucio(self):
        resignation = compute_settlement(_base_input())
        desahucio = compute_settlement(
            _base_input(exit_cause=ExitCause.EMPLOYEE_DESAHUCIO)
        )
        assert line_amount(resignation, "DESAHUCIO") == line_amount(
            desahucio, "DESAHUCIO"
        )

    def test_resignation_before_one_year_pays_no_bonus(self):
        # Art. 185 pays per year of service; the module counts completed years.
        result = compute_settlement(
            _base_input(hire_date=date(2023, 9, 1), exit_date=date(2024, 6, 15))
        )
        assert line_amount(result, "DESAHUCIO") == D("0.00")

    def test_resignation_after_five_years(self):
        # 25% x 1500 x 5 completed years (2019-03-01 to 2024-06-15) = 1875.
        result = compute_settlement(
            _base_input(
                hire_date=date(2019, 3, 1),
                last_monthly_wage=D("1500"),
            )
        )
        assert line_amount(result, "DESAHUCIO") == D("1875.00")


class TestProportionalVacationPartialYear:
    """Art. 71: proportional vacation for the incomplete service year."""

    def test_under_one_year_service(self):
        inp = _base_input(
            hire_date=date(2024, 3, 1),
            exit_date=date(2024, 8, 31),
            worked_days_last_month=30,
            last_month_iess_taxable=D("1200"),
            thirteenth_iess_accrual_total=D("0"),
            fourteenth_accrual_days=0,
        )
        result = compute_settlement(inp)
        assert line_amount(result, "VAC_COMP") == D("300.00")

    def test_days_taken_exceed_entitlement_pays_zero(self):
        inp = _base_input(vacation_days_taken=D("100"))
        result = compute_settlement(inp)
        assert line_amount(result, "VAC_COMP") == D("0.00")


class TestEmployerDesahucioFourYears:
    """Exit 2026-01-01 after 4 years; wage 1000 -> desahucio 25% * 1000 * 4 = 1000."""

    def test_desahucio_bonus(self):
        inp = _base_input(
            hire_date=date(2022, 1, 1),
            exit_date=date(2026, 1, 1),
            exit_cause=ExitCause.EMPLOYER_DESAHUCIO,
            last_monthly_wage=D("1000"),
            last_year_remuneration=D("12000"),
            worked_days_last_month=30,
            last_month_iess_taxable=D("1000"),
            thirteenth_iess_accrual_total=D("0"),
            fourteenth_accrual_days=0,
            vacation_days_taken=D("15"),
        )
        result = compute_settlement(inp)
        assert line_amount(result, "DESAHUCIO") == D("1000.00")
        assert line_amount(result, "DISMISSAL") == D("0.00")


class TestDismissalTwoYears:
    """Art. 188: up to 3 years -> 3 months of last wage (1200 -> 3600)."""

    def test_three_months_indemnity(self):
        inp = _base_input(
            exit_cause=ExitCause.DISMISSAL_WITHOUT_CAUSE,
            last_monthly_wage=D("1200"),
            worked_days_last_month=0,
            last_month_iess_taxable=D("0"),
            thirteenth_iess_accrual_total=D("0"),
            fourteenth_accrual_days=0,
            vacation_days_taken=D("30"),
        )
        result = compute_settlement(inp)
        assert line_amount(result, "DISMISSAL") == D("3600.00")
        assert line_amount(result, "DESAHUCIO") == D("600.00")


class TestDismissalTenYears:
    """10 service years -> 10 months indemnity (1000 wage -> 10000)."""

    def test_ten_months(self):
        inp = _base_input(
            hire_date=date(2014, 1, 1),
            exit_date=date(2024, 1, 1),
            exit_cause=ExitCause.DISMISSAL_WITHOUT_CAUSE,
            last_monthly_wage=D("1000"),
            worked_days_last_month=0,
            last_month_iess_taxable=D("0"),
            thirteenth_iess_accrual_total=D("0"),
            fourteenth_accrual_days=0,
            vacation_days_taken=D("150"),
        )
        result = compute_settlement(inp)
        assert line_amount(result, "DISMISSAL") == D("10000.00")


class TestMonthlyDecimosEmployee:
    """When décimos are paid monthly, settlement omits proportional décimos."""

    def test_no_proportional_decimos(self):
        inp = _base_input(
            thirteenth_monthly=True,
            fourteenth_monthly=True,
            thirteenth_iess_accrual_total=D("12000"),
            fourteenth_accrual_days=360,
        )
        result = compute_settlement(inp)
        assert line_amount(result, "D13_PROP") == D("0.00")
        assert line_amount(result, "D14_PROP") == D("0.00")


class TestRounding:
    def test_half_up_to_cents(self):
        inp = _base_input(
            last_monthly_wage=D("1000"),
            worked_days_last_month=7,
            last_month_iess_taxable=D("233.33"),
        )
        result = compute_settlement(inp)
        assert line_amount(result, "PENDING_SAL") == D("233.33")
        assert line_amount(result, "IESS_PER") == D("22.05")
