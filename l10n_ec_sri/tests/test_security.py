from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import SriFlowCommon

OTHER_KEY = "9" * 49


@tagged("post_install", "-at_install")
class TestDocumentSecurity(SriFlowCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company2 = cls.env["res.company"].create({"name": "Other EC"})
        journal2 = cls.env["account.journal"].create(
            {
                "name": "Other sales",
                "code": "OSL",
                "type": "sale",
                "company_id": cls.company2.id,
            }
        )
        cls.manager.company_ids |= cls.company2
        move2 = (
            cls.env["account.move"]
            .with_company(cls.company2)
            .create(
                {
                    "move_type": "out_invoice",
                    "partner_id": cls.buyer.id,
                    "journal_id": journal2.id,
                }
            )
        )
        cls.doc2 = cls.env["l10n_ec.sri.document"].create(
            {
                "move_id": move2.id,
                "doc_type": "01",
                "access_key": OTHER_KEY,
                "environment": "pruebas",
            }
        )
        cls.msg2 = cls._message(cls.doc2)

    def setUp(self):
        super().setUp()
        self.doc1 = self.make_invoice().l10n_ec_sri_document_id
        self.msg1 = self._message(self.doc1)

    @classmethod
    def _message(cls, document):
        return cls.env["l10n_ec.sri.message"].create(
            {"document_id": document.id, "identifier": "35", "message": "x"}
        )

    def _as(self, user, *companies):
        return {
            "doc": self.env["l10n_ec.sri.document"].with_user(user),
            "msg": self.env["l10n_ec.sri.message"].with_user(user),
            "ctx": {"allowed_company_ids": [c.id for c in companies]},
        }

    # -- multi-company record rules ---------------------------------------------

    def test_document_rule_hides_other_companies(self):
        env = self._as(self.manager, self.company)
        visible = env["doc"].with_context(**env["ctx"]).search([])
        self.assertIn(self.doc1, visible)
        self.assertNotIn(self.doc2, visible)
        with self.assertRaises(AccessError):
            self.doc2.with_user(self.manager).with_context(**env["ctx"]).read(["state"])

    def test_withholding_line_rule_hides_other_companies(self):
        journal2 = self.env["account.journal"].create(
            {
                "name": "Other misc",
                "code": "OMS",
                "type": "general",
                "company_id": self.company2.id,
            }
        )
        move2 = (
            self.env["account.move"]
            .with_company(self.company2)
            .create({"move_type": "entry", "journal_id": journal2.id})
        )
        tax = self.env["account.tax"].search(
            [("company_id", "=", self.company.id)], limit=1
        )
        line2 = self.env["l10n_ec.sri.withhold.line"].create(
            {
                "move_id": move2.id,
                "tax_id": tax.id,
                "kind": "1",
                "code": "303",
                "base": 10.0,
                "rate": 10.0,
            }
        )
        self.assertEqual(line2.amount, 1.0)
        lines = self.env["l10n_ec.sri.withhold.line"].with_user(self.manager)
        own = lines.with_context(allowed_company_ids=[self.company.id]).search([])
        self.assertNotIn(line2, own)
        both = lines.with_context(
            allowed_company_ids=[self.company.id, self.company2.id]
        ).search([])
        self.assertIn(line2, both)

    def test_document_rule_shows_all_allowed_companies(self):
        env = self._as(self.manager, self.company, self.company2)
        visible = env["doc"].with_context(**env["ctx"]).search([])
        self.assertIn(self.doc1, visible)
        self.assertIn(self.doc2, visible)

    def test_message_rule_hides_other_companies(self):
        env = self._as(self.manager, self.company)
        visible = env["msg"].with_context(**env["ctx"]).search([])
        self.assertIn(self.msg1, visible)
        self.assertNotIn(self.msg2, visible)
        with self.assertRaises(AccessError):
            self.msg2.with_user(self.manager).with_context(**env["ctx"]).read(
                ["message"]
            )

    def test_message_rule_shows_all_allowed_companies(self):
        env = self._as(self.manager, self.company, self.company2)
        visible = env["msg"].with_context(**env["ctx"]).search([])
        self.assertIn(self.msg1, visible)
        self.assertIn(self.msg2, visible)

    # -- non-manager access -----------------------------------------------------

    def test_accountant_reads_state_and_messages(self):
        doc = self.doc1.with_user(self.accountant)
        data = doc.read(["state", "access_key", "sri_message_ids"])[0]
        self.assertEqual(data["state"], self.doc1.state)
        messages = self.msg1.with_user(self.accountant).read(["identifier", "message"])
        self.assertEqual(messages[0]["identifier"], "35")

    def test_accountant_cannot_change_documents_or_messages(self):
        doc = self.doc1.with_user(self.accountant)
        with self.assertRaises(AccessError):
            doc.write({"state": "authorized"})
        with self.assertRaises(AccessError):
            self.msg1.with_user(self.accountant).write({"message": "tampered"})
        with self.assertRaises(AccessError):
            self.env["l10n_ec.sri.message"].with_user(self.accountant).create(
                {"document_id": self.doc1.id, "identifier": "1"}
            )

    def test_accountant_never_reaches_certificates_or_secrets(self):
        certificates = self.env["l10n_ec.sri.certificate"].with_user(self.accountant)
        with self.assertRaises(AccessError):
            certificates.search([])
        with self.assertRaises(AccessError):
            self.certificate.with_user(self.accountant).read(
                ["password_encrypted", "p12_encrypted", "p12_file"]
            )

    def test_documents_cannot_be_deleted_even_by_managers(self):
        with self.assertRaises(UserError):
            self.doc1.with_user(self.manager).unlink()
