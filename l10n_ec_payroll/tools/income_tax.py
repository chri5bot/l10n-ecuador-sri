"""Map payslip YTD data to core income tax withholding."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from odoo.exceptions import UserError
from sri_ec.payroll.income_tax import compute_income_tax_withholding

if TYPE_CHECKING:
    from odoo.models import BaseModel


def _dec(value: float | int | str | None) -> Decimal:
    if value is None:
        return Decimal("0")
    return Decimal(str(value))


def _payslip_line_total(payslip: BaseModel, code: str) -> Decimal:
    line = payslip.line_ids.filtered(lambda ln: ln.code == code)
    if not line:
        return Decimal("0")
    return _dec(line.total)


def _ytd_done_payslips(payslip: BaseModel):
    """Done payslips for the same employee and fiscal year before this period."""
    year = payslip.date_from.year
    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)
    domain = [
        ("employee_id", "=", payslip.employee_id.id),
        ("state", "=", "done"),
        ("date_from", ">=", year_start),
        ("date_to", "<=", year_end),
        ("date_to", "<", payslip.date_from),
    ]
    if payslip.id:
        domain.append(("id", "!=", payslip.id))
    return payslip.env["hr.payslip"].search(domain, order="date_from")


def _taxable_base_from_payslip(payslip: BaseModel) -> Decimal:
    iess_base = _payslip_line_total(payslip, "IESS_BASE")
    iess_per = abs(_payslip_line_total(payslip, "IESS_PER"))
    return iess_base - iess_per


def income_tax_withholding_from_payslip(payslip: BaseModel) -> Decimal:
    """Monthly income tax withholding for one payslip (positive USD)."""
    monthly = payslip._l10n_ec_monthly_result()
    iess_base = monthly.iess_base
    iess_per_line = monthly.lines_by_code.get("IESS_PER")
    if not iess_per_line:
        raise ValueError("Missing IESS_PER in monthly result")
    current_taxable = iess_base - iess_per_line.amount

    ytd_base = Decimal("0")
    ytd_withheld = Decimal("0")
    for prior in _ytd_done_payslips(payslip):
        ytd_base += _taxable_base_from_payslip(prior)
        ytd_withheld += abs(_payslip_line_total(prior, "INC_TAX"))

    year = payslip.date_from.year
    expense = payslip.env["l10n_ec.payroll.personal.expense"].search(
        [
            ("employee_id", "=", payslip.employee_id.id),
            ("year", "=", year),
        ],
        limit=1,
    )
    projected_expenses = _dec(expense.projected_amount) if expense else Decimal("0")
    dependents = expense.dependents if expense else 0
    catastrophic = bool(expense.catastrophic) if expense else False

    param = payslip.env["l10n_ec.payroll.parameter"].get_for_year(
        year, payslip.company_id
    )
    core_parameters = param.to_core()
    if (
        projected_expenses > Decimal("0")
        and not catastrophic
        and not core_parameters.personal_expense_dependent_multipliers
    ):
        raise UserError(
            payslip.env._(
                "Dependents multipliers are not configured for year %(year)s and "
                "company %(company)s. Configure them under Payroll > Configuration "
                "before declaring personal expenses.",
                year=year,
                company=payslip.company_id.display_name,
            )
        )
    result = compute_income_tax_withholding(
        month=payslip.date_from.month,
        current_month_taxable_base=current_taxable,
        ytd_taxable_base=ytd_base,
        ytd_tax_withheld=ytd_withheld,
        projected_personal_expenses=projected_expenses,
        dependents=dependents,
        catastrophic=catastrophic,
        parameters=core_parameters,
    )
    return result.monthly_withholding
