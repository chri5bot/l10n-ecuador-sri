from odoo import api, fields, models


class BankExportSequence(models.Model):
    """The last file number written per company, bank and day."""

    _name = "l10n_ec.bank.export.sequence"
    _description = "Bank payment file numbers"

    company_id = fields.Many2one("res.company", required=True, ondelete="cascade")
    prefix = fields.Char(required=True)
    last = fields.Integer(required=True, default=0)

    _company_prefix_unique = models.Constraint(
        "UNIQUE(company_id, prefix)", "One file counter per company, bank and day."
    )

    @api.model
    def next_number(self, company, prefix):
        # One upsert: two concurrent exports collide on the row and Postgres makes the
        # later one fail with a serialization error, which Odoo retries.
        self.env.cr.execute(
            """
            INSERT INTO l10n_ec_bank_export_sequence (company_id, prefix, last)
            VALUES (%s, %s, 1)
            ON CONFLICT (company_id, prefix)
            DO UPDATE SET last = l10n_ec_bank_export_sequence.last + 1
            RETURNING last
            """,
            [company.id, prefix],
        )
        return self.env.cr.fetchone()[0]
