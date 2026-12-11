from datetime import date
from unittest.mock import patch

from lxml import etree
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestHrVersionEcuador(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Version = cls.env["hr.version"]
        cls.employee = cls.env["hr.employee"].create({"name": "Ecuador Payroll Test"})
        cls.structure = cls.env["hr.payroll.structure"].create(
            {
                "name": "Test Structure",
                "code": "TEST_EC",
                "company_id": cls.env.company.id,
            }
        )

    def _write_contract(self, **values):
        defaults = {
            "name": "EC contract",
            "wage": 1000.0,
            "struct_id": self.structure.id,
            "contract_date_start": date(2024, 1, 1),
        }
        defaults.update(values)
        self.employee.version_id.write(defaults)
        return self.employee.version_id

    def test_ecuador_field_defaults(self):
        version = self._write_contract()
        self.assertEqual(version.l10n_ec_region, "sierra_amazonia")
        self.assertFalse(version.l10n_ec_thirteenth_monthly)
        self.assertFalse(version.l10n_ec_fourteenth_monthly)
        self.assertFalse(version.l10n_ec_reserve_fund_monthly)
        self.assertEqual(version.l10n_ec_hire_date, date(2024, 1, 1))
        self.assertFalse(version.l10n_ec_iess_sector_code)

    def test_region_field_is_required(self):
        field = self.Version._fields["l10n_ec_region"]
        self.assertTrue(field.required)

    def test_reserve_fund_applies_at_twelve_month_boundary(self):
        version = self._write_contract(l10n_ec_hire_date=date(2024, 1, 1))
        today_false = date(2024, 12, 31)
        today_true = date(2025, 1, 1)
        with patch(
            "odoo.addons.l10n_ec_payroll.models.hr_version.fields.Date.today",
            return_value=today_false,
        ):
            version._compute_l10n_ec_reserve_fund_applies()
            self.assertFalse(version.l10n_ec_reserve_fund_applies)
        with patch(
            "odoo.addons.l10n_ec_payroll.models.hr_version.fields.Date.today",
            return_value=today_true,
        ):
            version._compute_l10n_ec_reserve_fund_applies()
            self.assertTrue(version.l10n_ec_reserve_fund_applies)

    def test_contract_form_view_loads_ecuador_fields(self):
        view = self.Version.get_view(
            self.env.ref("payroll.hr_contract_view_form").id,
            view_type="form",
        )
        arch = etree.fromstring(view["arch"].encode())
        field_names = {node.get("name") for node in arch.xpath("//field[@name]")}
        self.assertIn("l10n_ec_region", field_names)
        self.assertIn("l10n_ec_hire_date", field_names)
        page = arch.xpath("//page[@name='l10n_ec_payroll']")
        self.assertTrue(page)

    def test_hire_date_required_for_reserve_fund_compute(self):
        version = self._write_contract(l10n_ec_hire_date=False)
        with patch(
            "odoo.addons.l10n_ec_payroll.models.hr_version.fields.Date.today",
            return_value=date(2025, 2, 1),
        ):
            version._compute_l10n_ec_reserve_fund_applies()
        self.assertFalse(version.l10n_ec_reserve_fund_applies)

    def test_future_hire_date_does_not_apply_reserve_fund(self):
        version = self._write_contract(l10n_ec_hire_date=date(2025, 3, 1))
        with patch(
            "odoo.addons.l10n_ec_payroll.models.hr_version.fields.Date.today",
            return_value=date(2025, 2, 1),
        ):
            version._compute_l10n_ec_reserve_fund_applies()
        self.assertFalse(version.l10n_ec_reserve_fund_applies)
