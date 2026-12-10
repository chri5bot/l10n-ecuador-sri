from decimal import Decimal as D

import pytest

from sri_ec.tax_forms.formula import evaluate, references
from sri_ec.tax_forms.model import TaxFormError


def lookup(values):
    return lambda code: D(values.get(code, 0))


def test_references_lists_each_casillero_once_in_order():
    assert references("c401+c402-c401+max(0, c403)") == ("401", "402", "403")


def test_sum_and_difference():
    assert evaluate(
        "c421+c422+c423-c424", lookup({"421": 10, "423": 3, "424": 1})
    ) == D("12")


def test_ratio_divides_and_is_zero_when_the_divisor_is_zero():
    assert evaluate("ratio(c411, c419)", lookup({"411": 3, "419": 4})) == D("0.75")
    assert evaluate("ratio(c411, c419)", lookup({"411": 3})) == D(0)


def test_max_min_and_parentheses():
    values = lookup({"1": 5, "2": 9})
    assert evaluate("max(c1-c2, 0)", values) == D(0)
    assert evaluate("min(c1, c2)*(c1+c2)", values) == D(70)


def test_unary_minus_and_decimal_constants():
    assert evaluate("-c1*0.5", lookup({"1": 4})) == D("-2.0")


@pytest.mark.parametrize(
    "formula",
    [
        "__import__('os')",
        "c1 ** 2",
        "abs(c1)",
        "c1 if c2 else c3",
        "c1.real",
        "[c1]",
        "x1",
        "c1 +",
        "",
    ],
)
def test_anything_outside_the_grammar_is_rejected(formula):
    with pytest.raises(TaxFormError):
        evaluate(formula, lookup({}))
    with pytest.raises(TaxFormError):
        references(formula)


def test_division_by_zero_and_bad_ratio_arity_are_formula_errors():
    with pytest.raises(TaxFormError, match="cannot evaluate"):
        evaluate("c1/c2", lookup({"1": 1}))
    with pytest.raises(TaxFormError, match="two arguments"):
        evaluate("ratio(c1)", lookup({}))
    with pytest.raises(TaxFormError, match="constant"):
        evaluate("'a'", lookup({}))
    with pytest.raises(TaxFormError, match="call"):
        evaluate("max(a=c1)", lookup({}))
