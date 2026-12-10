from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import SriFlowCommon

OTHER_KEY = "9" * 49


@tagged("post_install", "-at_install")
class TestDocumentSecurity(SriFlowCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company2 = cls.company_data_2["company"]
        cls.sri_manager.company_ids |= cls.company2
        move2 = (
            cls.env["account.move"]
            .with_company(cls.company2)
            .create(
                {
                    "move_type": "out_invoice",
                    "partner_id": cls.buyer.id,
                    "journal_id": cls.company_data_2["default_journal_sale"].id,
                }
            )
        )
        cls.doc1 = cls.make_invoice().l10n_ec_sri_document_id
        cls.doc2 = cls.env["l10n_ec.sri.document"].create(
            {
                "move_id": move2.id,
                "doc_type": "01",
                "access_key": OTHER_KEY,
                "environment": "pruebas",
            }
        )
        cls.msg1 = cls._message(cls.doc1)
        cls.msg2 = cls._message(cls.doc2)

    @classmethod
    def _message(cls, document):
        return cls.env["l10n_ec.sri.message"].create(
            {
                "document_id": document.id,
                "source": "system",
                "identifier": "35",
                "message": "x",
            }
        )

    def _search(self, model, user, *companies):
        env_model = self.env[model].with_user(user)
        return env_model.with_context(
            allowed_company_ids=[c.id for c in companies]
        ).search([])

    # -- multi-company record rules ---------------------------------------------

    def test_document_rule_hides_other_companies(self):
        visible = self._search("l10n_ec.sri.document", self.sri_manager, self.company)
        self.assertIn(self.doc1, visible)
        self.assertNotIn(self.doc2, visible)
        with self.assertRaises(AccessError):
            self.doc2.with_user(self.sri_manager).with_context(
                allowed_company_ids=[self.company.id]
            ).read(["state"])

    def test_document_rule_shows_all_allowed_companies(self):
        visible = self._search(
            "l10n_ec.sri.document", self.sri_manager, self.company, self.company2
        )
        self.assertIn(self.doc1, visible)
        self.assertIn(self.doc2, visible)

    def test_message_rule_hides_other_companies(self):
        visible = self._search("l10n_ec.sri.message", self.sri_manager, self.company)
        self.assertIn(self.msg1, visible)
        self.assertNotIn(self.msg2, visible)
        with self.assertRaises(AccessError):
            self.msg2.with_user(self.sri_manager).with_context(
                allowed_company_ids=[self.company.id]
            ).read(["message"])

    def test_message_rule_shows_all_allowed_companies(self):
        visible = self._search(
            "l10n_ec.sri.message", self.sri_manager, self.company, self.company2
        )
        self.assertIn(self.msg1, visible)
        self.assertIn(self.msg2, visible)

    def test_withholding_line_rule_hides_other_companies(self):
        move2 = (
            self.env["account.move"]
            .with_company(self.company2)
            .create(
                {
                    "move_type": "entry",
                    "journal_id": self.company_data_2["default_journal_misc"].id,
                }
            )
        )
        line2 = self.env["l10n_ec.sri.withhold.line"].create(
            {
                "move_id": move2.id,
                "tax_id": self.tax_iva15.id,
                "kind": "1",
                "code": "303",
                "base": 10.0,
                "rate": 10.0,
            }
        )
        self.assertEqual(line2.amount, 1.0)
        visible = self._search(
            "l10n_ec.sri.withhold.line", self.sri_manager, self.company
        )
        self.assertNotIn(line2, visible)
        visible = self._search(
            "l10n_ec.sri.withhold.line", self.sri_manager, self.company, self.company2
        )
        self.assertIn(line2, visible)

    # -- non-manager access -----------------------------------------------------

    def test_accountant_reads_state_and_messages(self):
        doc = self.doc1.with_user(self.sri_biller)
        data = doc.read(["state", "access_key", "sri_message_ids"])[0]
        self.assertEqual(data["state"], self.doc1.state)
        messages = self.msg1.with_user(self.sri_biller).read(["identifier", "message"])
        self.assertEqual(messages[0]["identifier"], "35")

    def test_accountant_cannot_change_documents_or_messages(self):
        doc = self.doc1.with_user(self.sri_biller)
        with self.assertRaises(AccessError):
            doc.write({"state": "authorized"})
        with self.assertRaises(AccessError):
            doc.unlink()
        with self.assertRaises(AccessError):
            self.msg1.with_user(self.sri_biller).write({"message": "tampered"})
        with self.assertRaises(AccessError):
            self.env["l10n_ec.sri.message"].with_user(self.sri_biller).create(
                {"document_id": self.doc1.id, "source": "system", "identifier": "1"}
            )

    def test_accountant_cannot_read_the_raw_sri_answer(self):
        with self.assertRaises(AccessError):
            self.doc1.with_user(self.sri_biller).read(["last_result_json"])

    def test_accountant_never_reaches_certificates_or_secrets(self):
        certificates = self.env["l10n_ec.sri.certificate"].with_user(self.sri_biller)
        with self.assertRaises(AccessError):
            certificates.search([])
        with self.assertRaises(AccessError):
            self.certificate.with_user(self.sri_biller).read(
                ["password_encrypted", "p12_encrypted", "p12_file"]
            )
