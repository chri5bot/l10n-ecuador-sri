import tempfile

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_path
from odoo.tools.translate import trans_export, translation_file_reader

MODULE = "l10n_ec_sri_pos"

# The exact Spanish text of the user-facing messages, keyed by their English source.
MESSAGES = {
    "Sales to consumidor final cannot exceed USD 50. Identify the customer with a "
    "cédula, RUC or passport.": "Las ventas a consumidor final no pueden superar "
    "USD 50. Identifica al cliente con su cédula, RUC o pasaporte.",
    "This customer needs a cédula, RUC or passport for the invoice.": "Este cliente "
    "necesita su cédula, RUC o pasaporte para la factura.",
    "Since 2026 the SRI does not allow voiding or issuing credit notes on invoices "
    "to consumidor final.": "Desde 2026 el SRI no permite anular ni emitir notas de "
    "crédito sobre facturas a consumidor final.",
    "Check your invoice on the SRI portal with the access key.": "Consulta tu "
    "factura en el portal del SRI con la clave de acceso.",
    "Invoice pending issuance.": "Factura pendiente de emisión.",
    "An order cannot mix returns and new products. Record the return and the new "
    "sale separately.": "Una venta no puede mezclar devoluciones y productos nuevos. "
    "Registra la devolución y la nueva venta por separado.",
    "Testing": "Pruebas",
    "Production": "Producción",
}


@tagged("post_install", "-at_install")
class TestTranslations(TransactionCase):
    def _terms(self, lang):
        path = file_path("%s/i18n/%s.po" % (MODULE, lang))
        with open(path, "rb") as handle:
            rows = list(translation_file_reader(handle, fileformat="po"))
        return {row["src"]: row["value"] for row in rows if row.get("value")}

    def test_every_term_of_the_module_is_translated(self):
        """The terms Odoo extracts today (code, views, POS templates), not a stale .pot."""
        with tempfile.NamedTemporaryFile(suffix=".pot") as handle:
            trans_export(False, [MODULE], handle, "po", self.env)
            handle.seek(0)
            sources = {
                row["src"]
                for row in translation_file_reader(handle, fileformat="po")
                if row["src"]
            }
        self.assertTrue(set(MESSAGES) <= sources)
        for lang in ("es_EC", "es"):
            missing = sorted(sources - set(self._terms(lang)))
            self.assertFalse(missing, "untranslated in %s: %s" % (lang, missing[:10]))

    def test_the_messages_read_exactly_as_the_spec_says_in_spanish(self):
        for lang in ("es_EC", "es"):
            terms = self._terms(lang)
            for source, spanish in MESSAGES.items():
                self.assertEqual(terms.get(source), spanish, (lang, source))
