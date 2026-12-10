from odoo import api, fields, models

DISPATCH_GUIDE = "06"
DISPATCH_XSD_VERSION = "1.1.0"


class SriDocument(models.Model):
    _inherit = "l10n_ec.sri.document"

    doc_type = fields.Selection(
        selection_add=[(DISPATCH_GUIDE, "Guía de remisión")],
        # A guía is a tax document: uninstalling the addon is refused while any exists
        # (documents are never deleted).
        ondelete={DISPATCH_GUIDE: "cascade"},
    )
    picking_id = fields.Many2one(
        "stock.picking", ondelete="restrict", index=True, copy=False
    )

    _sql_constraints = [
        (
            "picking_unique",
            "unique(picking_id)",
            "A delivery has at most one SRI document.",
        ),
        (
            "has_source",
            "CHECK(move_id IS NOT NULL OR picking_id IS NOT NULL)",
            "An SRI document needs the record it was issued from.",
        ),
    ]

    def _source(self):
        self.ensure_one()
        return self.picking_id or super()._source()

    @api.model
    def _xsd_versions(self):
        return {**super()._xsd_versions(), DISPATCH_GUIDE: DISPATCH_XSD_VERSION}

    @api.depends("picking_id.company_id")
    def _compute_company_id(self):  # pylint: disable=missing-return
        super()._compute_company_id()
        for document in self.filtered("picking_id"):
            document.company_id = document.picking_id.company_id
