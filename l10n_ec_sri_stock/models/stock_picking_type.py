import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class StockPickingType(models.Model):
    _inherit = "stock.picking.type"

    l10n_ec_sri_dispatch_enabled = fields.Boolean(
        string="Dispatch Guide (SRI)",
        copy=False,
        help="Validated deliveries of this operation type can be issued to the SRI as "
        "a guía de remisión, numbered by the emission point set here. Requires an "
        "active certificate.",
    )
    l10n_ec_sri_entity = fields.Char(
        string="Dispatch Entity",
        size=3,
        copy=False,
        help="Establishment (3 digits) of the dispatch guide series.",
    )
    l10n_ec_sri_emission = fields.Char(
        string="Dispatch Emission Point",
        size=3,
        copy=False,
        help="Emission point (3 digits) of the dispatch guide series.",
    )
    l10n_ec_sri_last_sequential = fields.Integer(
        string="Last Dispatch Guide Number",
        copy=False,
        default=0,
        help="Sequential of the last guía issued from this series: the next one is "
        "this number plus one. Raise it to continue a series already used outside "
        "Odoo; it cannot go below a number already issued here.",
    )

    # --- configuration -------------------------------------------------------------

    @api.constrains(
        "l10n_ec_sri_dispatch_enabled",
        "l10n_ec_sri_entity",
        "l10n_ec_sri_emission",
        "code",
        "company_id",
    )
    def _check_l10n_ec_sri_series(self):
        for picking_type in self.filtered("l10n_ec_sri_dispatch_enabled"):
            if picking_type.code != "outgoing":
                raise ValidationError(
                    self.env._(
                        "Operation type %s is not a delivery: only delivery operation "
                        "types issue dispatch guides.",
                        picking_type.display_name,
                    )
                )
            for value in (
                picking_type.l10n_ec_sri_entity,
                picking_type.l10n_ec_sri_emission,
            ):
                if not (value and re.fullmatch(r"[0-9]{3}", value)):
                    raise ValidationError(
                        self.env._(
                            "Operation type %s issues dispatch guides to the SRI: set "
                            "its entity and emission point (3 digits each).",
                            picking_type.display_name,
                        )
                    )
            twin = self.sudo().search(
                [
                    ("id", "!=", picking_type.id),
                    ("company_id", "=", picking_type.company_id.id),
                    ("l10n_ec_sri_dispatch_enabled", "=", True),
                    ("l10n_ec_sri_entity", "=", picking_type.l10n_ec_sri_entity),
                    ("l10n_ec_sri_emission", "=", picking_type.l10n_ec_sri_emission),
                ],
                limit=1,
            )
            if twin:
                raise ValidationError(
                    self.env._(
                        "The emission point %(entity)s-%(emission)s is already used "
                        "by %(other)s: every operation type needs a series of its own.",
                        entity=picking_type.l10n_ec_sri_entity,
                        emission=picking_type.l10n_ec_sri_emission,
                        other=twin.display_name,
                    )
                )

    def _l10n_ec_sri_last_issued(self):
        """The highest sequential issued from this series (0 when none)."""
        self.ensure_one()
        picking = (
            self.env["stock.picking"]
            .sudo()
            .search(
                [
                    ("picking_type_id", "=", self.id),
                    ("l10n_ec_sri_dispatch_number", "!=", False),
                ],
                order="l10n_ec_sri_dispatch_number desc",
                limit=1,
            )
        )
        return int(picking.l10n_ec_sri_dispatch_number[-9:]) if picking else 0

    def write(self, vals):
        series = ("l10n_ec_sri_entity", "l10n_ec_sri_emission")
        if any(name in vals for name in series):
            for picking_type in self:
                changed = any(
                    name in vals and vals[name] != picking_type[name] for name in series
                )
                if changed and picking_type._l10n_ec_sri_last_issued():
                    raise ValidationError(
                        self.env._(
                            "Operation type %s already issued dispatch guides: its "
                            "series cannot change, or the numbering would restart.",
                            picking_type.display_name,
                        )
                    )
        if "l10n_ec_sri_last_sequential" in vals:
            for picking_type in self:
                if (
                    vals["l10n_ec_sri_last_sequential"]
                    < picking_type._l10n_ec_sri_last_issued()
                ):
                    raise ValidationError(
                        self.env._(
                            "The last number cannot be lower than the guide already "
                            "issued from %(type)s (%(last)s).",
                            type=picking_type.display_name,
                            last=picking_type._l10n_ec_sri_last_issued(),
                        )
                    )
        return super().write(vals)

    # --- numbering ------------------------------------------------------------------

    def _l10n_ec_sri_next_number(self):
        """The next ``001-005-000000001``: the counter is locked until the transaction
        ends, so two issuers never get the same number, and a guide refused after this
        call rolls the counter back with it (a number is never burnt)."""
        self.ensure_one()
        self.flush_recordset(["l10n_ec_sri_last_sequential"])
        self.env.cr.execute(
            "SELECT l10n_ec_sri_last_sequential FROM stock_picking_type "
            "WHERE id = %s FOR UPDATE",
            (self.id,),
        )
        number = (self.env.cr.fetchone()[0] or 0) + 1
        self.env.cr.execute(
            "UPDATE stock_picking_type SET l10n_ec_sri_last_sequential = %s "
            "WHERE id = %s",
            (number, self.id),
        )
        self.invalidate_recordset(["l10n_ec_sri_last_sequential"])
        return "%s-%s-%09d" % (
            self.l10n_ec_sri_entity,
            self.l10n_ec_sri_emission,
            number,
        )
