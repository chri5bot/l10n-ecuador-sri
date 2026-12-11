from odoo import api, fields, models
from odoo.exceptions import ValidationError


class AccountJournal(models.Model):
    _inherit = "account.journal"

    l10n_ec_sri_enabled = fields.Boolean(
        string="Electronic Invoicing (SRI)",
        help="Customer invoices, credit notes and debit notes posted in this "
        "journal are signed and sent to the SRI. In a purchase journal, vendor "
        "bills of type Purchase Settlement (liquidación de compra) are signed and "
        "sent; other vendor bills are not. A dedicated miscellaneous "
        "journal with this option issues the withholdings (retenciones) of vendor "
        "bills, which are signed and sent too. Requires an active certificate.",
        copy=False,
    )

    @api.depends(
        "type", "country_code", "l10n_latam_use_documents", "l10n_ec_sri_enabled"
    )
    def _compute_l10n_ec_require_emission(self):  # pylint: disable=missing-return
        """Journals issuing withholdings or settlements also need their series."""
        super()._compute_l10n_ec_require_emission()
        for journal in self:
            if (
                journal.type in ("general", "purchase")
                and journal.country_code == "EC"
                and journal.l10n_ec_sri_enabled
            ):
                journal.l10n_ec_require_emission = True

    @api.constrains("type", "l10n_ec_sri_enabled", "l10n_ec_entity", "l10n_ec_emission")
    def _check_l10n_ec_sri_withhold_series(self):
        for journal in self.filtered(
            lambda j: j.type in ("general", "purchase") and j.l10n_ec_sri_enabled
        ):
            for value in (journal.l10n_ec_entity, journal.l10n_ec_emission):
                if not (value and value.isdigit() and len(value) == 3):
                    if journal.type == "purchase":
                        message = self.env._(
                            "Journal %s issues purchase settlements to the SRI: "
                            "set its emission entity and emission point "
                            "(3 digits each).",
                            journal.display_name,
                        )
                    else:
                        message = self.env._(
                            "Journal %s issues withholdings to the SRI: set its "
                            "emission entity and emission point (3 digits each).",
                            journal.display_name,
                        )
                    raise ValidationError(message)

    # --- withholding journals -------------------------------------------------------

    @api.model
    def _l10n_ec_withhold_journal_domain(self, company):
        """Search domain of the journals that can issue withholdings of ``company``."""
        return [
            ("type", "=", "general"),
            ("l10n_ec_sri_enabled", "=", True),
            ("company_id", "=", company.id),
        ]

    def _l10n_ec_is_withhold_journal(self, company=None):
        """True when this miscellaneous journal issues SRI withholdings."""
        self.ensure_one()
        return bool(
            self.type == "general"
            and self.l10n_ec_sri_enabled
            and (company is None or self.company_id == company)
        )

    @api.model
    def _l10n_ec_automatic_entry_journals(self, company):
        """Miscellaneous journals ``company`` posts automatic entries in.

        The exchange difference, cash basis and opening journals, and the journal Odoo
        picks for a plain entry: the first active miscellaneous journal of the company
        (``_search_default_journal`` takes the first by ``sequence, type, code``).
        """
        company = company.sudo()
        default = self.sudo().search(
            [("company_id", "=", company.id), ("type", "=", "general")], limit=1
        )
        return (
            company.currency_exchange_journal_id
            | company.tax_cash_basis_journal_id
            | company.account_opening_move_id.journal_id
            | default
        )

    def _l10n_ec_withhold_automatic_error(self):
        """The error of a withholding journal that takes automatic entries."""
        return ValidationError(
            self.env._(
                "Journal %s is used by the company for automatic entries "
                "(exchange differences, cash basis taxes, opening balance "
                "or as its default miscellaneous journal), which a "
                "withholding journal rejects. Create a dedicated "
                "Retenciones miscellaneous journal for the SRI "
                "withholdings instead.",
                self.display_name,
            )
        )

    @api.model
    def _l10n_ec_check_withhold_journals_not_automatic(self, companies):
        """No withholding journal of ``companies`` may receive automatic entries."""
        for company in companies:
            withholdings = self.sudo().search(
                self._l10n_ec_withhold_journal_domain(company)
            )
            if not withholdings:
                continue
            automatic = self._l10n_ec_automatic_entry_journals(company)
            for journal in withholdings & automatic:
                raise journal._l10n_ec_withhold_automatic_error()

    @api.constrains("type", "l10n_ec_sri_enabled")
    def _check_l10n_ec_sri_withhold_automatic(self):
        """A withholding journal rejects other entries, so it cannot take automatic ones."""
        self._l10n_ec_check_withhold_journals_not_automatic(
            self.filtered(lambda j: j._l10n_ec_is_withhold_journal()).company_id
        )

    # Other journals decide which journal Odoo picks for a plain entry: archiving the
    # first miscellaneous journal or renumbering or recoding any journal can make a
    # withholding journal the default, which no constraint on the withholding journal
    # itself would see.
    _L10N_EC_DEFAULT_JOURNAL_FIELDS = {
        "sequence",
        "code",
        "active",
        "type",
        "company_id",
    }

    def write(self, vals):
        companies = self.company_id
        result = super().write(vals)
        if self._L10N_EC_DEFAULT_JOURNAL_FIELDS & set(vals):
            self._l10n_ec_check_withhold_journals_not_automatic(
                companies | self.company_id
            )
        return result

    @api.constrains("type", "l10n_ec_sri_enabled")
    def _check_l10n_ec_sri_withhold_dedicated(self):
        """The series of a withholding journal is the SRI's: nothing else may use it."""
        moves = self.env["account.move"].sudo()
        for journal in self.filtered(lambda j: j._l10n_ec_is_withhold_journal()):
            foreign = moves.search(
                [
                    ("journal_id", "=", journal.id),
                    ("state", "=", "posted"),
                    ("l10n_ec_withhold_origin_id", "=", False),
                ],
                limit=1,
            )
            if foreign:
                raise ValidationError(
                    self.env._(
                        "Journal %(journal)s must be dedicated to withholdings to "
                        "issue them to the SRI, but it has posted entries that are "
                        "not withholdings (%(entry)s). Use another journal.",
                        journal=journal.display_name,
                        entry=foreign.display_name,
                    )
                )
