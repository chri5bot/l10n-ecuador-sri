import io

from odoo.tests import tagged
from pdfminer.high_level import extract_text

from .common import DispatchCommon

REPORT = "l10n_ec_sri_stock.action_report_ride_dispatch"
INVOICE_REPORT = "l10n_ec_sri.action_report_ride"


@tagged("post_install", "-at_install")
class TestDispatchRide(DispatchCommon):
    def _pdf_text(self, picking):
        report = self.env["ir.actions.report"].with_context(
            force_report_rendering=True, l10n_ec_sri_real_pdf=True
        )
        pdf, _kind = report._render_qweb_pdf(REPORT, picking.ids)
        self.assertTrue(pdf.startswith(b"%PDF"))
        return " ".join(extract_text(io.BytesIO(pdf)).split())

    def _html(self, report, record):
        return (
            self.env["ir.actions.report"]
            ._render_qweb_html(report, record.ids)[0]
            .decode()
        )

    def test_the_ride_prints_the_guia_layout(self):
        invoice = self.make_invoice(invoice_origin="S00077")
        self.run_cron()
        picking = self.make_delivery(origin="S00077", **self.transport())
        picking.action_l10n_ec_sri_issue_dispatch()
        self.run_cron()
        doc = picking.l10n_ec_sri_document_id
        self.assertEqual(doc.state, "authorized")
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
            "PRUEBAS SERVICIO DE RENTAS INTERNAS",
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
        self.run_cron()
        html = self._html(REPORT, picking)
        for absent in ("SUBTOTAL", "Precio Unitario", "VALOR TOTAL"):
            self.assertNotIn(absent, html)

    def test_an_invoice_ride_is_unchanged_by_this_addon(self):
        invoice = self.make_invoice()
        self.run_cron()
        html = self._html(INVOICE_REPORT, invoice)
        self.assertIn("VALOR TOTAL", html)
        self.assertNotIn("Punto de partida", html)
