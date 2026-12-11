from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import DispatchCommon


@tagged("post_install", "-at_install")
class TestDispatchVoiding(DispatchCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.keeper = cls.env["res.users"].create(
            {
                "name": "Bodeguero",
                "login": "bodeguero_void",
                "email": "bodeguero.void@example.com",
                "company_id": cls.company.id,
                "company_ids": [(6, 0, cls.company.ids)],
                "group_ids": [
                    (6, 0, [
                        cls.env.ref("base.group_user").id,
                        cls.env.ref("stock.group_stock_user").id,
                    ])
                ],
            }
        )  # fmt: skip

    def authorized_guide(self):
        picking = self.make_guide()
        doc = self.process(picking.l10n_ec_sri_document_id)
        self.assertEqual(doc.state, "authorized")
        return picking

    def void(self, document, user=None, **values):
        wizard = (
            self.env["l10n_ec.sri.void.wizard"]
            .with_user(user or self.manager)
            .create(
                {
                    "document_id": document.id,
                    "voided_date": fields.Date.context_today(document),
                    "reference": "Portal SRI guia",
                    **values,
                }
            )
        )
        return wizard.action_confirm()

    def test_an_authorized_guide_blocks_the_cancellation_of_its_picking(self):
        picking = self.authorized_guide()
        with self.assertRaisesRegex(UserError, "Mark as voided in SRI"):
            picking.action_cancel()

    def test_a_guide_the_sri_never_authorized_does_not_block_the_cancellation(self):
        picking = self.make_guide()
        picking._l10n_ec_sri_check_can_cancel()  # signed
        doc = picking.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_35")
        self.process(doc)
        self.assertEqual(doc.state, "rejected")
        picking._l10n_ec_sri_check_can_cancel()
        self.assertEqual(self.make_delivery().l10n_ec_sri_state, False)

    def test_a_manager_voids_the_guide_and_it_keeps_its_number_and_key(self):
        picking = self.authorized_guide()
        doc = picking.l10n_ec_sri_document_id
        key, number = doc.access_key, picking.l10n_ec_sri_dispatch_number
        self.void(doc)
        self.assertEqual(doc.state, "voided")
        self.assertEqual(picking.l10n_ec_sri_state, "voided")
        self.assertEqual(doc.voided_by, self.manager)
        self.assertEqual(
            (doc.access_key, picking.l10n_ec_sri_dispatch_number), (key, number)
        )
        self.assertTrue(picking.l10n_ec_sri_dispatch_locked)
        bodies = " ".join(picking.message_ids.mapped("body"))
        self.assertIn("voided in the SRI", bodies)
        self.assertIn("Portal SRI guia", bodies)
        # The cancellation guard no longer applies: Odoo's own rules decide.
        picking._l10n_ec_sri_check_can_cancel()

    def test_a_voided_guide_is_never_issued_again(self):
        picking = self.authorized_guide()
        self.void(picking.l10n_ec_sri_document_id)
        with self.assertRaisesRegex(UserError, "voided in the SRI"):
            picking.action_l10n_ec_sri_issue_dispatch()
        with self.assertRaisesRegex(UserError, "Only signed"):
            picking.action_l10n_ec_sri_send()
        with self.assertRaises(UserError):
            picking.action_l10n_ec_sri_retry()

    def test_a_voided_guide_keeps_the_transport_data_locked(self):
        picking = self.authorized_guide()
        self.void(picking.l10n_ec_sri_document_id)
        with self.assertRaisesRegex(UserError, "can no longer be changed"):
            picking.write({"l10n_ec_sri_plate": "XYZ-0001"})

    def test_warehouse_users_cannot_void_a_guide(self):
        picking = self.authorized_guide()
        doc = picking.l10n_ec_sri_document_id
        with self.assertRaises(AccessError):
            self.void(doc, user=self.keeper)
        with self.assertRaisesRegex(AccessError, "SRI managers"):
            doc.with_user(self.keeper).sudo().mark_voided(
                fields.Date.context_today(doc)
            )
        self.assertEqual(doc.state, "authorized")

    def test_the_picking_button_opens_the_wizard_for_its_document(self):
        picking = self.authorized_guide()
        action = picking.with_user(self.manager).action_l10n_ec_sri_mark_voided()
        self.assertEqual(action["res_model"], "l10n_ec.sri.void.wizard")
        self.assertEqual(
            action["context"]["default_document_id"],
            picking.l10n_ec_sri_document_id.id,
        )
        with self.assertRaises(UserError):
            self.make_delivery().action_l10n_ec_sri_mark_voided()

    def test_the_picking_form_offers_the_voiding_to_managers_only(self):
        from lxml import etree

        view = self.env.ref("l10n_ec_sri_stock.view_picking_form_l10n_ec_sri")
        source = etree.fromstring(view.arch_db.encode())
        node = source.xpath("//button[@name='action_l10n_ec_sri_mark_voided']")[0]
        self.assertEqual(node.get("groups"), "l10n_ec_sri.group_sri_manager")
        self.assertIn("authorized", node.get("invisible"))

    def test_the_voided_filter_finds_the_picking(self):
        picking = self.authorized_guide()
        self.void(picking.l10n_ec_sri_document_id)
        found = self.env["stock.picking"].search([("l10n_ec_sri_state", "=", "voided")])
        self.assertIn(picking, found)
