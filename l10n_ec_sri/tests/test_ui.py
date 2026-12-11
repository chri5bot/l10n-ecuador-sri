from lxml import etree
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .common import SriFlowCommon


@tagged("post_install", "-at_install")
class TestUi(SriFlowCommon):
    def _arch(self, model, view_ref=None, view_type="form"):
        view_id = self.env.ref(view_ref).id if view_ref else None
        return etree.fromstring(
            self.env[model].get_view(view_id, view_type)["arch"].encode()
        )

    def _invisible(self, button, **values):
        arch = self._arch("account.move", "account.view_move_form")
        node = arch.xpath("//header/button[@name='%s']" % button)[0]
        return bool(safe_eval(node.get("invisible"), values))

    def test_retry_button_only_shows_on_a_posted_rejected_document(self):
        retry = "action_l10n_ec_sri_retry"
        for sri_state in ("rejected", "not_authorized"):
            self.assertFalse(
                self._invisible(retry, state="posted", l10n_ec_sri_state=sri_state)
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

    def test_mark_voided_button_only_shows_on_an_authorized_document(self):
        button = "action_l10n_ec_sri_mark_voided"
        self.assertFalse(self._invisible(button, l10n_ec_sri_state="authorized"))
        for sri_state in ("signed", "rejected", "voided", False):
            self.assertTrue(self._invisible(button, l10n_ec_sri_state=sri_state))
        source = etree.fromstring(
            self.env.ref("l10n_ec_sri.view_move_form_l10n_ec_sri").arch_db.encode()
        )
        node = source.xpath("//button[@name='%s']" % button)[0]
        self.assertEqual(node.get("groups"), "l10n_ec_sri.group_sri_manager")

    def test_the_document_form_offers_the_voiding_to_managers_only(self):
        source = etree.fromstring(
            self.env.ref("l10n_ec_sri.view_sri_document_form").arch_db.encode()
        )
        node = source.xpath("//header/button[@name='action_open_void_wizard']")[0]
        self.assertEqual(node.get("groups"), "l10n_ec_sri.group_sri_manager")
        self.assertIn("authorized", node.get("invisible"))

    def test_the_message_column_wraps_instead_of_truncating(self):
        move_form = self._arch("account.move", "account.view_move_form")
        document_form = self._arch("l10n_ec.sri.document")
        for arch in (move_form, document_form):
            nodes = arch.xpath("//field[@name='message']")
            self.assertTrue(nodes)
            for node in nodes:
                self.assertIn("o_list_text", node.get("class", ""))
