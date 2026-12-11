import tempfile

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_path
from odoo.tools.translate import trans_export, translation_file_reader


@tagged("post_install", "-at_install")
class TestTranslations(TransactionCase):
    def _terms(self, lang):
        path = file_path("l10n_ec_sri/i18n/%s.po" % lang)
        with open(path, "rb") as handle:
            rows = list(translation_file_reader(handle, fileformat="po"))
        return {row["src"]: row["value"] for row in rows if row.get("value")}

    def test_spanish_files_cover_the_user_facing_strings(self):
        for lang in ("es_EC", "es"):
            terms = self._terms(lang)
            for source, expected in (
                ("SRI Status", "Estado SRI"),
                ("Validity", "Vigencia"),
            ):
                self.assertEqual(terms.get(source), expected, (lang, source))

    def test_the_state_fields_are_not_translated_as_a_province(self):
        for lang in ("es_EC", "es"):
            terms = self._terms(lang)
            self.assertNotIn("Provincia", terms.values(), lang)
            self.assertNotEqual(terms.get("State"), "Provincia", lang)

    def test_every_term_of_the_module_is_translated(self):
        """The terms Odoo extracts today (code, views, data), not a stale .pot."""
        with tempfile.NamedTemporaryFile(suffix=".pot") as handle:
            trans_export(False, ["l10n_ec_sri"], handle, "po", self.env)
            handle.seek(0)
            sources = {
                row["src"]
                for row in translation_file_reader(handle, fileformat="po")
                if row["src"]
            }
        for lang in ("es_EC", "es"):
            missing = sorted(sources - set(self._terms(lang)))
            self.assertFalse(missing, "untranslated in %s: %s" % (lang, missing))

    def test_the_localization_payment_methods_menu_is_translated(self):
        """``l10n_ec`` ships "Payment Methods SRI" without a Spanish translation."""
        for lang in ("es_EC", "es"):
            self.assertTrue(self._terms(lang).get("Payment Methods SRI"), lang)

    def test_spanish_is_applied_at_runtime_to_our_labels_and_to_l10n_ec_menus(self):
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_sri"], ["es_EC"], overwrite=True
        )
        fields = (
            self.env["l10n_ec.sri.document"]
            .with_context(lang="es_EC")
            .fields_get(["state"])
        )
        self.assertEqual(fields["state"]["string"], "Estado SRI")
        cert_fields = (
            self.env["l10n_ec.sri.certificate"]
            .with_context(lang="es_EC")
            .fields_get(["state"])
        )
        self.assertEqual(cert_fields["state"]["string"], "Vigencia")
        menu = self.env.ref("l10n_ec.menu_action_account_l10n_ec_sri_payment")
        self.assertEqual(menu.with_context(lang="es_EC").name, "Métodos de pago SRI")
