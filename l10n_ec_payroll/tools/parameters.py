"""Map Odoo payroll parameter records to core dataclasses."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from sri_ec.payroll.parameters import (
    PayrollParameters,
    TaxBracket,
    _validate_dependent_multipliers,
    _validate_income_tax_brackets,
)

if TYPE_CHECKING:
    from odoo.models import BaseModel


def _dec(value: float) -> Decimal:
    return Decimal(str(value))


def brackets_to_core(brackets: BaseModel) -> tuple[TaxBracket, ...]:
    ordered = brackets.sorted("lower")
    result: list[TaxBracket] = []
    for row in ordered:
        upper = None if not row.upper else _dec(row.upper)
        result.append(
            TaxBracket(
                lower=_dec(row.lower),
                upper=upper,
                base_tax=_dec(row.base_tax),
                rate=_dec(row.rate),
            )
        )
    ordered = tuple(result)
    _validate_income_tax_brackets(ordered)
    return ordered


def dependent_multipliers_to_core(rows: BaseModel) -> tuple[tuple[int, Decimal], ...]:
    if not rows:
        return ()
    ordered = rows.sorted("dependents")
    result = tuple((row.dependents, _dec(row.multiplier)) for row in ordered)
    _validate_dependent_multipliers(result)
    return result


def parameter_to_core(record: BaseModel) -> PayrollParameters:
    sources = {}
    if record.source_url_sbu:
        sources["sbu"] = record.source_url_sbu
    if record.source_url_iess:
        sources["iess"] = record.source_url_iess
    if record.source_url_income_tax:
        sources["income_tax"] = record.source_url_income_tax
    if record.source_url_personal_expense:
        sources["personal_expense"] = record.source_url_personal_expense
    if record.source_url_reserve_fund:
        sources["reserve_fund"] = record.source_url_reserve_fund

    personal: dict[str, Decimal] = {}
    if record.personal_expense_rebate_rate:
        personal["rebate_rate"] = _dec(record.personal_expense_rebate_rate)
    if record.personal_expense_basic_basket:
        personal["basic_family_basket"] = _dec(record.personal_expense_basic_basket)
    if record.personal_expense_max_0_dependents:
        personal["max_expenses_0_dependents"] = _dec(
            record.personal_expense_max_0_dependents
        )

    return PayrollParameters(
        year=record.year,
        sbu=_dec(record.sbu),
        iess_personal_rate=_dec(record.iess_personal_rate),
        iess_employer_rate=_dec(record.iess_employer_rate),
        iece_rate=_dec(record.iece_rate),
        secap_rate=_dec(record.secap_rate),
        reserve_fund_rate=_dec(record.reserve_fund_rate),
        income_tax_brackets=brackets_to_core(record.bracket_ids),
        personal_expense_max_ratio_or_amounts=personal,
        personal_expense_dependent_multipliers=dependent_multipliers_to_core(
            record.dependent_multiplier_ids
        ),
        personal_expense_catastrophic_multiplier=_dec(
            record.personal_expense_catastrophic_multiplier
        ),
        sources=sources,
        to_verify=record.to_verify,
    )
