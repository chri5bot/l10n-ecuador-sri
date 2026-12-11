"""Fixtures: an SRI-enabled company with a delivery operation type and a carrier."""

from odoo import fields
from odoo.addons.l10n_ec_sri.tests.common import SriFlowCommon


class DispatchCommon(SriFlowCommon):
    """Adds a warehouse whose delivery type issues guías (001-005), a carrier and a
    storable-free product (consumables need no stock on hand)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.warehouse = env["stock.warehouse"].search(
            [("company_id", "=", cls.company.id)], limit=1
        ) or env["stock.warehouse"].create(
            {"name": "Bodega Quito", "code": "BQ", "company_id": cls.company.id}
        )
        cls.warehouse.partner_id = env["res.partner"].create(
            {
                "name": "Bodega Quito",
                "street": "Calle Falsa S12-34",
                "city": "Quito",
                "country_id": env.ref("base.ec").id,
            }
        )
        cls.out_type = cls.warehouse.out_type_id
        cls.out_type.write(
            {
                "l10n_ec_sri_dispatch_enabled": True,
                "l10n_ec_sri_entity": "001",
                "l10n_ec_sri_emission": "005",
            }
        )
        cls.product.type = "consu"
        cls.carrier = cls.person  # a cédula holder: "Juan Perez" 1700000019
        cls.today = fields.Date.context_today(env["stock.picking"])
        cls.customer_location = env.ref("stock.stock_location_customers")

    def make_delivery(
        self, partner=None, quantity=2.0, qty_done=None, validate=True, **values
    ):
        """An outgoing picking of ``quantity`` units, validated (done) by default."""
        picking = self.env["stock.picking"].create(
            {
                "picking_type_id": self.out_type.id,
                "partner_id": (partner or self.buyer).id,
                "location_id": self.out_type.default_location_src_id.id,
                "location_dest_id": self.customer_location.id,
                "move_ids": [
                    (
                        0,
                        0,
                        {
                            "product_id": self.product.id,
                            "product_uom_qty": quantity,
                            "location_id": self.out_type.default_location_src_id.id,
                            "location_dest_id": self.customer_location.id,
                        },
                    )
                ],
                **values,
            }
        )
        if validate:
            self.validate(picking, qty_done)
        return picking

    def validate(self, picking, quantity=None):
        picking.action_confirm()
        for move in picking.move_ids:
            move.write(
                {
                    "quantity": move.product_uom_qty if quantity is None else quantity,
                    "picked": True,
                }
            )
        picking.with_context(
            skip_sanity_check=True, skip_immediate=True, skip_backorder=True
        ).button_validate()
        self.assertEqual(picking.state, "done")

    def transport(self, **overrides):
        """Transport data of a guía: carrier, plate and dates (starting today)."""
        values = {
            "l10n_ec_sri_carrier_id": self.carrier.id,
            "l10n_ec_sri_plate": "PBA-1234",
            "l10n_ec_sri_transport_start": self.today,
            "l10n_ec_sri_transport_end": fields.Date.add(self.today, days=1),
        }
        values.update(overrides)
        return values

    def make_guide(self, **overrides):
        """A delivery with its transport data and the guía signed (not yet sent)."""
        picking = self.make_delivery(**self.transport(**overrides))
        picking.action_l10n_ec_sri_issue_dispatch()
        return picking
