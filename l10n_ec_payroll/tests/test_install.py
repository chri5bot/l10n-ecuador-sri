from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestInstall(TransactionCase):
    def test_module_is_installed(self):
        module = self.env["ir.module.module"].search(
            [("name", "=", "l10n_ec_payroll")], limit=1
        )
        self.assertEqual(module.state, "installed")

    def test_hr_payslip_model_exists(self):
        self.assertIn("hr.payslip", self.env)

    def test_refuses_to_install_next_to_enterprise_payroll(self):
        # Enterprise hr_payroll declares the same models as OCA payroll; a stub of its
        # module record is enough for Odoo's manifest "excludes" check.
        Module = self.env["ir.module.module"]
        enterprise = Module.search(
            [("name", "=", "hr_payroll")], limit=1
        ) or Module.create(
            {"name": "hr_payroll", "shortdesc": "Payroll", "state": "uninstalled"}
        )
        with self.assertRaisesRegex(UserError, "incompatible"):
            enterprise.button_install()
