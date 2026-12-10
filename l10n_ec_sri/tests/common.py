import os
from contextlib import contextmanager
from datetime import timedelta
from unittest import mock

from psycopg2.errors import InvalidSavepointSpecification

from odoo import fields
from odoo.sql_db import Savepoint
from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from . import certs

MASTER_KEY = "1:" + "m" * 48


class SriCommon(AccountTestInvoicingCommon):
    """Ecuadorian company with the l10n_ec chart, the SRI master key in the env."""

    @classmethod
    def setUpClass(cls, chart_template_ref="l10n_ec.l10n_ec_ifrs"):
        super().setUpClass(chart_template_ref=chart_template_ref)
        patcher = mock.patch.dict(os.environ, {"SRI_EC_MASTER_KEY": MASTER_KEY})
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        cls.company = cls.company_data["company"]
        cls.sri_manager = cls.env["res.users"].create(
            {
                "name": "SRI Manager",
                "login": "sri_manager",
                "company_id": cls.company.id,
                "company_ids": [(6, 0, cls.company.ids)],
                "groups_id": [
                    (6, 0, [cls.env.ref("l10n_ec_sri.group_sri_manager").id]),
                ],
            }
        )

        cls._setup_company()
        cls.sri_biller = cls.env["res.users"].create(
            {
                "name": "SRI Biller",
                "login": "sri_biller",
                "company_id": cls.company.id,
                "company_ids": [(6, 0, cls.company.ids)],
                "groups_id": [
                    (6, 0, [cls.env.ref("account.group_account_invoice").id]),
                ],
            }
        )

    @classmethod
    def _setup_company(cls):
        env = cls.env
        ec = env.ref("base.ec")
        cls.company.write(
            {
                "name": "EMPRESA DE PRUEBAS S.A.",
                "country_id": ec.id,
                "vat": "1799000012001",
                "street": "Calle Falsa 123 y Calle Inventada",
                "city": "Quito",
                "l10n_ec_sri_dev_mode": True,
                "l10n_ec_sri_provider_ruc": "1790012345001",
                "l10n_ec_sri_obligado_contabilidad": True,
                "l10n_ec_sri_contribuyente_especial": "5368",
                "l10n_ec_sri_agente_retencion": "1",
                "l10n_ec_sri_rimpe": "emprendedor",
            }
        )
        cls.company.partner_id.write(
            {"l10n_latam_identification_type_id": env.ref("l10n_ec.ec_ruc").id}
        )
        cls.journal = cls.company_data["default_journal_sale"]
        cls.journal.write(
            {
                "l10n_ec_entity": "001",
                "l10n_ec_emission": "001",
                "l10n_ec_sri_enabled": True,
            }
        )
        cls.buyer = env["res.partner"].create(
            {
                "name": "PRUEBAS SERVICIO DE RENTAS INTERNAS",
                "country_id": ec.id,
                "l10n_latam_identification_type_id": env.ref("l10n_ec.ec_ruc").id,
                "vat": "1700000019001",
                "street": "Calle Falsa y Calle Inventada",
                "email": "compras@example.com",
                "phone": "022222222",
            }
        )
        cls.tax_iva15 = cls._tax("vat15")
        cls.tax_iva0 = cls._tax("zero_vat")
        cls.tax_exempt = cls._tax("exempt_vat")
        cls.product = env["product.product"].create(
            {"name": "Laptop 14", "default_code": "LAP-14", "list_price": 450.0}
        )

    @classmethod
    def _tax(cls, ec_type):
        return cls.env["account.tax"].search(
            [
                ("company_id", "=", cls.company.id),
                ("type_tax_use", "=", "sale"),
                ("tax_group_id.l10n_ec_type", "=", ec_type),
            ],
            limit=1,
            order="id",
        )

    @classmethod
    def make_invoice(cls, lines=None, partner=None, post=True, **kw):
        """``lines``: (price, quantity, taxes, discount) tuples; default one 15% line."""
        lines = lines or [(100.0, 2.0, cls.tax_iva15, 0.0)]
        vals = {
            "move_type": "out_invoice",
            "partner_id": (partner or cls.buyer).id,
            "journal_id": cls.journal.id,
            "company_id": cls.company.id,
            "invoice_date": fields.Date.context_today(cls.env["account.move"]),
            "l10n_ec_sri_payment_id": cls.env.ref("l10n_ec.P20").id,
            "invoice_line_ids": [
                (
                    0,
                    0,
                    {
                        "product_id": cls.product.id,
                        "name": "Laptop 14",
                        "price_unit": price,
                        "quantity": qty,
                        "discount": discount,
                        "tax_ids": [(6, 0, taxes.ids)],
                    },
                )
                for price, qty, taxes, discount in lines
            ],
        }
        vals.update(kw)
        move = cls.env["account.move"].create(vals)
        if post:
            move.action_post()
        return move

    @classmethod
    def make_certificate(cls, company=None, **kw):
        vals = {
            "name": "Firma de prueba",
            "company_id": (company or cls.company).id,
            "p12_file": base64_b64(certs.make_p12(kw.pop("days_valid", 335))),
            "p12_filename": "firma.p12",
            "password": certs.PASSWORD,
        }
        vals.update(kw)
        return cls.env["l10n_ec.sri.certificate"].create(vals)


def base64_b64(data):
    import base64

    return base64.b64encode(data)


class SriFlowCommon(SriCommon):
    """Adds an active certificate and an in-process fake SRI on a random port."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from sri_ec.fake_sri import FakeSriServer

        cls.fake = FakeSriServer().start()
        cls.addClassCleanup(cls.fake.stop)
        patcher = mock.patch.dict(os.environ, {"SRI_FAKE_URL": cls.fake.url})
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        cls.env["ir.config_parameter"].sudo().set_param("l10n_ec_sri.timeout", "2,5")
        cls._stub_pdf_rendering()
        cls.certificate = cls.make_certificate()

    @classmethod
    def _stub_pdf_rendering(cls):
        """wkhtmltopdf takes seconds per page in tests: stub it unless asked."""
        report_model = type(cls.env["ir.actions.report"])
        real = report_model._render_qweb_pdf

        def render(self, report_ref, res_ids=None, data=None):
            if self.env.context.get("l10n_ec_sri_real_pdf"):
                return real(self, report_ref, res_ids, data)
            # The real renderer asks the asset bundle to COMMIT the first time it
            # builds the assets, unless the caller says ``commit_assetsbundle=False``.
            if self.env.context.get("commit_assetsbundle", True) is True:
                hook = getattr(cls, "_asset_commit_hook", None)
                if hook:
                    hook()
            return b"%PDF-1.4 stub", "pdf"

        patcher = mock.patch.object(report_model, "_render_qweb_pdf", render)
        patcher.start()
        cls.addClassCleanup(patcher.stop)

    def setUp(self):
        super().setUp()
        self.fake.reset()

    @contextmanager
    def real_commit_semantics(self):
        """Make every commit of the SRI code behave like a real ``COMMIT``.

        Tests run in one transaction, so ``_commit`` is normally a no-op and the cron
        tests never see what a real commit does: it ends every open savepoint, so the
        ``RELEASE SAVEPOINT`` of an enclosing ``with cr.savepoint()`` then fails with
        ``InvalidSavepointSpecification``. Here a commit (the model's, or the one the
        asset bundle does on the first render) raises that error when a savepoint is
        open. Yields the list of commits that ran inside one.
        """
        depth = [0]
        inside = []
        original_init, original_close = Savepoint.__init__, Savepoint._close

        def init(savepoint, cr):
            original_init(savepoint, cr)
            depth[0] += 1

        def close(savepoint, rollback):
            try:
                original_close(savepoint, rollback)
            finally:
                depth[0] -= 1

        def commit(*_args):
            if depth[0]:
                inside.append(depth[0])
                raise InvalidSavepointSpecification("savepoint does not exist")

        cls = type(self)
        model = type(self.env["l10n_ec.sri.document"])
        with (
            mock.patch.object(Savepoint, "__init__", init),
            mock.patch.object(Savepoint, "_close", close),
            mock.patch.object(model, "_commit", commit),
            mock.patch.object(cls, "_asset_commit_hook", commit, create=True),
        ):
            yield inside

    def run_cron(self, rounds=6, step=timedelta(minutes=20)):
        """Run the SRI cron repeatedly, skipping the backoff waits."""
        model = self.env["l10n_ec.sri.document"]
        now = fields.Datetime.now()
        for _i in range(rounds):
            model._cron_process(now=now)
            now += step

    def set_scenario(self, scenario, key="*", **options):
        self.fake.set_scenario(key, scenario, **options)


class WithholdCommon(SriFlowCommon):
    """Adds a supplier, a purchase journal with documents, a withholding journal."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        ec = env.ref("base.ec")
        cls.supplier = env["res.partner"].create(
            {
                "name": "Prueba Núñez Cinco",
                "country_id": ec.id,
                "l10n_latam_identification_type_id": env.ref("l10n_ec.ec_ruc").id,
                "vat": "1760999920001",
                "street": "Calle Inventada y Calle Falsa",
                "email": "proveedor@example.com",
            }
        )
        cls.purchase_journal = cls.company_data["default_journal_purchase"]
        cls.withhold_journal = env["account.journal"].create(
            {
                "name": "Retenciones",
                "code": "RET",
                "type": "general",
                "company_id": cls.company.id,
                "l10n_ec_entity": "001",
                "l10n_ec_emission": "003",
                "l10n_ec_emission_address_id": cls.company.partner_id.id,
                "l10n_ec_sri_enabled": True,
            }
        )
        cls.tax_buy_iva15 = cls._buy_tax("vat15")
        cls.tax_buy_iva0 = cls._buy_tax("zero_vat")
        cls.wh_income = cls._wh_tax("withhold_income_purchase", ats="303")
        cls.wh_income_2 = cls._wh_tax("withhold_income_purchase", ats="307")
        cls.wh_income_2.amount = -3.0  # l10n_ec ships 2.0; the SRI expects 3.0
        cls.wh_vat30 = cls._wh_tax("withhold_vat_purchase", amount=-30.0)
        cls.wh_vat100 = cls._wh_tax("withhold_vat_purchase", amount=-100.0)
        cls._bill_number = 14

    @classmethod
    def _buy_tax(cls, ec_type):
        return cls.env["account.tax"].search(
            [
                ("company_id", "=", cls.company.id),
                ("type_tax_use", "=", "purchase"),
                ("tax_group_id.l10n_ec_type", "=", ec_type),
            ],
            limit=1,
            order="id",
        )

    @classmethod
    def _wh_tax(cls, ec_type, ats=None, amount=None):
        domain = [
            ("company_id", "=", cls.company.id),
            ("tax_group_id.l10n_ec_type", "=", ec_type),
        ]
        if ats:
            domain.append(("l10n_ec_code_ats", "=", ats))
        if amount is not None:
            domain.append(("amount", "=", amount))
        return cls.env["account.tax"].search(domain, limit=1, order="id")

    @classmethod
    def make_bill(cls, lines=None, post=True, **kw):
        """A posted vendor bill; ``lines``: (price, quantity, taxes) tuples."""
        lines = lines or [(100.0, 2.0, cls.tax_buy_iva15)]
        cls._bill_number += 1
        vals = {
            "move_type": "in_invoice",
            "partner_id": cls.supplier.id,
            "journal_id": cls.purchase_journal.id,
            "company_id": cls.company.id,
            "invoice_date": fields.Date.context_today(cls.env["account.move"]),
            "l10n_latam_document_type_id": cls.env.ref("l10n_ec.ec_dt_01").id,
            "l10n_latam_document_number": "002-001-%09d" % cls._bill_number,
            "l10n_ec_sri_payment_id": cls.env.ref("l10n_ec.P20").id,
            "invoice_line_ids": [
                (
                    0,
                    0,
                    {
                        "product_id": cls.product.id,
                        "name": "Servicio de soporte",
                        "price_unit": price,
                        "quantity": qty,
                        "tax_ids": [(6, 0, taxes.ids)],
                    },
                )
                for price, qty, taxes in lines
            ],
        }
        vals.update(kw)
        bill = cls.env["account.move"].create(vals)
        if post:
            bill.action_post()
        return bill

    @classmethod
    def withhold(cls, bill, income=None, vat=None, post_wizard=True, **kw):
        """Run the wizard on ``bill`` (income/vat: taxes applied to every line)."""
        wizard = cls.env["l10n_ec.sri.withhold.wizard"].create(
            dict({"move_id": bill.id}, **kw)
        )
        for line in wizard.line_ids:
            line.write(
                {
                    "income_tax_id": income.id if income else False,
                    "vat_tax_id": vat.id if vat else False,
                }
            )
        return wizard.action_confirm() if post_wizard else wizard


class SettlementCommon(WithholdCommon):
    """Adds a purchase journal that issues liquidaciones de compra to a person."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.purchase_journal.write(
            {
                "l10n_ec_entity": "001",
                "l10n_ec_emission": "004",
                "l10n_ec_emission_address_id": cls.company.partner_id.id,
                "l10n_ec_sri_enabled": True,
            }
        )
        cls.person = env["res.partner"].create(
            {
                "name": "Persona de Prueba Tres",
                "country_id": env.ref("base.ec").id,
                "l10n_latam_identification_type_id": env.ref("l10n_ec.ec_dni").id,
                "vat": "1700000019",
                "street": "Calle Falsa 123",
                "city": "Ambato",
                "email": "maria@example.com",
            }
        )
        cls.doc_03 = env.ref("l10n_ec.ec_dt_03")
        cls.doc_01 = env.ref("l10n_ec.ec_dt_01")

    @classmethod
    def make_settlement(cls, lines=None, partner=None, post=True, **kw):
        """A vendor bill of document type 03; ``lines``: (price, quantity, taxes)."""
        lines = lines or [(80.0, 2.0, cls.tax_buy_iva15)]
        vals = {
            "move_type": "in_invoice",
            "partner_id": (partner or cls.person).id,
            "journal_id": cls.purchase_journal.id,
            "company_id": cls.company.id,
            "invoice_date": "2026-10-12",
            "l10n_latam_document_type_id": cls.doc_03.id,
            "l10n_ec_sri_payment_id": cls.env.ref("l10n_ec.P20").id,
            "invoice_line_ids": [
                (
                    0,
                    0,
                    {
                        "product_id": cls.product.id,
                        "name": "Servicio de limpieza",
                        "price_unit": price,
                        "quantity": qty,
                        "tax_ids": [(6, 0, taxes.ids)],
                    },
                )
                for price, qty, taxes in lines
            ],
        }
        vals.update(kw)
        bill = cls.env["account.move"].create(vals)
        if post:
            bill.action_post()
        return bill


class TaxFormCommon(WithholdCommon):
    """Adds an accounting manager and the helpers of the tax form (104 / 103) tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env["res.users"].create(
            {
                "name": "Tax Form Manager",
                "login": "tax_form_manager",
                "company_id": cls.company.id,
                "company_ids": [(6, 0, cls.company.ids)],
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            cls.env.ref("account.group_account_manager").id,
                            cls.env.ref("l10n_ec_sri.group_sri_manager").id,
                        ],
                    )
                ],
            }
        )
        cls.accountant = cls.sri_biller

    @classmethod
    def named_tax(cls, name, use, company=None):
        """The active tax of the l10n_ec chart called ``name`` (they carry known tags)."""
        tax = (
            cls.env["account.tax"]
            .with_context(active_test=False)
            .search(
                [
                    ("company_id", "=", (company or cls.company).id),
                    ("type_tax_use", "=", use),
                    ("name", "=", name),
                ]
            )
        )
        assert len(tax) == 1, name
        tax.active = True
        return tax

    def sale(self, **values):
        """A posted customer invoice of October 2026 (2 x 100 at 15 % by default)."""
        values.setdefault("invoice_date", "2026-10-12")
        return self.make_invoice(**values)

    def bill(self, **values):
        """A posted vendor bill of October 2026 (2 x 100 at 15 % by default)."""
        values.setdefault("invoice_date", "2026-10-05")
        return self.make_bill(**values)

    def process(self, document):
        """Run the SRI cron until ``document`` is authorized (the fake SRI accepts it)."""
        self.run_cron()
        self.assertEqual(document.state, "authorized")
        return document

    def authorized_invoice(self, **values):
        move = self.sale(**values)
        self.process(move.l10n_ec_sri_document_id)
        return move

    def sale_refund(self, invoice, quantity=1.0, taxes=None):
        """A posted credit note of ``quantity`` units at the price of the first line."""
        line = invoice.invoice_line_ids[:1]
        return self.make_invoice(
            lines=[(line.price_unit, quantity, taxes or line.tax_ids, 0.0)],
            move_type="out_refund",
            reversed_entry_id=invoice.id,
            ref="Devolución",
            invoice_date="2026-10-20",
        )

    def bill_refund(self, bill, quantity=1.0, number="002-001-000000099"):
        """A posted vendor credit note of ``quantity`` units of each line of ``bill``."""
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=bill.ids)
            .create({"reason": "Devolución", "journal_id": bill.journal_id.id})
        )
        credit = self.env["account.move"].browse(wizard.reverse_moves()["res_id"])
        credit.invoice_line_ids.write({"quantity": quantity})
        credit.write(
            {
                "l10n_latam_document_type_id": self.env.ref("l10n_ec.ec_dt_04").id,
                "l10n_latam_document_number": number,
                "invoice_date": "2026-10-20",
                "date": "2026-10-20",
            }
        )
        credit.action_post()
        return credit

    def issue(self, income=None, vat=None, **bill_values):
        """Withhold a new bill of October 2026: ``(bill, withholding entry)``."""
        bill = self.bill(**bill_values)
        action = self.withhold(bill, income=income, vat=vat, date="2026-10-20")
        return bill, self.env["account.move"].browse(action["res_id"])
