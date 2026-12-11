from odoo import fields, models

CLASSIFICATIONS = [
    ("fix_document", "Fix the document and retry"),
    ("stop", "Needs action outside Odoo"),
    ("retry_later", "Temporary SRI problem"),
    ("query_authorization", "Already at the SRI: query"),
    ("warning", "Warning"),
]


class SriMessage(models.Model):
    _name = "l10n_ec.sri.message"
    _description = "SRI Message"
    _order = "id desc"

    document_id = fields.Many2one(
        "l10n_ec.sri.document", required=True, ondelete="cascade", index=True
    )
    batch = fields.Integer(help="Which SRI answer brought this message.")
    stage = fields.Selection(
        [("reception", "Reception"), ("authorization", "Authorization")]
    )
    identifier = fields.Char(required=True)
    message = fields.Char()
    additional_info = fields.Text()
    type = fields.Selection(
        [("ERROR", "Error"), ("ADVERTENCIA", "Warning")], default="ERROR"
    )
    classification = fields.Selection(CLASSIFICATIONS)
    summary = fields.Char(help="English gloss of the SRI catalog entry.")
    is_current = fields.Boolean(compute="_compute_is_current")

    def _compute_is_current(self):
        for message in self:
            message.is_current = message.batch == message.document_id.answer_batch
