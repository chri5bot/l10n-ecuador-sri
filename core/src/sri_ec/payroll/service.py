"""Payroll date rules and enums (no Odoo imports)."""

from __future__ import annotations

import calendar
from datetime import date
from enum import Enum


class Region(str, Enum):
    """Geographic grouping for décimo cuarto periods."""

    SIERRA_AMAZONIA = "sierra_amazonia"
    COSTA_GALAPAGOS = "costa_galapagos"


def _add_months(d: date, months: int) -> date:
    """Add calendar months, clamping the day to the target month's length."""
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


def months_of_service(hire_date: date, on_date: date) -> int:
    """Return complete months of service from hire_date through on_date."""
    if on_date < hire_date:
        raise ValueError("on_date must not be before hire_date")
    months = 0
    n = 1
    while True:
        anniversary = _add_months(hire_date, n)
        if anniversary <= on_date:
            months += 1
            n += 1
        else:
            break
    return months


def reserve_fund_applies(hire_date: date, period_start: date) -> bool:
    """True from the 13th month of service (after one full year)."""
    return months_of_service(hire_date, period_start) >= 12


COMMERCIAL_MONTH_DAYS = 30


def commercial_days(
    period_start: date,
    period_end: date,
    contract_start: date,
    contract_end: date | None,
    unpaid_days: int,
) -> int:
    """Worked days in the Ecuadorian 30-day commercial month (0..30)."""
    if period_end < period_start:
        raise ValueError("period_end must not be before period_start")
    if unpaid_days < 0:
        raise ValueError("unpaid_days must not be negative")

    effective_contract_end = contract_end if contract_end is not None else period_end
    covered_start = max(period_start, contract_start)
    covered_end = min(period_end, effective_contract_end)
    if covered_start > covered_end:
        return 0

    month_start = period_start.replace(day=1)
    month_last = calendar.monthrange(period_start.year, period_start.month)[1]
    month_end = date(period_start.year, period_start.month, month_last)

    if covered_start <= month_start and covered_end >= month_end:
        days = COMMERCIAL_MONTH_DAYS
    elif covered_end == month_end:
        days = COMMERCIAL_MONTH_DAYS - (covered_start.day - 1)
    else:
        days = (covered_end - covered_start).days + 1

    days = max(days - unpaid_days, 0)
    return min(days, COMMERCIAL_MONTH_DAYS)


def reserve_fund_days(hire_date: date, period_start: date, period_end: date) -> int:
    """Days in [period_start, period_end] on or after the first-year anniversary."""
    if period_end < period_start:
        raise ValueError("period_end must not be before period_start")
    first_anniversary = _add_months(hire_date, 12)
    if first_anniversary > period_end:
        return 0
    effective_start = max(period_start, first_anniversary)
    return (period_end - effective_start).days + 1
