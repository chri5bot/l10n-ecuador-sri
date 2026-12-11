"""Annual décimo payslip helpers (map parameters and payslip history to core)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sri_ec.payroll.annual_bonus import (
    AnnualDecimoParameters,
    DecimoKind,
    accrual_commercial_days,
    accrual_period,
    fourteenth_accrued,
    payment_deadline,
    thirteenth_accrued,
)
from sri_ec.payroll.service import Region

if TYPE_CHECKING:
    from odoo.models import BaseModel


def _parse_date(value: date | str) -> date:
    if isinstance(value, str):
        return date.fromisoformat(value)
    return value


def decimo_params_from_record(record: BaseModel) -> AnnualDecimoParameters:
    return AnnualDecimoParameters(
        thirteenth_accrual_start_month=record.thirteenth_accrual_start_month,
        thirteenth_accrual_start_day=record.thirteenth_accrual_start_day,
        thirteenth_accrual_end_month=record.thirteenth_accrual_end_month,
        thirteenth_accrual_end_day=record.thirteenth_accrual_end_day,
        thirteenth_payment_month=record.thirteenth_payment_month,
        thirteenth_payment_day=record.thirteenth_payment_day,
        fourteenth_sierra_accrual_start_month=record.fourteenth_sierra_accrual_start_month,
        fourteenth_sierra_accrual_start_day=record.fourteenth_sierra_accrual_start_day,
        fourteenth_sierra_accrual_end_month=record.fourteenth_sierra_accrual_end_month,
        fourteenth_sierra_accrual_end_day=record.fourteenth_sierra_accrual_end_day,
        fourteenth_sierra_payment_month=record.fourteenth_sierra_payment_month,
        fourteenth_sierra_payment_day=record.fourteenth_sierra_payment_day,
        fourteenth_costa_accrual_start_month=record.fourteenth_costa_accrual_start_month,
        fourteenth_costa_accrual_start_day=record.fourteenth_costa_accrual_start_day,
        fourteenth_costa_accrual_end_month=record.fourteenth_costa_accrual_end_month,
        fourteenth_costa_accrual_end_day=record.fourteenth_costa_accrual_end_day,
        fourteenth_costa_payment_month=record.fourteenth_costa_payment_month,
        fourteenth_costa_payment_day=record.fourteenth_costa_payment_day,
    )


def region_from_contract(contract: BaseModel) -> Region:
    value = contract.l10n_ec_region or "sierra_amazonia"
    if value == "costa_galapagos":
        return Region.COSTA_GALAPAGOS
    return Region.SIERRA_AMAZONIA


def accrual_window(
    kind: DecimoKind,
    contract: BaseModel,
    payment_year: int,
    parameter_record: BaseModel,
) -> tuple[date, date, date]:
    """Return accrual (start, end) and payment deadline."""
    params = decimo_params_from_record(parameter_record)
    region = region_from_contract(contract) if kind == "fourteenth" else None
    start, end = accrual_period(kind, region, payment_year, params)
    deadline = payment_deadline(kind, region, payment_year, params)
    return start, end, deadline


def _monthly_structure(payslip_env: BaseModel):
    return payslip_env.ref(
        "l10n_ec_payroll.l10n_ec_payroll_structure_monthly",
        raise_if_not_found=False,
    )


def _payslip_overlaps(
    slip_date_from: date,
    slip_date_to: date,
    accrual_start: date,
    accrual_end: date,
) -> bool:
    return slip_date_from <= accrual_end and slip_date_to >= accrual_start


def sum_iess_base_in_accrual(
    payslip_model: BaseModel,
    employee,
    company,
    accrual_start: date,
    accrual_end: date,
) -> Decimal:
    """Sum IESS_BASE from done monthly payslips overlapping the accrual window."""
    monthly_struct = _monthly_structure(payslip_model.env)
    if not monthly_struct:
        return Decimal("0")
    slips = payslip_model.search(
        [
            ("employee_id", "=", employee.id),
            ("company_id", "=", company.id),
            ("state", "=", "done"),
            ("struct_id", "=", monthly_struct.id),
            ("date_from", "<=", accrual_end.isoformat()),
            ("date_to", ">=", accrual_start.isoformat()),
        ]
    )
    total = Decimal("0")
    for slip in slips:
        slip_from = _parse_date(slip.date_from)
        slip_to = _parse_date(slip.date_to)
        if not _payslip_overlaps(slip_from, slip_to, accrual_start, accrual_end):
            continue
        line = slip.line_ids.filtered(lambda ln: ln.code == "IESS_BASE")
        if line:
            total += Decimal(str(abs(line.total)))
        else:
            total += Decimal(str(slip._l10n_ec_iess_base_amount()))
    return total


def accrual_days_for_fourteenth(
    payslip_model: BaseModel,
    contract,
    accrual_start: date,
    accrual_end: date,
) -> int:
    """Commercial days in the accrual period from monthly payslips or contract dates."""
    monthly_struct = _monthly_structure(payslip_model.env)
    employee = payslip_model.employee_id
    company = payslip_model.company_id
    slips = payslip_model.browse()
    if monthly_struct:
        slips = payslip_model.search(
            [
                ("employee_id", "=", employee.id),
                ("company_id", "=", company.id),
                ("state", "=", "done"),
                ("struct_id", "=", monthly_struct.id),
                ("date_from", "<=", accrual_end.isoformat()),
                ("date_to", ">=", accrual_start.isoformat()),
            ]
        )
    if slips:
        total = 0
        for slip in slips:
            slip_from = _parse_date(slip.date_from)
            slip_to = _parse_date(slip.date_to)
            if not _payslip_overlaps(slip_from, slip_to, accrual_start, accrual_end):
                continue
            total += slip._l10n_ec_commercial_days()
        return total

    contract_start = _parse_date(contract.contract_date_start)
    contract_end_raw = contract.contract_date_end
    contract_end = _parse_date(contract_end_raw) if contract_end_raw else None
    return accrual_commercial_days(
        accrual_start, accrual_end, contract_start, contract_end
    )


def annual_decimo_amount(
    payslip: BaseModel,
    kind: DecimoKind,
) -> Decimal:
    contract = payslip.contract_id
    if not contract:
        raise ValueError("Payslip has no contract")
    payment_year = payslip.l10n_ec_payment_year
    if not payment_year:
        raise ValueError("Annual décimo payslip requires l10n_ec_payment_year")

    if kind == "thirteenth" and contract.l10n_ec_thirteenth_monthly:
        return Decimal("0")
    if kind == "fourteenth" and contract.l10n_ec_fourteenth_monthly:
        return Decimal("0")

    param = payslip.env["l10n_ec.payroll.parameter"].get_for_year(
        payment_year, payslip.company_id
    )
    accrual_start, accrual_end, _deadline = accrual_window(
        kind, contract, payment_year, param
    )

    if kind == "thirteenth":
        total = sum_iess_base_in_accrual(
            payslip,
            payslip.employee_id,
            payslip.company_id,
            accrual_start,
            accrual_end,
        )
        return thirteenth_accrued(total)

    sbu = Decimal(str(param.sbu))
    days = accrual_days_for_fourteenth(payslip, contract, accrual_start, accrual_end)
    return fourteenth_accrued(sbu, days)
