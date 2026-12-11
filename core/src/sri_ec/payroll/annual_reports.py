"""Annual employment summaries for Formulario 107 and the RDEP annex.

Sources: the portal ``RDEP.xsd`` of
14 December 2023, the ficha técnica vigente for fiscal year 2025, and the
catálogo last saved 4 December 2024. Amounts are Decimal. This module does
not import Odoo.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from lxml import etree

from sri_ec.payroll.income_tax import personal_expense_deduction_limit
from sri_ec.payroll.parameters import (
    PayrollParameters,
    _quantize_money,
    income_tax_for,
)
from sri_ec.xml._common import fmt_money

ZERO = Decimal("0.00")
_NAME = re.compile(r"[A-Za-z]+(?: [A-Za-z]+)*")


class AnnualReportError(ValueError):
    """The annual figures cannot be reported on Formulario 107 or in the RDEP."""


@dataclass(frozen=True)
class PersonalExpenseBreakdown:
    """Projected personal expenses by the RDEP categories (ficha 1.4)."""

    housing: Decimal = ZERO
    tourism: Decimal = ZERO
    health: Decimal = ZERO
    education_art_culture: Decimal = ZERO
    food: Decimal = ZERO
    clothing: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return _quantize_money(
            self.housing
            + self.tourism
            + self.health
            + self.education_art_culture
            + self.food
            + self.clothing
        )


@dataclass(frozen=True)
class AnnualMonthAmounts:
    """One month of payslip amounts already computed (not re-rated here)."""

    iess_base: Decimal = ZERO
    other_taxable_not_iess: Decimal = ZERO
    thirteenth: Decimal = ZERO
    fourteenth: Decimal = ZERO
    reserve_fund: Decimal = ZERO
    profit_sharing: Decimal = ZERO
    other_exempt: Decimal = ZERO
    personal_iess: Decimal = ZERO
    income_tax_withheld: Decimal = ZERO


@dataclass(frozen=True)
class EmployeeAnnualInput:
    identification_type: str
    identification: str
    last_names: str
    first_names: str
    months: tuple[AnnualMonthAmounts, ...]
    parameters: PayrollParameters
    personal_expenses: PersonalExpenseBreakdown = PersonalExpenseBreakdown()
    establishment: str = "001"
    dependents: int = 0
    catastrophic: bool = False
    galapagos_benefit: bool = False
    other_employer_taxable: Decimal = ZERO
    other_employer_iess: Decimal = ZERO
    other_employer_withheld: Decimal = ZERO
    tax_assumed_income: Decimal = ZERO
    tax_assumed_withheld: Decimal = ZERO
    disability_exemption: Decimal = ZERO
    senior_exemption: Decimal = ZERO
    salary_dignity: Decimal = ZERO
    net_salary_system: int = 1
    disability_condition: str = "01"
    disability_percent: int = 0
    disability_id_type: str = "N"
    disability_identification: str = "999"
    residence: str = "01"
    country_code: str = "593"
    double_tax_treaty: str = "NA"


@dataclass(frozen=True)
class EmployeeAnnualSummary:
    identification_type: str
    identification: str
    last_names: str
    first_names: str
    establishment: str
    galapagos_benefit: bool
    catastrophic: bool
    dependents: int
    residence: str
    country_code: str
    double_tax_treaty: str
    net_salary_system: int
    disability_condition: str
    disability_percent: int
    disability_id_type: str
    disability_identification: str
    suel_sal: Decimal
    other_taxable: Decimal
    profit_sharing: Decimal
    other_employer_taxable: Decimal
    tax_assumed_income: Decimal
    thirteenth: Decimal
    fourteenth: Decimal
    reserve_fund: Decimal
    salary_dignity: Decimal
    other_exempt: Decimal
    taxable_with_this_employer: Decimal
    personal_iess: Decimal
    other_employer_iess: Decimal
    personal_expenses: PersonalExpenseBreakdown
    disability_exemption: Decimal
    senior_exemption: Decimal
    taxable_base: Decimal
    income_tax_caused: Decimal
    personal_expense_rebate: Decimal
    tax_after_rebate: Decimal
    other_employer_withheld: Decimal
    tax_assumed_withheld: Decimal
    income_tax_withheld: Decimal
    months_reported: int


@dataclass(frozen=True)
class EmployerAnnualReport:
    ruc: str
    year: int
    employer_type: str
    social_security_entity: str
    employees: tuple[EmployeeAnnualSummary, ...]

    @property
    def withholding_total(self) -> Decimal:
        return _quantize_money(
            sum((row.income_tax_withheld for row in self.employees), ZERO)
        )

    @property
    def tax_assumed_total(self) -> Decimal:
        return _quantize_money(
            sum((row.tax_assumed_withheld for row in self.employees), ZERO)
        )


def summarize_employee(employee: EmployeeAnnualInput) -> EmployeeAnnualSummary:
    """Roll monthly payslip amounts into the Formulario 107 / RDEP figures."""
    if employee.galapagos_benefit:
        raise AnnualReportError(
            "Galapagos personal-expense rebate needs the IPCEG index, which "
            "the RDEP ficha does not publish as a number"
        )
    last_names = _person_name(employee.last_names, "last names")
    first_names = _person_name(employee.first_names, "first names")
    identification = _identification(
        employee.identification_type, employee.identification
    )
    _check_residence(employee)
    _check_disability(employee)
    if employee.dependents < 0:
        raise AnnualReportError("dependents must not be negative")
    if employee.net_salary_system not in (1, 2):
        raise AnnualReportError("net salary system must be 1 or 2")
    expenses = _expenses(employee.personal_expenses)

    suel = _sum_months(employee.months, "iess_base")
    other = _sum_months(employee.months, "other_taxable_not_iess")
    thirteenth = _sum_months(employee.months, "thirteenth")
    fourteenth = _sum_months(employee.months, "fourteenth")
    reserve = _sum_months(employee.months, "reserve_fund")
    profit = _sum_months(employee.months, "profit_sharing")
    exempt = _sum_months(employee.months, "other_exempt")
    personal_iess = _sum_months(employee.months, "personal_iess")
    withheld = _sum_months(employee.months, "income_tax_withheld")

    other_employer = _money(employee.other_employer_taxable, "other employer income")
    other_iess = _money(employee.other_employer_iess, "other employer IESS")
    assumed_income = _money(employee.tax_assumed_income, "tax assumed as income")
    assumed_withheld = _money(employee.tax_assumed_withheld, "tax assumed")
    other_withheld = _money(employee.other_employer_withheld, "other employer tax")
    disability = _money(employee.disability_exemption, "disability exemption")
    senior = _money(employee.senior_exemption, "senior exemption")
    dignity = _money(employee.salary_dignity, "salary dignity")

    taxable_here = _quantize_money(suel + other + profit + assumed_income)
    base = taxable_here + other_employer - personal_iess - other_iess - disability
    base -= senior
    base = ZERO if base < ZERO else _quantize_money(base)

    caused = income_tax_for(base, employee.parameters.income_tax_brackets)
    rebate = _rebate(expenses.total, employee)
    after = caused - rebate
    after = ZERO if after < ZERO else _quantize_money(after)

    return EmployeeAnnualSummary(
        identification_type=employee.identification_type,
        identification=identification,
        last_names=last_names,
        first_names=first_names,
        establishment=_establishment(employee.establishment),
        galapagos_benefit=False,
        catastrophic=employee.catastrophic,
        dependents=min(employee.dependents, 5),
        residence=employee.residence,
        country_code=employee.country_code,
        double_tax_treaty=employee.double_tax_treaty,
        net_salary_system=employee.net_salary_system,
        disability_condition=employee.disability_condition,
        disability_percent=employee.disability_percent,
        disability_id_type=employee.disability_id_type,
        disability_identification=employee.disability_identification,
        suel_sal=suel,
        other_taxable=other,
        profit_sharing=profit,
        other_employer_taxable=other_employer,
        tax_assumed_income=assumed_income,
        thirteenth=thirteenth,
        fourteenth=fourteenth,
        reserve_fund=reserve,
        salary_dignity=dignity,
        other_exempt=exempt,
        taxable_with_this_employer=taxable_here,
        personal_iess=personal_iess,
        other_employer_iess=other_iess,
        personal_expenses=expenses,
        disability_exemption=disability,
        senior_exemption=senior,
        taxable_base=base,
        income_tax_caused=caused,
        personal_expense_rebate=rebate,
        tax_after_rebate=after,
        other_employer_withheld=other_withheld,
        tax_assumed_withheld=assumed_withheld,
        income_tax_withheld=withheld,
        months_reported=len(employee.months),
    )


def summarize_employer(
    ruc: str,
    year: int,
    employees: Sequence[EmployeeAnnualInput],
    employer_type: str = "PRIVADO_MIXTO",
    social_security_entity: str = "IESS",
) -> EmployerAnnualReport:
    """One employer's RDEP: header plus one summary per worker."""
    cleaned_ruc = _ruc(ruc)
    if not isinstance(year, int) or year < 2004:
        raise AnnualReportError(f"year must be 2004 or later, got {year!r}")
    if employer_type not in ("PRIVADO_MIXTO", "PUBLICO"):
        raise AnnualReportError(
            f"employer type {employer_type!r} is not in the catalog"
        )
    if social_security_entity not in ("IESS", "ISSFA_ISSPOL"):
        raise AnnualReportError(
            f"social security entity {social_security_entity!r} is not in the catalog"
        )
    if employer_type == "PRIVADO_MIXTO" and social_security_entity != "IESS":
        raise AnnualReportError("a private employer reports IESS")
    rows = tuple(summarize_employee(employee) for employee in employees)
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (row.identification_type, row.identification)
        if key in seen:
            raise AnnualReportError(
                f"duplicate worker {row.identification_type} {row.identification}"
            )
        seen.add(key)
    return EmployerAnnualReport(
        ruc=cleaned_ruc,
        year=year,
        employer_type=employer_type,
        social_security_entity=social_security_entity,
        employees=rows,
    )


def build_rdep_xml(report: EmployerAnnualReport) -> bytes:
    """RDEP XML in the element order of the official XSD (UTF-8)."""
    root = etree.Element("rdep")
    _sub(root, "numRuc", report.ruc)
    _sub(root, "anio", str(report.year))
    _sub(root, "tipoEmpleador", report.employer_type)
    _sub(root, "enteSegSocial", report.social_security_entity)
    if report.employees:
        section = etree.SubElement(root, "retRelDep")
        for employee in report.employees:
            _employee_row(section, employee)
    return etree.tostring(
        root, encoding="UTF-8", xml_declaration=True, pretty_print=True
    )


def _employee_row(section: etree._Element, row: EmployeeAnnualSummary) -> None:
    block = etree.SubElement(section, "datRetRelDep")
    person = etree.SubElement(block, "empleado")
    _sub(person, "benGalpg", "SI" if row.galapagos_benefit else "NO")
    _sub(person, "enfcatastro", "SI" if row.catastrophic else "NO")
    _sub(person, "numCargRebGastPers", str(row.dependents))
    _sub(person, "tipIdRet", row.identification_type)
    _sub(person, "idRet", row.identification)
    _sub(person, "apellidoTrab", row.last_names)
    _sub(person, "nombreTrab", row.first_names)
    _sub(person, "estab", row.establishment)
    _sub(person, "residenciaTrab", row.residence)
    _sub(person, "paisResidencia", row.country_code)
    _sub(person, "aplicaConvenio", row.double_tax_treaty)
    _sub(person, "tipoTrabajDiscap", row.disability_condition)
    _sub(person, "porcentajeDiscap", str(row.disability_percent))
    _sub(person, "tipIdDiscap", row.disability_id_type)
    _sub(person, "idDiscap", row.disability_identification)
    expenses = row.personal_expenses
    for tag, amount in (
        ("suelSal", row.suel_sal),
        ("sobSuelComRemu", row.other_taxable),
        ("partUtil", row.profit_sharing),
        ("intGrabGen", row.other_employer_taxable),
        ("impRentEmpl", row.tax_assumed_income),
        ("decimTer", row.thirteenth),
        ("decimCuar", row.fourteenth),
        ("fondoReserva", row.reserve_fund),
        ("salarioDigno", row.salary_dignity),
        ("otrosIngRenGrav", row.other_exempt),
        ("ingGravConEsteEmpl", row.taxable_with_this_employer),
        ("sisSalNet", str(row.net_salary_system)),
        ("apoPerIess", row.personal_iess),
        ("aporPerIessConOtrosEmpls", row.other_employer_iess),
        ("deducVivienda", expenses.housing),
        ("deducSalud", expenses.health),
        ("deducEducartcult", expenses.education_art_culture),
        ("deducAliement", expenses.food),
        ("deducVestim", expenses.clothing),
        ("deduccionTurismo", expenses.tourism),
        ("exoDiscap", row.disability_exemption),
        ("exoTerEd", row.senior_exemption),
        ("basImp", row.taxable_base),
        ("impRentCaus", row.income_tax_caused),
        ("rebajaGastosPersonales", row.personal_expense_rebate),
        ("impuestoRentaRebajaGastosPersonales", row.tax_after_rebate),
        ("valRetAsuOtrosEmpls", row.other_employer_withheld),
        ("valImpAsuEsteEmpl", row.tax_assumed_withheld),
        ("valRet", row.income_tax_withheld),
    ):
        text = amount if isinstance(amount, str) else fmt_money(amount)
        _sub(block, tag, text)


def _sub(parent: etree._Element, tag: str, value: str) -> None:
    node = etree.SubElement(parent, tag)
    node.text = value


def _rebate(total_expenses: Decimal, employee: EmployeeAnnualInput) -> Decimal:
    if total_expenses <= ZERO:
        return ZERO
    personal = employee.parameters.personal_expense_max_ratio_or_amounts
    rate = personal.get("rebate_rate", ZERO)
    limit = personal_expense_deduction_limit(
        employee.dependents, employee.catastrophic, employee.parameters
    )
    deductible = min(total_expenses, limit)
    return _quantize_money(rate * deductible)


def _expenses(raw: PersonalExpenseBreakdown) -> PersonalExpenseBreakdown:
    return PersonalExpenseBreakdown(
        housing=_money(raw.housing, "housing"),
        tourism=_money(raw.tourism, "tourism"),
        health=_money(raw.health, "health"),
        education_art_culture=_money(raw.education_art_culture, "education"),
        food=_money(raw.food, "food"),
        clothing=_money(raw.clothing, "clothing"),
    )


def _sum_months(months: tuple[AnnualMonthAmounts, ...], field: str) -> Decimal:
    total = ZERO
    for month in months:
        total += _money(getattr(month, field), field)
    return _quantize_money(total)


def _money(value: Decimal, name: str) -> Decimal:
    if not isinstance(value, Decimal):
        raise AnnualReportError(f"{name} must be a Decimal, got {value!r}")
    if value < ZERO:
        raise AnnualReportError(f"{name} must not be negative, got {value}")
    return _quantize_money(value)


def _person_name(value: str, label: str) -> str:
    folded = unicodedata.normalize("NFKD", value or "")
    ascii_only = folded.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z]+", " ", ascii_only)
    cleaned = re.sub(r" +", " ", cleaned).strip()
    if not _NAME.fullmatch(cleaned) or not 2 <= len(cleaned) <= 100:
        raise AnnualReportError(f"{label} must be 2 to 100 letters: {value!r}")
    return cleaned


def _identification(kind: str, value: str) -> str:
    if kind not in ("C", "P", "E"):
        raise AnnualReportError(f"identification type {kind!r} is not C, P or E")
    cleaned = re.sub(r"[^0-9A-Za-z]", "", value or "")
    if kind == "C":
        if not re.fullmatch(r"[0-9]{10}", cleaned):
            raise AnnualReportError(f"cédula must be 10 digits: {value!r}")
        return cleaned
    if not re.fullmatch(r"[0-9A-Za-z]{3,13}", cleaned):
        raise AnnualReportError(f"identification must be 3 to 13 characters: {value!r}")
    return cleaned


def _ruc(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if not re.fullmatch(r"[0-9]{10}001", digits):
        raise AnnualReportError(
            f"employer RUC must be 13 digits ending in 001: {value!r}"
        )
    return digits


def _establishment(value: str) -> str:
    if not re.fullmatch(r"[0-9]{3}", value or "") or value == "000":
        raise AnnualReportError(
            f"establishment must be three digits other than 000: {value!r}"
        )
    return value


def _check_residence(employee: EmployeeAnnualInput) -> None:
    if employee.residence not in ("01", "02"):
        raise AnnualReportError("residence must be 01 or 02")
    if not re.fullmatch(r"[0-9]{3}", employee.country_code or ""):
        raise AnnualReportError("country code must be three digits")
    if employee.residence == "01":
        if employee.country_code != "593" or employee.double_tax_treaty != "NA":
            raise AnnualReportError("a local resident uses country 593 and treaty NA")
    elif employee.double_tax_treaty not in ("SI", "NO"):
        raise AnnualReportError("a resident abroad uses treaty SI or NO")


def _check_disability(employee: EmployeeAnnualInput) -> None:
    if employee.disability_condition not in ("01", "02", "03", "04"):
        raise AnnualReportError("disability condition must be 01, 02, 03 or 04")
    if employee.disability_condition == "01" and (
        employee.disability_percent != 0
        or employee.disability_id_type != "N"
        or employee.disability_identification != "999"
        or employee.disability_exemption != ZERO
    ):
        raise AnnualReportError(
            "disability condition 01 (does not apply) uses percentage 0, "
            "id type N and id 999"
        )
    if not isinstance(employee.disability_percent, int) or not (
        0 <= employee.disability_percent <= 100
    ):
        raise AnnualReportError(
            "disability percentage must be an integer from 0 to 100"
        )
