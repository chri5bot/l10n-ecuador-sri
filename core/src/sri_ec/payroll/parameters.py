"""Yearly legal parameters for Ecuador payroll (rates, SBU, income tax table)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def _quantize_money(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def _validate_rate(name: str, rate: Decimal) -> None:
    if rate < Decimal("0") or rate > Decimal("1"):
        raise ValueError(f"{name} must be between 0 and 1, got {rate}")


@dataclass(frozen=True)
class TaxBracket:
    """One row of the SRI annual income tax table (Art. 36 LRTI)."""

    lower: Decimal
    upper: Decimal | None
    base_tax: Decimal
    rate: Decimal

    def __post_init__(self) -> None:
        _validate_rate("rate", self.rate)
        if self.upper is not None and self.upper <= self.lower:
            raise ValueError(
                "bracket upper must be greater than lower, "
                f"got {self.lower}..{self.upper}"
            )


@dataclass(frozen=True)
class PayrollParameters:
    """Legal payroll parameters for one calendar year."""

    year: int
    sbu: Decimal
    iess_personal_rate: Decimal
    iess_employer_rate: Decimal
    iece_rate: Decimal
    secap_rate: Decimal
    reserve_fund_rate: Decimal
    income_tax_brackets: tuple[TaxBracket, ...]
    personal_expense_max_ratio_or_amounts: Mapping[str, Decimal]
    personal_expense_dependent_multipliers: tuple[tuple[int, Decimal], ...]
    personal_expense_catastrophic_multiplier: Decimal
    sources: Mapping[str, str]
    to_verify: bool

    def __post_init__(self) -> None:
        if self.year < 2020:
            raise ValueError(f"year must be >= 2020, got {self.year}")
        for name, rate in (
            ("iess_personal_rate", self.iess_personal_rate),
            ("iess_employer_rate", self.iess_employer_rate),
            ("iece_rate", self.iece_rate),
            ("secap_rate", self.secap_rate),
            ("reserve_fund_rate", self.reserve_fund_rate),
        ):
            _validate_rate(name, rate)
        _validate_income_tax_brackets(self.income_tax_brackets)
        _validate_dependent_multipliers(self.personal_expense_dependent_multipliers)
        if self.personal_expense_catastrophic_multiplier < Decimal("0"):
            raise ValueError(
                "personal_expense_catastrophic_multiplier must be non-negative"
            )


def _validate_dependent_multipliers(
    rows: Sequence[tuple[int, Decimal]],
) -> None:
    if not rows:
        return
    prev_deps = -1
    for deps, multiplier in rows:
        if deps < 0:
            raise ValueError("dependent count must not be negative")
        if deps <= prev_deps:
            raise ValueError(
                "personal_expense_dependent_multipliers must be ascending "
                "by dependent count"
            )
        if multiplier < Decimal("0"):
            raise ValueError("personal expense multipliers must be non-negative")
        prev_deps = deps


def _validate_income_tax_brackets(brackets: Sequence[TaxBracket]) -> None:
    if not brackets:
        raise ValueError("income_tax_brackets must not be empty")
    if brackets[0].lower != Decimal("0"):
        raise ValueError("first bracket lower must be 0")
    if brackets[-1].upper is not None:
        raise ValueError("last bracket upper must be None")
    for index, bracket in enumerate(brackets):
        if index and bracket.lower <= brackets[index - 1].lower:
            raise ValueError("income tax brackets must be ascending by lower bound")
        if index and brackets[index - 1].upper != bracket.lower:
            raise ValueError("income tax brackets must be contiguous")


def income_tax_for(taxable_annual: Decimal, brackets: Sequence[TaxBracket]) -> Decimal:
    """Annual income tax from the SRI progressive table (half-up to cents)."""
    if taxable_annual <= Decimal("0"):
        return CENT * 0
    applicable: TaxBracket | None = None
    for bracket in brackets:
        if taxable_annual >= bracket.lower:
            applicable = bracket
    if applicable is None:
        return CENT * 0
    tax = applicable.base_tax + (taxable_annual - applicable.lower) * applicable.rate
    return _quantize_money(tax)
