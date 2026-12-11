"""The bank payment file export of supplier payments, through the wizard and the models."""

from decimal import Decimal

from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import AccessError, UserError
from odoo.fields import Date
from odoo.tests import tagged
from sri_ec.banks import (
    PaymentFileRequest,
    PaymentLine,
    payment_file_name,
    write_payment_file,
)

WIZARD = "l10n_ec.bank.export.wizard"
# Banks the l10n_ec chart ships, by xmlid (code in the payment file).
PICHINCHA, GUAYAQUIL, INTERNACIONAL, BGR = (
    "l10n_ec.bank_2",
    "l10n_ec.bank_3",
    "l10n_ec.bank_8",
    "l10n_ec.bank_14",
)


@tagged("post_install", "-at_install")
class TestBankExport(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country("ec")
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.journal = cls.company_data["default_journal_bank"]
        cls.manager = cls._make_user(
            "bank_manager", "account.group_account_manager", cls.company
        )
        cls.biller = cls._make_user(
            "bank_biller", "account.group_account_invoice", cls.company
        )
        cls.other = cls.setup_other_company(name="Otra EC")["company"]
        cls.other_journal = cls.env["account.journal"].create(
            {
                "name": "Bank 2",
                "type": "bank",
                "code": "BNK2",
                "company_id": cls.other.id,
            }
        )
        cls.vendor_a = cls._vendor("Proveedor Uno S.A.", "1799000209001", "ec_ruc")
        cls.vendor_b = cls._vendor("Proveedora Prueba", "1700000043", "ec_dni")

    @classmethod
    def _make_user(cls, login, group, company):
        return cls.env["res.users"].create(
            {
                "name": login,
                "login": login,
                "email": "%s@example.com" % login,
                "company_id": company.id,
                "company_ids": [Command.set(company.ids)],
                "group_ids": [
                    Command.set(
                        [cls.env.ref("base.group_user").id, cls.env.ref(group).id]
                    )
                ],
            }
        )

    @classmethod
    def _vendor(cls, name, vat, id_type):
        return cls.env["res.partner"].create(
            {
                "name": name,
                "vat": vat,
                "l10n_latam_identification_type_id": cls.env.ref(
                    "l10n_ec.%s" % id_type
                ).id,
            }
        )

    @classmethod
    def _account(cls, partner, number, bank=GUAYAQUIL, kind="savings"):
        return cls.env["res.partner.bank"].create(
            {
                "partner_id": partner.id,
                "acc_number": number,
                "bank_id": cls.env.ref(bank).id if bank else False,
                "l10n_ec_account_type": kind,
            }
        )

    def _issuer(self, bank, journal=None):
        journal = journal or self.journal
        if not journal.bank_account_id:
            journal.bank_account_id = self.env["res.partner.bank"].create(
                {
                    "partner_id": journal.company_id.partner_id.id,
                    "acc_number": "2100123456",
                }
            )
        journal.bank_account_id.bank_id = self.env.ref(bank)

    def _pay(self, partner, bank_account, amount=10.5, memo="Factura 001", post=True):
        payment = self.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "supplier",
                "partner_id": partner.id,
                "partner_bank_id": bank_account.id if bank_account else False,
                "amount": amount,
                "memo": memo,
                "journal_id": self.journal.id,
            }
        )
        if post:
            payment.action_post()
        return payment

    def _wizard(self, payments, user=None):
        env = self.env if user is None else self.env(user=user)
        return (
            env[WIZARD]
            .with_context(active_model="account.payment", active_ids=payments.ids)
            .create({})
        )

    def _two_payments(self):
        acc_a = self._account(self.vendor_a, "2200111222")
        acc_b = self._account(self.vendor_b, "0300333444", kind="checking")
        return self._pay(self.vendor_a, acc_a) | self._pay(
            self.vendor_b, acc_b, amount=99.99, memo=""
        )

    def _expected(self, bank, payments):
        lines = (
            PaymentLine(
                name=p.partner_id.name,
                id_type="R" if p.partner_id.vat.endswith("001") else "C",
                id_number=p.partner_id.vat,
                account_type="AHO"
                if p.partner_bank_id.l10n_ec_account_type == "savings"
                else "CTE",
                account_number=p.partner_bank_id.acc_number,
                bank_code="17",
                amount=Decimal(str(p.amount)),
                reference=p.memo or p.name,
            )
            for p in payments
        )
        return write_payment_file(
            PaymentFileRequest(
                bank=bank, lines=tuple(lines), date=Date.context_today(self.env.user)
            )
        )

    # S3 -- data
    def test_main_banks_carry_their_codes_and_only_three_have_a_format(self):
        codes = {
            "l10n_ec.bank_2": ("10", "pichincha"),
            "l10n_ec.bank_3": ("17", False),
            "l10n_ec.bank_7": ("30", False),
            "l10n_ec.bank_8": ("32", "internacional"),
            "l10n_ec.bank_11": ("36", False),
            "l10n_ec.bank_12": ("37", False),
            "l10n_ec.bank_14": ("42", "bgr"),
        }
        for xmlid, (code, fmt) in codes.items():
            bank = self.env.ref(xmlid)
            self.assertEqual(bank.l10n_ec_ifi_code, code, xmlid)
            self.assertEqual(bank.l10n_ec_payment_format, fmt, xmlid)
        self.assertFalse(self.env.ref("l10n_ec.bank_5").l10n_ec_ifi_code)

    # S4 -- happy paths
    def test_export_writes_the_core_file_for_each_supported_bank(self):
        payments = self._two_payments()
        for xmlid, bank in (
            (PICHINCHA, "pichincha"),
            (INTERNACIONAL, "internacional"),
            (BGR, "bgr"),
        ):
            with self.subTest(bank=bank):
                self._issuer(xmlid)
                payments.write(
                    {
                        "l10n_ec_bank_export_date": False,
                        "l10n_ec_bank_attachment_id": False,
                    }
                )
                wizard = self._wizard(payments)
                self.assertFalse(wizard.error_message)
                wizard.action_export()
                today = Date.context_today(self.env.user)
                self.assertEqual(wizard.file_name, payment_file_name(bank, today, 1))
                attachment = payments[0].l10n_ec_bank_attachment_id
                self.assertEqual(attachment.raw, self._expected(bank, payments))
                self.assertEqual(attachment.name, wizard.file_name)
                self.assertEqual(attachment.res_model, "account.payment")
                self.assertEqual(attachment.res_id, payments[0].id)
                self.assertEqual(payments.l10n_ec_bank_attachment_id, attachment)
                self.assertEqual(
                    payments.mapped("l10n_ec_bank_export_date"), [today] * 2
                )

    def test_file_name_counts_the_exports_of_the_day_for_the_journal(self):
        self._issuer(PICHINCHA)
        first = self._two_payments()
        wizard = self._wizard(first)
        wizard.action_export()
        today = Date.context_today(self.env.user)
        self.assertEqual(wizard.file_name, payment_file_name("pichincha", today, 1))
        second = self._pay(self.vendor_a, first[0].partner_bank_id)
        wizard = self._wizard(second)
        wizard.action_export()
        self.assertEqual(wizard.file_name, payment_file_name("pichincha", today, 2))

    def test_same_bank_beneficiary_leaves_the_pichincha_code_blank(self):
        self._issuer(PICHINCHA)
        same = self._account(self.vendor_a, "2200555666", bank=PICHINCHA)
        other = self._account(self.vendor_b, "0300333444", bank=GUAYAQUIL)
        payments = self._pay(self.vendor_a, same) | self._pay(self.vendor_b, other)
        self._wizard(payments).action_export()
        lines = payments[0].l10n_ec_bank_attachment_id.raw.split(b"\r\n")
        self.assertEqual(lines[0].split(b"\t")[11], b"")
        self.assertEqual(lines[1].split(b"\t")[11], b"17")

    def test_reference_is_the_memo_or_the_payment_name(self):
        self._issuer(PICHINCHA)
        payments = self._two_payments()
        self._wizard(payments).action_export()
        lines = payments[0].l10n_ec_bank_attachment_id.raw.split(b"\r\n")
        self.assertEqual(lines[0].split(b"\t")[7], b"FACTURA 001")
        self.assertEqual(
            lines[1].split(b"\t")[7], payments[1].name.encode().replace(b"/", b"")
        )

    def test_exporting_again_warns_but_is_allowed(self):
        self._issuer(PICHINCHA)
        payments = self._two_payments()
        self._wizard(payments).action_export()
        again = self._wizard(payments)
        self.assertIn(payments[0].name, again.warning_message)
        self.assertFalse(again.error_message)
        again.action_export()
        self.assertEqual(again.state, "done")

    def test_each_export_of_the_day_gets_a_new_file_number(self):
        self._issuer(PICHINCHA)
        payments = self._two_payments()
        names = []
        for _ in range(3):
            wizard = self._wizard(payments)
            wizard.action_export()
            names.append(wizard.file_name[-6:-4])
        self.assertEqual(names, ["01", "02", "03"])

    def test_core_errors_read_in_the_users_language(self):
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(["l10n_ec_bank"], ["es_EC"])
        self._issuer(PICHINCHA)
        acc = self._account(self.vendor_a, "22A0111222")
        payment = self._pay(self.vendor_a, acc)
        wizard = (
            self.env[WIZARD]
            .with_context(
                lang="es_EC", active_model="account.payment", active_ids=payment.ids
            )
            .create({})
        )
        self.assertIn("solo puede contener dígitos", wizard.error_message)
        self.assertNotIn("digits only", wizard.error_message)

    def test_files_belong_to_the_payments_company_not_the_active_one(self):
        self._issuer(PICHINCHA)
        payments = self._two_payments()
        # Both companies allowed, the other one active: Odoo's default would pick it.
        env = self.env(
            context=dict(
                self.env.context, allowed_company_ids=[self.other.id, self.company.id]
            )
        )
        names = []
        for _ in range(2):
            wizard = (
                env[WIZARD]
                .with_context(active_model="account.payment", active_ids=payments.ids)
                .create({})
            )
            wizard.action_export()
            self.assertEqual(wizard.attachment_id.company_id, self.company)
            names.append(wizard.file_name[-6:-4])
        self.assertEqual(names, ["01", "02"])

    # S4 -- refusals
    def test_refusals_name_the_reason(self):
        self._issuer(PICHINCHA)
        acc = self._account(self.vendor_a, "2200111222")
        good = self._pay(self.vendor_a, acc)
        inbound = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.vendor_a.id,
                "amount": 5,
                "journal_id": self.journal.id,
            }
        )
        inbound.action_post()
        draft = self._pay(self.vendor_a, acc, post=False)
        cancelled = self._pay(self.vendor_a, acc)
        cancelled.action_cancel()
        other_journal = self.company_data["default_journal_cash"]
        elsewhere = self.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "supplier",
                "partner_id": self.vendor_a.id,
                "amount": 3,
                "journal_id": other_journal.id,
            }
        )
        elsewhere.action_post()
        foreign = self.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "supplier",
                "partner_id": self.vendor_a.id,
                "amount": 3,
                "journal_id": self.other_journal.id,
            }
        )
        cases = [
            ("outbound", good | inbound),
            ("draft or cancelled", good | draft),
            ("draft or cancelled", good | cancelled),
            ("same company", good | foreign),
            ("same journal", good | elsewhere),
        ]
        for reason, payments in cases:
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(UserError, "(?i)" + reason),
            ):
                self._wizard(payments)
        self._issuer(GUAYAQUIL)
        with self.assertRaisesRegex(UserError, "format"):
            self._wizard(good)

    def test_every_error_is_shown_together_and_no_file_exists(self):
        self._issuer(PICHINCHA)
        no_account = self._pay(self.vendor_a, False)
        no_type = self._pay(
            self.vendor_b,
            self.env["res.partner.bank"].create(
                {
                    "partner_id": self.vendor_b.id,
                    "acc_number": "0300999888",
                    "bank_id": self.env.ref(GUAYAQUIL).id,
                }
            ),
        )
        odd_id = self._vendor("Cliente Final", "9999999999999", "ec_unknown")
        bad_id = self._pay(odd_id, self._account(odd_id, "0300777666"))
        no_code = self._pay(
            self.vendor_a, self._account(self.vendor_a, "0300111000", bank=BGR)
        )
        no_code.partner_bank_id.bank_id.l10n_ec_ifi_code = False
        nameless = self._vendor("..", "1700000043", "ec_dni")
        core = self._pay(nameless, self._account(nameless, "0300222111"))
        payments = no_account | no_type | bad_id | no_code | core
        wizard = self._wizard(payments)
        for payment, text in (
            (no_account, "bank account"),
            (no_type, "account type"),
            (bad_id, "identification type"),
            (no_code, "institution code"),
            (core, "is empty"),
        ):
            self.assertRegex(
                wizard.error_message, "%s.*%s" % (payment.name, text), text
            )
        with self.assertRaises(UserError):
            wizard.action_export()
        self.assertFalse(payments.l10n_ec_bank_attachment_id)
        self.assertFalse(payments.mapped("l10n_ec_bank_export_date")[0])

    # S4 -- access
    def test_only_accounting_managers_export(self):
        self._issuer(PICHINCHA)
        payments = self._two_payments()
        with self.assertRaises(AccessError):
            self._wizard(payments, user=self.biller)
        self._wizard(payments, user=self.manager).action_export()

    def test_another_companys_payment_is_invisible(self):
        payment = (
            self.env["account.payment"]
            .with_company(self.other)
            .create(
                {
                    "payment_type": "outbound",
                    "partner_type": "supplier",
                    "partner_id": self.vendor_a.id,
                    "amount": 3,
                    "journal_id": self.other_journal.id,
                }
            )
        )
        visible = (
            self.env["account.payment"]
            .with_user(self.manager)
            .search([("id", "=", payment.id)])
        )
        self.assertFalse(visible)
        with self.assertRaises(UserError):
            self._wizard(payment, user=self.manager)
