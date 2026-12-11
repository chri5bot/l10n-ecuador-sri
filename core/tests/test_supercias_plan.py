"""The Supercias 2023 plan table matches its vendored primary source."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from official_texts import needs_official_text
from sri_ec.supercias.plan import (
    Sign,
    Statement,
    account,
    children_of,
    is_leaf,
    parent_of,
    plan,
)
from sri_ec.supercias.plan_2023 import PLAN_2023

SOURCE = (
    Path(__file__).resolve().parents[2]
    / "docs/research/supercias/PLAN_CUENTAS_balances.txt"
)
SECTIONS = {
    "Estado de Situación Financiera": "ESF",
    "Estado de Resultado Integral": "ERI",
    "Estado de Flujo de Efectivo": "EFE",
    "Estado de Cambios en el Patrimonio": "ECP",
}
ROW = re.compile(r"^\s*(\d+)\s+(.+?)\s{2,}(POSITIVO|NEGATIVO|DUAL)\s*$")


def parse_source():
    rows, section = [], None
    for line in SOURCE.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text in SECTIONS:
            section = SECTIONS[text]
            continue
        if not text or text.startswith("CÓDIGO") or text == "PLAN DE CUENTAS":
            continue
        match = ROW.match(line)
        if match:
            name = re.sub(r"\s+", " ", match[2])
            rows.append([section, match[1], name, match[3]])
        else:  # a name wrapped onto the next line
            rows[-1][2] += " " + text
    return tuple(tuple(row) for row in rows)


@needs_official_text("supercias/PLAN_CUENTAS_balances.txt")
def test_table_matches_the_vendored_plan():
    assert parse_source() == PLAN_2023


def test_statement_sizes_match_the_plan():
    assert len(plan(Statement.ESF)) == 376
    assert len(plan(Statement.ERI)) == 246


def test_account_carries_name_and_sign():
    row = account(Statement.ESF, "1020602")
    assert row.sign is Sign.NEGATIVE
    assert row.name.startswith("(-) PROVISION POR DETERIORO")
    assert account(Statement.ERI, "402").sign is Sign.DUAL


def test_unknown_code_is_rejected():
    with pytest.raises(KeyError):
        account(Statement.ESF, "999")


def test_parent_is_the_longest_listed_prefix():
    assert parent_of(Statement.ESF, "1010101") == "10101"
    assert parent_of(Statement.ESF, "10101") == "101"
    # 30 (patrimonio atribuible) skips a level: 301 hangs from 30, and 30 from 3.
    assert parent_of(Statement.ESF, "301") == "30"
    assert parent_of(Statement.ESF, "30") == "3"
    assert parent_of(Statement.ESF, "1") is None


def test_children_and_leaves():
    assert children_of(Statement.ESF, "10101") == ("1010101", "1010102", "1010103")
    assert is_leaf(Statement.ESF, "1010101")
    assert not is_leaf(Statement.ESF, "10101")
    assert is_leaf(Statement.ERI, "402")
