import os
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from .common import SriCommon


@tagged("post_install", "-at_install")
class TestCompanyConfig(SriCommon):
    def test_defaults(self):
        company = self.company
        self.assertEqual(company.l10n_ec_sri_environment, "pruebas")
        self.assertNotIn("l10n_ec_sri_enabled", company._fields)  # per journal now
        self.assertFalse(company.l10n_ec_sri_provider_ruc)
        self.assertEqual(company.l10n_ec_sri_rimpe, "none")
        self.assertTrue(company.l10n_ec_sri_send_email)

    def test_journals_are_opt_in(self):
        journal = self.env["account.journal"].create(
            {"name": "New sales", "code": "NSL", "type": "sale"}
        )
        self.assertFalse(journal.l10n_ec_sri_enabled)

    def test_provider_ruc_must_have_13_digits(self):
        with self.assertRaises(ValidationError):
            self.company.l10n_ec_sri_provider_ruc = "123"
        self.company.l10n_ec_sri_provider_ruc = "1790012345001"

    def test_base_url_override_wins(self):
        self.company.l10n_ec_sri_base_url = "http://example.test:1234"
        self.assertEqual(
            self.company._l10n_ec_sri_base_url(), "http://example.test:1234"
        )

    def test_fake_url_only_for_pruebas_with_dev_flag(self):
        company = self.company
        company.l10n_ec_sri_base_url = False
        with patch.dict(os.environ, {"SRI_FAKE_URL": "http://fake-sri:8090"}):
            self.assertIsNone(company._l10n_ec_sri_base_url())
            company.l10n_ec_sri_use_fake = True
            self.assertEqual(company._l10n_ec_sri_base_url(), "http://fake-sri:8090")
            company.l10n_ec_sri_environment = "produccion"
            self.assertIsNone(company._l10n_ec_sri_base_url())

    def test_only_sri_managers_edit_the_configuration(self):
        company = self.company.with_user(self.accountant)
        with self.assertRaises(AccessError):
            company.write({"l10n_ec_sri_environment": "produccion"})

    def test_withholding_agent_must_be_numeric(self):
        with self.assertRaises(ValidationError):
            self.company.l10n_ec_sri_agente_retencion = "NAC-1"
        self.company.l10n_ec_sri_agente_retencion = "00000001"
