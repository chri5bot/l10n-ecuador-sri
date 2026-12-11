"""Compute the Supercias ESF and ERI from account balances and render their TXT files.

An adapter hands in one ``AccountBalance`` per account: its debit-minus-credit
balance and the Supercias code it maps to. Each leaf row sums the balances mapped to
it, with the sign of its section (assets, costs and expenses keep debit minus credit;
liabilities, equity and income turn to credit minus debit), rounded to cents half up.
Every other row is the sum of its children, except the ERI results, which use the
formulas in ``INFERRED_TOTALS``.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal

from ..tax_forms.formula import evaluate
from .plan import (
    PlanAccount,
    Sign,
    Statement,
    children_of,
    has_code,
    is_leaf,
    plan,
)

CENTS = Decimal("0.01")
ZERO = Decimal("0.00")

# ERI rows that are not the sum of their children. No Supercias document states these
# formulas: they follow the labels and the order of the plan, so they are unverified.
INFERRED_TOTALS: Mapping[str, str] = {
    "402": "c401 - c501",  # ganancia bruta
    "600": "c402 + c403 - c502",  # ganancia antes de 15 % e impuesto a la renta
    "602": "c600 - c601",  # ganancia antes de impuestos
    "604": "c602 - c603",  # ganancia antes del impuesto diferido
    "607": "c604 - c605 + c606",  # ganancia de operaciones continuadas
    "702": "c700 - c701",  # discontinuadas antes de 15 % e impuesto a la renta
    "704": "c702 - c703",
    "706": "c704 - c705",
    "707": "c607 + c706",  # ganancia neta del periodo
    "801": "c707 + c800",  # resultado integral total
}

# Rows that take the period results the books have not closed into equity.
CURRENT_GAIN, CURRENT_LOSS = "30701", "30702"
PRIOR_GAIN, PRIOR_LOSS = "30601", "30602"
OCI = "305"  # comprehensive income accumulated in equity


@dataclass(frozen=True)
class AccountBalance:
    """One account of the books. ``balance`` is debit minus credit."""

    account_code: str
    supercias_code: str | None
    balance: Decimal
    name: str = ""
    ref: str = ""  # adapter identifier for drill-down


@dataclass(frozen=True)
class ResultEntry:
    """An amount (debit minus credit) booked on a period result account."""

    ref: str
    year: int
    amount: Decimal
    closing: bool = False


@dataclass(frozen=True)
class StatementWarning:
    kind: str  # unmapped, unknown_code, not_leaf, sign, cuadre, oci, closing
    message: str
    ref: str = ""  # the account it is about
    code: str = ""  # the Supercias row it is about


@dataclass(frozen=True)
class Row:
    account: PlanAccount
    value: Decimal
    sources: tuple[AccountBalance, ...] = ()

    @property
    def code(self) -> str:
        return self.account.code


@dataclass(frozen=True)
class StatementResult:
    statement: Statement
    year: int
    rows: tuple[Row, ...]
    warnings: tuple[StatementWarning, ...]
    inferred: tuple[str, ...] = ()
    cuadre_difference: Decimal | None = None  # ESF: activo - pasivo - patrimonio

    def row(self, code: str) -> Row:
        for row in self.rows:
            if row.code == code:
                return row
        raise KeyError(f"{self.statement.value} has no account {code}")

    def value(self, code: str) -> Decimal:
        return self.row(code).value


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENTS, rounding=ROUND_HALF_UP)


def _credit_side(statement: Statement, code: str) -> bool:
    """Whether a row reads credit minus debit."""
    if statement is Statement.ESF:
        return not code.startswith("1")
    return code.startswith(("4", "606", "700", "80"))


def _compute(
    statement: Statement,
    year: int,
    balances: Iterable[AccountBalance],
    extra: Mapping[str, Decimal],
    formulas: Mapping[str, str],
    sign_split: tuple[tuple[str, str], ...] = (),
) -> tuple[dict[str, Decimal], dict[str, list[AccountBalance]], list[StatementWarning]]:
    sums: dict[str, Decimal] = {}
    fed: dict[str, list[AccountBalance]] = {}
    warnings: list[StatementWarning] = []
    for item in balances:
        code = item.supercias_code
        if not code:
            if item.balance:
                warnings.append(
                    StatementWarning(
                        "unmapped",
                        f"account {item.account_code} has a balance and no "
                        "Supercias code",
                        ref=item.ref,
                    )
                )
            continue
        if not has_code(statement, code):
            warnings.append(
                StatementWarning(
                    "unknown_code",
                    f"account {item.account_code}: {statement.value} has no row {code}",
                    ref=item.ref,
                    code=code,
                )
            )
            continue
        if not is_leaf(statement, code) or code in formulas:
            warnings.append(
                StatementWarning(
                    "not_leaf",
                    f"account {item.account_code}: row {code} is a total, map it to "
                    "one of its detail rows",
                    ref=item.ref,
                    code=code,
                )
            )
            continue
        signed = -item.balance if _credit_side(statement, code) else item.balance
        sums[code] = sums.get(code, Decimal(0)) + signed
        fed.setdefault(code, []).append(item)
    for code, value in extra.items():
        sums[code] = sums.get(code, Decimal(0)) + value
    # A gain row and its loss row hold one net figure, on the row its sign names.
    for gain, loss in sign_split:
        total = sums.pop(gain, Decimal(0)) + sums.pop(loss, Decimal(0))
        sources = fed.pop(gain, []) + fed.pop(loss, [])
        target = gain if total >= 0 else loss
        sums[target] = total
        if sources:
            fed[target] = sources

    values: dict[str, Decimal] = {}

    def value_of(code: str) -> Decimal:
        if code in values:
            return values[code]
        if code in formulas:
            value = evaluate(formulas[code], value_of)
        elif is_leaf(statement, code):
            value = sums.get(code, Decimal(0))
        else:
            value = sum(
                (value_of(child) for child in children_of(statement, code)), ZERO
            )
        values[code] = _cents(value)
        return values[code]

    for row in plan(statement):
        value_of(row.code)
    return values, fed, warnings


def _sign_warnings(
    statement: Statement, values: Mapping[str, Decimal]
) -> list[StatementWarning]:
    warnings = []
    for row in plan(statement):
        value = values[row.code]
        wrong = (row.sign is Sign.POSITIVE and value < 0) or (
            row.sign is Sign.NEGATIVE and value > 0
        )
        if wrong and is_leaf(statement, row.code):
            warnings.append(
                StatementWarning(
                    "sign",
                    f"row {row.code} ({row.name}) should be {row.sign.value}: {value}",
                    code=row.code,
                )
            )
    return warnings


def _result(statement, year, values, fed, warnings, **extra) -> StatementResult:
    rows = tuple(
        Row(row, values[row.code], tuple(fed.get(row.code, ())))
        for row in plan(statement)
    )
    return StatementResult(statement, year, rows, tuple(warnings), **extra)


def accumulate_earlier_results(
    year: int,
    balances: Iterable[AccountBalance],
    results: Mapping[int, Decimal],
    entries: Iterable[ResultEntry],
) -> Iterator[AccountBalance]:
    """Move what the period result accounts hold of earlier years to the accumulated
    results by replaying the years in order up to ``year``.

    ``results`` is the unclosed income minus expenses per year, ``year`` included;
    ``entries`` are the ``ResultEntry`` booked on period result accounts in
    chronological order. The entries do not name the year they allocate, so earlier
    results are settled first."""
    by_year: dict[int, Decimal] = dict(results)
    earlier: dict[str, Decimal] = {}
    allocations: dict[int, list[ResultEntry]] = {}
    for entry in entries:
        if entry.year > year:
            continue
        if entry.year < year:
            earlier[entry.ref] = earlier.get(entry.ref, ZERO) + entry.amount
        if entry.closing:
            by_year[entry.year] = by_year.get(entry.year, ZERO) - entry.amount
        else:
            allocations.setdefault(entry.year, []).append(entry)
    gains = losses = ZERO
    for y in sorted(y for y in by_year.keys() | allocations.keys() if y <= year):
        current = by_year.get(y, ZERO)
        for entry in allocations.get(y, ()):
            net = gains + losses
            if entry.amount == net or (
                entry.amount == net + current and net * current >= 0
            ):
                settled, gains, losses = net, ZERO, ZERO
            elif entry.amount > 0:
                settled = min(entry.amount, gains)
                gains -= settled
            else:
                settled = max(entry.amount, losses)
                losses -= settled
            current -= entry.amount - settled
            if y == year:
                earlier[entry.ref] = earlier.get(entry.ref, ZERO) + settled
        gains += max(current, ZERO)
        losses += min(current, ZERO)
    for item in balances:
        if item.supercias_code in (CURRENT_GAIN, CURRENT_LOSS):
            moved = earlier.get(item.ref, ZERO)
            yield replace(item, supercias_code=PRIOR_GAIN, balance=moved)
            item = replace(item, balance=item.balance - moved)
        yield item


def compute_esf(
    year: int,
    balances: Iterable[AccountBalance],
    current_result: Decimal = ZERO,
    prior_result: Decimal = ZERO,
) -> StatementResult:
    """The ESF at 31 December of ``year``.

    ``current_result`` and ``prior_result`` are the income-minus-expense results of
    the year and of earlier years that the books have not closed into equity. Each
    adds to what the books already carry on its gain and loss rows (30701/30702,
    30601/30602), and the net goes to the gain or the loss row by its sign."""
    extra = {CURRENT_GAIN: Decimal(current_result), PRIOR_GAIN: Decimal(prior_result)}
    statement = Statement.ESF
    values, fed, warnings = _compute(
        statement,
        year,
        balances,
        extra,
        {},
        sign_split=((CURRENT_GAIN, CURRENT_LOSS), (PRIOR_GAIN, PRIOR_LOSS)),
    )
    warnings += _sign_warnings(statement, values)
    difference = _cents(values["1"] - values["2"] - values["3"])
    if difference:
        warnings.append(
            StatementWarning(
                "cuadre",
                f"activo {values['1']} differs from pasivo {values['2']} plus "
                f"patrimonio {values['3']} by {difference}",
                code="1",
            )
        )
    return _result(statement, year, values, fed, warnings, cuadre_difference=difference)


def compute_eri(
    year: int,
    balances: Iterable[AccountBalance],
    equity_movements: Iterable[AccountBalance] = (),
    closing: Iterable[str] = (),
    mixed: Iterable[str] = (),
) -> StatementResult:
    """The ERI for the movements of ``year``.

    ``equity_movements`` only warn about the comprehensive income booked directly in
    equity: the books do not tell which of the 800 rows a movement belongs to, nor
    whether it is income of the year or a transfer within equity. ``closing`` and
    ``mixed`` name year-end closing entries the adapter left out or could not
    separate."""
    statement = Statement.ERI
    values, fed, warnings = _compute(statement, year, balances, {}, INFERRED_TOTALS)
    warnings += _sign_warnings(statement, values)
    warnings += [
        StatementWarning(
            "oci",
            f"account {item.account_code} (other comprehensive income in equity) has "
            "movements in the year that rows 800 and 801 do not include: check them",
            ref=item.ref,
            code="800",
        )
        for item in equity_movements
        if (item.supercias_code or "").startswith(OCI)
    ]
    warnings += [
        StatementWarning(
            "closing",
            f"entry {name} closes income and expenses into equity: "
            "the ERI does not include it",
        )
        for name in closing
    ]
    warnings += [
        StatementWarning(
            "closing",
            f"entry {name} closes income and expenses together with other accounts: "
            "the ERI includes it, check the rows",
        )
        for name in mixed
    ]
    return _result(
        statement, year, values, fed, warnings, inferred=tuple(INFERRED_TOTALS)
    )


def render_txt(result: StatementResult) -> str:
    """The TXT the Supercias portal takes: every row, ``code value``, two decimals."""
    lines = []
    for row in result.rows:
        value = row.value if row.value else ZERO  # never write -0.00
        lines.append(f"{row.code} {value:.2f}")
    return "\n".join(lines) + "\n"
