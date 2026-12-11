"""The Supercias 2023 plan de cuentas as a hierarchy.

Codes are hierarchical (one digit, then two per level), but the equity rows break
the pattern (30 hangs from 3, and 301 from 30), so a row's parent is the longest
proper prefix that the same statement lists."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import cache

from .plan_2023 import PLAN_2023


class Statement(str, Enum):
    ESF = "ESF"  # Estado de Situación Financiera
    ERI = "ERI"  # Estado de Resultado Integral


class Sign(str, Enum):
    """The sign the plan expects a row's value to have."""

    POSITIVE = "POSITIVO"
    NEGATIVE = "NEGATIVO"
    DUAL = "DUAL"


@dataclass(frozen=True)
class PlanAccount:
    statement: Statement
    code: str
    name: str
    sign: Sign


@cache
def plan(statement: Statement) -> tuple[PlanAccount, ...]:
    """The rows of a statement in plan order."""
    return tuple(
        PlanAccount(Statement(stmt), code, name, Sign(sign))
        for stmt, code, name, sign in PLAN_2023
        if stmt == statement.value
    )


@cache
def _by_code(statement: Statement) -> dict[str, PlanAccount]:
    return {row.code: row for row in plan(statement)}


def account(statement: Statement, code: str) -> PlanAccount:
    """The row ``code`` of a statement; ``KeyError`` when the plan lacks it."""
    try:
        return _by_code(statement)[code]
    except KeyError:
        raise KeyError(f"{statement.value} has no account {code}") from None


def has_code(statement: Statement, code: str) -> bool:
    return code in _by_code(statement)


@cache
def _parents(statement: Statement) -> dict[str, str | None]:
    codes = _by_code(statement)
    parents: dict[str, str | None] = {}
    for code in codes:
        parents[code] = next(
            (
                code[:size]
                for size in range(len(code) - 1, 0, -1)
                if code[:size] in codes
            ),
            None,
        )
    return parents


@cache
def _children(statement: Statement) -> dict[str, tuple[str, ...]]:
    children: dict[str, list[str]] = {code: [] for code in _by_code(statement)}
    for code, parent in _parents(statement).items():
        if parent is not None:
            children[parent].append(code)
    return {code: tuple(rows) for code, rows in children.items()}


def parent_of(statement: Statement, code: str) -> str | None:
    account(statement, code)
    return _parents(statement)[code]


def children_of(statement: Statement, code: str) -> tuple[str, ...]:
    account(statement, code)
    return _children(statement)[code]


def is_leaf(statement: Statement, code: str) -> bool:
    return not children_of(statement, code)
