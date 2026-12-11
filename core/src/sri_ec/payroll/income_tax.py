"""Monthly income tax withholding for employees (relación de dependencia)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sri_ec.payroll.parameters import (
    CENT,
    PayrollParameters,
    _quantize_money,
    income_tax_for,
)


@dataclass(frozen=True)
class IncomeTaxWithholdingResult:
    projected_annual_taxable_base: Decimal
    projected_annual_tax: Decimal
    personal_expense_rebate: Decimal
    annual_tax_after_rebate: Decimal
    monthly_withholding: Decimal


def _dependent_multiplier(
    dependents: int,
    catastrophic: bool,
    parameters: PayrollParameters,
) -> Decimal:
    if catastrophic:
        return parameters.personal_expense_catastrophic_multiplier
    if dependents < 0:
        raise ValueError(f"dependents must not be negative, got {dependents}")
    rows = parameters.personal_expense_dependent_multipliers
    if not rows:
        raise ValueError("personal_expense_dependent_multipliers are not configured")
    chosen = rows[0][1]
    for dep_count, multiplier in rows:
        if dep_count <= dependents:
            chosen = multiplier
    return chosen


def personal_expense_deduction_limit(
    dependents: int,
    catastrophic: bool,
    parameters: PayrollParameters,
) -> Decimal:
    """Max deductible personal expenses (canasta básica × multiplier)."""
    personal = parameters.personal_expense_max_ratio_or_amounts
    basket = personal.get("basic_family_basket")
    if basket is None:
        raise ValueError("basic_family_basket is required in payroll parameters")
    multiplier = _dependent_multiplier(dependents, catastrophic, parameters)
    return _quantize_money(basket * multiplier)


def compute_income_tax_withholding(
    month: int,
    current_month_taxable_base: Decimal,
    ytd_taxable_base: Decimal,
    ytd_tax_withheld: Decimal,
    projected_personal_expenses: Decimal,
    dependents: int,
    catastrophic: bool,
    parameters: PayrollParameters,
) -> IncomeTaxWithholdingResult:
    """
    Project annual taxable income and spread remaining tax over months left.

    January is never withheld; February to December share the balance over the
    months left including the current one (11 in February, 1 in December).

    Monthly taxable base is employment income subject to IESS minus the personal
    IESS contribution (see SRI employment withholding methodology).
    """
    if month < 1 or month > 12:
        raise ValueError(f"month must be between 1 and 12, got {month}")
    months_remaining = 12 - month + 1
    projected_base = _quantize_money(
        ytd_taxable_base + current_month_taxable_base * months_remaining
    )
    projected_tax = income_tax_for(projected_base, parameters.income_tax_brackets)

    personal = parameters.personal_expense_max_ratio_or_amounts
    rebate_rate = personal.get("rebate_rate", CENT * 0)
    if projected_personal_expenses <= CENT * 0:
        rebate = CENT * 0
    else:
        limit = personal_expense_deduction_limit(dependents, catastrophic, parameters)
        deductible_expenses = min(projected_personal_expenses, limit)
        rebate = _quantize_money(rebate_rate * deductible_expenses)

    tax_after_rebate = projected_tax - rebate
    if tax_after_rebate < CENT * 0:
        tax_after_rebate = CENT * 0
    else:
        tax_after_rebate = _quantize_money(tax_after_rebate)

    remaining = tax_after_rebate - ytd_tax_withheld
    # RALRTI art. 104 (DE 876): the employer abstains from withholding on January pay.
    if month == 1 or remaining <= CENT * 0:
        monthly = CENT * 0
    else:
        monthly = _quantize_money(remaining / Decimal(months_remaining))

    return IncomeTaxWithholdingResult(
        projected_annual_taxable_base=projected_base,
        projected_annual_tax=projected_tax,
        personal_expense_rebate=rebate,
        annual_tax_after_rebate=tax_after_rebate,
        monthly_withholding=monthly,
    )
