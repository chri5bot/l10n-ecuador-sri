import tempfile

from odoo.modules import get_module_resource
from odoo.tests import TransactionCase, tagged
from odoo.tools.translate import TranslationFileReader, trans_export

MODULE = "l10n_ec_sri_stock"


@tagged("post_install", "-at_install")
class TestTranslations(TransactionCase):
    def _terms(self, lang):
        path = get_module_resource(MODULE, "i18n", lang + ".po")
        self.assertTrue(path, "missing i18n/%s.po" % lang)
        with open(path, "rb") as handle:
            rows = list(TranslationFileReader(handle, fileformat="po"))
        return {row["src"]: row["value"] for row in rows if row.get("value")}

    def test_every_term_of_the_module_is_translated(self):
        """The terms Odoo extracts today (code, views, data), not a stale .pot."""
        with tempfile.NamedTemporaryFile(suffix=".pot") as handle:
            trans_export(False, [MODULE], handle, "po", self.cr)
            handle.seek(0)
            sources = {
                row["src"]
                for row in TranslationFileReader(handle, fileformat="po")
                if row["src"]
            }
        self.assertIn("Issue Dispatch Guide", sources)
        for lang in ("es_EC", "es"):
            missing = sorted(sources - set(self._terms(lang)))
            self.assertFalse(missing, "untranslated in %s: %s" % (lang, missing))

    def test_the_issue_button_reads_emitir_guia_de_remision(self):
        for lang in ("es_EC", "es"):
            self.assertEqual(
                self._terms(lang).get("Issue Dispatch Guide"),
                "Emitir guía de remisión",
            )
