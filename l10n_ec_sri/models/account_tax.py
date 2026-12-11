import logging
import re
from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import AccessError
from sri_ec.catalogs import INCOME_WITHHOLDING_RATES
from sri_ec.documents import normalize_rate
from sri_ec.taxmap import TaxMappingError, resolve_tax

_logger = logging.getLogger(__name__)

INCOME_WITHHOLDING_GROUP = "withhold_income_purchase"
# The rate a tax name quotes: "312 1.75% Transferencia de Bienes ..." (first one).
RATE_IN_NAME = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*%")


def _rate_label(rate):
    """2.00 -> "2", 1.75 -> "1.75": how the Ecuadorian chart writes a rate."""
    return format(normalize_rate(rate), "f").rstrip("0").rstrip(".")


class AccountTax(models.Model):
    _inherit = "account.tax"

    l10n_ec_sri_percentage_code = fields.Char(
        string="SRI Percentage Code",
        help="Overrides the SRI IVA code derived from the tax group. Use the "
        "codigoPorcentaje of Table 17, e.g. 6 = No objeto de IVA, 7 = Exento de IVA, "
        "8 = IVA diferenciado.",
    )
    l10n_ec_sri_ice_code = fields.Char(
        string="SRI ICE Code",
        size=4,
        help="Ecuador: ICE rate code (codigoPorcentaje, SRI Table 18) sent for taxes "
        "of the ICE tax group. Required for ICE taxes.",
    )

    # --- SRI code -> tax -----------------------------------------------------------

    @api.model
    def _l10n_ec_sri_find_tax(self, company, type_tax_use, code, percentage_code):
        """The tax of ``company`` the SRI would report as ``code`` / ``percentage_code``.

        The reverse of the tax map the builders use (``sri_ec.taxmap.resolve_tax``):
        the first tax (by sequence) of ``type_tax_use`` whose mapping gives that pair,
        or an empty recordset.
        """
        taxes = self.search(
            [
                ("company_id", "=", company.id),
                ("type_tax_use", "=", type_tax_use),
                ("amount_type", "in", ("percent", "fixed")),
            ],
            order="sequence, id",
        )
        for tax in taxes:
            try:
                resolved = resolve_tax(
                    tax.tax_group_id.l10n_ec_type,
                    tax.amount,
                    tax.amount_type,
                    percentage_override=tax.l10n_ec_sri_percentage_code,
                    ice_code=tax.l10n_ec_sri_ice_code,
                    name=tax.name,
                )
            except TaxMappingError:
                continue
            if (resolved.code, resolved.percentage_code) == (code, percentage_code):
                return tax
        return self.browse()

    # --- income withholding rates vs the SRI table ---------------------------------

    def _l10n_ec_sri_expected_rate(self):
        """The SRI rate of this income withholding tax, or None when not listed."""
        self.ensure_one()
        if self.tax_group_id.l10n_ec_type != INCOME_WITHHOLDING_GROUP:
            return None
        return INCOME_WITHHOLDING_RATES.get((self.l10n_ec_code_ats or "").strip())

    @api.model
    def _l10n_ec_sri_income_withholding_taxes(self, companies=None):
        """Income withholding taxes with a code of the SRI table (archived too)."""
        domain = [
            ("tax_group_id.l10n_ec_type", "=", INCOME_WITHHOLDING_GROUP),
            ("amount_type", "=", "percent"),
            ("l10n_ec_code_ats", "in", list(INCOME_WITHHOLDING_RATES)),
        ]
        if companies is not None:
            domain.append(("company_id", "in", companies.ids))
        return self.sudo().with_context(active_test=False).search(domain)

    @api.model
    def _l10n_ec_sri_stale_withholding_taxes(self, companies=None):
        """Income withholding taxes whose rate differs from the SRI table."""
        taxes = self._l10n_ec_sri_income_withholding_taxes(companies)
        return taxes.filtered(
            lambda tax: (
                normalize_rate(abs(tax.amount)) != tax._l10n_ec_sri_expected_rate()
            )
        )

    @staticmethod
    def _l10n_ec_sri_name_for_rate(name, rate):
        """``name`` with the first percentage it quotes replaced by ``rate``.

        Names without a percentage, or quoting the right one, come back unchanged.
        """
        match = RATE_IN_NAME.search(name or "")
        if not match:
            return name
        quoted = Decimal(match.group(1).replace(",", "."))
        if normalize_rate(quoted) == normalize_rate(rate):
            return name
        return name[: match.start()] + _rate_label(rate) + "%" + name[match.end() :]

    def _l10n_ec_sri_sync_names_with_rates(self):
        """Make the rate quoted in each tax name match the tax amount (every language)."""
        for tax in self:
            tax.flush_recordset(["name", "amount"])
            self.env.cr.execute("SELECT name FROM account_tax WHERE id = %s", [tax.id])
            names = self.env.cr.fetchone()[0]
            if not isinstance(names, dict):
                names = {self.env.lang or "en_US": names}
            for lang, text in names.items():
                renamed = self._l10n_ec_sri_name_for_rate(text, abs(tax.amount))
                if renamed != text:
                    tax.with_context(lang=lang).write({"name": renamed})
                    _logger.info(
                        "Withholding tax %s: name %r -> %r (%s)",
                        tax.id,
                        text,
                        renamed,
                        lang,
                    )

    def _l10n_ec_sri_taxes_in_use(self):
        """The subset of ``self`` referenced by posted entries or issued withholdings."""
        if not self:
            return self.browse()
        self.env["account.move.line"].flush_model(["tax_line_id", "tax_ids"])
        self.env["l10n_ec.sri.withhold.line"].flush_model(["tax_id", "move_id"])
        self.env.cr.execute(
            """
            SELECT t.id
              FROM account_tax t
             WHERE t.id IN %(ids)s
               AND (
                    EXISTS (
                        SELECT 1
                          FROM account_move_line l
                          JOIN account_move m ON m.id = l.move_id
                         WHERE m.state = 'posted' AND l.tax_line_id = t.id)
                 OR EXISTS (
                        SELECT 1
                          FROM account_move_line_account_tax_rel r
                          JOIN account_move_line l ON l.id = r.account_move_line_id
                          JOIN account_move m ON m.id = l.move_id
                         WHERE m.state = 'posted' AND r.account_tax_id = t.id)
                 OR EXISTS (
                        SELECT 1
                          FROM l10n_ec_sri_withhold_line w
                          JOIN account_move m ON m.id = w.move_id
                         WHERE m.state = 'posted' AND w.tax_id = t.id)
               )
            """,
            {"ids": tuple(self.ids)},
        )
        return self.browse([row[0] for row in self.env.cr.fetchall()])

    @api.model
    def _l10n_ec_sri_update_withholding_rates(self, companies=None):
        """Align the rate of the income withholding taxes with the SRI table.

        Only taxes never used on a posted entry are changed (nothing issued depends on
        their rate). Used taxes are left alone and returned for the accountant to
        archive and duplicate. Returns ``(updated, in_use)``.
        """
        stale = self._l10n_ec_sri_stale_withholding_taxes(companies)
        in_use = stale._l10n_ec_sri_taxes_in_use()
        updated = stale - in_use
        for tax in updated:
            expected = float(tax._l10n_ec_sri_expected_rate())
            old = tax.amount
            tax.write({"amount": -expected if old < 0 else expected})
            _logger.info(
                "Withholding tax %s (ATS %s, company %s): rate %s -> %s per the SRI "
                "table",
                tax.id,
                tax.l10n_ec_code_ats,
                tax.company_id.id,
                old,
                tax.amount,
            )
        # A name that still quotes a rate the tax no longer has (this update or an
        # earlier one) is a label, not history: keep it consistent with the amount.
        self._l10n_ec_sri_income_withholding_taxes(
            companies
        )._l10n_ec_sri_sync_names_with_rates()
        for tax in in_use:
            _logger.warning(
                "Withholding tax %s (ATS %s, company %s) is used on posted entries "
                "and its rate %s differs from the SRI table (%s): archive it and "
                "duplicate it with the new rate",
                tax.id,
                tax.l10n_ec_code_ats,
                tax.company_id.id,
                tax.amount,
                tax._l10n_ec_sri_expected_rate(),
            )
        return updated, in_use

    @api.model
    def action_l10n_ec_sri_update_withholding_rates(self):
        """Manager button: update the unused taxes and list the used ones."""
        if not self.env.user.has_group("l10n_ec_sri.group_sri_manager"):
            raise AccessError(
                self.env._("Only SRI managers can update the withholding rates.")
            )
        updated, in_use = self._l10n_ec_sri_update_withholding_rates(self.env.companies)
        if in_use:
            message = self.env._(
                "%(updated)s withholding tax(es) updated. %(used)s tax(es) are used "
                "on posted entries and were not changed: %(names)s. Archive each one "
                "and duplicate it with the SRI rate.",
                updated=len(updated),
                used=len(in_use),
                names=", ".join(
                    "%s (%s%%)" % (tax.display_name, tax._l10n_ec_sri_expected_rate())
                    for tax in in_use
                ),
            )
        elif updated:
            message = self.env._("%s withholding tax(es) updated.", len(updated))
        else:
            message = self.env._("The withholding rates already match the SRI table.")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Withholding rates"),
                "message": message,
                "type": "warning" if in_use else "success",
                "sticky": bool(in_use),
            },
        }
