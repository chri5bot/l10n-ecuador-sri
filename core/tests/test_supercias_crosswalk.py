"""Crosswalk from the Odoo ``l10n_ec`` chart (2013 plan) to the Supercias 2023 plan."""

import csv
from pathlib import Path

import pytest

from sri_ec.supercias.crosswalk import CROSSWALK
from sri_ec.supercias.plan_2023 import PLAN_2023

FIXTURES = Path(__file__).parent / "fixtures" / "supercias"
CSV_FILES = ("odoo16_l10n_ec_accounts.csv", "odoo19_l10n_ec_accounts.csv")


def _odoo_codes():
    codes = set()
    for name in CSV_FILES:
        with (FIXTURES / name).open(encoding="utf-8") as handle:
            codes.update(row["code"] for row in csv.DictReader(handle))
    return codes


def _leaves(statement):
    codes = [code for stmt, code, _name, _sign in PLAN_2023 if stmt == statement]
    return {c for c in codes if not any(o != c and o.startswith(c) for o in codes)}


def _odoo_accounts():
    for name in CSV_FILES:
        with (FIXTURES / name).open(encoding="utf-8") as handle:
            yield from csv.DictReader(handle)


def _statement_for(account_type):
    return "ERI" if account_type.startswith(("income", "expense")) else "ESF"


def test_every_odoo_account_of_both_versions_has_a_2023_code():
    missing = sorted(_odoo_codes() - set(CROSSWALK))
    assert missing == []


def test_crosswalk_has_no_codes_outside_the_odoo_charts():
    extra = sorted(set(CROSSWALK) - _odoo_codes())
    assert extra == []


def test_every_target_is_a_leaf_of_the_matching_statement():
    leaves = {"ESF": _leaves("ESF"), "ERI": _leaves("ERI")}
    wrong = {
        row["code"]: CROSSWALK[row["code"]]
        for row in _odoo_accounts()
        if CROSSWALK[row["code"]] not in leaves[_statement_for(row["account_type"])]
    }
    assert wrong == {}


@pytest.mark.parametrize(
    ("odoo_code", "expected"),
    [
        # Renumbered: 2013 1020403 exploration assets is 2023 1020404.
        ("120403", "1020404"),
        ("120406", "1020407"),
        # Contra accounts land on the "(-)" rows.
        ("12011205", "1020112"),
        ("120404", "1020405"),
        ("110210", "1010207"),
        ("110308", "1010313"),
        # Equity results by name.
        ("3601", "30601"),
        ("3602", "30602"),
        ("3701", "30701"),
        # Taxes.
        ("11050101", "1010501"),
        ("2114010101", "2010701"),
        ("210702", "2010702"),
        # Other financial income moved under 401 in 2023.
        ("430501", "40116"),
        # An expense with an asset code: inventory variation.
        ("110310", "5010101"),
        # Non-deductible expenses keep their nature.
        ("5202281806", "5020220"),
    ],
)
def test_hand_checked_mappings(odoo_code, expected):
    assert CROSSWALK[odoo_code] == expected


def test_default_code_uses_the_longest_mapped_prefix():
    from sri_ec.supercias.crosswalk import default_code

    assert default_code("3701") == "30701"  # a template account
    assert default_code("37010105") == "30701"  # a sub-account the company added
    assert default_code("1102050101") == "10102050201"
    assert default_code("110205010199") == "10102050201"
    assert default_code("") is None
    assert default_code("9999") is None  # no mapped prefix
    assert default_code(" 3701 ") == "30701"
