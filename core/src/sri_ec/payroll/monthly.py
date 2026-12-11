"""Monthly Ecuador payslip calculation (pure Python, Decimal)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from sri_ec.payroll.parameters import CENT, PayrollParameters, _quantize_money

COMMERCIAL_MONTH_DAYS = 30
MONTHLY_HOURS_DIVISOR = Decimal("240")


class LineCategory(str, Enum):
    EARNING = "earning"
    DEDUCTION = "deduction"
    EMPLOYER = "employer"
    PROVISION = "provision"


@dataclass(frozen=True)
class MonthlyLine:
    code: str
    name: str
    amount: Decimal
    category: LineCategory


@dataclass(frozen=True)
class MonthlyInput:
    wage: Decimal
    worked_days: int
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    other_taxable: Decimal
    non_taxable: Decimal
    other_deductions: Decimal
    thirteenth_monthly: bool
    fourteenth_monthly: bool
    reserve_fund_monthly: bool
    reserve_fund_days: int
    days_in_period: int
    parameters: PayrollParameters

    def __post_init__(self) -> None:
        if self.worked_days < 0 or self.worked_days > COMMERCIAL_MONTH_DAYS:
            raise ValueError(
                f"worked_days must be between 0 and {COMMERCIAL_MONTH_DAYS}, "
                f"got {self.worked_days}"
            )
        if self.reserve_fund_days < 0:
            raise ValueError("reserve_fund_days must not be negative")
        if self.days_in_period <= 0:
            raise ValueError("days_in_period must be positive")


@dataclass(frozen=True)
class MonthlyResult:
    lines: tuple[MonthlyLine, ...]
    net_pay: Decimal
    iess_base: Decimal
    total_employee_earnings: Decimal
    total_deductions: Decimal
    total_employer_cost: Decimal

    @property
    def lines_by_code(self) -> dict[str, MonthlyLine]:
        return {line.code: line for line in self.lines}


def line_amount(result: MonthlyResult, code: str) -> Decimal:
    line = result.lines_by_code.get(code)
    if line is None:
        raise KeyError(code)
    return line.amount


def compute_monthly(inp: MonthlyInput) -> MonthlyResult:
    params = inp.parameters
    basic = _quantize_money(inp.wage / COMMERCIAL_MONTH_DAYS * inp.worked_days)
    hourly = inp.wage / MONTHLY_HOURS_DIVISOR
    overtime_50 = _quantize_money(hourly * Decimal("1.5") * inp.overtime_50_hours)
    overtime_100 = _quantize_money(hourly * Decimal("2") * inp.overtime_100_hours)
    iess_base = _quantize_money(basic + overtime_50 + overtime_100 + inp.other_taxable)

    iess_personal = _quantize_money(iess_base * params.iess_personal_rate)
    iess_employer = _quantize_money(iess_base * params.iess_employer_rate)
    iece = _quantize_money(iess_base * params.iece_rate)
    secap = _quantize_money(iess_base * params.secap_rate)

    thirteenth = _quantize_money(iess_base / Decimal("12"))
    fourteenth = _quantize_money(
        params.sbu / Decimal("12") / COMMERCIAL_MONTH_DAYS * inp.worked_days
    )
    reserve_fund_total = (
        _quantize_money(
            iess_base
            * params.reserve_fund_rate
            * Decimal(inp.reserve_fund_days)
            / Decimal(inp.days_in_period)
        )
        if inp.reserve_fund_days
        else CENT * 0
    )
    vacation_provision = _quantize_money(iess_base / Decimal("24"))
    income_tax_withheld = CENT * 0

    paid_thirteenth = thirteenth if inp.thirteenth_monthly else CENT * 0
    paid_fourteenth = fourteenth if inp.fourteenth_monthly else CENT * 0
    paid_reserve = reserve_fund_total if inp.reserve_fund_monthly else CENT * 0

    net = _quantize_money(
        iess_base
        + inp.non_taxable
        + paid_thirteenth
        + paid_fourteenth
        + paid_reserve
        - iess_personal
        - income_tax_withheld
        - inp.other_deductions
    )

    lines: list[MonthlyLine] = [
        MonthlyLine("BASIC", "Basic salary", basic, LineCategory.EARNING),
        MonthlyLine("OT50", "Overtime 50%", overtime_50, LineCategory.EARNING),
        MonthlyLine("OT100", "Overtime 100%", overtime_100, LineCategory.EARNING),
        MonthlyLine(
            "OTHER_TAX", "Other taxable income", inp.other_taxable, LineCategory.EARNING
        ),
        MonthlyLine(
            "NON_TAX", "Non-taxable income", inp.non_taxable, LineCategory.EARNING
        ),
        MonthlyLine("IESS_BASE", "IESS taxable base", iess_base, LineCategory.EARNING),
        MonthlyLine(
            "IESS_PER",
            "IESS personal contribution",
            iess_personal,
            LineCategory.DEDUCTION,
        ),
        MonthlyLine(
            "IESS_ER",
            "IESS employer contribution",
            iess_employer,
            LineCategory.EMPLOYER,
        ),
        MonthlyLine("IECE", "IECE", iece, LineCategory.EMPLOYER),
        MonthlyLine("SECAP", "SECAP", secap, LineCategory.EMPLOYER),
    ]

    if inp.thirteenth_monthly:
        lines.append(
            MonthlyLine("D13", "Thirteenth salary", thirteenth, LineCategory.EARNING)
        )
    else:
        lines.append(
            MonthlyLine(
                "D13_PROV",
                "Thirteenth salary provision",
                thirteenth,
                LineCategory.PROVISION,
            )
        )

    if inp.fourteenth_monthly:
        lines.append(
            MonthlyLine("D14", "Fourteenth salary", fourteenth, LineCategory.EARNING)
        )
    else:
        lines.append(
            MonthlyLine(
                "D14_PROV",
                "Fourteenth salary provision",
                fourteenth,
                LineCategory.PROVISION,
            )
        )

    if inp.reserve_fund_days:
        if inp.reserve_fund_monthly:
            lines.append(
                MonthlyLine(
                    "RF",
                    "Reserve fund",
                    reserve_fund_total,
                    LineCategory.EARNING,
                )
            )
        else:
            lines.append(
                MonthlyLine(
                    "RF_EMP",
                    "Reserve fund (IESS deposit)",
                    reserve_fund_total,
                    LineCategory.EMPLOYER,
                )
            )

    lines.extend(
        [
            MonthlyLine(
                "VAC_PROV",
                "Vacation provision",
                vacation_provision,
                LineCategory.PROVISION,
            ),
            MonthlyLine(
                "INC_TAX",
                "Income tax withheld",
                income_tax_withheld,
                LineCategory.DEDUCTION,
            ),
            MonthlyLine(
                "OTHER_DED",
                "Other deductions",
                inp.other_deductions,
                LineCategory.DEDUCTION,
            ),
        ]
    )

    total_employee_earnings = _quantize_money(
        iess_base + inp.non_taxable + paid_thirteenth + paid_fourteenth + paid_reserve
    )
    total_deductions = _quantize_money(
        iess_personal + income_tax_withheld + inp.other_deductions
    )
    employer_reserve = CENT * 0
    if inp.reserve_fund_days and not inp.reserve_fund_monthly:
        employer_reserve = reserve_fund_total
    total_employer_cost = _quantize_money(
        iess_employer + iece + secap + employer_reserve
    )

    return MonthlyResult(
        lines=tuple(lines),
        net_pay=net,
        iess_base=iess_base,
        total_employee_earnings=total_employee_earnings,
        total_deductions=total_deductions,
        total_employer_cost=total_employer_cost,
    )
