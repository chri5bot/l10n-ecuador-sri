"""Compute a tax form from normalised document lines.

``compute_form`` routes every ``TaxFormLine`` to the casilleros of its ``LineGroup``,
rounds each summed casillero to cents (half up), then evaluates the totals from the
rounded values, the way the SRI form does. Every value keeps the lines that fed it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .formula import evaluate
from .model import (
    Casillero,
    FormCatalog,
    Kind,
    Source,
    TaxFormError,
    TaxFormLine,
)

CENTS = Decimal("0.01")
RATIO = Decimal("0.0001")  # the factor de proporcionalidad (563)
_RATIO_CASILLEROS = ("563",)


@dataclass(frozen=True)
class Contribution:
    """What one line added to one casillero (signed)."""

    line: TaxFormLine
    role: Kind
    value: Decimal


@dataclass(frozen=True)
class CasilleroValue:
    casillero: Casillero
    value: Decimal
    contributions: tuple[Contribution, ...] = ()
    typed_in: bool = False


@dataclass(frozen=True)
class CodeTotals:
    """Base and amount of the lines that carry one SRI retention code."""

    code: str
    casillero: str
    base: Decimal
    withheld: Decimal


@dataclass(frozen=True)
class FormResult:
    form: str
    year: int
    month: int
    entries: Mapping[str, CasilleroValue]
    by_code: Mapping[str, CodeTotals] = field(default_factory=dict)

    def entry(self, code: str) -> CasilleroValue:
        try:
            return self.entries[code]
        except KeyError:
            period = f"{self.year}-{self.month:02}"
            raise TaxFormError(
                f"form {self.form} has no casillero {code} in {period}"
            ) from None

    def value(self, code: str) -> Decimal:
        return self.entry(code).value

    @property
    def unverified(self) -> tuple[str, ...]:
        """Values computed with a formula that no SRI document states.

        A suggested value the taxpayer typed over is the taxpayer's number, not ours."""
        return tuple(
            code
            for code, entry in self.entries.items()
            if entry.casillero.source is Source.INFERRED and not entry.typed_in
        )


def _round(code: str, value: Decimal) -> Decimal:
    quantum = RATIO if code in _RATIO_CASILLEROS else CENTS
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def compute_form(
    catalog: FormCatalog,
    year: int,
    month: int,
    lines: Iterable[TaxFormLine],
    manual: Mapping[str, Decimal] | None = None,
) -> FormResult:
    """The casillero values of ``catalog`` for a period.

    ``manual`` fills the casilleros the taxpayer types in (counters, carry-overs,
    adjustments, payment); a manual casillero with a default takes it when absent.
    """
    on = date(year, month, 1)
    active = {c.code: c for c in catalog.at(on)}
    sums: dict[str, Decimal] = {}
    fed: dict[str, list[Contribution]] = {}

    def add(code: str, line: TaxFormLine, role: Kind, value: Decimal) -> None:
        if code not in active:
            raise TaxFormError(
                f"casillero {code} does not exist on {on.isoformat()[:7]} "
                f"(form {catalog.form}, line {line.move_ref or line.casillero})"
            )
        sums[code] = sums.get(code, Decimal(0)) + value
        fed.setdefault(code, []).append(Contribution(line, role, value))

    lines_seen = list(lines)
    for line in lines_seen:
        group = catalog.group(line.casillero)
        if line.base and group.net is None:
            raise TaxFormError(f"group {group.key} has no base casillero")
        if line.amount and group.tax is None:
            raise TaxFormError(f"group {group.key} has no tax casillero")
        if group.gross and line.sign > 0:
            add(group.gross, line, Kind.GROSS, line.base)
        if group.net:
            add(group.net, line, Kind.NET, line.sign * line.base)
        if group.tax:
            add(group.tax, line, Kind.TAX, line.sign * line.amount)

    by_code: dict[str, CodeTotals] = {}
    for line in lines_seen:
        if line.code:
            old = by_code.get(line.code)
            base = (old.base if old else Decimal(0)) + line.sign * line.base
            amount = (old.withheld if old else Decimal(0)) + line.sign * line.amount
            by_code[line.code] = CodeTotals(
                line.code,
                line.casillero,
                _round("", base),
                _round("", amount),
            )

    typed: dict[str, Decimal] = {}
    for code, value in (manual or {}).items():
        catalog.casillero(code)  # unknown code
        if code not in active:
            raise TaxFormError(
                f"casillero {code} does not exist on {on.isoformat()[:7]}"
            )
        casillero = active[code]
        if casillero.kind is Kind.TOTAL:
            raise TaxFormError(f"casillero {code} is computed, it cannot be typed in")
        if casillero.kind is not Kind.MANUAL:
            raise TaxFormError(f"casillero {code} is filled from document lines")
        typed[code] = _round(code, Decimal(value))

    entries: dict[str, CasilleroValue] = {}

    def value_of(code: str) -> Decimal:
        if code not in active:
            return Decimal(0)
        if code in entries:
            return entries[code].value
        casillero = active[code]
        contributions = tuple(fed.get(code, ()))
        is_typed = code in typed
        if casillero.kind is Kind.TOTAL:
            value = evaluate(casillero.formula, value_of)
        elif is_typed:
            value = typed[code]
        elif casillero.default:
            value = evaluate(casillero.default, value_of)
        else:
            value = sums.get(code, Decimal(0))
        entries[code] = CasilleroValue(
            casillero, _round(code, value), contributions, is_typed
        )
        return entries[code].value

    for code in active:
        value_of(code)
    return FormResult(catalog.form, year, month, entries, by_code)
