"""Bridge to pure-Python payroll service (no Odoo in core)."""

from datetime import date

from sri_ec.payroll.service import reserve_fund_applies as _reserve_fund_applies


def reserve_fund_applies(hire_date: date, period_start: date) -> bool:
    return _reserve_fund_applies(hire_date, period_start)
