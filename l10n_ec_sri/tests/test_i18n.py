import tempfile

from odoo.modules import get_module_resource
from odoo.tests import TransactionCase, tagged
from odoo.tools.translate import TranslationFileReader, trans_export


@tagged("post_install", "-at_install")
class TestTranslations(TransactionCase):
    def _terms(self, lang):
        path = get_module_resource("l10n_ec_sri", "i18n", lang + ".po")
        self.assertTrue(path, "missing i18n/%s.po" % lang)
        with open(path, "rb") as handle:
            rows = list(TranslationFileReader(handle, fileformat="po"))
        return {row["src"]: row["value"] for row in rows if row.get("value")}

    def test_spanish_files_cover_the_user_facing_strings(self):
        for lang in ("es_EC", "es"):
            terms = self._terms(lang)
            for source, expected in (
                ("Send to SRI", "Enviar al SRI"),
                ("Retry (same key)", "Reintentar (misma clave)"),
                ("SRI rejected", "SRI rechazado"),
                ("Ecuador SRI", "SRI Ecuador"),
                ("Issue Withholding", "Emitir retención"),
                ("Withholdings (SRI)", "Retenciones (SRI)"),
                ("Income Tax Withholding", "Retención de renta"),
                ("SRI Status", "Estado SRI"),
                ("Validity", "Vigencia"),
            ):
                self.assertEqual(terms.get(source), expected, (lang, source))

    def test_every_source_string_is_translated(self):
        pot = self._terms("es_EC")
        path = get_module_resource("l10n_ec_sri", "i18n", "l10n_ec_sri.pot")
        with open(path, "rb") as handle:
            sources = {
                row["src"]
                for row in TranslationFileReader(handle, fileformat="po")
                if row["src"]
            }
        missing = sorted(sources - set(pot))
        self.assertFalse(missing, "untranslated in es_EC: %s" % missing)

    def test_the_state_fields_are_not_translated_as_a_province(self):
        for lang in ("es_EC", "es"):
            terms = self._terms(lang)
            self.assertNotIn("Provincia", terms.values(), lang)
            self.assertNotEqual(terms.get("State"), "Provincia", lang)

    def test_every_term_of_the_module_is_translated(self):
        """The terms Odoo extracts today (code, views, data), not a stale .pot."""
        with tempfile.NamedTemporaryFile(suffix=".pot") as handle:
            trans_export(False, ["l10n_ec_sri"], handle, "po", self.cr)
            handle.seek(0)
            sources = {
                row["src"]
                for row in TranslationFileReader(handle, fileformat="po")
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
