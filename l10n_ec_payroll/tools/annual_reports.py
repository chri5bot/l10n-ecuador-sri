"""Map done Ecuador payslips to the annual RDEP / Formulario 107 summary."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sri_ec.payroll.annual_reports import (
    AnnualMonthAmounts,
    EmployeeAnnualInput,
    EmployeeAnnualSummary,
    EmployerAnnualReport,
    PersonalExpenseBreakdown,
    summarize_employer,
)

from .iess_export import employee_identification

if TYPE_CHECKING:
    from odoo.models import BaseModel

ZERO = Decimal("0.00")

_DATE_FROM_STRUCTURES = (
    "l10n_ec_payroll.l10n_ec_payroll_structure_monthly",
    "l10n_ec_payroll.l10n_ec_payroll_structure_settlement",
)
_DECIMO_STRUCTURES = (
    "l10n_ec_payroll.l10n_ec_payroll_structure_d13",
    "l10n_ec_payroll.l10n_ec_payroll_structure_d14",
)
_PROFIT_STRUCTURE = "l10n_ec_payroll.l10n_ec_payroll_structure_profit"
_STRUCTURES = _DATE_FROM_STRUCTURES + _DECIMO_STRUCTURES + (_PROFIT_STRUCTURE,)


def annual_report_rows(
    company: BaseModel, year: int
) -> tuple[EmployerAnnualReport, list[tuple[BaseModel, EmployeeAnnualSummary]]]:
    """The RDEP report and ``(employee, summary)`` pairs, same worker order."""
    employees = _employees_with_payslips(company, year)
    inputs = tuple(_employee_input(company, employee, year) for employee in employees)
    ruc = "".join(ch for ch in (company.vat or "") if ch.isdigit())
    report = summarize_employer(ruc=ruc, year=year, employees=inputs)
    return report, list(zip(employees, report.employees))


def _employees_with_payslips(company: BaseModel, year: int) -> list[BaseModel]:
    slips = _done_payslips(company, year)
    ordered: list[BaseModel] = []
    seen: set[int] = set()
    for slip in slips.sorted(lambda slip: (slip.employee_id.name or "", slip.id)):
        if slip.employee_id.id in seen:
            continue
        seen.add(slip.employee_id.id)
        ordered.append(slip.employee_id)
    return ordered


def _done_payslips(company: BaseModel, year: int):
    """Done payslips paid in ``year`` (RDEP / Form 107 report by payment year)."""
    env = company.env
    date_from_ids = [env.ref(xmlid).id for xmlid in _DATE_FROM_STRUCTURES]
    decimo_ids = [env.ref(xmlid).id for xmlid in _DECIMO_STRUCTURES]
    profit_id = env.ref(_PROFIT_STRUCTURE).id
    start, end = date(year, 1, 1), date(year, 12, 31)
    prev_start, prev_end = date(year - 1, 1, 1), date(year - 1, 12, 31)
    slips = env["hr.payslip"].search(
        [
            ("company_id", "=", company.id),
            ("state", "=", "done"),
            "|",
            "&",
            ("struct_id", "in", date_from_ids),
            "&",
            ("date_from", ">=", start),
            ("date_from", "<=", end),
            "|",
            "&",
            ("struct_id", "in", decimo_ids),
            "|",
            ("l10n_ec_payment_year", "=", year),
            "|",
            "&",
            ("l10n_ec_payment_deadline", ">=", start),
            ("l10n_ec_payment_deadline", "<=", end),
            "&",
            ("date_to", ">=", start),
            ("date_to", "<=", end),
            "&",
            ("struct_id", "=", profit_id),
            "|",
            ("l10n_ec_payment_year", "=", year),
            "|",
            "&",
            ("l10n_ec_payment_deadline", ">=", start),
            ("l10n_ec_payment_deadline", "<=", end),
            "&",
            ("date_from", ">=", prev_start),
            ("date_from", "<=", prev_end),
        ]
    )

    def paid_in_year(slip: BaseModel) -> bool:
        if slip.struct_id.id == profit_id:
            return _profit_payment_year(slip) == year
        if slip.struct_id.id in decimo_ids:
            return _decimo_payment_year(slip) == year
        return True

    return slips.filtered(paid_in_year)


def _profit_payment_year(payslip: BaseModel) -> int | None:
    if payslip.l10n_ec_payment_year:
        return payslip.l10n_ec_payment_year
    if payslip.l10n_ec_payment_deadline:
        return payslip.l10n_ec_payment_deadline.year
    return payslip.date_from.year + 1 if payslip.date_from else None


def _decimo_payment_year(payslip: BaseModel) -> int | None:
    # The D13 / D14 accrual window ends in the payment year (30 Nov, 31 Jul, end of Feb).
    if payslip.l10n_ec_payment_year:
        return payslip.l10n_ec_payment_year
    if payslip.l10n_ec_payment_deadline:
        return payslip.l10n_ec_payment_deadline.year
    return payslip.date_to.year if payslip.date_to else None


def _employee_input(company: BaseModel, employee: BaseModel, year: int):
    slips = _done_payslips(company, year).filtered(
        lambda slip: slip.employee_id == employee
    )
    months = tuple(_month_from_payslip(slip) for slip in slips)
    last_names, first_names = _split_name(employee.name)
    expense = company.env["l10n_ec.payroll.personal.expense"].search(
        [("employee_id", "=", employee.id), ("year", "=", year)],
        limit=1,
    )
    parameters = company.env["l10n_ec.payroll.parameter"].get_for_year(year, company)
    return EmployeeAnnualInput(
        identification_type="C",
        identification=employee_identification(employee),
        last_names=last_names,
        first_names=first_names,
        months=months,
        parameters=parameters.to_core(),
        personal_expenses=_expenses(expense),
        dependents=expense.dependents if expense else 0,
        catastrophic=bool(expense.catastrophic) if expense else False,
    )


def _month_from_payslip(payslip: BaseModel) -> AnnualMonthAmounts:
    """Paid amounts only. Provisions (D13_PROV, D14_PROV, RF_EMP) are not income.

    Vacation compensation, desahucio and dismissal indemnity are left out: the
    RDEP ficha does not say which tag they belong in.
    """

    def earned(*codes: str) -> Decimal:
        return sum((_line(payslip, code) for code in codes), ZERO)

    def deducted(code: str) -> Decimal:
        return -_line(payslip, code)

    return AnnualMonthAmounts(
        iess_base=earned("IESS_BASE", "PENDING_SAL"),
        thirteenth=earned("D13", "D13_PROP"),
        fourteenth=earned("D14", "D14_PROP"),
        reserve_fund=earned("RF", "RF_PROP"),
        profit_sharing=earned("PROFIT_10", "PROFIT_5"),
        other_exempt=earned("NON_TAX"),
        personal_iess=deducted("IESS_PER"),
        income_tax_withheld=deducted("INC_TAX"),
    )


def _line(payslip: BaseModel, code: str) -> Decimal:
    total = ZERO
    for line in payslip.line_ids.filtered(lambda ln: ln.code == code):
        total += Decimal(str(line.total))
    return total


def _expenses(expense: BaseModel) -> PersonalExpenseBreakdown:
    if not expense:
        return PersonalExpenseBreakdown()
    return PersonalExpenseBreakdown(
        housing=_dec(expense.housing),
        tourism=_dec(expense.tourism),
        health=_dec(expense.health),
        education_art_culture=_dec(expense.education_art_culture),
        food=_dec(expense.food),
        clothing=_dec(expense.clothing),
    )


def _dec(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def _split_name(name: str) -> tuple[str, str]:
    parts = (name or "").split()
    if len(parts) < 2:
        raise ValueError(
            f"Employee {name!r} needs surnames and given names separated by a space "
            "(RDEP stores them in separate fields)"
        )
    return parts[0], " ".join(parts[1:])
