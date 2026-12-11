"""Restricted arithmetic for the totals of a form.

Grammar: ``+ - * /``, parentheses, decimal constants, casilleros as ``c401`` and
the functions ``max``, ``min`` and ``ratio(a, b)`` (zero when ``b`` is zero).
Anything else is rejected, so a catalog can never run code."""

from __future__ import annotations

import ast
import re
from decimal import Decimal
from typing import Callable

from .model import TaxFormError

_NAME = re.compile(r"c(\d+)")
_FUNCTIONS = {"max": max, "min": min}


def _parse(formula: str) -> ast.expr:
    try:
        return ast.parse(formula.strip(), mode="eval").body
    except SyntaxError as exc:
        raise TaxFormError(f"invalid formula {formula!r}") from exc


def _walk(node: ast.AST, formula: str):
    """Yield every node after checking it belongs to the grammar."""
    allowed = (
        ast.BinOp,
        ast.UnaryOp,
        ast.Constant,
        ast.Name,
        ast.Call,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.USub,
        ast.Load,
    )
    for child in ast.walk(node):
        if not isinstance(child, allowed):
            raise TaxFormError(f"invalid formula {formula!r}: {type(child).__name__}")
        if isinstance(child, ast.Constant) and not isinstance(
            child.value, (int, float)
        ):
            raise TaxFormError(f"invalid formula {formula!r}: constant")
        if isinstance(child, ast.Name) and not (
            _NAME.fullmatch(child.id) or child.id in (*_FUNCTIONS, "ratio")
        ):
            raise TaxFormError(f"invalid formula {formula!r}: name {child.id}")
        if isinstance(child, ast.Call) and (
            not isinstance(child.func, ast.Name)
            or child.func.id not in (*_FUNCTIONS, "ratio")
            or child.keywords
        ):
            raise TaxFormError(f"invalid formula {formula!r}: call")
        yield child


def references(formula: str) -> tuple[str, ...]:
    """Casillero codes the formula reads, first use first, without repeats."""
    names = sorted(
        (n for n in _walk(_parse(formula), formula) if isinstance(n, ast.Name)),
        key=lambda n: n.col_offset,
    )
    codes: list[str] = []
    for node in names:
        found = _NAME.fullmatch(node.id)
        if found and found.group(1) not in codes:
            codes.append(found.group(1))
    return tuple(codes)


def evaluate(formula: str, value_of: Callable[[str], Decimal]) -> Decimal:
    """Evaluate ``formula``; ``value_of(code)`` gives a casillero's value."""
    tree = _parse(formula)
    list(_walk(tree, formula))

    def run(node: ast.expr) -> Decimal:
        if isinstance(node, ast.Constant):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name):
            return value_of(_NAME.fullmatch(node.id).group(1))
        if isinstance(node, ast.UnaryOp):
            return -run(node.operand)
        if isinstance(node, ast.BinOp):
            left, right = run(node.left), run(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            return left / right
        args = [run(arg) for arg in node.args]
        if node.func.id == "ratio":
            if len(args) != 2:
                raise TaxFormError(f"ratio takes two arguments: {formula!r}")
            return args[0] / args[1] if args[1] else Decimal(0)
        return _FUNCTIONS[node.func.id](*args)

    try:
        return run(tree)
    except (ZeroDivisionError, ArithmeticError) as exc:
        raise TaxFormError(f"cannot evaluate {formula!r}: {exc}") from exc
