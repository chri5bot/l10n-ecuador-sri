from odoo import models


class ReportRideDispatch(models.AbstractModel):
    _name = "report.l10n_ec_sri_stock.report_ride_dispatch"
    _description = "SRI RIDE report of a dispatch guide"

    def _get_report_values(self, docids, data=None):
        pickings = self.env["stock.picking"].browse(docids)
        return {
            "doc_ids": docids,
            "doc_model": "stock.picking",
            "docs": pickings,
            "rides": {picking.id: picking._l10n_ec_sri_ride() for picking in pickings},
        }
