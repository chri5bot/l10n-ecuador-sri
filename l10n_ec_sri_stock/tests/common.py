"""Fixtures: an SRI-enabled company with a delivery operation type and a carrier."""

from odoo import fields
from odoo.addons.l10n_ec_sri.tests.common import SriFlowCommon


class DispatchCommon(SriFlowCommon):
    """Adds a warehouse whose delivery type issues guías (001-005), a carrier and a
    consumable product (it needs no stock on hand)."""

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
        cls.product.detailed_type = "consu"
        cls.carrier = env["res.partner"].create(
            {
                "name": "Juan Perez",
                "country_id": env.ref("base.ec").id,
                "l10n_latam_identification_type_id": env.ref("l10n_ec.ec_dni").id,
                "vat": "1700000019",
            }
        )
        cls.today = fields.Date.context_today(env["stock.picking"])
        cls.customer_location = env.ref("stock.stock_location_customers")

    @classmethod
    def make_delivery(
        cls, partner=None, quantity=2.0, qty_done=None, validate=True, **values
    ):
        """An outgoing picking of ``quantity`` units, validated (done) by default."""
        picking = cls.env["stock.picking"].create(
            {
                "picking_type_id": cls.out_type.id,
                "partner_id": (partner or cls.buyer).id,
                "location_id": cls.out_type.default_location_src_id.id,
                "location_dest_id": cls.customer_location.id,
                "move_ids": [
                    (
                        0,
                        0,
                        {
                            "name": "Laptop 14",
                            "product_id": cls.product.id,
                            "product_uom_qty": quantity,
                            "product_uom": cls.product.uom_id.id,
                            "location_id": cls.out_type.default_location_src_id.id,
                            "location_dest_id": cls.customer_location.id,
                        },
                    )
                ],
                **values,
            }
        )
        if validate:
            cls.validate(picking, qty_done)
        return picking

    @classmethod
    def validate(cls, picking, quantity=None):
        picking.action_confirm()
        for move in picking.move_ids:
            move.quantity_done = move.product_uom_qty if quantity is None else quantity
        picking.with_context(
            skip_immediate=True, skip_backorder=True, skip_sms=True
        ).button_validate()
        assert picking.state == "done", picking.state

    @classmethod
    def transport(cls, **overrides):
        """Transport data of a guía: carrier, plate and dates (starting today)."""
        values = {
            "l10n_ec_sri_carrier_id": cls.carrier.id,
            "l10n_ec_sri_plate": "PBA-1234",
            "l10n_ec_sri_transport_start": cls.today,
            "l10n_ec_sri_transport_end": fields.Date.add(cls.today, days=1),
        }
        values.update(overrides)
        return values

    @classmethod
    def make_guide(cls, **overrides):
        """A delivery with its transport data and the guía signed (not yet sent)."""
        picking = cls.make_delivery(**cls.transport(**overrides))
        picking.action_l10n_ec_sri_issue_dispatch()
        return picking
