from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import DispatchCommon


@tagged("post_install", "-at_install")
class TestDispatchSecurity(DispatchCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.keeper = env["res.users"].create(
            {
                "name": "Bodeguero",
                "login": "bodeguero",
                "email": "bodeguero@example.com",
                "company_id": cls.company.id,
                "company_ids": [(6, 0, cls.company.ids)],
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            env.ref("base.group_user").id,
                            env.ref("stock.group_stock_user").id,
                        ],
                    )
                ],
            }
        )
        cls.plain = env["res.users"].create(
            {
                "name": "Empleado",
                "login": "empleado",
                "email": "empleado@example.com",
                "company_id": cls.company.id,
                "company_ids": [(6, 0, cls.company.ids)],
                "groups_id": [(6, 0, [env.ref("base.group_user").id])],
            }
        )
        cls.company2 = env["res.company"].create({"name": "Otra Empresa S.A."})

    def test_a_warehouse_user_issues_and_reads_the_state_of_the_guia(self):
        picking = self.make_delivery(**self.transport()).with_user(self.keeper)
        picking.action_l10n_ec_sri_issue_dispatch()
        self.assertEqual(picking.l10n_ec_sri_state, "signed")
        self.assertTrue(picking.l10n_ec_sri_access_key)
        self.assertEqual(picking.l10n_ec_sri_dispatch_number, "001-005-000000001")

    def test_a_warehouse_user_sends(self):
        picking = self.make_delivery(**self.transport()).with_user(self.keeper)
        picking.action_l10n_ec_sri_issue_dispatch()
        picking.action_l10n_ec_sri_send()
        self.assertEqual(picking.l10n_ec_sri_state, "sent")

    def test_the_documents_stay_behind_the_sri_groups(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        with self.assertRaises(AccessError):
            doc.with_user(self.keeper).read(["state"])
        self.assertEqual(
            doc.with_user(self.sri_biller).read(["state"])[0]["state"], "signed"
        )
        self.assertEqual(
            doc.with_user(self.sri_manager).read(["state"])[0]["state"], "signed"
        )

    def test_certificates_stay_manager_only(self):
        with self.assertRaises(AccessError):
            self.env["l10n_ec.sri.certificate"].with_user(self.keeper).search([])

    def test_a_user_without_inventory_access_cannot_issue(self):
        picking = self.make_delivery(**self.transport())
        with self.assertRaises(AccessError):
            picking.with_user(self.sri_biller).action_l10n_ec_sri_issue_dispatch()

    def test_documents_follow_the_company_of_their_picking(self):
        self.sri_manager.company_ids |= self.company2
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.assertEqual(doc.company_id, picking.company_id)
        documents = self.env["l10n_ec.sri.document"].with_user(self.sri_manager)
        only_b = documents.with_context(allowed_company_ids=[self.company2.id])
        self.assertNotIn(doc, only_b.search([]))
        only_a = documents.with_context(allowed_company_ids=[self.company.id])
        self.assertIn(doc, only_a.search([]))

    def test_the_lifecycle_actions_refuse_a_user_outside_the_warehouse_groups(self):
        """The buttons hide behind view groups, but an RPC call skips the view: the
        model itself must refuse."""
        picking = self.make_guide()
        # Let the user read and write pickings, so only the group check can refuse.
        self.env["ir.model.access"].create(
            {
                "name": "plain picking",
                "model_id": self.env.ref("stock.model_stock_picking").id,
                "group_id": self.env.ref("base.group_user").id,
                "perm_read": True,
                "perm_write": True,
            }
        )
        as_plain = picking.with_user(self.plain)
        for action in (
            "action_l10n_ec_sri_send",
            "action_l10n_ec_sri_check",
            "action_l10n_ec_sri_retry",
            "action_l10n_ec_sri_regenerate_ride",
            "action_l10n_ec_sri_issue_dispatch",
        ):
            with self.subTest(action=action), self.assertRaises(AccessError):
                getattr(as_plain, action)()
        self.assertEqual(picking.l10n_ec_sri_state, "signed", "nothing was sent")
        self.assertFalse(self.fake.received)
