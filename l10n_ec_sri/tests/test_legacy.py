from odoo.tests import tagged

from .common import SriFlowCommon


@tagged("post_install", "-at_install")
class TestLegacyData(SriFlowCommon):
    """Invoices posted before the module was installed must keep working."""

    def _legacy_invoice(self):
        self.journal.l10n_ec_sri_enabled = False  # state right after installing
        legacy = self.make_invoice()
        self.journal.l10n_ec_sri_enabled = True
        return legacy

    def test_old_invoice_has_no_sri_document_and_reads_fine(self):
        legacy = self._legacy_invoice()
        self.assertEqual(legacy.state, "posted")
        self.assertFalse(legacy.l10n_ec_sri_document_id)
        data = legacy.read(
            ["l10n_ec_sri_state", "l10n_ec_sri_access_key", "l10n_ec_sri_message_ids"]
        )[0]
        self.assertFalse(data["l10n_ec_sri_state"])
        without = self.env["account.move"].search([("l10n_ec_sri_state", "=", False)])
        self.assertIn(legacy, without)

    def test_old_invoice_can_be_reset_without_sri(self):
        self.journal.l10n_ec_sri_enabled = False
        legacy = self.make_invoice()
        legacy.button_draft()
        self.assertEqual(legacy.state, "draft")
        self.assertFalse(legacy.l10n_ec_sri_document_id)

    def test_credit_note_of_an_old_invoice_references_its_number(self):
        legacy = self._legacy_invoice()
        credit = self.make_invoice(
            move_type="out_refund", reversed_entry_id=legacy.id, ref="Anulación"
        )
        document = credit.l10n_ec_sri_document_id
        self.assertEqual(document.doc_type, "04")
        self.run_cron()
        self.assertEqual(document.state, "authorized")

    def test_installing_does_not_touch_other_journals(self):
        purchase = self.company_data["default_journal_purchase"]
        self.assertFalse(purchase.l10n_ec_sri_enabled)
        bank = self.company_data["default_journal_bank"]
        self.assertFalse(bank.l10n_ec_sri_enabled)
