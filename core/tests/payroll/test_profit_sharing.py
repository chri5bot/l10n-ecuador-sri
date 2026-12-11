"""Profit sharing (participación en utilidades) — Código del Trabajo art. 97."""

from decimal import Decimal

import pytest

from sri_ec.payroll.profit_sharing import (
    ProfitSharingParameters,
    ProfitSharingWorkerInput,
    compute_profit_sharing,
)

D = Decimal


def _params(**kwargs) -> ProfitSharingParameters:
    defaults = {
        "cap_sbu_multiplier": D("24"),
        "sbu": D("482"),
        "redistribute_five_percent_when_no_family_loads": True,
    }
    defaults.update(kwargs)
    return ProfitSharingParameters(**defaults)


class TestTwoWorkersFullYear:
    """
    Profit 100_000.00 -> pool 15_000.00 (10% = 10_000, 5% = 5_000).
    Two workers, 360 days each, 0 cargas: 5% redistributed by days -> 7_500 each.
    """

    def test_equal_split(self):
        workers = (
            ProfitSharingWorkerInput("a", 360, 0),
            ProfitSharingWorkerInput("b", 360, 0),
        )
        result = compute_profit_sharing(D("100000"), workers, _params())
        assert result.total_payable + result.total_cap_excess == D("15000.00")
        assert result.total_payable == D("15000.00")
        assert result.total_cap_excess == D("0.00")
        by_id = {line.worker_id: line for line in result.lines}
        assert by_id["a"].share_ten_percent == D("5000.00")
        assert by_id["b"].share_ten_percent == D("5000.00")
        assert by_id["a"].share_five_percent == D("2500.00")
        assert by_id["b"].share_five_percent == D("2500.00")
        assert by_id["a"].payable == D("7500.00")
        assert by_id["b"].payable == D("7500.00")


class TestPartialYearWorker:
    """One worker 360 days, one 180 days -> 10% split 2:1; 5% same when no cargas."""

    def test_proportional_days(self):
        workers = (
            ProfitSharingWorkerInput("full", 360, 0),
            ProfitSharingWorkerInput("half", 180, 0),
        )
        result = compute_profit_sharing(D("100000"), workers, _params())
        by_id = {line.worker_id: line for line in result.lines}
        assert by_id["full"].share_ten_percent == D("6666.67")
        assert by_id["half"].share_ten_percent == D("3333.33")
        assert by_id["full"].payable == D("10000.00")
        assert by_id["half"].payable == D("5000.00")
        assert result.total_payable == D("15000.00")


class TestFamilyLoadsSplit:
    """
    Profit 100_000; A: 360 days, 2 cargas; B: 360 days, 0 cargas.
    10%: 5_000 each. 5% pool 5_000 all to A (factor B = 720).
    """

    def test_five_percent_only_to_loaded_worker(self):
        workers = (
            ProfitSharingWorkerInput("a", 360, 2),
            ProfitSharingWorkerInput("b", 360, 0),
        )
        result = compute_profit_sharing(
            D("100000"),
            workers,
            _params(redistribute_five_percent_when_no_family_loads=False),
        )
        by_id = {line.worker_id: line for line in result.lines}
        assert by_id["a"].share_five_percent == D("5000.00")
        assert by_id["b"].share_five_percent == D("0.00")
        assert by_id["a"].payable == D("10000.00")
        assert by_id["b"].payable == D("5000.00")
        assert result.total_payable == D("15000.00")


class TestCapTriggered:
    """Cap 24 * 482 = 11_568.00 per worker; high profit triggers excess to IESS."""

    def test_cap_and_excess(self):
        workers = (ProfitSharingWorkerInput("only", 360, 0),)
        result = compute_profit_sharing(D("1000000"), workers, _params())
        line = result.lines[0]
        cap = D("24") * D("482")
        assert cap == D("11568.00")
        assert line.total_before_cap == D("150000.00")
        assert line.payable == cap
        assert line.cap_excess == D("150000.00") - cap
        assert result.total_payable == cap
        assert result.total_cap_excess == D("150000.00") - cap
        assert result.total_payable + result.total_cap_excess == D("150000.00")


class TestNoCapWhenMultiplierZero:
    def test_no_cap(self):
        workers = (ProfitSharingWorkerInput("only", 360, 0),)
        result = compute_profit_sharing(
            D("1000000"),
            workers,
            _params(cap_sbu_multiplier=D("0")),
        )
        assert result.lines[0].payable == D("150000.00")
        assert result.lines[0].cap_excess == D("0.00")


class TestLargestRemainderCents:
    """Three equal workers on profit 100.00 -> 5.00 each from 15.00 pool."""

    def test_three_way_split(self):
        workers = tuple(ProfitSharingWorkerInput(str(i), 120, 0) for i in range(3))
        result = compute_profit_sharing(D("100"), workers, _params())
        assert result.total_payable == D("15.00")
        assert sum(line.payable for line in result.lines) == D("15.00")
        for line in result.lines:
            assert line.payable == D("5.00")


class TestValidation:
    def test_negative_profit(self):
        with pytest.raises(ValueError, match="liquid_profit"):
            compute_profit_sharing(D("-1"), (), _params())

    def test_no_workers(self):
        with pytest.raises(ValueError, match="workers"):
            compute_profit_sharing(D("100"), (), _params())

    def test_zero_total_days(self):
        workers = (ProfitSharingWorkerInput("a", 0, 0),)
        with pytest.raises(ValueError, match="days"):
            compute_profit_sharing(D("100"), workers, _params())

    def test_five_percent_unallocated_when_no_redistribution(self):
        workers = (
            ProfitSharingWorkerInput("a", 360, 0),
            ProfitSharingWorkerInput("b", 360, 0),
        )
        result = compute_profit_sharing(
            D("100000"),
            workers,
            _params(redistribute_five_percent_when_no_family_loads=False),
        )
        assert result.total_payable == D("10000.00")
        assert result.total_unallocated_five_percent == D("5000.00")
