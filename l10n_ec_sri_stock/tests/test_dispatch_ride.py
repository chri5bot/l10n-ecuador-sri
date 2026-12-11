import io

from odoo.tests import tagged
from pdfminer.high_level import extract_text

from .common import DispatchCommon


@tagged("post_install", "-at_install")
class TestDispatchRide(DispatchCommon):
    def _pdf_text(self, picking):
        self.env["ir.config_parameter"].sudo().set_param(
            "report.url", "http://127.0.0.1:1"
        )
        report = self.env["ir.actions.report"].with_context(force_report_rendering=True)
        pdf, _kind = report._render_qweb_pdf(
            "l10n_ec_sri_stock.report_ride_dispatch", picking.ids
        )
        self.assertTrue(pdf.startswith(b"%PDF"))
        return extract_text(io.BytesIO(pdf))

    def _html(self, picking):
        report = self.env["ir.actions.report"]._get_report_from_name(
            "l10n_ec_sri_stock.report_ride_dispatch"
        )
        html, _kind = report._render_qweb_html(report.report_name, picking.ids)
        return html.decode()

    def test_the_ride_prints_the_guia_layout(self):
        invoice = self.make_invoice(invoice_origin="S00077")
        self.process(invoice.l10n_ec_sri_document_id)
        picking = self.make_delivery(origin="S00077", **self.transport())
        picking.action_l10n_ec_sri_issue_dispatch()
        doc = self.process(picking.l10n_ec_sri_document_id)
        text = self._pdf_text(picking)
        for expected in (
            "GUÍA DE REMISIÓN",
            "001-005-000000001",
            doc.access_key,
            doc.authorization_number,
            "Identificación (Transportista)",
            "1700000019",
            "Juan Perez",
            "PBA-1234",
            "Punto de partida",
            "Calle Falsa S12-34",
            "Cliente Pruebas S.A.",
            "1700000019001",
            "Venta",
            "LAP-14",
            "Laptop 14",
            "FACTURA",
            invoice.l10n_latam_document_number,
        ):
            self.assertIn(expected, text)
        self.assertNotIn("VALOR TOTAL", text)
        self.assertNotIn("Forma de pago", text)

    def test_the_ride_has_no_invoice_sections(self):
        picking = self.make_guide()
        self.process(picking.l10n_ec_sri_document_id)
        html = self._html(picking)
        for absent in ("SUBTOTAL", "Precio Unitario", "VALOR TOTAL"):
            self.assertNotIn(absent, html)

    def test_an_invoice_ride_is_unchanged_by_this_addon(self):
        invoice = self.make_invoice()
        self.process(invoice.l10n_ec_sri_document_id)
        report = self.env["ir.actions.report"]._get_report_from_name(
            "l10n_ec_sri.report_ride"
        )
        html, _kind = report._render_qweb_html(report.report_name, invoice.ids)
        self.assertIn("VALOR TOTAL", html.decode())
        self.assertNotIn("Punto de partida", html.decode())
