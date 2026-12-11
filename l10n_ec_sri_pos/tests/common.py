"""Fixtures: an SRI-enabled point of sale in the Ecuadorian test company."""

from itertools import count

from odoo import fields
from odoo.addons.l10n_ec_sri.tests.common import SriFlowCommon
from odoo.addons.point_of_sale.tests.test_frontend import TestPointOfSaleHttpCommon

_uuids = count(1)


class PosSetup:
    """Builds the SRI point of sale on top of a SriFlowCommon test class."""

    @classmethod
    def setup_pos(cls, config=None):
        cls.env.user.group_ids += cls.env.ref("point_of_sale.group_pos_manager")
        cls.final_consumer = cls.env.ref("l10n_ec.ec_final_consumer")
        cls.cash_method = cls._payment_method("Cash", "default_journal_cash")
        cls.card_method = cls._payment_method("Card", "default_journal_bank")
        cls.pos_journal = cls.env["account.journal"].create(
            {
                "name": "Punto de venta",
                "code": "PDV",
                "type": "general",
                "company_id": cls.company.id,
            }
        )
        values = {
            "name": "Tienda",
            "journal_id": cls.pos_journal.id,
            "invoice_journal_id": cls.journal.id,
            "payment_method_ids": [(6, 0, (cls.cash_method | cls.card_method).ids)],
        }
        if config:
            config.write(values)
            cls.config = config
        else:
            cls.config = cls.env["pos.config"].create(values)
        cls.pos_product = cls.env["product.product"].create(
            {
                "name": "Cafe",
                "available_in_pos": True,
                "list_price": 10.0,
                "taxes_id": [(6, 0, cls.tax_15.ids)],
            }
        )

    @classmethod
    def _payment_method(cls, name, journal_key):
        return cls.env["pos.payment.method"].create(
            {
                "name": name,
                "journal_id": cls.company_data[journal_key].id,
                "receivable_account_id": cls.company_data[
                    "default_account_receivable"
                ].id,
            }
        )


class PosCommon(PosSetup, SriFlowCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_pos()

    def open_session(self, config=None):
        config = config or self.config
        for method in config.payment_method_ids:
            method.l10n_ec_sri_payment_id = method.l10n_ec_sri_payment_id or self.env[
                "l10n_ec.sri.payment"
            ].search([("code", "=", "19")])
        config.open_ui()
        session = config.current_session_id
        session.set_opening_control(0, None)
        return session

    def make_order(
        self, subtotal=40.0, partner=None, payments=None, session=None, **values
    ):
        """What the POS client sends for a paid order: one line of ``subtotal`` + IVA 15%."""
        session = session or self.config.current_session_id
        taxes = self.pos_product.taxes_id.filtered(
            lambda tax: tax.company_id == self.company
        )
        total = taxes.compute_all(subtotal, self.company.currency_id, 1)[
            "total_included"
        ]
        payments = payments or [(self.cash_method, total)]
        uuid = "0000%04d-0000-4000-8000-000000000000" % next(_uuids)
        order = {
            "uuid": uuid,
            "name": "Order %s" % uuid,
            "session_id": session.id,
            "user_id": self.env.uid,
            "partner_id": partner.id if partner else False,
            "pricelist_id": self.config.pricelist_id.id,
            "fiscal_position_id": False,
            "date_order": fields.Datetime.to_string(fields.Datetime.now()),
            "last_order_preparation_change": "{}",
            "amount_total": total,
            "amount_tax": total - subtotal,
            "amount_paid": sum(amount for _method, amount in payments),
            "amount_return": 0,
            "to_invoice": False,
            "lines": [
                (0, 0, {
                    "product_id": self.pos_product.id,
                    "price_unit": subtotal,
                    "qty": 1,
                    "price_subtotal": subtotal,
                    "price_subtotal_incl": total,
                    "tax_ids": [(6, 0, taxes.ids)],
                    "pack_lot_ids": [],
                })
            ],
            "payment_ids": [
                (0, 0, {
                    "amount": amount,
                    "name": fields.Datetime.to_string(fields.Datetime.now()),
                    "payment_method_id": method.id,
                })
                for method, amount in payments
            ],
            **values,
        }  # fmt: skip
        return order

    def sync(self, *orders):
        result = self.env["pos.order"].sync_from_ui(list(orders))
        return self.env["pos.order"].browse([row["id"] for row in result["pos.order"]])


class PosTourCommon(PosSetup, SriFlowCommon, TestPointOfSaleHttpCommon):
    """The point of sale of Odoo's own HTTP tests, switched to the SRI journal."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_pos(cls.main_pos_config)
        cls.card_method.l10n_ec_sri_payment_id = cls.env["l10n_ec.sri.payment"].search(
            [("code", "=", "19")]
        )
        # Odoo's "Need an invoice?" ticket QR, on: the SRI receipt must still hide it.
        cls.main_pos_config.company_id.point_of_sale_use_ticket_qr_code = True
        cls.env["res.partner"].create(
            {
                "name": "Cliente sin cedula",
                "country_id": cls.env.ref("base.ec").id,
            }
        )

    def start_pos_tour(self, tour_name, login="pos_user", **kwargs):
        self.start_tour(self._get_url(), tour_name, login=login, **kwargs)
