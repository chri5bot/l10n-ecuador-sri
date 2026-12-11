"""Annual décimo tercero/cuarto accrual (worked examples in comments)."""

from datetime import date
from decimal import Decimal

import pytest

from sri_ec.payroll.annual_bonus import (
    COMMERCIAL_YEAR_DAYS,
    AnnualDecimoParameters,
    accrual_commercial_days,
    accrual_period,
    fourteenth_accrued,
    payment_deadline,
    thirteenth_accrued,
)
from sri_ec.payroll.service import Region

D = Decimal


def _default_decimo_params() -> AnnualDecimoParameters:
    """Defaults aligned with Código del Trabajo arts. 111 and 113 (seeded in Odoo)."""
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


class TestThirteenthAccrued:
    """
    Full year: twelve monthly IESS bases of 1200.00 -> total 14400 / 12 = 1200.00.
    """

    def test_full_year_twelve_months(self):
        earnings = [D("1200")] * 12
        assert thirteenth_accrued(sum(earnings, D("0"))) == D("1200.00")

    def test_mid_period_six_months(self):
        earnings = [D("1200")] * 6
        assert thirteenth_accrued(sum(earnings, D("0"))) == D("600.00")

    def test_rounding_half_up_to_cents(self):
        # 100.00 / 12 = 8.333... -> 8.33 per month * 12 would differ; total/12 once:
        assert thirteenth_accrued(D("100")) == D("8.33")
        assert thirteenth_accrued(D("1000")) == D("83.33")

    def test_zero_earnings(self):
        assert thirteenth_accrued(D("0")) == D("0.00")


class TestFourteenthAccrued:
    """
    SBU 482, full commercial year (360 days) -> 482.00.
    Half year (180 days) -> 241.00.
    """

    def test_full_year(self):
        assert fourteenth_accrued(D("482"), 360) == D("482.00")

    def test_half_year(self):
        assert fourteenth_accrued(D("482"), 180) == D("241.00")

    def test_mid_month_hire_fifteen_days_one_month(self):
        assert fourteenth_accrued(D("482"), 15) == D("20.08")

    def test_rounding_half_up(self):
        assert fourteenth_accrued(D("482"), 1) == D("1.34")

    def test_invalid_days_raises(self):
        with pytest.raises(ValueError, match="days_worked"):
            fourteenth_accrued(D("482"), 361)
        with pytest.raises(ValueError, match="days_worked"):
            fourteenth_accrued(D("482"), -1)

    def test_custom_year_days(self):
        assert fourteenth_accrued(D("360"), 90, year_days=360) == D("90.00")


class TestAccrualPeriod:
    def test_thirteenth_payment_year_2026(self):
        params = _default_decimo_params()
        start, end = accrual_period("thirteenth", None, 2026, params)
        assert start == date(2025, 12, 1)
        assert end == date(2026, 11, 30)

    def test_fourteenth_sierra_payment_year_2026(self):
        params = _default_decimo_params()
        start, end = accrual_period("fourteenth", Region.SIERRA_AMAZONIA, 2026, params)
        assert start == date(2025, 8, 1)
        assert end == date(2026, 7, 31)

    def test_fourteenth_costa_payment_year_2026(self):
        params = _default_decimo_params()
        start, end = accrual_period("fourteenth", Region.COSTA_GALAPAGOS, 2026, params)
        assert start == date(2025, 3, 1)
        assert end == date(2026, 2, 28)

    def test_fourteenth_costa_leap_year_end(self):
        params = _default_decimo_params()
        start, end = accrual_period("fourteenth", Region.COSTA_GALAPAGOS, 2028, params)
        assert end == date(2028, 2, 29)

    def test_fourteenth_requires_region(self):
        with pytest.raises(ValueError, match="region"):
            accrual_period("fourteenth", None, 2026, _default_decimo_params())


class TestPaymentDeadline:
    def test_thirteenth_2026(self):
        params = _default_decimo_params()
        assert payment_deadline("thirteenth", None, 2026, params) == date(2026, 12, 24)

    def test_fourteenth_sierra_2026(self):
        params = _default_decimo_params()
        assert payment_deadline(
            "fourteenth", Region.SIERRA_AMAZONIA, 2026, params
        ) == date(2026, 8, 15)

    def test_fourteenth_costa_2026(self):
        params = _default_decimo_params()
        assert payment_deadline(
            "fourteenth", Region.COSTA_GALAPAGOS, 2026, params
        ) == date(2026, 3, 15)


class TestAccrualCommercialDays:
    def test_full_year_twelve_months(self):
        start = date(2025, 12, 1)
        end = date(2026, 11, 30)
        days = accrual_commercial_days(
            start, end, contract_start=date(2020, 1, 1), contract_end=None
        )
        assert days == 12 * 30

    def test_hire_mid_december(self):
        """Hire 16 Dec 2025: 15 days in Dec commercial month + 11 full months."""
        start = date(2025, 12, 1)
        end = date(2026, 11, 30)
        days = accrual_commercial_days(
            start, end, contract_start=date(2025, 12, 16), contract_end=None
        )
        assert days == 15 + 11 * 30

    def test_commercial_year_constant(self):
        assert COMMERCIAL_YEAR_DAYS == 360
