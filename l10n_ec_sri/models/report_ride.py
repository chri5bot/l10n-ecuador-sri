from odoo import models


class ReportRide(models.AbstractModel):
    _name = "report.l10n_ec_sri.report_ride_document"
    _description = "SRI RIDE report"

    def _get_report_values(self, docids, data=None):
        moves = self.env["account.move"].browse(docids)
        return {
            "doc_ids": docids,
            "doc_model": "account.move",
            "docs": moves,
            "rides": {move.id: move._l10n_ec_sri_ride() for move in moves},
        }
