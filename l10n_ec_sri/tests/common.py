"""Shared fixtures: an Ecuadorian company with the l10n_ec chart and a test certificate."""

import base64
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from odoo import fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon

MASTER_KEY = "1:" + "m" * 48
P12_PASSWORD = "s3cret-Pässword"
COMPANY_RUC = "1799000012001"


def make_p12(ruc=COMPANY_RUC, password=P12_PASSWORD, days_valid=365, days_ago=1):
    """A throwaway self-signed signing certificate as .p12 bytes."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "EC"),
            x509.NameAttribute(NameOID.COMMON_NAME, "EMPRESA DE PRUEBA"),
            x509.NameAttribute(NameOID.SERIAL_NUMBER, ruc),
        ]
    )
    now = datetime.now(timezone.utc)
    usage = x509.KeyUsage(
        digital_signature=True, content_commitment=True, key_encipherment=False,
        data_encipherment=False, key_agreement=False, key_cert_sign=False,
        crl_sign=False, encipher_only=False, decipher_only=False,
    )  # fmt: skip
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(424242)
        .not_valid_before(now - timedelta(days=days_ago))
        .not_valid_after(now + timedelta(days=days_valid))
        .add_extension(usage, True)
        .sign(key, hashes.SHA256())
    )
    return pkcs12.serialize_key_and_certificates(
        b"firma",
        key,
        cert,
        None,
        serialization.BestAvailableEncryption(password.encode()),
    )


class SriCommon(AccountTestInvoicingCommon):
    """Base class: EC company, l10n_ec chart, master key in the environment."""

    @classmethod
    @AccountTestInvoicingCommon.setup_country("ec")
    def setUpClass(cls):
        super().setUpClass()
        env_patch = patch.dict(os.environ, {"SRI_EC_MASTER_KEY": MASTER_KEY})
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)
        cls.company = cls.company_data["company"]
        # The default test user runs as an SRI manager; other roles use with_user().
        cls.env.user.write(
            {"group_ids": [(4, cls.env.ref("l10n_ec_sri.group_sri_manager").id)]}
        )
        cls.company.vat = COMPANY_RUC
        cls.manager = cls.env["res.users"].create(
            {
                "name": "SRI Manager",
                "login": "sri_manager",
                "email": "sri.manager@example.com",
                "company_id": cls.company.id,
                "company_ids": [(6, 0, cls.company.ids)],
                "group_ids": [
                    (6, 0, [
                        cls.env.ref("base.group_user").id,
                        cls.env.ref("account.group_account_manager").id,
                        cls.env.ref("l10n_ec_sri.group_sri_manager").id,
                    ])
                ],
            }
        )  # fmt: skip
        cls.accountant = cls.env["res.users"].create(
            {
                "name": "SRI Biller",
                "login": "sri_biller",
                "email": "sri.biller@example.com",
                "company_id": cls.company.id,
                "company_ids": [(6, 0, cls.company.ids)],
                "group_ids": [
                    (6, 0, [
                        cls.env.ref("base.group_user").id,
                        cls.env.ref("account.group_account_invoice").id,
                    ])
                ],
            }
        )  # fmt: skip

    @classmethod
    def create_certificate(cls, company=None, **overrides):
        values = {
            "name": "Test certificate",
            "company_id": (company or cls.company).id,
            "p12_file": base64.b64encode(make_p12()),
            "p12_filename": "firma.p12",
            "password": P12_PASSWORD,
        }
        values.update(overrides)
        return cls.env["l10n_ec.sri.certificate"].create(values)


class SriFlowCommon(SriCommon):
    """Adds a certificate, an in-process fake SRI and helpers to build invoices."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from sri_ec.fake_sri import FakeSriServer

        cls.fake = FakeSriServer().start()
        cls.addClassCleanup(cls.fake.stop)
        cls.certificate = cls.create_certificate()
        cls.company.write(
            {
                "l10n_ec_sri_base_url": cls.fake.url,
                "l10n_ec_sri_provider_ruc": "1790012345001",
                "l10n_ec_sri_obligado_contabilidad": True,
                "street": "Calle Falsa 123",
                "city": "Quito",
                "country_id": cls.env.ref("base.ec").id,
            }
        )
        cls.journal = cls.company_data["default_journal_sale"]
        cls.journal.l10n_ec_sri_enabled = True
        cls.env["ir.config_parameter"].sudo().set_param("l10n_ec_sri.timeout", "10")
        ec = cls.env.ref("base.ec")
        ruc_type = cls.env.ref("l10n_ec.ec_ruc")
        dni_type = cls.env.ref("l10n_ec.ec_dni")
        cls.buyer = cls.env["res.partner"].create(
            {
                "name": "Cliente Pruebas S.A.",
                "vat": "1700000019001",
                "l10n_latam_identification_type_id": ruc_type.id,
                "country_id": ec.id,
                "street": "Calle Falsa y Calle Inventada",
                "city": "Quito",
                "email": "cliente@example.com",
                "phone": "020000000",
            }
        )
        cls.person = cls.env["res.partner"].create(
            {
                "name": "Juan Perez",
                "vat": "1700000019",
                "l10n_latam_identification_type_id": dni_type.id,
                "country_id": ec.id,
            }
        )
        cls.tax_15 = cls._sale_tax("vat15", 15)
        cls.tax_0 = cls._sale_tax("zero_vat", 0)
        cls.tax_5 = cls._sale_tax("vat05", 5)
        cls.tax_not_charged = cls._sale_tax("not_charged_vat", 0)
        cls.tax_exempt = cls._sale_tax("exempt_vat", 0)
        cls.product = cls.env["product.product"].create(
            {"name": "Laptop 14", "default_code": "LAP-14", "list_price": 450.0}
        )

    @classmethod
    def _sale_tax(cls, group_type, amount):
        tax = (
            cls.env["account.tax"]
            .with_context(active_test=False)
            .search(
                [
                    ("company_id", "=", cls.company.id),
                    ("type_tax_use", "=", "sale"),
                    ("amount_type", "=", "percent"),
                    ("amount", "=", amount),
                    ("name", "like", "VAT%"),
                    ("tax_group_id.l10n_ec_type", "=", group_type),
                ],
                limit=1,
            )
        )
        tax.active = True
        return tax

    def setUp(self):
        super().setUp()
        self.fake.reset()
        self.company.l10n_ec_sri_environment = "pruebas"

    def make_invoice(self, lines=None, partner=None, post=True, **values):
        lines = lines or [{"price_unit": 100.0, "quantity": 2, "tax_ids": self.tax_15}]
        commands = []
        for line in lines:
            line = dict(line)
            taxes = line.pop("tax_ids", self.tax_15)
            commands.append(
                (
                    0,
                    0,
                    {
                        "product_id": self.product.id,
                        "name": line.pop("name", "Laptop 14"),
                        "tax_ids": [(6, 0, taxes.ids)],
                        **line,
                    },
                )
            )
        move = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": (partner or self.buyer).id,
                "invoice_date": values.pop("invoice_date", "2026-10-12"),
                "invoice_line_ids": commands,
                **values,
            }
        )
        if post:
            move.action_post()
        return move

    def process(self, document):
        document._process()
        return document

    def cron_process_trigger(self):
        return self.env.ref("l10n_ec_sri.ir_cron_process_documents")

    def make_credit_note(self, invoice, reason="Devolucion de mercaderia", post=False):
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=invoice.ids)
            .create(
                {
                    "reason": reason,
                    "journal_id": invoice.journal_id.id,
                    "date": invoice.invoice_date,
                }
            )
        )
        credit = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        if post:
            credit.action_post()
        return credit

    def make_debit_note(self, invoice, post=False):
        wizard = (
            self.env["account.debit.note"]
            .with_context(active_model="account.move", active_ids=invoice.ids)
            .create(
                {
                    "reason": "Interes por mora",
                    "copy_lines": False,
                    "date": invoice.invoice_date,
                }
            )
        )
        debit = self.env["account.move"].browse(wizard.create_debit()["res_id"])
        debit.write(
            {
                "invoice_line_ids": [
                    (
                        0,
                        0,
                        {
                            "name": "Interes por mora",
                            "quantity": 1,
                            "price_unit": 10.0,
                            "tax_ids": [(6, 0, self.tax_15.ids)],
                        },
                    )
                ]
            }
        )
        if post:
            debit.action_post()
        return debit


class WithholdCommon(SriFlowCommon):
    """Adds a supplier, vendor bills, a withholding journal and withholding taxes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company.write(
            {
                "l10n_ec_sri_agente_retencion": "1",
                "l10n_ec_sri_contribuyente_especial": "5368",
            }
        )
        cls.supplier = env["res.partner"].create(
            {
                "name": "Prueba Núñez Cinco",
                "vat": "1760999920001",
                "l10n_latam_identification_type_id": env.ref("l10n_ec.ec_ruc").id,
                "country_id": env.ref("base.ec").id,
                "street": "Calle Inventada y Calle Falsa",
                "city": "Quito",
                "email": "proveedor@example.com",
            }
        )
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
        cls.tax_buy_15 = cls._purchase_tax("vat15", 15)
        cls.tax_buy_0 = cls._purchase_tax("zero_vat", 0)
        cls.wh_income = cls._wh_tax("withhold_income_purchase", ats="303")
        cls.wh_income_2 = cls._wh_tax("withhold_income_purchase", ats="307", amount=-3)
        cls.wh_vat30 = cls._wh_tax("withhold_vat_purchase", amount=-30)
        cls.wh_vat100 = cls._wh_tax("withhold_vat_purchase", amount=-100)
        cls._bill_number = 14

    @classmethod
    def _purchase_tax(cls, group_type, amount):
        tax = (
            cls.env["account.tax"]
            .with_context(active_test=False)
            .search(
                [
                    ("company_id", "=", cls.company.id),
                    ("type_tax_use", "=", "purchase"),
                    ("amount_type", "=", "percent"),
                    ("amount", "=", amount),
                    ("tax_group_id.l10n_ec_type", "=", group_type),
                ],
                limit=1,
            )
        )
        tax.active = True
        return tax

    @classmethod
    def _wh_tax(cls, group_type, ats=None, amount=None):
        domain = [
            ("company_id", "=", cls.company.id),
            ("tax_group_id.l10n_ec_type", "=", group_type),
        ]
        if ats:
            domain.append(("l10n_ec_code_ats", "=", ats))
        if amount is not None:
            domain.append(("amount", "=", amount))
        tax = (
            cls.env["account.tax"]
            .with_context(active_test=False)
            .search(domain, limit=1)
        )
        tax.active = True
        return tax

    def make_bill(self, lines=None, post=True, **values):
        """A vendor bill; ``lines``: dicts like the ones of ``make_invoice``."""
        lines = lines or [
            {"price_unit": 100.0, "quantity": 2, "tax_ids": self.tax_buy_15}
        ]
        type(self)._bill_number += 1
        commands = []
        for line in lines:
            line = dict(line)
            taxes = line.pop("tax_ids", self.tax_buy_15)
            commands.append(
                (
                    0,
                    0,
                    {
                        "product_id": self.product.id,
                        "name": line.pop("name", "Servicio de soporte"),
                        "tax_ids": [(6, 0, taxes.ids)],
                        **line,
                    },
                )
            )
        bill = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": self.supplier.id,
                "invoice_date": fields.Date.context_today(self.env["account.move"]),
                "l10n_latam_document_type_id": self.env.ref("l10n_ec.ec_dt_01").id,
                "l10n_latam_document_number": "002-001-%09d" % self._bill_number,
                "l10n_ec_sri_payment_id": self.env.ref("l10n_ec.P20").id,
                "invoice_line_ids": commands,
                **values,
            }
        )
        if post:
            bill.action_post()
        return bill

    def withhold(self, bill, income=None, vat=None, post_wizard=True, **values):
        """Run the wizard on ``bill`` (income/vat: taxes applied to every line)."""
        wizard = self.env["l10n_ec.sri.withhold.wizard"].create(
            dict({"move_id": bill.id}, **values)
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
        cls.purchase_journal = cls.company_data["default_journal_purchase"]
        cls.purchase_journal.write(
            {
                "l10n_ec_entity": "001",
                "l10n_ec_emission": "004",
                "l10n_ec_emission_address_id": cls.company.partner_id.id,
                "l10n_ec_sri_enabled": True,
            }
        )
        cls.person.write(
            {
                "name": "Persona de Prueba Tres",
                "street": "Calle Falsa 123",
                "city": "Ambato",
                "email": "maria@example.com",
            }
        )
        cls.doc_03 = cls.env.ref("l10n_ec.ec_dt_03")
        cls.doc_01 = cls.env.ref("l10n_ec.ec_dt_01")

    def make_settlement(self, lines=None, partner=None, post=True, **values):
        """A vendor bill of document type 03 (liquidación de compra)."""
        lines = lines or [
            {"price_unit": 80.0, "quantity": 2, "tax_ids": self.tax_buy_15}
        ]
        commands = []
        for line in lines:
            line = dict(line)
            taxes = line.pop("tax_ids", self.tax_buy_15)
            commands.append(
                (
                    0,
                    0,
                    {
                        "product_id": self.product.id,
                        "name": line.pop("name", "Servicio de limpieza"),
                        "tax_ids": [(6, 0, taxes.ids)],
                        **line,
                    },
                )
            )
        bill = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "journal_id": values.pop("journal_id", self.purchase_journal.id),
                "partner_id": (partner or self.person).id,
                "invoice_date": values.pop("invoice_date", "2026-10-12"),
                "l10n_latam_document_type_id": self.doc_03.id,
                "l10n_ec_sri_payment_id": self.env.ref("l10n_ec.P20").id,
                "invoice_line_ids": commands,
                **values,
            }
        )
        if post:
            bill.action_post()
        return bill
