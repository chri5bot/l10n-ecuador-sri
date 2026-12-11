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
        self.assertEqual(move._l10n_ec_sri_label(), move.name)
        self.assertEqual(move._l10n_ec_sri_responsible(), move.invoice_user_id)
        self.assertEqual(
            move._l10n_ec_sri_ride_report(), "l10n_ec_sri.action_report_ride"
        )
        self.assertEqual(move._l10n_ec_sri_ride_name(), move.l10n_latam_document_number)
        self.assertEqual(
            move._l10n_ec_sri_email_template(),
            self.company.l10n_ec_sri_email_template_id,
        )
        self.assertTrue(self.env.ref(move._l10n_ec_sri_ride_report()))

    def test_the_builder_table_covers_the_accounting_documents(self):
        builders = self.env["l10n_ec.sri.document"]._builders()
        self.assertEqual(sorted(builders), ["01", "03", "04", "05", "07"])
        for builder, version in builders.values():
            self.assertTrue(callable(builder))
            self.assertRegex(version, r"^\d+\.\d+\.\d+$")

    def test_a_document_without_a_source_is_refused(self):
        with self.assertRaisesRegex(ValidationError, "record it was issued from"):
            self.env["l10n_ec.sri.document"].sudo().create(
                {
                    "doc_type": "01",
                    "environment": "pruebas",
                    "access_key": "1" * 49,
                }
            )

    def test_the_error_html_lists_the_messages_of_the_last_answer(self):
        move = self.make_invoice()
        document = move.l10n_ec_sri_document_id
        self.fake.set_scenario(document.access_key, "returned_35")
        self.process(document)
        html = str(document._error_html())
        self.assertIn("<b>35</b>", html)
        self.assertEqual(html, str(move._l10n_ec_sri_error_html(document)))
        fresh = self.make_invoice().l10n_ec_sri_document_id
        self.assertEqual(str(fresh._error_html()), "")

    def test_the_ride_values_come_from_the_signed_xml(self):
        move = self.make_invoice()
        document = self.process(move.l10n_ec_sri_document_id)
        values = document._ride_values()
        self.assertEqual(values["access_key"], document.access_key)
        self.assertEqual(values["state"], "authorized")
        self.assertTrue(values["barcode"])
        self.assertEqual(values, move._l10n_ec_sri_ride_values())

    def test_invoicing_never_requires_inventory(self):
        """Companies that only invoice must not be forced to install Inventory."""
        closure = _closure("l10n_ec_sri")
        for stock_module in ("stock", "l10n_ec_stock", "l10n_ec_sri_stock"):
            self.assertNotIn(stock_module, closure)
