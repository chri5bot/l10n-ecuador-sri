"""Annual décimo tercero and décimo cuarto (Código del Trabajo arts. 111, 113)."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sri_ec.payroll.parameters import _quantize_money
from sri_ec.payroll.service import Region, commercial_days

DecimoKind = Literal["thirteenth", "fourteenth"]

COMMERCIAL_YEAR_DAYS = 360


@dataclass(frozen=True)
class AnnualDecimoParameters:
    """Yearly accrual boundaries and payment deadlines (from payroll parameters)."""

    thirteenth_accrual_start_month: int
    thirteenth_accrual_start_day: int
    thirteenth_accrual_end_month: int
    thirteenth_accrual_end_day: int
    thirteenth_payment_month: int
    thirteenth_payment_day: int
    fourteenth_sierra_accrual_start_month: int
    fourteenth_sierra_accrual_start_day: int
    fourteenth_sierra_accrual_end_month: int
    fourteenth_sierra_accrual_end_day: int
    fourteenth_sierra_payment_month: int
    fourteenth_sierra_payment_day: int
    fourteenth_costa_accrual_start_month: int
    fourteenth_costa_accrual_start_day: int
    fourteenth_costa_accrual_end_month: int
    fourteenth_costa_accrual_end_day: int
    fourteenth_costa_payment_month: int
    fourteenth_costa_payment_day: int


def _last_day_of_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _resolve_day(year: int, month: int, day: int) -> int:
    return min(day, _last_day_of_month(year, month))


def thirteenth_accrued(total_iess_remuneraciones: Decimal) -> Decimal:
    """Décimo tercero: sum of IESS remuneraciones in the accrual period / 12."""
    if total_iess_remuneraciones < Decimal("0"):
        raise ValueError("total_iess_remuneraciones must not be negative")
    return _quantize_money(total_iess_remuneraciones / Decimal("12"))


def fourteenth_accrued(
    sbu: Decimal,
    days_worked: int,
    year_days: int = COMMERCIAL_YEAR_DAYS,
) -> Decimal:
    """Décimo cuarto: one SBU per year, proportional to commercial days worked."""
    if year_days <= 0:
        raise ValueError("year_days must be positive")
    if days_worked < 0 or days_worked > year_days:
        raise ValueError(
            f"days_worked must be between 0 and {year_days}, got {days_worked}"
        )
    if sbu < Decimal("0"):
        raise ValueError("sbu must not be negative")
    return _quantize_money(sbu * Decimal(days_worked) / Decimal(year_days))


def accrual_period(
    kind: DecimoKind,
    region: Region | None,
    payment_year: int,
    parameters: AnnualDecimoParameters,
) -> tuple[date, date]:
    """Return (start, end) inclusive accrual dates for a payment year."""
    if kind == "thirteenth":
        start = date(
            payment_year - 1,
            parameters.thirteenth_accrual_start_month,
            _resolve_day(
                payment_year - 1,
                parameters.thirteenth_accrual_start_month,
                parameters.thirteenth_accrual_start_day,
            ),
        )
        end = date(
            payment_year,
            parameters.thirteenth_accrual_end_month,
            _resolve_day(
                payment_year,
                parameters.thirteenth_accrual_end_month,
                parameters.thirteenth_accrual_end_day,
            ),
        )
        return start, end

    if kind != "fourteenth":
        raise ValueError(f"unknown décimo kind: {kind}")
    if region is None:
        raise ValueError("region is required for décimo cuarto accrual period")

    if region == Region.SIERRA_AMAZONIA:
        start = date(
            payment_year - 1,
            parameters.fourteenth_sierra_accrual_start_month,
            _resolve_day(
                payment_year - 1,
                parameters.fourteenth_sierra_accrual_start_month,
                parameters.fourteenth_sierra_accrual_start_day,
            ),
        )
        end = date(
            payment_year,
            parameters.fourteenth_sierra_accrual_end_month,
            _resolve_day(
                payment_year,
                parameters.fourteenth_sierra_accrual_end_month,
                parameters.fourteenth_sierra_accrual_end_day,
            ),
        )
        return start, end

    start = date(
        payment_year - 1,
        parameters.fourteenth_costa_accrual_start_month,
        _resolve_day(
            payment_year - 1,
            parameters.fourteenth_costa_accrual_start_month,
            parameters.fourteenth_costa_accrual_start_day,
        ),
    )
    end_month = parameters.fourteenth_costa_accrual_end_month
    if end_month == 2 and parameters.fourteenth_costa_accrual_end_day >= 28:
        end_day = _last_day_of_month(payment_year, end_month)
    else:
        end_day = _resolve_day(
            payment_year,
            end_month,
            parameters.fourteenth_costa_accrual_end_day,
        )
    end = date(payment_year, end_month, end_day)
    return start, end


def payment_deadline(
    kind: DecimoKind,
    region: Region | None,
    payment_year: int,
    parameters: AnnualDecimoParameters,
) -> date:
    if kind == "thirteenth":
        m = parameters.thirteenth_payment_month
        return date(
            payment_year,
            m,
            _resolve_day(payment_year, m, parameters.thirteenth_payment_day),
        )
    if region is None:
        raise ValueError("region is required for décimo cuarto payment deadline")
    if region == Region.SIERRA_AMAZONIA:
        m = parameters.fourteenth_sierra_payment_month
        return date(
            payment_year,
            m,
            _resolve_day(payment_year, m, parameters.fourteenth_sierra_payment_day),
        )
    m = parameters.fourteenth_costa_payment_month
    return date(
        payment_year,
        m,
        _resolve_day(payment_year, m, parameters.fourteenth_costa_payment_day),
    )


def _iter_month_periods(period_start: date, period_end: date):
    """Yield (month_start, month_end) for each calendar month in [start, end]."""
    cursor = period_start.replace(day=1)
    while cursor <= period_end:
        last = _last_day_of_month(cursor.year, cursor.month)
        month_start = date(cursor.year, cursor.month, 1)
        month_end = date(cursor.year, cursor.month, last)
        yield month_start, month_end
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)


def accrual_commercial_days(
    accrual_start: date,
    accrual_end: date,
    contract_start: date,
    contract_end: date | None,
    unpaid_days_by_month: dict[tuple[int, int], int] | None = None,
) -> int:
    """Sum Ecuador commercial days worked in the accrual window."""
    if accrual_end < accrual_start:
        raise ValueError("accrual_end must not be before accrual_start")
    unpaid = unpaid_days_by_month or {}
    total = 0
    for month_start, month_end in _iter_month_periods(accrual_start, accrual_end):
        seg_start = max(accrual_start, month_start)
        seg_end = min(accrual_end, month_end)
        if seg_start > seg_end:
            continue
        key = (seg_start.year, seg_start.month)
        total += commercial_days(
            seg_start,
            seg_end,
            contract_start,
            contract_end,
            unpaid.get(key, 0),
        )
    return total
