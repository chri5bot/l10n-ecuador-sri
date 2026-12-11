"""Map Odoo payroll data to IESS batch novelty rows."""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sri_ec.payroll.iess_files import (
    IessEntRow,
    IessInsRow,
    IessMsuRow,
    IessPaymentOrigin,
    IessSalaryVariationCause,
    IessSalRow,
    IessSocialInsuranceCode,
    IessWorkExitCause,
    IessWorkScheduleCode,
)

if TYPE_CHECKING:
    from odoo.models import BaseModel


def employee_identification(employee: BaseModel) -> str:
    partner = employee.work_contact_id
    if not partner or not partner.vat:
        raise ValueError(f"Employee {employee.display_name} has no identification")
    digits = "".join(ch for ch in partner.vat if ch.isdigit())
    if len(digits) == 13:
        digits = digits[:10]
    if len(digits) != 10:
        raise ValueError(
            f"Employee {employee.display_name} identification must be 10 digits"
        )
    return digits


def _period_bounds(year: int, month: int) -> tuple[date, date]:
    last = monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last)


def _done_monthly_payslips(env: BaseModel, company: BaseModel, year: int, month: int):
    start, end = _period_bounds(year, month)
    monthly_struct = env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly").id
    return env["hr.payslip"].search(
        [
            ("company_id", "=", company.id),
            ("state", "=", "done"),
            ("date_from", "<=", end),
            ("date_to", ">=", start),
            ("struct_id", "=", monthly_struct),
        ]
    )


def _company_iess_codes(company: BaseModel) -> dict:
    if not company.vat or len("".join(c for c in company.vat if c.isdigit())) != 13:
        raise ValueError("Company VAT must be a 13-digit Ecuador RUC")
    ruc = "".join(c for c in company.vat if c.isdigit())
    return {
        "company_ruc": ruc,
        "branch_code": company.l10n_ec_iess_branch_code or "0001",
        "employer_type_code": company.l10n_ec_iess_employer_type_code or "2",
        "work_relation_code": company.l10n_ec_iess_work_relation_code or "06",
        "social_insurance": IessSocialInsuranceCode(
            company.l10n_ec_iess_social_insurance_code or "R"
        ),
        "payment_origin": IessPaymentOrigin(company.l10n_ec_iess_payment_origin or "P"),
    }


def _format_yyyymmdd(value: date) -> str:
    return value.strftime("%Y%m%d")


def _registration_date(hire: date, period_start: date) -> str:
    if hire < period_start:
        return _format_yyyymmdd(period_start)
    return _format_yyyymmdd(hire)


def overtime_extra_total(payslip: BaseModel) -> Decimal:
    total = Decimal("0")
    for code in ("OT50", "OT100"):
        lines = payslip.line_ids.filtered(lambda ln, c=code: ln.code == c)
        for line in lines:
            total += Decimal(str(line.total))
    return total


def _inferred_monthly_wage(payslip: BaseModel) -> Decimal | None:
    basic = payslip.line_ids.filtered(lambda ln: ln.code == "BASIC")
    if not basic:
        return None
    worked = payslip.worked_days_line_ids.filtered(lambda ln: ln.code == "WORK100")
    days = sum(worked.mapped("number_of_days")) if worked else 30
    if days <= 0:
        return None
    amount = Decimal(str(basic.total))
    return (amount * Decimal("30") / Decimal(str(days))).quantize(Decimal("0.01"))


def build_ent_rows(company: BaseModel, year: int, month: int) -> list[IessEntRow]:
    codes = _company_iess_codes(company)
    period_start, period_end = _period_bounds(year, month)
    rows: list[IessEntRow] = []
    payslips = _done_monthly_payslips(company.env, company, year, month)
    seen: set[str] = set()
    for payslip in payslips:
        contract = payslip.contract_id
        hire = contract.l10n_ec_hire_date or contract.contract_date_start
        if not hire:
            continue
        if isinstance(hire, str):
            hire = date.fromisoformat(hire)
        if hire < period_start or hire > period_end:
            continue
        cedula = employee_identification(payslip.employee_id)
        if cedula in seen:
            continue
        seen.add(cedula)
        sector = contract.l10n_ec_iess_sector_code
        if not sector or len(sector) != 13:
            raise ValueError(
                f"Contract for {payslip.employee_id.display_name} "
                "needs a 13-digit IESS sector code"
            )
        job = payslip.employee_id.job_id.name or contract.name or "Employee"
        rows.append(
            IessEntRow(
                company_ruc=codes["company_ruc"],
                branch_code=codes["branch_code"],
                year=year,
                month=month,
                employee_id=cedula,
                hire_date=_format_yyyymmdd(hire),
                registration_date=_registration_date(hire, period_start),
                work_schedule=IessWorkScheduleCode.NORMAL,
                social_insurance=codes["social_insurance"],
                employer_type_code=codes["employer_type_code"],
                work_relation_code=codes["work_relation_code"],
                job_title=job[:64],
                sector_code=sector,
                salary=Decimal(str(contract.wage)),
                payment_origin=codes["payment_origin"],
            )
        )
    return rows


def build_sal_rows(company: BaseModel, year: int, month: int) -> list[IessSalRow]:
    codes = _company_iess_codes(company)
    period_start, period_end = _period_bounds(year, month)
    Version = company.env["hr.version"]
    contracts = Version.search([("company_id", "=", company.id)])
    rows: list[IessSalRow] = []
    for contract in contracts:
        end = contract.contract_date_end
        if not end:
            continue
        if isinstance(end, str):
            end = date.fromisoformat(end)
        if end < period_start or end > period_end:
            continue
        employee = contract.employee_id
        if not employee:
            continue
        cause_code = contract.l10n_ec_iess_exit_cause or "V"
        cause = IessWorkExitCause(cause_code)
        death_date = "00000000"
        if cause == IessWorkExitCause.DEATH and contract.l10n_ec_iess_death_date:
            death = contract.l10n_ec_iess_death_date
            if isinstance(death, str):
                death = date.fromisoformat(death)
            death_date = _format_yyyymmdd(death)
        rows.append(
            IessSalRow(
                company_ruc=codes["company_ruc"],
                branch_code=codes["branch_code"],
                year=year,
                month=month,
                employee_id=employee_identification(employee),
                exit_date=_format_yyyymmdd(end),
                cause=cause,
                death_date=death_date,
            )
        )
    return rows


def build_msu_rows(company: BaseModel, year: int, month: int) -> list[IessMsuRow]:
    codes = _company_iess_codes(company)
    rows: list[IessMsuRow] = []
    payslips = _done_monthly_payslips(company.env, company, year, month)
    if month == 1:
        prev_year, prev_month = year - 1, 12
    else:
        prev_year, prev_month = year, month - 1
    prev_slips = {
        employee_identification(slip.employee_id): slip
        for slip in _done_monthly_payslips(company.env, company, prev_year, prev_month)
    }
    seen: set[str] = set()
    for payslip in payslips:
        contract = payslip.contract_id
        hire = contract.l10n_ec_hire_date or contract.contract_date_start
        if hire:
            if isinstance(hire, str):
                hire = date.fromisoformat(hire)
            period_start, _ = _period_bounds(year, month)
            if period_start <= hire <= _period_bounds(year, month)[1]:
                continue
        cedula = employee_identification(payslip.employee_id)
        if cedula in seen:
            continue
        current_wage = Decimal(str(contract.wage))
        prev = prev_slips.get(cedula)
        if prev is None:
            continue
        prev_wage = _inferred_monthly_wage(prev)
        if prev_wage is None or prev_wage == current_wage:
            continue
        seen.add(cedula)
        rows.append(
            IessMsuRow(
                company_ruc=codes["company_ruc"],
                branch_code=codes["branch_code"],
                year=year,
                month=month,
                employee_id=cedula,
                new_salary=current_wage,
            )
        )
    return rows


def build_ins_rows(company: BaseModel, year: int, month: int) -> list[IessInsRow]:
    codes = _company_iess_codes(company)
    rows: list[IessInsRow] = []
    for payslip in _done_monthly_payslips(company.env, company, year, month):
        extra = overtime_extra_total(payslip)
        if extra <= 0:
            continue
        rows.append(
            IessInsRow(
                company_ruc=codes["company_ruc"],
                branch_code=codes["branch_code"],
                year=year,
                month=month,
                employee_id=employee_identification(payslip.employee_id),
                extra_amount=extra,
                cause=IessSalaryVariationCause.OTHER,
            )
        )
    return rows


def write_rows_for_file_type(
    company: BaseModel, year: int, month: int, file_type: str
) -> bytes:
    from sri_ec.payroll.iess_files import (
        write_ent_file,
        write_ins_file,
        write_msu_file,
        write_sal_file,
    )

    builders = {
        "ent": (build_ent_rows, write_ent_file),
        "sal": (build_sal_rows, write_sal_file),
        "msu": (build_msu_rows, write_msu_file),
        "ins": (build_ins_rows, write_ins_file),
    }
    build, write = builders[file_type]
    return write(build(company, year, month))
