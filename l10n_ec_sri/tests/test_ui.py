import json

from lxml import etree

from odoo.tests import tagged

from .common import SriFlowCommon


@tagged("post_install", "-at_install")
class TestUi(SriFlowCommon):
    def _arch(self, model, view_ref=None, view_type="form"):
        view_id = self.env.ref(view_ref).id if view_ref else None
        return etree.fromstring(
            self.env[model].get_view(view_id, view_type)["arch"].encode()
        )

    def test_settings_section(self):
        arch = self._arch(
            "res.config.settings", "account.res_config_settings_view_form"
        )
        names = set(arch.xpath("//field/@name"))
        for name in (
            "l10n_ec_sri_environment",
            "l10n_ec_sri_provider_ruc",
            "l10n_ec_sri_agente_retencion",
            "l10n_ec_sri_contribuyente_especial",
            "l10n_ec_sri_rimpe",
            "l10n_ec_sri_obligado_contabilidad",
            "l10n_ec_sri_gran_contribuyente",
            "l10n_ec_sri_send_email",
        ):
            self.assertIn(name, names)

    def test_certificate_views_never_show_the_secret(self):
        form = self._arch("l10n_ec.sri.certificate")
        password = form.xpath("//field[@name='password']")
        self.assertEqual(password[0].get("password"), "True")
        tree = self._arch("l10n_ec.sri.certificate", view_type="tree")
        self.assertFalse(tree.xpath("//field[@name='password']"))
        self.assertFalse(tree.xpath("//field[@name='password_encrypted']"))
        self.assertFalse(form.xpath("//field[@name='password_encrypted']"))

    def test_document_views(self):
        self._arch("l10n_ec.sri.document")
        self._arch("l10n_ec.sri.document", view_type="tree")
        self._arch("l10n_ec.sri.document", view_type="search")

    def test_menus_exist(self):
        self.assertTrue(self.env.ref("l10n_ec_sri.menu_sri_documents"))
        self.assertTrue(self.env.ref("l10n_ec_sri.menu_sri_certificates"))

    @staticmethod
    def _holds(domain, values):
        """Evaluate a prefix-notation attrs domain against a dict of field values."""
        domain = list(domain)

        def term():
            item = domain.pop(0)
            if item in ("|", "&"):
                left, right = term(), term()
                return (left or right) if item == "|" else (left and right)
            field, operator, value = item
            return {
                "=": values[field] == value,
                "!=": values[field] != value,
                "in": values[field] in value,
                "not in": values[field] not in value,
            }[operator]

        result = True
        while domain:
            result = term() and result
        return result

    def _invisible(self, button, **values):
        arch = self._arch("account.move", "account.view_move_form")
        node = arch.xpath("//header/button[@name='%s']" % button)[0]
        modifiers = json.loads(node.get("modifiers"))
        return self._holds(modifiers["invisible"], values)

    def test_retry_button_only_shows_on_a_posted_rejected_document(self):
        retry = "action_l10n_ec_sri_retry"
        self.assertFalse(
            self._invisible(retry, state="posted", l10n_ec_sri_state="rejected")
        )
        self.assertFalse(
            self._invisible(retry, state="posted", l10n_ec_sri_state="not_authorized")
        )
        self.assertTrue(
            self._invisible(retry, state="draft", l10n_ec_sri_state="rejected")
        )
        self.assertTrue(
            self._invisible(retry, state="cancel", l10n_ec_sri_state="rejected")
        )
        self.assertTrue(
            self._invisible(retry, state="posted", l10n_ec_sri_state="authorized")
        )

    def test_the_message_column_wraps_instead_of_truncating(self):
        move_form = self._arch("account.move", "account.view_move_form")
        document_form = self._arch("l10n_ec.sri.document")
        for arch in (move_form, document_form):
            for node in arch.xpath("//field[@name='message']"):
                self.assertIn("o_list_text", node.get("class", ""))

    def test_the_document_number_is_not_required_on_sri_documents(self):
        arch = self._arch("account.move", "account.view_move_form")
        node = arch.xpath("//field[@name='l10n_latam_document_number']")[0]
        required = json.loads(node.get("modifiers"))["required"]
        self.assertIn("l10n_ec_sri_auto_number", str(required))
        self.assertIn("highest_name", str(required), "still required elsewhere")

    def test_move_form_buttons_and_banner(self):
        arch = self._arch("account.move", "account.view_move_form")
        buttons = set(arch.xpath("//header/button/@name"))
        for name in (
            "action_l10n_ec_sri_send",
            "action_l10n_ec_sri_check",
            "action_l10n_ec_sri_retry",
            "action_l10n_ec_sri_download_xml",
        ):
            self.assertIn(name, buttons)
        self.assertTrue(
            arch.xpath(
                "//div[contains(@class,'alert-danger')]//field[@name='l10n_ec_sri_message_ids']"
            )
        )
        self.assertTrue(arch.xpath("//page[@name='l10n_ec_sri']"))

    def test_search_filter_and_list_column(self):
        search = self._arch(
            "account.move", "account.view_account_invoice_filter", "search"
        )
        self.assertTrue(search.xpath("//filter[@name='l10n_ec_sri_rejected']"))
        tree = self._arch("account.move", "account.view_out_invoice_tree", "tree")
        self.assertTrue(tree.xpath("//field[@name='l10n_ec_sri_state']"))
        # Settlements are vendor bills: their SRI status shows in that list too.
        tree = self._arch("account.move", "account.view_in_invoice_tree", "tree")
        self.assertTrue(tree.xpath("//field[@name='l10n_ec_sri_state']"))

    def test_journal_and_tax_forms(self):
        self.assertTrue(
            self._arch("account.journal", "account.view_account_journal_form").xpath(
                "//field[@name='l10n_ec_sri_enabled']"
            )
        )
        self.assertTrue(
            self._arch("account.tax", "account.view_tax_form").xpath(
                "//field[@name='l10n_ec_sri_percentage_code']"
            )
        )
        self.assertTrue(
            self._arch("account.tax", "account.view_tax_form").xpath(
                "//field[@name='l10n_ec_sri_ice_code']"
            )
        )

    def test_rejected_document_shows_messages_and_filters(self):
        self.set_scenario("returned_35")
        move = self.make_invoice(invoice_user_id=self.sri_biller.id)
        self.run_cron()
        message = move.l10n_ec_sri_message_ids.filtered(lambda m: m.identifier == "35")
        self.assertTrue(message.recommended_action)
        found = self.env["account.move"].search(
            [("l10n_ec_sri_state", "in", ("rejected", "not_authorized"))]
        )
        self.assertIn(move, found)

    def test_activity_for_the_responsible_user_until_fixed(self):
        self.set_scenario("returned_35")
        move = self.make_invoice(invoice_user_id=self.sri_biller.id)
        self.run_cron()
        activity = move.activity_ids
        self.assertEqual(activity.user_id, self.sri_biller)
        self.assertTrue(activity.summary.startswith("SRI"))
        self.fake.reset()
        move.action_l10n_ec_sri_retry()
        self.run_cron()
        self.assertFalse(move.activity_ids)

    def test_move_buttons_delegate_to_the_document(self):
        move = self.make_invoice()
        move.action_l10n_ec_sri_send()
        self.assertEqual(move.l10n_ec_sri_state, "sent")
        move.action_l10n_ec_sri_check()
        self.assertEqual(move.l10n_ec_sri_state, "authorized")
        action = move.action_l10n_ec_sri_download_xml()
        self.assertIn("authorized_xml", action["url"])
        self.assertEqual(
            move.l10n_ec_sri_authorization_number, move.l10n_ec_sri_access_key
        )
