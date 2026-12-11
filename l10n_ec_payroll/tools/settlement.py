"""Map contracts and payslips to core settlement calculation."""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sri_ec.payroll.annual_bonus import accrual_commercial_days, accrual_period
from sri_ec.payroll.monthly import COMMERCIAL_MONTH_DAYS, LineCategory
from sri_ec.payroll.service import (
    Region,
    _add_months,
    commercial_days,
    reserve_fund_days,
)
from sri_ec.payroll.settlement import (
    ExitCause,
    SettlementInput,
    SettlementParameters,
    compute_settlement,
)

from ..tools.annual_bonus import (
    decimo_params_from_record,
    region_from_contract,
    sum_iess_base_in_accrual,
)
from ..tools.parameters import parameter_to_core

if TYPE_CHECKING:
    from odoo.models import BaseModel

SETTLEMENT_LINE_CODES = frozenset(
    {
        "PENDING_SAL",
        "D13_PROP",
        "D14_PROP",
        "RF_PROP",
        "VAC_COMP",
        "DESAHUCIO",
        "DISMISSAL",
        "IESS_PER",
        "INC_TAX",
        "ADVANCES",
        "NET",
    }
)

EXIT_CAUSE_FROM_ODOO = {
    "voluntary_resignation": ExitCause.VOLUNTARY_RESIGNATION,
    "employee_desahucio": ExitCause.EMPLOYEE_DESAHUCIO,
    "employer_desahucio": ExitCause.EMPLOYER_DESAHUCIO,
    "dismissal_without_cause": ExitCause.DISMISSAL_WITHOUT_CAUSE,
    "mutual_agreement": ExitCause.MUTUAL_AGREEMENT,
    "fixed_term_or_project_end": ExitCause.FIXED_TERM_OR_PROJECT_END,
    "visto_bueno": ExitCause.VISTO_BUENO,
    "death": ExitCause.DEATH,
    "other": ExitCause.OTHER,
}


def settlement_params_from_record(record: BaseModel) -> SettlementParameters:
    return SettlementParameters(
        desahucio_rate=Decimal(str(record.settlement_desahucio_rate)),
        dismissal_flat_service_years=record.settlement_dismissal_flat_years,
        dismissal_flat_months=record.settlement_dismissal_flat_months,
        dismissal_max_months=record.settlement_dismissal_max_months,
        vacation_base_days_per_year=record.settlement_vacation_base_days,
        vacation_seniority_from_year=record.settlement_vacation_seniority_from_year,
        vacation_seniority_extra_cap=record.settlement_vacation_seniority_extra_cap,
        vacation_remuneration_divisor=record.settlement_vacation_remuneration_divisor,
        vacation_days_per_period=record.settlement_vacation_days_per_period,
    )


def exit_cause_from_contract(contract: BaseModel) -> ExitCause:
    value = contract.l10n_ec_settlement_exit_cause
    if value:
        return EXIT_CAUSE_FROM_ODOO[value]
    iess = contract.l10n_ec_iess_exit_cause
    if iess == "V":
        return ExitCause.VOLUNTARY_RESIGNATION
    if iess == "B":
        return ExitCause.MUTUAL_AGREEMENT
    if iess == "R":
        return ExitCause.DISMISSAL_WITHOUT_CAUSE
    if iess == "T":
        return ExitCause.FIXED_TERM_OR_PROJECT_END
    if iess == "F":
        return ExitCause.DEATH
    return ExitCause.OTHER


def _parse_date(value: date | str) -> date:
    if isinstance(value, str):
        return date.fromisoformat(value)
    return value


def _payslip_input_amount(payslip: BaseModel, code: str) -> Decimal:
    line = payslip.input_line_ids.filtered(lambda ln: ln.code == code)
    if not line:
        return Decimal("0")
    return Decimal(str(line[0].amount))


def _thirteenth_payment_year(exit_date: date, parameter_record: BaseModel) -> int:
    params = decimo_params_from_record(parameter_record)
    start, end = accrual_period("thirteenth", None, exit_date.year, params)
    if exit_date < start:
        return exit_date.year
    if exit_date <= end:
        return exit_date.year
    return exit_date.year + 1


def _fourteenth_payment_year(
    exit_date: date, region: Region, parameter_record: BaseModel
) -> int:
    params = decimo_params_from_record(parameter_record)
    start, end = accrual_period("fourteenth", region, exit_date.year, params)
    if exit_date < start:
        return exit_date.year
    if exit_date <= end:
        return exit_date.year
    return exit_date.year + 1


def _sum_last_year_remuneration(payslip: BaseModel, exit_date: date) -> Decimal:
    """Sum IESS bases from done monthly payslips in the 12 months before exit."""
    monthly_struct = payslip.env.ref(
        "l10n_ec_payroll.l10n_ec_payroll_structure_monthly",
        raise_if_not_found=False,
    )
    if not monthly_struct:
        return Decimal("0")
    start = _add_months(exit_date, -12)
    slips = payslip.search(
        [
            ("employee_id", "=", payslip.employee_id.id),
            ("company_id", "=", payslip.company_id.id),
            ("state", "=", "done"),
            ("struct_id", "=", monthly_struct.id),
            ("date_to", "<=", exit_date.isoformat()),
            ("date_from", ">=", start.isoformat()),
        ]
    )
    total = Decimal("0")
    for slip in slips:
        line = slip.line_ids.filtered(lambda ln: ln.code == "IESS_BASE")
        if line:
            total += Decimal(str(abs(line.total)))
    return total


def settlement_input_from_payslip(payslip: BaseModel) -> SettlementInput:
    contract = payslip.contract_id
    if not contract:
        raise ValueError("Settlement payslip requires a contract")
    exit_date = contract.l10n_ec_exit_date or _parse_date(payslip.date_to)
    hire = contract.l10n_ec_hire_date or contract.contract_date_start
    if not hire or not exit_date:
        raise ValueError("Hire date and exit date are required for settlement")
    hire_date = _parse_date(hire)
    exit_date = _parse_date(exit_date)

    param = payslip.env["l10n_ec.payroll.parameter"].get_for_year(
        exit_date.year, payslip.company_id
    )
    decimo_params = decimo_params_from_record(param)
    region = region_from_contract(contract)

    payment_year_d13 = _thirteenth_payment_year(exit_date, param)
    accrual_start_d13, accrual_end_d13 = accrual_period(
        "thirteenth", None, payment_year_d13, decimo_params
    )
    accrual_end_d13 = min(accrual_end_d13, exit_date)
    d13_override = _payslip_input_amount(payslip, "D13_IESS_TOTAL")
    if d13_override > 0:
        d13_total = d13_override
    else:
        d13_total = sum_iess_base_in_accrual(
            payslip,
            payslip.employee_id,
            payslip.company_id,
            accrual_start_d13,
            accrual_end_d13,
        )

    payment_year_d14 = _fourteenth_payment_year(exit_date, region, param)
    accrual_start_d14, accrual_end_d14 = accrual_period(
        "fourteenth", region, payment_year_d14, decimo_params
    )
    accrual_end_d14 = min(accrual_end_d14, exit_date)
    contract_end = exit_date
    contract_start = _parse_date(contract.contract_date_start)
    d14_override = int(_payslip_input_amount(payslip, "D14_COMM_DAYS"))
    if d14_override > 0:
        d14_days = d14_override
    else:
        d14_days = accrual_commercial_days(
            accrual_start_d14,
            accrual_end_d14,
            contract_start,
            contract_end,
        )

    period_start = exit_date.replace(day=1)
    month_last = calendar.monthrange(exit_date.year, exit_date.month)[1]
    period_end = date(exit_date.year, exit_date.month, month_last)
    unpaid = int(_payslip_input_amount(payslip, "UNPAID_DAYS"))
    worked_days = commercial_days(
        period_start,
        period_end,
        contract_start,
        contract_end,
        unpaid,
    )

    wage = Decimal(str(contract.wage or 0))
    pending_taxable = wage / COMMERCIAL_MONTH_DAYS * worked_days

    hire_for_rf = hire_date
    rf_days = reserve_fund_days(hire_for_rf, period_start, exit_date)

    last_year = _payslip_input_amount(payslip, "LAST_YEAR_REM")
    if last_year <= 0:
        last_year = _sum_last_year_remuneration(payslip, exit_date)
    if last_year <= 0:
        last_year = wage * Decimal("12")

    vacation_taken = _payslip_input_amount(payslip, "VAC_TAKEN")
    if vacation_taken <= 0 and contract.l10n_ec_vacation_days_taken:
        vacation_taken = Decimal(str(contract.l10n_ec_vacation_days_taken))

    income_tax = _payslip_input_amount(payslip, "SET_INC_TAX")
    advances = _payslip_input_amount(payslip, "ADVANCES")

    return SettlementInput(
        hire_date=hire_date,
        exit_date=exit_date,
        exit_cause=exit_cause_from_contract(contract),
        last_monthly_wage=wage,
        last_year_remuneration=last_year,
        vacation_days_taken=vacation_taken,
        worked_days_last_month=worked_days,
        thirteenth_monthly=bool(contract.l10n_ec_thirteenth_monthly),
        fourteenth_monthly=bool(contract.l10n_ec_fourteenth_monthly),
        reserve_fund_monthly=bool(contract.l10n_ec_reserve_fund_monthly),
        thirteenth_iess_accrual_total=d13_total,
        fourteenth_accrual_days=d14_days,
        reserve_fund_days_in_exit_month=rf_days,
        last_month_iess_taxable=pending_taxable,
        income_tax_withheld=income_tax,
        advances_and_loans=advances,
        region=region,
        payroll_parameters=parameter_to_core(param),
        decimo_parameters=decimo_params,
        settlement_parameters=settlement_params_from_record(param),
    )


def settlement_result_from_payslip(payslip: BaseModel):
    return compute_settlement(settlement_input_from_payslip(payslip))


def settlement_line_amount(payslip: BaseModel, code: str) -> float:
    result = settlement_result_from_payslip(payslip)
    if code == "NET":
        return float(result.net_pay)
    line = result.lines_by_code.get(code)
    if not line:
        return 0.0
    amount = float(line.amount)
    if line.category == LineCategory.DEDUCTION:
        return -amount
    return amount
