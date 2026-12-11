"""Tests for Ecuador payroll date rules (months of service, reserve fund)."""

from datetime import date

import pytest

from sri_ec.payroll.service import (
    Region,
    commercial_days,
    months_of_service,
    reserve_fund_applies,
    reserve_fund_days,
)


class TestMonthsOfService:
    def test_same_day_zero_months(self):
        assert months_of_service(date(2024, 6, 15), date(2024, 6, 15)) == 0

    def test_one_calendar_month(self):
        assert months_of_service(date(2024, 1, 15), date(2024, 2, 15)) == 1

    def test_jan_31_hire_to_feb_28_non_leap(self):
        assert months_of_service(date(2023, 1, 31), date(2023, 2, 28)) == 1

    def test_jan_31_hire_to_feb_29_leap_year(self):
        assert months_of_service(date(2024, 1, 31), date(2024, 2, 29)) == 1

    def test_jan_31_hire_to_feb_27_not_full_month(self):
        assert months_of_service(date(2024, 1, 31), date(2024, 2, 27)) == 0

    def test_twelve_complete_months(self):
        hire = date(2024, 1, 1)
        assert months_of_service(hire, date(2025, 1, 1)) == 12

    def test_jan_31_hire_no_drift_before_second_anniversary(self):
        hire = date(2025, 1, 31)
        assert months_of_service(hire, date(2025, 3, 28)) == 1

    def test_feb_29_hire_anniversary_in_non_leap_year(self):
        hire = date(2024, 2, 29)
        assert months_of_service(hire, date(2025, 2, 28)) == 12
        assert months_of_service(hire, date(2025, 2, 27)) == 11

    def test_hire_after_on_date_raises(self):
        with pytest.raises(ValueError, match="on_date"):
            months_of_service(date(2024, 6, 1), date(2024, 5, 31))


class TestReserveFundApplies:
    def test_false_before_twelfth_month_anniversary(self):
        hire = date(2025, 1, 1)
        assert reserve_fund_applies(hire, date(2025, 12, 1)) is False

    def test_true_from_first_day_of_thirteenth_month(self):
        hire = date(2025, 1, 1)
        assert reserve_fund_applies(hire, date(2026, 1, 1)) is True

    def test_false_day_before_twelfth_month_anniversary(self):
        hire = date(2024, 1, 1)
        assert reserve_fund_applies(hire, date(2024, 12, 31)) is False

    def test_true_on_twelfth_month_anniversary(self):
        hire = date(2024, 1, 1)
        assert reserve_fund_applies(hire, date(2025, 1, 1)) is True

    def test_hire_after_period_start_raises(self):
        with pytest.raises(ValueError, match="on_date"):
            reserve_fund_applies(date(2024, 6, 1), date(2024, 5, 1))


class TestReserveFundDays:
    def test_zero_when_anniversary_after_period(self):
        hire = date(2025, 1, 1)
        assert reserve_fund_days(hire, date(2025, 12, 1), date(2025, 12, 31)) == 0

    def test_full_month_when_anniversary_on_period_start(self):
        hire = date(2025, 1, 1)
        assert reserve_fund_days(hire, date(2026, 1, 1), date(2026, 1, 31)) == 31

    def test_partial_month_when_anniversary_mid_period(self):
        hire = date(2024, 6, 15)
        assert reserve_fund_days(hire, date(2025, 6, 1), date(2025, 6, 30)) == 16

    def test_jan_31_hire_partial_june_after_first_anniversary(self):
        hire = date(2024, 1, 31)
        assert reserve_fund_days(hire, date(2025, 1, 1), date(2025, 1, 31)) == 1

    def test_feb_29_hire_first_anniversary_clamped_in_non_leap_year(self):
        hire = date(2024, 2, 29)
        assert reserve_fund_days(hire, date(2026, 2, 1), date(2026, 2, 28)) == 28


class TestRegionEnum:
    def test_region_values(self):
        assert Region.SIERRA_AMAZONIA.value == "sierra_amazonia"
        assert Region.COSTA_GALAPAGOS.value == "costa_galapagos"


class TestCommercialDays:
    """Ecuador 30-day commercial month for payslip worked days."""

    @pytest.mark.parametrize(
        ("period_end_day",),
        [(28,), (29,), (30,), (31,)],
    )
    def test_full_calendar_month_always_30(self, period_end_day):
        year = 2024 if period_end_day == 29 else 2025
        month = 2 if period_end_day in (28, 29) else (4 if period_end_day == 30 else 1)
        period_start = date(year, month, 1)
        period_end = date(year, month, period_end_day)
        contract_start = date(2020, 1, 1)
        assert (
            commercial_days(
                period_start,
                period_end,
                contract_start,
                None,
                unpaid_days=0,
            )
            == 30
        )

    def test_mid_month_start_ends_on_month_last(self):
        period_start = date(2025, 3, 1)
        period_end = date(2025, 3, 31)
        contract_start = date(2025, 3, 16)
        assert (
            commercial_days(
                period_start,
                period_end,
                contract_start,
                None,
                unpaid_days=0,
            )
            == 15
        )

    def test_mid_month_start_february(self):
        period_start = date(2025, 2, 1)
        period_end = date(2025, 2, 28)
        contract_start = date(2025, 2, 15)
        assert (
            commercial_days(
                period_start,
                period_end,
                contract_start,
                None,
                unpaid_days=0,
            )
            == 16
        )

    def test_mid_month_end_calendar_days(self):
        period_start = date(2025, 3, 1)
        period_end = date(2025, 3, 31)
        contract_start = date(2020, 1, 1)
        contract_end = date(2025, 3, 15)
        assert (
            commercial_days(
                period_start,
                period_end,
                contract_start,
                contract_end,
                unpaid_days=0,
            )
            == 15
        )

    def test_start_and_end_inside_month(self):
        period_start = date(2025, 3, 1)
        period_end = date(2025, 3, 31)
        contract_start = date(2025, 3, 5)
        contract_end = date(2025, 3, 20)
        assert (
            commercial_days(
                period_start,
                period_end,
                contract_start,
                contract_end,
                unpaid_days=0,
            )
            == 16
        )

    def test_no_overlap_returns_zero(self):
        period_start = date(2025, 3, 1)
        period_end = date(2025, 3, 31)
        contract_start = date(2025, 4, 1)
        assert (
            commercial_days(
                period_start,
                period_end,
                contract_start,
                None,
                unpaid_days=0,
            )
            == 0
        )

    def test_unpaid_days_subtracted(self):
        period_start = date(2025, 3, 1)
        period_end = date(2025, 3, 31)
        contract_start = date(2020, 1, 1)
        assert (
            commercial_days(
                period_start,
                period_end,
                contract_start,
                None,
                unpaid_days=5,
            )
            == 25
        )

    def test_unpaid_days_exceeding_covered_floors_at_zero(self):
        period_start = date(2025, 3, 1)
        period_end = date(2025, 3, 31)
        contract_start = date(2025, 3, 16)
        assert (
            commercial_days(
                period_start,
                period_end,
                contract_start,
                None,
                unpaid_days=20,
            )
            == 0
        )

    def test_unpaid_days_30_on_full_month_zeros(self):
        period_start = date(2025, 3, 1)
        period_end = date(2025, 3, 31)
        contract_start = date(2020, 1, 1)
        assert (
            commercial_days(
                period_start,
                period_end,
                contract_start,
                None,
                unpaid_days=30,
            )
            == 0
        )
