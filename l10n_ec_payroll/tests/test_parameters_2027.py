from datetime import date
from decimal import Decimal

from lxml import etree
from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestParameters2027(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.p2026 = cls.env.ref("l10n_ec_payroll.payroll_parameter_2026")
        cls.p2027 = cls.env.ref("l10n_ec_payroll.payroll_parameter_2027")

    def test_sbu_500_is_marked_to_verify_with_its_source(self):
        self.assertEqual(self.p2027.year, 2027)
        self.assertEqual(self.p2027.company_id, self.env.ref("base.main_company"))
        self.assertEqual(self.p2027.sbu, 500.0)
        self.assertTrue(self.p2027.to_verify)
        self.assertIn("Decreto Ejecutivo 538", self.p2027.to_verify_reason)
        self.assertIn("not yet published", self.p2027.to_verify_reason)

    def test_tax_table_and_basket_are_the_2026_values_flagged_provisional(self):
        self.assertTrue(self.p2027.income_tax_provisional)
        self.assertTrue(self.p2027.basic_basket_provisional)
        self.assertIn("income-tax table", self.p2027.to_verify_reason)
        self.assertIn("basic family basket", self.p2027.to_verify_reason)
        self.assertEqual(
            self.p2027.bracket_ids.mapped(
                lambda b: (b.lower, b.upper, b.base_tax, b.rate)
            ),
            self.p2026.bracket_ids.mapped(
                lambda b: (b.lower, b.upper, b.base_tax, b.rate)
            ),
        )
        self.assertEqual(
            self.p2027.personal_expense_basic_basket,
            self.p2026.personal_expense_basic_basket,
        )
        self.assertFalse(self.p2026.income_tax_provisional)
        self.assertFalse(self.p2026.basic_basket_provisional)

    def test_form_warns_about_provisional_values(self):
        arch = self.env["l10n_ec.payroll.parameter"].get_view(
            self.env.ref("l10n_ec_payroll.l10n_ec_payroll_parameter_view_form").id
        )["arch"]
        alerts = etree.fromstring(arch).xpath(
            "//div[contains(@class, 'alert')][contains(., 'provisional')]"
        )
        self.assertEqual(len(alerts), 2)
        by_invisible = {
            alert.get("invisible"): "".join(alert.itertext()) for alert in alerts
        }
        tax_alert = next(
            (
                text
                for inv, text in by_invisible.items()
                if "income_tax_provisional" in inv
            ),
            None,
        )
        basket_alert = next(
            (
                text
                for inv, text in by_invisible.items()
                if "basic_basket_provisional" in inv
            ),
            None,
        )
        self.assertIsNotNone(tax_alert)
        self.assertIsNotNone(basket_alert)
        self.assertIn("SRI", tax_alert)
        self.assertNotIn("INEC", tax_alert)
        self.assertIn("Payslips use these provisional values until", tax_alert)
        self.assertIn("reliquidate the withholdings", tax_alert)
        self.assertIn("INEC", basket_alert)
        self.assertNotIn("SRI", basket_alert)
        self.assertIn("Payslips use these provisional values until", basket_alert)
        self.assertIn("reliquidate the withholdings", basket_alert)

    def test_seed_preserves_existing_2027_record_on_upgrade(self):
        self.addCleanup(self.env.registry.clear_cache)
        Parameter = self.env["l10n_ec.payroll.parameter"]
        main_company = self.env.ref("base.main_company")
        imd = self.env["ir.model.data"].search(
            [
                ("module", "=", "l10n_ec_payroll"),
                ("name", "=", "payroll_parameter_2027"),
            ]
        )
        imd.unlink()
        self.p2027.unlink()
        self.env.registry.clear_cache()

        existing = self.p2026.copy(
            {
                "year": 2027,
                "company_id": main_company.id,
                "sbu": 777.0,
                "to_verify": False,
            }
        )

        Parameter._seed_2027_parameters()

        rows = Parameter.search(
            [("year", "=", 2027), ("company_id", "=", main_company.id)]
        )
        self.assertEqual(rows, existing)
        self.assertEqual(existing.sbu, 777.0)
        self.assertTrue(existing.income_tax_provisional)
        self.assertTrue(existing.basic_basket_provisional)
        self.assertTrue(existing.to_verify)
        self.assertNotIn("Decreto Ejecutivo 538", existing.to_verify_reason)
        self.assertIn("income-tax table", existing.to_verify_reason)
        self.assertEqual(
            self.env.ref("l10n_ec_payroll.payroll_parameter_2027"), existing
        )
        new_imd = self.env["ir.model.data"].search(
            [
                ("module", "=", "l10n_ec_payroll"),
                ("name", "=", "payroll_parameter_2027"),
            ]
        )
        self.assertTrue(new_imd.noupdate)

        # Calling the seed again is a no-op.
        Parameter._seed_2027_parameters()
        rows_after = Parameter.search(
            [("year", "=", 2027), ("company_id", "=", main_company.id)]
        )
        self.assertEqual(rows_after, existing)
        self.assertEqual(existing.sbu, 777.0)

        # A pre-created 2027 row with updated basket and brackets stays untouched.
        new_imd.unlink()
        existing.unlink()
        self.env.registry.clear_cache()

        custom_brackets = [
            (0.0, 13000.0, 0.0, 0.0),
            (13000.0, 0.0, 0.0, 0.10),
        ]
        custom = self.p2026.copy(
            {
                "year": 2027,
                "company_id": main_company.id,
                "sbu": 600.0,
                "personal_expense_basic_basket": 850.00,
                "to_verify": False,
                "bracket_ids": [
                    Command.create(
                        {
                            "lower": lower,
                            "upper": upper or False,
                            "base_tax": base_tax,
                            "rate": rate,
                        }
                    )
                    for lower, upper, base_tax, rate in custom_brackets
                ],
            }
        )

        Parameter._seed_2027_parameters()

        self.assertEqual(custom.sbu, 600.0)
        self.assertEqual(custom.personal_expense_basic_basket, 850.00)
        self.assertEqual(
            custom.bracket_ids.mapped(lambda b: (b.lower, b.upper, b.base_tax, b.rate)),
            custom_brackets,
        )
        self.assertFalse(custom.income_tax_provisional)
        self.assertFalse(custom.basic_basket_provisional)
        self.assertFalse(custom.to_verify)
        self.assertFalse(custom.to_verify_reason)

    def _seed_precreated(self, **vals):
        self.addCleanup(self.env.registry.clear_cache)
        self.env["ir.model.data"].search(
            [
                ("module", "=", "l10n_ec_payroll"),
                ("name", "=", "payroll_parameter_2027"),
            ]
        ).unlink()
        self.p2027.unlink()
        self.env.registry.clear_cache()
        record = self.p2026.copy(
            {
                "year": 2027,
                "company_id": self.env.ref("base.main_company").id,
                "to_verify": False,
                **vals,
            }
        )
        self.env["l10n_ec.payroll.parameter"]._seed_2027_parameters()
        return record

    def test_seed_reason_only_covers_the_flagged_tax_table(self):
        record = self._seed_precreated(sbu=777.0, personal_expense_basic_basket=850.00)
        self.assertTrue(record.income_tax_provisional)
        self.assertFalse(record.basic_basket_provisional)
        reason = record.with_context(lang="en_US").to_verify_reason
        self.assertIn("income-tax table", reason)
        self.assertIn("reliquidate the withholdings", reason)
        self.assertIn("starts in February 2027", reason)
        self.assertNotIn("SBU USD 500", reason)
        self.assertNotIn("821.80", reason)

    def test_es_ec_terms_do_not_import_a_whole_reason_by_xmlid(self):
        record = self._seed_precreated(sbu=777.0, personal_expense_basic_basket=850.00)
        # The seed ran before es_EC was installed: only en_US holds the reason.
        self.env.cr.execute(
            "UPDATE l10n_ec_payroll_parameter "
            "SET to_verify_reason = to_verify_reason - 'es_EC' WHERE id = %s",
            [record.id],
        )
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_payroll"], ["es_EC"], overwrite=True
        )
        record.invalidate_recordset()
        reason = record.with_context(lang="es_EC").to_verify_reason
        self.assertNotIn("821.80", reason)

    def test_seed_backfills_es_ec_reason_when_spanish_is_activated_later(self):
        self.addCleanup(self.env.registry.clear_cache)
        self.env["res.lang"]._activate_lang("es_EC")
        record = self.env.ref("l10n_ec_payroll.payroll_parameter_2027")
        record.update_field_translations("to_verify_reason", {"es_EC": False})
        record.invalidate_recordset()
        amounts = (record.sbu, record.to_verify, record.income_tax_provisional)
        self.env["l10n_ec.payroll.parameter"]._seed_2027_parameters()
        record.invalidate_recordset()
        es = record.with_context(lang="es_EC").to_verify_reason
        self.assertIn("Decreto Ejecutivo 538", es)
        self.assertNotEqual(es, record.with_context(lang="en_US").to_verify_reason)
        self.assertEqual(
            amounts, (record.sbu, record.to_verify, record.income_tax_provisional)
        )

    def test_seed_does_not_touch_a_reason_the_user_edited(self):
        self.addCleanup(self.env.registry.clear_cache)
        self.env["res.lang"]._activate_lang("es_EC")
        record = self.env.ref("l10n_ec_payroll.payroll_parameter_2027")
        record.with_context(lang="en_US").to_verify_reason = "Checked by our accountant"
        record.update_field_translations("to_verify_reason", {"es_EC": False})
        record.invalidate_recordset()
        self.env["l10n_ec.payroll.parameter"]._seed_2027_parameters()
        record.invalidate_recordset()
        self.assertEqual(
            record.with_context(lang="en_US").to_verify_reason,
            "Checked by our accountant",
        )
        self.assertEqual(
            record.with_context(lang="es_EC").to_verify_reason,
            "Checked by our accountant",
        )

    def test_seed_reason_only_covers_the_flagged_basket(self):
        record = self._seed_precreated(
            sbu=500.0,
            bracket_ids=[
                Command.clear(),
                Command.create(
                    {"lower": 0.0, "upper": 13000.0, "base_tax": 0.0, "rate": 0.0}
                ),
                Command.create(
                    {"lower": 13000.0, "upper": 0.0, "base_tax": 0.0, "rate": 0.10}
                ),
            ],
        )
        self.assertFalse(record.income_tax_provisional)
        self.assertTrue(record.basic_basket_provisional)
        reason = record.with_context(lang="en_US").to_verify_reason
        self.assertIn("SBU USD 500", reason)
        self.assertIn("basic family basket", reason)
        self.assertNotIn("income-tax table", reason)

    def test_to_verify_reason_is_translated_to_es_ec(self):
        self.addCleanup(self.env.registry.clear_cache)
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_payroll"], ["es_EC"], overwrite=True
        )
        self.env.invalidate_all()

        # The seed populates es_EC directly when es_EC is already active.
        imd = self.env["ir.model.data"].search(
            [
                ("module", "=", "l10n_ec_payroll"),
                ("name", "=", "payroll_parameter_2027"),
            ]
        )
        imd.unlink()
        self.p2027.unlink()
        self.env.registry.clear_cache()

        self.env["l10n_ec.payroll.parameter"]._seed_2027_parameters()
        reseeded = self.env.ref("l10n_ec_payroll.payroll_parameter_2027")
        reseeded_es = reseeded.with_context(lang="es_EC").to_verify_reason
        self.assertIn("Decreto Ejecutivo 538", reseeded_es)
        self.assertNotEqual(
            reseeded_es, reseeded.with_context(lang="en_US").to_verify_reason
        )

        # Also verify a pre-created 2027 carry-over gets the es_EC reason when es_EC is active.
        self.env["ir.model.data"].search(
            [
                ("module", "=", "l10n_ec_payroll"),
                ("name", "=", "payroll_parameter_2027"),
            ]
        ).unlink()
        reseeded.unlink()
        self.env.registry.clear_cache()

        copied = self.p2026.copy(
            {
                "year": 2027,
                "company_id": self.env.ref("base.main_company").id,
                "sbu": 500.0,
            }
        )
        self.env["l10n_ec.payroll.parameter"]._seed_2027_parameters()
        copied_es = copied.with_context(lang="es_EC").to_verify_reason
        self.assertIn("Decreto Ejecutivo 538", copied_es)
        self.assertNotEqual(
            copied_es, copied.with_context(lang="en_US").to_verify_reason
        )

        # Verify the split provisional alerts translate cleanly in es_EC.
        arch_es = (
            self.env["l10n_ec.payroll.parameter"]
            .with_context(lang="es_EC")
            .get_view(
                self.env.ref("l10n_ec_payroll.l10n_ec_payroll_parameter_view_form").id
            )["arch"]
        )
        self.assertIn("Tabla de impuesto a la renta provisional:", arch_es)
        self.assertIn("Canasta familiar básica provisional:", arch_es)

    def test_january_2027_payslip_computes_with_sbu_500(self):
        structure = self.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        employee = self.env["hr.employee"].create(
            {
                "name": "January 2027",
                "resource_calendar_id": self.env.company.resource_calendar_id.id,
            }
        )
        employee.version_id.write(
            {
                "wage": 1200.0,
                "struct_id": structure.id,
                "contract_date_start": date(2026, 1, 1),
                "l10n_ec_hire_date": date(2026, 1, 1),
                "l10n_ec_thirteenth_monthly": True,
                "l10n_ec_fourteenth_monthly": True,
            }
        )
        payslip = self.env["hr.payslip"].create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": structure.id,
                "date_from": date(2027, 1, 1),
                "date_to": date(2027, 1, 31),
            }
        )
        payslip.worked_days_line_ids = [
            (
                0,
                0,
                {
                    "name": "Normal Working Days paid at 100%",
                    "code": "WORK100",
                    "number_of_days": 30,
                    "contract_id": employee.version_id.id,
                },
            )
        ]

        payslip.compute_sheet()

        def total(code):
            line = payslip.line_ids.filtered(lambda ln: ln.code == code)
            self.assertEqual(len(line), 1, f"Missing payslip line {code}")
            return Decimal(str(line.total))

        self.assertEqual(total("BASIC"), Decimal("1200.00"))
        # Monthly décimo cuarto = SBU 2027 / 12 = 500 / 12.
        self.assertEqual(total("D14"), Decimal("41.67"))
        self.assertEqual(total("IESS_PER"), Decimal("-113.40"))
        # RALRTI art. 104 (DE 876): no income-tax withholding on January pay.
        self.assertEqual(total("INC_TAX"), Decimal("0.00"))
