"""Default dependent multipliers and backfill for payroll parameters."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from odoo.api import Environment

DEFAULT_DEPENDENT_MULTIPLIER_ROWS: tuple[tuple[int, float], ...] = (
    (0, 7.0),
    (1, 9.0),
    (2, 11.0),
    (3, 14.0),
    (4, 17.0),
    (5, 20.0),
)


def backfill_dependent_multipliers(env: Environment) -> None:
    """Create default multiplier rows on parameters that have none."""
    Parameter = env["l10n_ec.payroll.parameter"]
    Multiplier = env["l10n_ec.payroll.dependent.multiplier"]
    for param in Parameter.search([]):
        if param.dependent_multiplier_ids:
            continue
        for dependents, multiplier in DEFAULT_DEPENDENT_MULTIPLIER_ROWS:
            Multiplier.create(
                {
                    "parameter_id": param.id,
                    "dependents": dependents,
                    "multiplier": multiplier,
                }
            )
