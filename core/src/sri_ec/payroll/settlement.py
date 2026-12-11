"""Liquidación de haberes (final employment settlement).

Legal references (Código del Trabajo, consolidated text):
- Art. 69 vacation days: https://vigente.ec/norma/ctrab/articulo-69
- Art. 71 vacation pay basis (1/24): https://vigente.ec/norma/ctrab/articulo-71
- Art. 76 vacation compensation: https://www.presidencia.gob.ec/wp-content/uploads/downloads/2015/04/a2_6_codigo_trabajo.pdf
- Art. 185 desahucio bonus (25% per year): https://vigente.ec/norma/ctrab/articulo-185
- Art. 188 dismissal indemnity: https://vigente.ec/norma/ctrab/articulo-188
- MDT settlement rubros (despido): https://www.trabajo.gob.ec/8-en-caso-de-despido-intempestivo-que-rubros-se-deben-tomar-en-cuenta-al-momento-de-realizar-la-liquidacion-del-trabajador/
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from sri_ec.payroll.annual_bonus import (
    COMMERCIAL_YEAR_DAYS,
    AnnualDecimoParameters,
    accrual_commercial_days,
    fourteenth_accrued,
    thirteenth_accrued,
)
from sri_ec.payroll.monthly import COMMERCIAL_MONTH_DAYS, LineCategory, MonthlyLine
from sri_ec.payroll.parameters import PayrollParameters, _quantize_money
from sri_ec.payroll.service import Region, _add_months

CENT = Decimal("0.01")


class ExitCause(str, Enum):
    """Settlement exit cause (maps to labor law termination types)."""

    VOLUNTARY_RESIGNATION = "voluntary_resignation"
    EMPLOYEE_DESAHUCIO = "employee_desahucio"
    EMPLOYER_DESAHUCIO = "employer_desahucio"
    DISMISSAL_WITHOUT_CAUSE = "dismissal_without_cause"
    MUTUAL_AGREEMENT = "mutual_agreement"
    FIXED_TERM_OR_PROJECT_END = "fixed_term_or_project_end"
    VISTO_BUENO = "visto_bueno"
    DEATH = "death"
    OTHER = "other"


@dataclass(frozen=True)
class SettlementParameters:
    """Yearly legal constants for settlement (seed in Odoo payroll parameters)."""

    desahucio_rate: Decimal
    dismissal_flat_service_years: int
    dismissal_flat_months: int
    dismissal_max_months: int
    vacation_base_days_per_year: int
    vacation_seniority_from_year: int
    vacation_seniority_extra_cap: int
    vacation_remuneration_divisor: int
    vacation_days_per_period: int


@dataclass(frozen=True)
class SettlementInput:
    hire_date: date
    exit_date: date
    exit_cause: ExitCause
    last_monthly_wage: Decimal
    last_year_remuneration: Decimal
    vacation_days_taken: Decimal
    worked_days_last_month: int
    thirteenth_monthly: bool
    fourteenth_monthly: bool
    reserve_fund_monthly: bool
    thirteenth_iess_accrual_total: Decimal
    fourteenth_accrual_days: int
    reserve_fund_days_in_exit_month: int
    last_month_iess_taxable: Decimal
    income_tax_withheld: Decimal
    advances_and_loans: Decimal
    region: Region
    payroll_parameters: PayrollParameters
    decimo_parameters: AnnualDecimoParameters
    settlement_parameters: SettlementParameters

    def __post_init__(self) -> None:
        if self.exit_date < self.hire_date:
            raise ValueError("exit_date must not be before hire_date")
        if self.worked_days_last_month < 0 or self.worked_days_last_month > (
            COMMERCIAL_MONTH_DAYS
        ):
            raise ValueError("worked_days_last_month out of range")
        if self.vacation_days_taken < 0:
            raise ValueError("vacation_days_taken must not be negative")


@dataclass(frozen=True)
class SettlementResult:
    lines: tuple[MonthlyLine, ...]
    net_pay: Decimal
    total_earnings: Decimal
    total_deductions: Decimal

    @property
    def lines_by_code(self) -> dict[str, MonthlyLine]:
        return {line.code: line for line in self.lines}


def line_amount(result: SettlementResult, code: str) -> Decimal:
    line = result.lines_by_code.get(code)
    if line is None:
        raise KeyError(code)
    return line.amount


def _complete_service_years(hire_date: date, exit_date: date) -> int:
    """Annual hire-date anniversaries reached on or before exit_date."""
    years = 0
    n = 1
    while _add_months(hire_date, 12 * n) <= exit_date:
        years = n
        n += 1
    return years


def _dismissal_service_years(hire_date: date, exit_date: date) -> int:
    """Art. 188: any fraction of a year counts as a full year."""
    complete = _complete_service_years(hire_date, exit_date)
    if exit_date <= hire_date:
        return 0
    if complete == 0:
        return 1
    if _add_months(hire_date, 12 * complete) < exit_date:
        return complete + 1
    return complete


def _annual_vacation_entitlement(
    service_year_number: int, params: SettlementParameters
) -> Decimal:
    """Vacation days earned in one service year (art. 69)."""
    base = Decimal(params.vacation_base_days_per_year)
    if service_year_number < params.vacation_seniority_from_year:
        return base
    extra_years = service_year_number - (params.vacation_seniority_from_year - 1)
    extra = min(extra_years, params.vacation_seniority_extra_cap)
    return base + Decimal(extra)


def _vacation_days_accrued(
    hire_date: date, exit_date: date, params: SettlementParameters
) -> Decimal:
    """Vacation days: completed service years (art. 69) plus the current year pro rata.

    Art. 71: on separation without having taken vacation, the worker receives the
    proportional part for time served; art. 76 applies the art. 71 liquidation.
    """
    years = _complete_service_years(hire_date, exit_date)
    total = Decimal("0")
    for y in range(1, years + 1):
        total += _annual_vacation_entitlement(y, params)
    if exit_date <= hire_date:
        return total
    partial_start = _add_months(hire_date, 12 * years) if years > 0 else hire_date
    if exit_date < partial_start:
        return total
    current_service_year = years + 1
    annual = _annual_vacation_entitlement(current_service_year, params)
    commercial = accrual_commercial_days(
        partial_start,
        exit_date,
        hire_date,
        exit_date,
    )
    total += annual * Decimal(commercial) / Decimal(COMMERCIAL_YEAR_DAYS)
    return total


def _vacation_compensation(
    pending_days: Decimal,
    last_year_remuneration: Decimal,
    params: SettlementParameters,
) -> Decimal:
    """Art. 71 / 76: pending days at 1/24 annual remuneration per 15-day block."""
    if pending_days <= 0:
        return CENT * 0
    period_pay = last_year_remuneration / Decimal(params.vacation_remuneration_divisor)
    per_day = period_pay / Decimal(params.vacation_days_per_period)
    return _quantize_money(pending_days * per_day)


def _dismissal_indemnity_months(
    service_years: int, wage: Decimal, params: SettlementParameters
) -> Decimal:
    if service_years <= params.dismissal_flat_service_years:
        months = params.dismissal_flat_months
    else:
        months = min(service_years, params.dismissal_max_months)
    return _quantize_money(wage * Decimal(months))


def _desahucio_applies(cause: ExitCause) -> bool:
    # A resignation pays the art. 185 bonus. Código del Trabajo (codification 2005-017,
    # Lexis text last amended 2024-05-16), art. 184 as replaced by art. 30 of the Ley
    # Orgánica para la Justicia Laboral (RO-S 483, 2015-04-20): "Desahucio.- Es el aviso
    # por escrito con el que una persona trabajadora le hace saber a la parte empleadora
    # que su voluntad es la de dar por terminado el contrato de trabajo"; art. 169.9
    # ends the contract "Por desahucio presentado por el trabajador"; art. 185 (art. 31,
    # same law): "el empleador bonificará al trabajador con el veinticinco por ciento
    # del equivalente a la última remuneración mensual por cada uno de los años de
    # servicio" and "Igual bonificación se pagará en los casos en que la relación
    # laboral termine por acuerdo entre las partes" (an accepted resignation).
    # to_verify: completed years only (fractions unpaid) and the "última remuneración"
    # base.
    return cause in (
        ExitCause.VOLUNTARY_RESIGNATION,
        ExitCause.EMPLOYEE_DESAHUCIO,
        ExitCause.EMPLOYER_DESAHUCIO,
        ExitCause.MUTUAL_AGREEMENT,
        ExitCause.FIXED_TERM_OR_PROJECT_END,
        ExitCause.DISMISSAL_WITHOUT_CAUSE,
    )


def _dismissal_indemnity_applies(cause: ExitCause) -> bool:
    return cause == ExitCause.DISMISSAL_WITHOUT_CAUSE


def compute_settlement(inp: SettlementInput) -> SettlementResult:
    params = inp.settlement_parameters
    payroll = inp.payroll_parameters
    dismissal_years = _dismissal_service_years(inp.hire_date, inp.exit_date)
    desahucio_years = _complete_service_years(inp.hire_date, inp.exit_date)

    pending_salary = _quantize_money(
        inp.last_monthly_wage / COMMERCIAL_MONTH_DAYS * inp.worked_days_last_month
    )

    d13 = CENT * 0
    if not inp.thirteenth_monthly:
        d13 = thirteenth_accrued(inp.thirteenth_iess_accrual_total)

    d14 = CENT * 0
    if not inp.fourteenth_monthly:
        d14 = fourteenth_accrued(payroll.sbu, inp.fourteenth_accrual_days)

    rf = CENT * 0
    if (
        inp.reserve_fund_monthly
        and inp.reserve_fund_days_in_exit_month > 0
        and inp.last_month_iess_taxable > 0
    ):
        import calendar

        month_last = calendar.monthrange(inp.exit_date.year, inp.exit_date.month)[1]
        days_in_period = month_last
        rf = _quantize_money(
            inp.last_month_iess_taxable
            * payroll.reserve_fund_rate
            * Decimal(inp.reserve_fund_days_in_exit_month)
            / Decimal(days_in_period)
        )

    vacation_accrued = _vacation_days_accrued(inp.hire_date, inp.exit_date, params)
    vacation_pending = max(vacation_accrued - inp.vacation_days_taken, CENT * 0)
    vacation_pay = _vacation_compensation(
        vacation_pending, inp.last_year_remuneration, params
    )

    desahucio = CENT * 0
    if _desahucio_applies(inp.exit_cause) and desahucio_years > 0:
        desahucio = _quantize_money(
            inp.last_monthly_wage * params.desahucio_rate * Decimal(desahucio_years)
        )

    dismissal = CENT * 0
    if _dismissal_indemnity_applies(inp.exit_cause):
        dismissal = _dismissal_indemnity_months(
            dismissal_years, inp.last_monthly_wage, params
        )

    iess_personal = _quantize_money(
        inp.last_month_iess_taxable * payroll.iess_personal_rate
    )
    income_tax = _quantize_money(inp.income_tax_withheld)
    advances = _quantize_money(inp.advances_and_loans)

    lines: list[MonthlyLine] = [
        MonthlyLine(
            "PENDING_SAL",
            "Pending salary",
            pending_salary,
            LineCategory.EARNING,
        ),
        MonthlyLine(
            "D13_PROP",
            "Proportional thirteenth salary",
            d13,
            LineCategory.EARNING,
        ),
        MonthlyLine(
            "D14_PROP",
            "Proportional fourteenth salary",
            d14,
            LineCategory.EARNING,
        ),
        MonthlyLine(
            "RF_PROP",
            "Proportional reserve fund",
            rf,
            LineCategory.EARNING,
        ),
        MonthlyLine(
            "VAC_COMP",
            "Unused vacation compensation",
            vacation_pay,
            LineCategory.EARNING,
        ),
        MonthlyLine(
            "DESAHUCIO",
            "Desahucio bonus",
            desahucio,
            LineCategory.EARNING,
        ),
        MonthlyLine(
            "DISMISSAL",
            "Dismissal indemnity",
            dismissal,
            LineCategory.EARNING,
        ),
        MonthlyLine(
            "IESS_PER",
            "IESS personal contribution",
            iess_personal,
            LineCategory.DEDUCTION,
        ),
        MonthlyLine(
            "INC_TAX",
            "Income tax withheld",
            income_tax,
            LineCategory.DEDUCTION,
        ),
        MonthlyLine(
            "ADVANCES",
            "Advances and loans",
            advances,
            LineCategory.DEDUCTION,
        ),
    ]

    total_earnings = _quantize_money(
        pending_salary + d13 + d14 + rf + vacation_pay + desahucio + dismissal
    )
    total_deductions = _quantize_money(iess_personal + income_tax + advances)
    net_pay = _quantize_money(total_earnings - total_deductions)

    return SettlementResult(
        lines=tuple(lines),
        net_pay=net_pay,
        total_earnings=total_earnings,
        total_deductions=total_deductions,
    )
