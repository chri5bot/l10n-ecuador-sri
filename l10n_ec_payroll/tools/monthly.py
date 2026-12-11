"""Build core monthly payslip input from Odoo payslip records."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sri_ec.payroll.monthly import MonthlyInput
from sri_ec.payroll.service import commercial_days as core_commercial_days
from sri_ec.payroll.service import reserve_fund_days as core_reserve_fund_days

if TYPE_CHECKING:
    from odoo.models import BaseModel


def _dec(value: float | int | str | None) -> Decimal:
    if value is None:
        return Decimal("0")
    return Decimal(str(value))


def _input_amount(payslip: BaseModel, code: str) -> Decimal:
    for line in payslip.input_line_ids:
        if line.code == code:
            return _dec(line.amount)
    return Decimal("0")


def _parse_date(value: date | str) -> date:
    if isinstance(value, str):
        return date.fromisoformat(value)
    return value


def monthly_input_from_payslip(payslip: BaseModel) -> MonthlyInput:
    contract = payslip.contract_id
    if not contract:
        raise ValueError("Payslip has no contract")
    year = payslip.date_from.year
    param = payslip.env["l10n_ec.payroll.parameter"].get_for_year(
        year, payslip.company_id
    )
    hire = contract.l10n_ec_hire_date or contract.contract_date_start
    if not hire:
        raise ValueError("Contract has no hire date")
    hire = _parse_date(hire)
    period_start = _parse_date(payslip.date_from)
    period_end = _parse_date(payslip.date_to)

    contract_start = contract.contract_date_start
    if not contract_start:
        raise ValueError("Contract has no start date")
    contract_start = _parse_date(contract_start)
    contract_end_raw = contract.contract_date_end
    contract_end = _parse_date(contract_end_raw) if contract_end_raw else None

    unpaid_days = int(_input_amount(payslip, "UNPAID_DAYS"))
    worked_days = core_commercial_days(
        period_start,
        period_end,
        contract_start,
        contract_end,
        unpaid_days,
    )

    rf_days = core_reserve_fund_days(hire, period_start, period_end)
    days_in_period = (period_end - period_start).days + 1

    return MonthlyInput(
        wage=_dec(contract.wage),
        worked_days=worked_days,
        overtime_50_hours=_input_amount(payslip, "OT50H"),
        overtime_100_hours=_input_amount(payslip, "OT100H"),
        other_taxable=_input_amount(payslip, "OTHER_TAX"),
        non_taxable=_input_amount(payslip, "NON_TAX"),
        other_deductions=_input_amount(payslip, "OTHER_DED"),
        thirteenth_monthly=bool(contract.l10n_ec_thirteenth_monthly),
        fourteenth_monthly=bool(contract.l10n_ec_fourteenth_monthly),
        reserve_fund_monthly=bool(contract.l10n_ec_reserve_fund_monthly),
        reserve_fund_days=rf_days,
        days_in_period=days_in_period,
        parameters=param.to_core(),
    )
