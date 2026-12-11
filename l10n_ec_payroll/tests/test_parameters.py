from decimal import Decimal

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger
from psycopg2 import IntegrityError


@tagged("post_install", "-at_install")
class TestPayrollParameters(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Parameter = cls.env["l10n_ec.payroll.parameter"]
        cls.Bracket = cls.env["l10n_ec.payroll.tax.bracket"]
        cls.company = cls.env.company

    def _create_parameter(self, year=2099, **values):
        bracket_commands = values.pop(
            "bracket_commands",
            [
                (
                    0,
                    0,
                    {
                        "lower": 0.0,
                        "upper": 12208.0,
                        "base_tax": 0.0,
                        "rate": 0.0,
                    },
                ),
                (
                    0,
                    0,
                    {
                        "lower": 12208.0,
                        "upper": 15549.0,
                        "base_tax": 0.0,
                        "rate": 0.05,
                    },
                ),
                (
                    0,
                    0,
                    {
                        "lower": 15549.0,
                        "upper": False,
                        "base_tax": 167.0,
                        "rate": 0.10,
                    },
                ),
            ],
        )
        multiplier_commands = values.pop(
            "multiplier_commands",
            [
                (0, 0, {"dependents": 0, "multiplier": 7.0}),
                (0, 0, {"dependents": 1, "multiplier": 9.0}),
            ],
        )
        defaults = {
            "year": year,
            "company_id": self.company.id,
            "sbu": 482.0,
            "iess_personal_rate": 0.0945,
            "iess_employer_rate": 0.1115,
            "iece_rate": 0.005,
            "secap_rate": 0.005,
            "reserve_fund_rate": 0.0833,
            "personal_expense_rebate_rate": 0.18,
            "personal_expense_basic_basket": 821.80,
            "personal_expense_max_0_dependents": 5752.60,
            "personal_expense_catastrophic_multiplier": 100.0,
            "dependent_multiplier_ids": multiplier_commands,
            "bracket_ids": bracket_commands,
            "to_verify": True,
        }
        defaults.update(values)
        return self.Parameter.create(defaults)

    def test_to_core_round_trip_fields(self):
        param = self._create_parameter()
        core = param.to_core()
        self.assertEqual(core.year, 2099)
        self.assertEqual(core.sbu, Decimal("482"))
        self.assertEqual(core.iess_personal_rate, Decimal("0.0945"))
        self.assertEqual(len(core.income_tax_brackets), 3)
        self.assertEqual(core.income_tax_brackets[0].lower, Decimal("0"))
        self.assertIsNone(core.income_tax_brackets[-1].upper)
        self.assertEqual(
            core.personal_expense_max_ratio_or_amounts["rebate_rate"],
            Decimal("0.18"),
        )

    def test_unique_year_per_company(self):
        self._create_parameter(year=2098)
        with (
            self.assertRaises(IntegrityError),
            mute_logger("odoo.sql_db"),
            self.cr.savepoint(),
        ):
            self._create_parameter(year=2098)

    def test_get_for_year_raises_when_missing(self):
        with self.assertRaises(UserError):
            self.Parameter.get_for_year(3000, self.company)

    def test_get_for_year_returns_record(self):
        param = self._create_parameter(year=2097)
        found = self.Parameter.get_for_year(2097, self.company)
        self.assertEqual(found, param)

    def test_bracket_order_validation_raises_validation_error(self):
        param = self._create_parameter(year=2095)
        with self.assertRaises(ValidationError):
            param.bracket_ids[0].write({"lower": 100.0})

    def test_parameter_write_shared_boundary_succeeds(self):
        """One parent write with two bracket updates must not fail mid-save."""
        param = self._create_parameter(year=2094)
        brackets = param.bracket_ids.sorted("lower")
        new_boundary = 13000.0
        param.write(
            {
                "bracket_ids": [
                    (1, brackets[0].id, {"upper": new_boundary}),
                    (1, brackets[1].id, {"lower": new_boundary}),
                ],
            }
        )
        brackets = param.bracket_ids.sorted("lower")
        self.assertEqual(brackets[0].upper, new_boundary)
        self.assertEqual(brackets[1].lower, new_boundary)

    def test_parameter_write_invalid_gap_raises(self):
        param = self._create_parameter(year=2093)
        bracket = param.bracket_ids.sorted("lower")[0]
        with self.assertRaises(ValidationError):
            param.write({"bracket_ids": [(1, bracket.id, {"upper": 10000.0})]})

    def test_direct_bracket_write_invalid_gap_raises(self):
        param = self._create_parameter(year=2092)
        bracket = param.bracket_ids.sorted("lower")[0]
        with self.assertRaises(ValidationError):
            bracket.write({"upper": 10000.0})
