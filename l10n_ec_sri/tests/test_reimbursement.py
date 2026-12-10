from datetime import date

from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import SettlementCommon

AUTHORIZATION = "0510202601176099992000110015010000000081234567814"


@tagged("post_install", "-at_install")
class TestReimbursement(SettlementCommon):
    def reimbursement(self, **overrides):
        """Values of a 15% IVA supplier invoice paid on behalf of the customer."""
        values = {
            "supplier_id_type": "04",
            "supplier_identification": "1760999920001",
            "supplier_type": "02",
            "country_code": "593",
            "document_type": "01",
            "establishment": "001",
            "emission_point": "501",
            "sequential": "000000008",
            "issue_date": date(2026, 10, 5),
            "authorization_number": AUTHORIZATION,
            "tax_ids": [
                (0, 0, {"tax_id": self.tax_buy_iva15.id, "base": 133.93}),
            ],
        }
        values.update(overrides)
        return values

    def invoice_with(self, *rows, post=True, **values):
        rows = rows or (self.reimbursement(),)
        return self.make_invoice(
            l10n_ec_reimbursement_ids=[(0, 0, row) for row in rows],
            post=post,
            **values,
        )

    def xml(self, move):
        return etree.fromstring(move.l10n_ec_sri_document_id._get_signed_xml())

    # -- model -----------------------------------------------------------------------

    def test_tax_amount_is_computed_from_the_base_and_the_tax(self):
        move = self.invoice_with(post=False)
        row = move.l10n_ec_reimbursement_ids.tax_ids
        self.assertEqual(row.amount, 20.09)
        self.assertEqual(move.l10n_ec_reimbursement_ids.taxable_base, 133.93)
        self.assertEqual(move.l10n_ec_reimbursement_ids.tax_amount, 20.09)

    def test_tax_amount_can_be_adjusted_by_a_cent(self):
        move = self.invoice_with(post=False)
        row = move.l10n_ec_reimbursement_ids.tax_ids
        row.amount = 20.1
        self.assertEqual(move.l10n_ec_reimbursement_ids.tax_amount, 20.1)

    def test_a_tax_without_a_percentage_has_no_computed_amount(self):
        fixed = self.tax_buy_iva15.copy(
            {"name": "Fixed test tax", "amount_type": "fixed", "amount": 2}
        )
        move = self.invoice_with(
            self.reimbursement(tax_ids=[(0, 0, {"tax_id": fixed.id, "base": 10.0})]),
            post=False,
        )
        self.assertEqual(move.l10n_ec_reimbursement_ids.tax_ids.amount, 0.0)

    def test_rows_that_the_core_rejects_are_refused_on_save(self):
        for field, value in (
            ("sequential", "8"),
            ("establishment", "01"),
            ("authorization_number", "123"),
            ("supplier_identification", "123"),
            ("country_code", "59"),
        ):
            with self.subTest(field=field), self.assertRaises(UserError):
                self.invoice_with(self.reimbursement(**{field: value}), post=False)

    def test_a_reimbursed_document_needs_a_tax_row(self):
        with self.assertRaises(UserError):
            self.invoice_with(self.reimbursement(tax_ids=[]), post=False)

    def test_editing_a_tax_row_is_checked_too(self):
        move = self.invoice_with(post=False)
        row = move.l10n_ec_reimbursement_ids.tax_ids
        with self.assertRaises(UserError):
            row.write({"base": -1.0})

    # -- mapping and XML -------------------------------------------------------------

    def test_invoice_carries_the_reimbursement_block_and_totals(self):
        move = self.invoice_with(
            self.reimbursement(),
            self.reimbursement(
                supplier_id_type="05",
                supplier_identification="1700000019",
                supplier_type="01",
                sequential="000000009",
                country_code=False,
                tax_ids=[(0, 0, {"tax_id": self.tax_buy_iva0.id, "base": 30.0})],
            ),
        )
        doc = move._l10n_ec_sri_build_document()
        self.assertEqual(len(doc.reimbursements), 2)
        self.assertEqual(str(doc.reimbursement_total), "184.02")
        root = self.xml(move)
        info = root.find("infoFactura")
        self.assertEqual(info.findtext("codDocReembolso"), "41")
        self.assertEqual(info.findtext("totalBaseImponibleReembolso"), "163.93")
        self.assertEqual(info.findtext("totalImpuestoReembolso"), "20.09")
        self.assertEqual(info.findtext("totalComprobantesReembolso"), "184.02")
        details = root.findall("reembolsos/reembolsoDetalle")
        self.assertEqual(len(details), 2)
        first, second = details
        self.assertEqual(first.findtext("tipoIdentificacionProveedorReembolso"), "04")
        self.assertEqual(first.findtext("tipoProveedorReembolso"), "02")
        self.assertEqual(first.findtext("codPaisPagoProveedorReembolso"), "593")
        self.assertEqual(first.findtext("secuencialDocReembolso"), "000000008")
        self.assertEqual(first.findtext("fechaEmisionDocReembolso"), "05/10/2026")
        self.assertEqual(first.findtext("numeroautorizacionDocReemb"), AUTHORIZATION)
        self.assertEqual(
            first.findtext("detalleImpuestos/detalleImpuesto/codigoPorcentaje"), "4"
        )
        self.assertIsNone(second.find("codPaisPagoProveedorReembolso"))

    def test_an_invoice_without_reimbursements_has_no_reimbursement_tags(self):
        xml = self.make_invoice().l10n_ec_sri_document_id._get_signed_xml().decode()
        self.assertNotIn("Reembolso", xml)

    def test_reimbursement_dated_after_the_invoice_blocks_posting(self):
        with self.assertRaises(UserError) as ctx:
            self.invoice_with(
                self.reimbursement(issue_date=date(2026, 10, 20)),
                invoice_date="2026-10-12",
            )
        self.assertIn("cannot be issued after", str(ctx.exception))

    def test_a_purchase_settlement_can_carry_reimbursements(self):
        bill = self.make_settlement(
            l10n_ec_reimbursement_ids=[(0, 0, self.reimbursement())]
        )
        root = self.xml(bill)
        self.assertEqual(root.findtext("infoLiquidacionCompra/codDocReembolso"), "41")
        self.assertEqual(len(root.findall("reembolsos/reembolsoDetalle")), 1)

    def test_a_credit_note_cannot_carry_reimbursements(self):
        invoice = self.make_invoice()
        credit = self.make_invoice(
            move_type="out_refund",
            reversed_entry_id=invoice.id,
            ref="Devolución",
            post=False,
            l10n_ec_reimbursement_ids=[(0, 0, self.reimbursement())],
        )
        with self.assertRaises(UserError) as ctx:
            credit.action_post()
        self.assertIn("credit or debit note", str(ctx.exception))

    def test_duplicating_an_invoice_does_not_copy_the_reimbursements(self):
        move = self.invoice_with(post=False)
        self.assertFalse(move.copy().l10n_ec_reimbursement_ids)

    # -- draft-only and access -------------------------------------------------------

    def test_rows_are_frozen_once_the_invoice_is_posted(self):
        move = self.invoice_with()
        row = move.l10n_ec_reimbursement_ids
        with self.assertRaises(UserError):
            row.write({"sequential": "000000009"})
        with self.assertRaises(UserError):
            row.tax_ids.write({"base": 1.0})
        with self.assertRaises(UserError):
            row.unlink()
        with self.assertRaises(UserError):
            self.env["l10n_ec.sri.reimbursement"].create(
                dict(self.reimbursement(), move_id=move.id)
            )

    def test_rows_can_be_changed_while_the_invoice_is_a_draft(self):
        move = self.invoice_with(post=False)
        row = move.l10n_ec_reimbursement_ids
        row.write({"sequential": "000000010"})
        row.tax_ids.base = 100.0
        self.assertEqual(row.tax_amount, 15.0)
        row.unlink()
        self.assertFalse(move.l10n_ec_reimbursement_ids)

    def test_a_biller_manages_rows_but_a_plain_user_cannot_see_them(self):
        move = self.invoice_with(post=False)
        as_biller = move.l10n_ec_reimbursement_ids.with_user(self.sri_biller)
        as_biller.write({"sequential": "000000011"})
        self.assertEqual(as_biller.sequential, "000000011")
        plain = self.env["res.users"].create(
            {
                "name": "Plain",
                "login": "plain_user",
                "company_id": self.company.id,
                "company_ids": [(6, 0, self.company.ids)],
                "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
            }
        )
        with self.assertRaises(AccessError):
            move.l10n_ec_reimbursement_ids.with_user(plain).read(["sequential"])
        with self.assertRaises(AccessError):
            move.l10n_ec_reimbursement_ids.with_user(plain).write({"sequential": "1"})

    # -- RIDE ------------------------------------------------------------------------

    def test_ride_lists_the_reimbursed_documents(self):
        move = self.invoice_with()
        self.run_cron()
        self.assertEqual(move.l10n_ec_sri_state, "authorized")
        html = (
            self.env["ir.actions.report"]
            ._render_qweb_html("l10n_ec_sri.action_report_ride", move.ids)[0]
            .decode()
        )
        for expected in (
            "Documentos reembolsados",
            "001-501-000000008",
            "1760999920001",
            AUTHORIZATION,
            "133.93",
            "20.09",
            "154.02",
        ):
            self.assertIn(expected, html)
