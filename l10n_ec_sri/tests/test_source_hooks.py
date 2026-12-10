"""The interface between ``l10n_ec.sri.document`` and the record it is issued from.

Companion addons (``l10n_ec_sri_stock``) issue documents from other models through
these hooks, so the accounting side has to keep honoring them.
"""

from odoo.exceptions import ValidationError
from odoo.modules.module import get_manifest
from odoo.tests import tagged

from .common import SriFlowCommon


def _closure(name, seen=None):
    seen = set() if seen is None else seen
    for dependency in get_manifest(name).get("depends", []):
        if dependency not in seen:
            seen.add(dependency)
            _closure(dependency, seen)
    return seen


@tagged("post_install", "-at_install")
class TestSourceHooks(SriFlowCommon):
    def test_a_move_document_is_its_own_source(self):
        move = self.make_invoice()
        document = move.l10n_ec_sri_document_id
        self.assertEqual(document._source(), move)
        self.assertEqual(document.company_id, move.company_id)

    def test_the_move_answers_the_source_interface(self):
        move = self.make_invoice()
        self.assertEqual(move._l10n_ec_sri_responsible(), move.invoice_user_id)
        self.assertEqual(
            move._l10n_ec_sri_ride_report(), "l10n_ec_sri.action_report_ride"
        )
        self.assertEqual(
            move._l10n_ec_sri_email_template(),
            self.env.ref("l10n_ec_sri.mail_template_authorized"),
        )
        self.assertTrue(self.env.ref(move._l10n_ec_sri_ride_report()))

    def test_the_xsd_table_covers_the_accounting_documents(self):
        versions = self.env["l10n_ec.sri.document"]._xsd_versions()
        self.assertEqual(sorted(versions), ["01", "03", "04", "05", "07"])

    def test_a_document_without_a_source_is_refused(self):
        with self.assertRaisesRegex(ValidationError, "record it was issued from"):
            self.env["l10n_ec.sri.document"].sudo().create(
                {
                    "doc_type": "01",
                    "environment": "pruebas",
                    "access_key": "1" * 49,
                }
            )

    def test_attach_reuses_the_attachment_of_the_same_name(self):
        move = self.make_invoice()
        document = move.l10n_ec_sri_document_id
        first = document._attach("x.pdf", b"one", "application/pdf")
        again = document._attach("x.pdf", b"two", "application/pdf")
        self.assertEqual(first, again)
        self.assertEqual(first.raw, b"one")
        document._attach("x.pdf", b"three", "application/pdf", replace=True)
        self.assertEqual(first.raw, b"three")
        self.assertEqual(first.res_model, "account.move")
        self.assertEqual(first.res_id, move.id)

    def test_the_ride_values_come_from_the_signed_xml(self):
        move = self.make_invoice()
        self.run_cron()
        document = move.l10n_ec_sri_document_id
        values = document._ride_values()
        self.assertEqual(values["access_key"], document.access_key)
        self.assertEqual(values["state"], "authorized")
        self.assertTrue(values["barcode"])
        again = move._l10n_ec_sri_ride()
        # The barcode image is rendered on every call: compare the rest.
        values.pop("barcode")
        again.pop("barcode")
        self.assertEqual(values, again)

    def test_invoicing_never_requires_inventory(self):
        """Companies that only invoice must not be forced to install Inventory."""
        closure = _closure("l10n_ec_sri")
        for stock_module in ("stock", "l10n_ec_stock", "l10n_ec_sri_stock"):
            self.assertNotIn(stock_module, closure)
