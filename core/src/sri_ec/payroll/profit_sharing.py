"""Worker profit sharing (utilidades) — Código del Trabajo art. 97; MDT-2020-079."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal

from sri_ec.payroll.parameters import _quantize_money

# MDT-2020-079, Disposición General Segunda: 360-day commercial year for utilidades.
COMMERCIAL_YEAR_DAYS = 360

TEN_PERCENT = Decimal("0.10")
FIVE_PERCENT = Decimal("0.05")
TOTAL_PERCENT = Decimal("0.15")


@dataclass(frozen=True)
class ProfitSharingParameters:
    """
    Yearly parameters (Odoo ``l10n_ec.payroll.parameter``).

    Cap: art. 97.1 Código del Trabajo (24 × SBU; excess to IESS prestaciones
    solidarias). Sentencia CC 002-18-SIN-CC declared art. 97.1 unconstitutional
    for fiscal 2017 onward — keep ``cap_sbu_multiplier`` at 0 to disable.
    """

    cap_sbu_multiplier: Decimal
    sbu: Decimal
    redistribute_five_percent_when_no_family_loads: bool = True


@dataclass(frozen=True)
class ProfitSharingWorkerInput:
    worker_id: str
    days_worked: int
    family_loads: int


@dataclass(frozen=True)
class ProfitSharingWorkerResult:
    worker_id: str
    days_worked: int
    family_loads: int
    share_ten_percent: Decimal
    share_five_percent: Decimal
    total_before_cap: Decimal
    cap_excess: Decimal
    payable: Decimal


@dataclass(frozen=True)
class ProfitSharingResult:
    liquid_profit: Decimal
    pool_total: Decimal
    pool_ten_percent: Decimal
    pool_five_percent: Decimal
    lines: tuple[ProfitSharingWorkerResult, ...]
    total_payable: Decimal
    total_cap_excess: Decimal
    total_unallocated_five_percent: Decimal


def _allocate_largest_remainder(
    weights: Sequence[Decimal],
    pool: Decimal,
) -> tuple[Decimal, ...]:
    """Split ``pool`` across ``weights`` proportionally; sum equals ``pool``."""
    if pool < Decimal("0"):
        raise ValueError("pool must not be negative")
    if not weights:
        raise ValueError("weights must not be empty")
    total_weight = sum(weights, Decimal("0"))
    if total_weight <= Decimal("0"):
        raise ValueError("total weight must be positive")
    pool_cents = int((pool * 100).to_integral_value())
    raw = [pool_cents * (w / total_weight) for w in weights]
    floors = [int(r.to_integral_value(rounding=ROUND_FLOOR)) for r in raw]
    allocated = sum(floors)
    remainder = pool_cents - allocated
    if remainder:
        fractional = sorted(
            enumerate(raw),
            key=lambda item: (item[1] - Decimal(floors[item[0]]), -item[0]),
            reverse=True,
        )
        for idx, _ in fractional[:remainder]:
            floors[idx] += 1
    return tuple(Decimal(f) / 100 for f in floors)


def compute_profit_sharing(
    liquid_profit: Decimal,
    workers: Sequence[ProfitSharingWorkerInput],
    parameters: ProfitSharingParameters,
) -> ProfitSharingResult:
    """
    Distribute 15% of ``liquid_profit`` (arts. 97, MDT-2020-079 arts. 5–7).

    10% by days worked; 5% by days × family loads (MDT-2020-079 art. 7).
    When no worker has loads and ``redistribute_five_percent_when_no_family_loads``,
    the 5% pool is split by days (MDT-2017 art. 7, derogated — confirm for 2020).
    """
    if liquid_profit < Decimal("0"):
        raise ValueError("liquid_profit must not be negative")
    if not workers:
        raise ValueError("workers must not be empty")

    for worker in workers:
        if worker.days_worked < 0:
            raise ValueError("days_worked must not be negative")
        if worker.family_loads < 0:
            raise ValueError("family_loads must not be negative")

    total_days = sum(w.days_worked for w in workers)
    if total_days <= 0:
        raise ValueError("sum of days_worked must be positive")

    pool_total = _quantize_money(liquid_profit * TOTAL_PERCENT)
    pool_ten = _quantize_money(liquid_profit * TEN_PERCENT)
    pool_five = _quantize_money(liquid_profit * FIVE_PERCENT)

    day_weights = [Decimal(w.days_worked) for w in workers]
    load_weights = [Decimal(w.days_worked * w.family_loads) for w in workers]
    total_load_weight = sum(load_weights, Decimal("0"))
    unallocated_five = Decimal("0")
    if total_load_weight > Decimal("0"):
        five_denominator = total_load_weight
        five_numerators = load_weights
    elif parameters.redistribute_five_percent_when_no_family_loads:
        five_denominator = Decimal(total_days)
        five_numerators = day_weights
    else:
        five_denominator = Decimal("0")
        five_numerators = [Decimal("0") for _ in workers]
        unallocated_five = pool_five

    combined_weights: list[Decimal] = []
    exact_ten: list[Decimal] = []
    exact_five: list[Decimal] = []
    for days, five_num in zip(day_weights, five_numerators):
        ten_part = pool_ten * days / Decimal(total_days)
        if five_denominator > Decimal("0"):
            five_part = pool_five * five_num / five_denominator
        else:
            five_part = Decimal("0")
        exact_ten.append(ten_part)
        exact_five.append(five_part)
        combined_weights.append(ten_part + five_part)

    if unallocated_five == Decimal("0"):
        payable_parts = _allocate_largest_remainder(combined_weights, pool_total)
    else:
        payable_parts = _allocate_largest_remainder(combined_weights, pool_ten)

    cap_amount = Decimal("0")
    if parameters.cap_sbu_multiplier > Decimal("0"):
        if parameters.sbu < Decimal("0"):
            raise ValueError("sbu must not be negative")
        cap_amount = _quantize_money(parameters.cap_sbu_multiplier * parameters.sbu)

    lines: list[ProfitSharingWorkerResult] = []
    total_payable = Decimal("0")
    total_excess = Decimal("0")
    for worker, before_cap, ten_exact, five_exact in zip(
        workers, payable_parts, exact_ten, exact_five
    ):
        before_cap = _quantize_money(before_cap)
        exact_total = ten_exact + five_exact
        if exact_total > Decimal("0"):
            part10 = _quantize_money(before_cap * ten_exact / exact_total)
            part5 = _quantize_money(before_cap - part10)
        else:
            part10 = before_cap
            part5 = Decimal("0")
        if cap_amount > Decimal("0") and before_cap > cap_amount:
            payable = cap_amount
            excess = _quantize_money(before_cap - cap_amount)
        else:
            payable = before_cap
            excess = Decimal("0")
        total_payable += payable
        total_excess += excess
        lines.append(
            ProfitSharingWorkerResult(
                worker_id=worker.worker_id,
                days_worked=worker.days_worked,
                family_loads=worker.family_loads,
                share_ten_percent=part10,
                share_five_percent=part5,
                total_before_cap=before_cap,
                cap_excess=excess,
                payable=payable,
            )
        )

    total_payable = _quantize_money(total_payable)
    total_excess = _quantize_money(total_excess)
    unallocated_five = _quantize_money(unallocated_five)

    return ProfitSharingResult(
        liquid_profit=liquid_profit,
        pool_total=pool_total,
        pool_ten_percent=pool_ten,
        pool_five_percent=pool_five,
        lines=tuple(lines),
        total_payable=total_payable,
        total_cap_excess=total_excess,
        total_unallocated_five_percent=unallocated_five,
    )
