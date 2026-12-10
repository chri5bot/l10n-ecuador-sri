from odoo import _, api, fields, models

CLASSIFICATIONS = [
    ("fix_document", "Fix the document"),
    ("stop", "Needs human action"),
    ("retry_later", "Temporary SRI problem"),
    ("query_authorization", "Already registered: query"),
    ("warning", "Warning"),
]


class SriMessage(models.Model):
    _name = "l10n_ec.sri.message"
    _description = "SRI Message"
    _order = "id desc"

    document_id = fields.Many2one(
        "l10n_ec.sri.document", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="document_id.company_id", store=True)
    source = fields.Selection(
        [
            ("reception", "Reception"),
            ("authorization", "Authorization"),
            ("system", "System"),
        ],
        required=True,
    )
    identifier = fields.Char(
        help="SRI message identifier (technical sheet, section 11)."
    )
    message = fields.Char(help="Message text as returned by the SRI.")
    additional_info = fields.Text()
    type = fields.Selection(
        [("ERROR", "Error"), ("ADVERTENCIA", "Warning")], default="ERROR"
    )
    classification = fields.Selection(CLASSIFICATIONS)
    summary = fields.Char(help="Plain-English gloss of the SRI message.")
    current = fields.Boolean(
        default=True, help="Belongs to the latest answer of the SRI."
    )
    recommended_action = fields.Text(compute="_compute_recommended_action")

    @api.depends("classification")
    def _compute_recommended_action(self):
        texts = {
            "fix_document": _(
                "Correct the data of the document and send it again. It keeps the "
                "same access key and number."
            ),
            "stop": _(
                "This cannot be solved by sending again. Check the RUC, the "
                "establishment and the certificate with the SRI, or ask support."
            ),
            "retry_later": _(
                "The SRI had a temporary problem. The document will be sent "
                "again automatically."
            ),
            "query_authorization": _(
                "The SRI already has this document. Its authorization is queried "
                "automatically; do not send it again."
            ),
            "warning": _("Informational: no action is required."),
        }
        for message in self:
            message.recommended_action = texts.get(message.classification, "")
