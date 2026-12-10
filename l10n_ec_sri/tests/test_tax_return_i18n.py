"""The tax return screen is in Spanish: every reference has its translation."""

import tempfile

from odoo.tests import TransactionCase, tagged
from odoo.modules import get_module_resource
from odoo.tools.translate import TranslationFileReader, trans_export

RETURN = "l10n_ec.sri.tax.return"
LINE = "l10n_ec.sri.tax.return.line"


@tagged("post_install", "-at_install")
class TestTaxReturnTranslations(TransactionCase):
    def _pot_references(self):
        with tempfile.NamedTemporaryFile(suffix=".pot") as handle:
            trans_export(False, ["l10n_ec_sri"], handle, "po", self.env.cr)
            handle.seek(0)
            rows = list(TranslationFileReader(handle, fileformat="po"))
        return {
            (row["type"], row["name"], row["res_id"], row["src"])
            for row in rows
            if row["src"]
        }

    def _po_references(self, lang):
        with open(
            get_module_resource("l10n_ec_sri", "i18n", lang + ".po"), "rb"
        ) as handle:
            rows = list(TranslationFileReader(handle, fileformat="po"))
        return {
            (row["type"], row["name"], row["res_id"], row["src"])
            for row in rows
            if row.get("value")
        }

    def test_every_reference_of_the_module_has_its_translation(self):
        """The messages are keyed by the record that shows them, not only by text."""
        wanted = self._pot_references()
        for lang in ("es_EC", "es"):
            missing = sorted(wanted - self._po_references(lang))
            self.assertFalse(
                missing,
                "untranslated in %s: %s" % (lang, [item[1:] for item in missing[:10]]),
            )

    def test_the_form_is_in_spanish_for_an_es_ec_user(self):
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_sri"], ["es_EC"], overwrite=True
        )
        model = self.env[RETURN].with_context(lang="es_EC")
        fields = model.fields_get(["year", "month", "state", "name", "form"])
        self.assertEqual(fields["year"]["string"], "Año")
        self.assertEqual(fields["month"]["string"], "Mes")
        self.assertEqual(fields["state"]["string"], "Estado")
        self.assertEqual(fields["name"]["string"], "Nombre")
        self.assertEqual(dict(fields["month"]["selection"])["01"], "Enero")
        self.assertEqual(dict(fields["state"]["selection"])["draft"], "Borrador")
        line_fields = self.env[LINE].with_context(lang="es_EC").fields_get(["label"])
        self.assertEqual(line_fields["label"]["string"], "Descripción")
        sections = dict(
            self.env[LINE]
            .with_context(lang="es_EC")
            .fields_get(["section"])["section"]["selection"]
        )
        self.assertEqual(sections["sales"], "Ventas")
        self.assertEqual(sections["purchases"], "Adquisiciones")
        self.assertEqual(sections["settlement"], "Liquidación del impuesto")
        self.assertEqual(sections["payment"], "Pago")
