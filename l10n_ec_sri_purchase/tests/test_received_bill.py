"""S8: the draft vendor bill built from an authorized voucher."""

import io
import zipfile

from odoo.tests import tagged

from .common import (
    NEW_SUPPLIER_RUC,
    SUPPLIER_RUC,
    ReceivedCommon,
    credit_note_xml,
    invoice_xml,
)


@tagged("post_install", "-at_install")
class TestDraftBill(ReceivedCommon):
    def test_an_invoice_becomes_a_draft_vendor_bill(self):
        outcome = self.import_invoice()
        row, bill = outcome.row, outcome.row.move_id
        self.assertEqual(outcome.kind, "imported")
        self.assertEqual(row.state, "imported")
        self.assertEqual(bill.move_type, "in_invoice")
        self.assertEqual(bill.state, "draft")
        self.assertEqual(bill.partner_id, self.supplier)
        self.assertEqual(str(bill.invoice_date), "2026-10-12")
        self.assertEqual(bill.l10n_latam_document_type_id.code, "01")
        self.assertEqual(bill.l10n_latam_document_number, "001-002-000000012")
        self.assertEqual(bill.amount_untaxed, 150.0)
        self.assertEqual(bill.amount_total, 172.5)
        self.assertEqual(row.move_id, bill)
        self.assertEqual(bill.l10n_ec_sri_received_id, row)
        self.assertFalse(bill.l10n_ec_sri_received_mismatch)

    def test_the_access_key_and_support_code_are_set_for_the_withholding(self):
        outcome = self.import_invoice()
        bill = outcome.row.move_id
        self.assertEqual(bill.l10n_ec_sri_bill_auth, outcome.row.access_key)
        self.assertEqual(
            bill.l10n_ec_sri_support_code,
            self.company.l10n_ec_sri_purchase_support_code,
        )

    def test_the_company_support_code_is_the_default(self):
        self.company.l10n_ec_sri_purchase_support_code = "02"
        bill = self.import_invoice(sequential=21).row.move_id
        self.assertEqual(bill.l10n_ec_sri_support_code, "02")

    def test_lines_taxes_and_discount_follow_the_voucher(self):
        bill = self.import_invoice().row.move_id
        first, second = bill.invoice_line_ids
        self.assertEqual(
            (first.quantity, first.price_unit, first.discount), (2, 50, 10)
        )
        self.assertEqual(first.price_subtotal, 90.0)
        self.assertEqual(first.name, "Insumo de oficina 1")
        self.assertEqual((second.quantity, second.price_unit), (3, 20))
        self.assertEqual(first.tax_ids, self.tax_buy_15)
        self.assertEqual(second.tax_ids, self.tax_buy_15)

    def test_the_import_leaves_the_voucher_xml_as_attachment(self):
        key, xml = invoice_xml(sequential=13)
        self.register(key, xml)
        (outcome,) = self.receive([("f.xml", xml.encode())])
        attachment = outcome.row.xml_attachment_id
        self.assertEqual(attachment.raw.decode().strip(), xml.strip())
        self.assertEqual(
            (attachment.res_model, attachment.res_id),
            (self.Received._name, outcome.row.id),
        )
        self.assertEqual(outcome.row.number, "001-002-000000013")
        self.assertEqual(outcome.row.issuer_ruc, SUPPLIER_RUC)
        self.assertEqual(outcome.row.doc_type, "01")
        self.assertEqual(outcome.row.total, 172.5)

    def test_a_missing_supplier_is_created_from_the_voucher(self):
        key, xml = invoice_xml(
            sequential=14,
            issuer_ruc=NEW_SUPPLIER_RUC,
            issuer_name="Nueva Proveedora S.A.",
        )
        self.register(key, xml)
        (outcome,) = self.receive([("f.xml", xml.encode())])
        partner = outcome.row.move_id.partner_id
        self.assertEqual(outcome.kind, "imported", outcome.reason)
        self.assertEqual(partner.vat, NEW_SUPPLIER_RUC)
        self.assertEqual(partner.name, "Nueva Proveedora S.A.")
        self.assertEqual(
            partner.l10n_latam_identification_type_id, self.env.ref("l10n_ec.ec_ruc")
        )
        self.assertEqual(partner.country_id, self.env.ref("base.ec"))
        self.assertIn("Inventada", partner.street)

    def test_the_supplier_code_picks_the_product(self):
        product = self.env["product.product"].create({"name": "Resma de papel"})
        self.env["product.supplierinfo"].create(
            {
                "partner_id": self.supplier.id,
                "product_tmpl_id": product.product_tmpl_id.id,
                "product_code": "ITEM-1",
            }
        )
        account = self.env["account.account"].search(
            [("company_ids", "in", self.company.id), ("account_type", "=", "expense")],
            limit=1,
        )
        self.company.l10n_ec_sri_purchase_expense_account_id = account
        first, second = self.import_invoice().row.move_id.invoice_line_ids
        self.assertEqual(first.product_id, product)
        self.assertFalse(second.product_id)
        self.assertEqual(second.account_id, account)

    def test_the_product_of_another_supplier_is_not_used(self):
        product = self.env["product.product"].create({"name": "Resma de papel"})
        self.env["product.supplierinfo"].create(
            {
                "partner_id": self.buyer.id,
                "product_tmpl_id": product.product_tmpl_id.id,
                "product_code": "ITEM-1",
            }
        )
        first, __ = self.import_invoice().row.move_id.invoice_line_ids
        self.assertFalse(first.product_id)

    def test_an_unmapped_tax_stops_the_voucher_with_a_message(self):
        outcome = self.import_invoice(
            sequential=15, tax_code="3", percentage_code="3051"
        )
        self.assertEqual(outcome.kind, "error")
        self.assertEqual(outcome.row.state, "error")
        self.assertIn("3051", outcome.row.messages)
        self.assertIn(self.company.display_name, outcome.row.messages)
        self.assertFalse(outcome.row.move_id)
        self.assertFalse(
            self.env["account.move"].search(
                [("l10n_ec_sri_received_id", "=", outcome.row.id)]
            )
        )

    def test_a_total_that_differs_is_imported_and_flagged(self):
        outcome = self.import_invoice(sequential=16, total="173.50")
        row, bill = outcome.row, outcome.row.move_id
        self.assertEqual(outcome.kind, "imported")
        self.assertTrue(row.totals_mismatch)
        self.assertTrue(bill.l10n_ec_sri_received_mismatch)
        self.assertIn("173.5", bill.message_ids[0].body)
        self.assertIn("172.5", row.messages)

    def test_a_credit_note_becomes_a_refund_linked_to_the_original_bill(self):
        original = self.import_invoice().row.move_id
        key, xml = credit_note_xml()
        self.register(key, xml)
        (outcome,) = self.receive([("nc.xml", xml.encode())])
        refund = outcome.row.move_id
        self.assertEqual(outcome.kind, "imported", outcome.reason)
        self.assertEqual(refund.move_type, "in_refund")
        self.assertEqual(refund.l10n_latam_document_type_id.code, "04")
        self.assertEqual(refund.reversed_entry_id, original)
        self.assertEqual(refund.amount_total, 115.0)
        self.assertEqual(refund.state, "draft")

    def test_a_credit_note_without_the_original_bill_is_still_imported(self):
        key, xml = credit_note_xml(sequential=5, modified="001-002-000000099")
        self.register(key, xml)
        (outcome,) = self.receive([("nc.xml", xml.encode())])
        self.assertEqual(outcome.kind, "imported")
        self.assertFalse(outcome.row.move_id.reversed_entry_id)

    def test_the_posted_bill_feeds_the_ats_without_manual_edits(self):
        bill = self.import_invoice().row.move_id
        bill.action_post()
        wizard = self.env["l10n_ec.sri.ats.wizard"].create(
            {"year": 2026, "month": "10"}
        )
        wizard.action_export()
        with zipfile.ZipFile(io.BytesIO(wizard.attachment_id.raw)) as archive:
            report = archive.read("AT102026.xml").decode()
        self.assertIn(bill.l10n_ec_sri_bill_auth, report)
        self.assertNotIn(bill.display_name, wizard.warnings or "")

    def test_a_posted_imported_bill_opens_the_withholding_wizard(self):
        bill = self.import_invoice().row.move_id
        bill.action_post()
        action = bill.action_l10n_ec_withhold()
        self.assertEqual(action["res_model"], "l10n_ec.sri.withhold.wizard")
