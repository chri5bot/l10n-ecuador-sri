"""Smoke test for the empty payroll core package."""

import sri_ec.payroll


def test_payroll_package_imports():
    assert sri_ec.payroll is not None
