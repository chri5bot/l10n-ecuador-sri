"""Map Odoo contracts and parameters to core profit-sharing calculation."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sri_ec.payroll.annual_bonus import accrual_commercial_days
from sri_ec.payroll.profit_sharing import (
    ProfitSharingParameters,
    ProfitSharingWorkerInput,
    compute_profit_sharing,
)

if TYPE_CHECKING:
    from odoo.models import BaseModel


def fiscal_year_bounds(fiscal_year: int) -> tuple[date, date]:
    return date(fiscal_year, 1, 1), date(fiscal_year, 12, 31)


def commercial_days_in_fiscal_year(contract: BaseModel, fiscal_year: int) -> int:
    """Commercial days worked in the calendar fiscal year (MDT-2020-079 disp. 2ª)."""
    year_start, year_end = fiscal_year_bounds(fiscal_year)
    contract_start = contract.contract_date_start
    if not contract_start:
        return 0
    contract_end = contract.contract_date_end or contract.l10n_ec_exit_date or None
    return accrual_commercial_days(
        year_start,
        year_end,
        contract_start,
        contract_end,
    )


def family_loads_for_employee(employee: BaseModel, fiscal_year: int) -> int:
    """Cargas from N4 personal expense projection when declared for the year."""
    expense = (
        employee.env["l10n_ec.payroll.personal.expense"]
        .sudo()
        .search(
            [("employee_id", "=", employee.id), ("year", "=", fiscal_year)],
            limit=1,
        )
    )
    return int(expense.dependents) if expense else 0


def profit_sharing_params_from_record(record: BaseModel) -> ProfitSharingParameters:
    return ProfitSharingParameters(
        cap_sbu_multiplier=Decimal(str(record.profit_sharing_cap_sbu_multiplier)),
        sbu=Decimal(str(record.sbu)),
        redistribute_five_percent_when_no_family_loads=bool(
            record.profit_sharing_redistribute_five_when_no_loads
        ),
    )


def compute_from_contracts(
    liquid_profit: Decimal,
    worker_rows: list[tuple[BaseModel, BaseModel, int, int]],
    parameter_record: BaseModel,
):
    """
    ``worker_rows``: list of (employee, contract, days_worked, family_loads).
    """
    inputs = tuple(
        ProfitSharingWorkerInput(str(employee.id), days, loads)
        for employee, _contract, days, loads in worker_rows
    )
    params = profit_sharing_params_from_record(parameter_record)
    return compute_profit_sharing(liquid_profit, inputs, params)
