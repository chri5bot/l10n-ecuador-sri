import tempfile

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_path
from odoo.tools.translate import trans_export, translation_file_reader

MODULE = "l10n_ec_sri_purchase"


@tagged("post_install", "-at_install")
class TestTranslations(TransactionCase):
    def _terms(self, lang):
        path = file_path("%s/i18n/%s.po" % (MODULE, lang))
        with open(path, "rb") as handle:
            rows = list(translation_file_reader(handle, fileformat="po"))
        return {row["src"]: row["value"] for row in rows if row.get("value")}

    def test_every_term_of_the_module_is_translated(self):
        """The terms Odoo extracts today (code, views, data), not a stale .pot."""
        with tempfile.NamedTemporaryFile(suffix=".pot") as handle:
            trans_export(False, [MODULE], handle, "po", self.env)
            handle.seek(0)
            sources = {
                row["src"]
                for row in translation_file_reader(handle, fileformat="po")
                if row["src"]
            }
        self.assertIn("This voucher was not issued to %s.", sources)
        for lang in ("es_EC", "es"):
            missing = sorted(sources - set(self._terms(lang)))
            self.assertFalse(missing, "untranslated in %s: %s" % (lang, missing[:10]))

    def test_the_rejection_reads_in_spanish(self):
        for lang in ("es_EC", "es"):
            self.assertEqual(
                self._terms(lang).get("This voucher was not issued to %s."),
                "Este comprobante no está emitido a %s.",
            )
