"""Pure-Python payroll calculations for Ecuador (no Odoo imports)."""

from sri_ec.payroll.annual_bonus import (
    COMMERCIAL_YEAR_DAYS,
    AnnualDecimoParameters,
    accrual_commercial_days,
    accrual_period,
    fourteenth_accrued,
    payment_deadline,
    thirteenth_accrued,
)
from sri_ec.payroll.annual_reports import (
    AnnualMonthAmounts,
    EmployeeAnnualInput,
    EmployeeAnnualSummary,
    EmployerAnnualReport,
    PersonalExpenseBreakdown,
    build_rdep_xml,
    summarize_employee,
    summarize_employer,
)
from sri_ec.payroll.income_tax import (
    IncomeTaxWithholdingResult,
    compute_income_tax_withholding,
    personal_expense_deduction_limit,
)
from sri_ec.payroll.monthly import (
    LineCategory,
    MonthlyInput,
    MonthlyLine,
    MonthlyResult,
    compute_monthly,
    line_amount,
)
from sri_ec.payroll.parameters import (
    PayrollParameters,
    TaxBracket,
    income_tax_for,
)
from sri_ec.payroll.profit_sharing import (
    COMMERCIAL_YEAR_DAYS as PROFIT_SHARING_COMMERCIAL_YEAR_DAYS,
)
from sri_ec.payroll.profit_sharing import (
    ProfitSharingParameters,
    ProfitSharingResult,
    ProfitSharingWorkerInput,
    ProfitSharingWorkerResult,
    compute_profit_sharing,
)
from sri_ec.payroll.service import (
    Region,
    commercial_days,
    months_of_service,
    reserve_fund_applies,
    reserve_fund_days,
)
from sri_ec.payroll.settlement import (
    ExitCause,
    SettlementInput,
    SettlementParameters,
    SettlementResult,
    compute_settlement,
)
from sri_ec.payroll.settlement import (
    line_amount as settlement_line_amount,
)

__all__ = [
    "AnnualDecimoParameters",
    "AnnualMonthAmounts",
    "EmployeeAnnualInput",
    "EmployeeAnnualSummary",
    "EmployerAnnualReport",
    "PersonalExpenseBreakdown",
    "build_rdep_xml",
    "summarize_employee",
    "summarize_employer",
    "COMMERCIAL_YEAR_DAYS",
    "LineCategory",
    "MonthlyInput",
    "MonthlyLine",
    "MonthlyResult",
    "PayrollParameters",
    "Region",
    "TaxBracket",
    "accrual_commercial_days",
    "accrual_period",
    "commercial_days",
    "fourteenth_accrued",
    "payment_deadline",
    "thirteenth_accrued",
    "IncomeTaxWithholdingResult",
    "compute_income_tax_withholding",
    "compute_monthly",
    "income_tax_for",
    "personal_expense_deduction_limit",
    "line_amount",
    "months_of_service",
    "reserve_fund_applies",
    "reserve_fund_days",
    "ExitCause",
    "SettlementInput",
    "SettlementParameters",
    "SettlementResult",
    "compute_settlement",
    "settlement_line_amount",
    "PROFIT_SHARING_COMMERCIAL_YEAR_DAYS",
    "ProfitSharingParameters",
    "ProfitSharingResult",
    "ProfitSharingWorkerInput",
    "ProfitSharingWorkerResult",
    "compute_profit_sharing",
]
