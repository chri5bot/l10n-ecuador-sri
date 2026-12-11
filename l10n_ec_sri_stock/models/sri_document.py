from odoo import api, fields, models
from sri_ec.xml import build_dispatch_guide

DISPATCH_GUIDE = "06"
DISPATCH_XSD_VERSION = "1.1.0"


class SriDocument(models.Model):
    _inherit = "l10n_ec.sri.document"

    doc_type = fields.Selection(
        selection_add=[(DISPATCH_GUIDE, "Dispatch Guide")],
        # A guía is a tax document: uninstalling the addon is refused while any exists
        # (documents cannot be deleted).
        ondelete={DISPATCH_GUIDE: "cascade"},
    )
    picking_id = fields.Many2one(
        "stock.picking", ondelete="restrict", index=True, copy=False
    )

    _picking_unique = models.Constraint(
        "UNIQUE(picking_id)", "A document can only be sent to the SRI once."
    )
    _has_source = models.Constraint(
        "CHECK(move_id IS NOT NULL OR picking_id IS NOT NULL)",
        "An SRI document needs the record it was issued from.",
    )

    def _source(self):
        self.ensure_one()
        return self.picking_id or super()._source()

    @api.model
    def _builders(self):
        builders = dict(super()._builders())
        builders[DISPATCH_GUIDE] = (build_dispatch_guide, DISPATCH_XSD_VERSION)
        return builders

    @api.depends("picking_id.company_id")
    def _compute_company_id(self):  # pylint: disable=missing-return
        super()._compute_company_id()
        for document in self.filtered("picking_id"):
            document.company_id = document.picking_id.company_id
