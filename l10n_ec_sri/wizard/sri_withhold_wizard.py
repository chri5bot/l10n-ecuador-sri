from decimal import Decimal

import psycopg2.errors
from odoo import api, fields, models
from odoo.exceptions import UserError
from sri_ec.catalogs import DEFAULT_SUPPORT_CODE, TaxCode
from sri_ec.documents import normalize_rate, withheld_amount

from ..models.account_move import SUPPORT_CODES
from ..tools import builder

# Digits of numAutDocSustento in the ficha técnica: 10, 37 or 49.
SUPPORT_AUTH_LENGTHS = (10, 37, 49)

WITHHOLD_GROUPS = ("withhold_income_purchase", "withhold_vat_purchase")


class SriWithholdWizard(models.TransientModel):
    _name = "l10n_ec.sri.withhold.wizard"
    _description = "Issue a Withholding (retención)"

    move_id = fields.Many2one(
        "account.move", string="Vendor Bill", required=True, readonly=True
    )
    company_id = fields.Many2one(related="move_id.company_id")
    partner_id = fields.Many2one(related="move_id.partner_id")
    currency_id = fields.Many2one(related="move_id.currency_id")
    date = fields.Date(
        string="Withholding Date", required=True, default=fields.Date.context_today
    )
    journal_id = fields.Many2one(
        "account.journal",
        string="Withholding Journal",
        required=True,
        domain="[('type', '=', 'general'), ('l10n_ec_sri_enabled', '=', True), "
        "('company_id', '=', company_id)]",
        help="Miscellaneous journal with SRI invoicing enabled. Its emission "
        "entity and point number the withholdings.",
    )
    support_code = fields.Selection(
        SUPPORT_CODES,
        string="Support Type",
        required=True,
        default=DEFAULT_SUPPORT_CODE,
    )
    support_auth = fields.Char(
        string="Supporting Authorization No.",
        size=49,
        help="Authorization number of the supplier's document (10, 37 or 49 digits).",
    )
    line_ids = fields.One2many(
        "l10n_ec.sri.withhold.wizard.line", "wizard_id", string="Bill Lines"
    )

    # --- defaults -------------------------------------------------------------

    @api.model
    def _check_bill(self, bill):
        if not bill or bill.move_type != "in_invoice" or bill.state != "posted":
            raise UserError(
                self.env._("Withholdings are issued from a posted vendor bill.")
            )
        if bill._l10n_ec_is_settlement() and bill.l10n_ec_sri_state != "authorized":
            raise UserError(
                self.env._(
                    "%s is a purchase settlement that the SRI has not authorized "
                    "yet. Issue its withholding once it is authorized.",
                    bill.display_name,
                )
            )
        if bill.company_id.sudo().country_code != "EC":
            raise UserError(
                self.env._("Withholdings are only issued for Ecuadorian companies.")
            )
        if bill.currency_id != bill.company_id.currency_id:
            raise UserError(
                self.env._(
                    "%(bill)s is in %(currency)s, not in the company currency. SRI "
                    "documents are issued in USD, so withholdings of foreign "
                    "currency bills are not supported.",
                    bill=bill.display_name,
                    currency=bill.currency_id.name,
                )
            )
        if bill.currency_id.compare_amounts(bill.amount_residual, 0) <= 0:
            raise UserError(
                self.env._(
                    "%s has no open payable amount: it is already paid. A "
                    "withholding settles part of the payable, so issue it before "
                    "paying the bill.",
                    bill.display_name,
                )
            )
        taxes = bill.invoice_line_ids.tax_ids
        if taxes.filtered(lambda t: t.tax_group_id.l10n_ec_type in WITHHOLD_GROUPS):
            raise UserError(
                self.env._(
                    "%s already applies withholding taxes in its lines, so its "
                    "payable is already reduced. Remove them to issue the electronic "
                    "withholding from here.",
                    bill.display_name,
                )
            )
        if bill.l10n_ec_withhold_count:
            raise UserError(
                self.env._(
                    "%s already has a withholding. Cancel it first if it was "
                    "rejected by the SRI.",
                    bill.display_name,
                )
            )

    @api.model
    def _default_journal(self, bill):
        journals = self.env["account.journal"]
        return journals.search(
            journals._l10n_ec_withhold_journal_domain(bill.company_id), limit=1
        )

    @api.model
    def _default_support_auth(self, bill):
        """Our own settlement is the supporting document: its authorization number."""
        if bill._l10n_ec_is_settlement():
            return bill.l10n_ec_sri_authorization_number or False
        return bill.l10n_ec_sri_bill_auth or False

    @api.model
    def _default_lines(self, bill):
        core_lines = builder.build_lines_by_id(bill)
        lines = []
        for line in bill.invoice_line_ids.browse(list(core_lines)):
            core = core_lines[line.id]
            vat = sum(
                (t.amount for t in core.taxes if t.code == TaxCode.IVA.value),
                Decimal("0.00"),
            )
            lines.append(
                (
                    0,
                    0,
                    {
                        "name": line.name or line.product_id.display_name,
                        "base": float(core.net),
                        "vat_amount": float(vat),
                    },
                )
            )
        return lines

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        bill = self.env["account.move"].browse(
            res.get("move_id") or self.env.context.get("default_move_id")
        )
        if bill:
            self._check_bill(bill)
            res.setdefault("move_id", bill.id)
            res["journal_id"] = self._default_journal(bill).id
            res["line_ids"] = self._default_lines(bill)
            res["support_auth"] = self._default_support_auth(bill)
            res["support_code"] = bill.l10n_ec_sri_support_code or DEFAULT_SUPPORT_CODE
        return res

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            bill = self.env["account.move"].browse(vals.get("move_id"))
            self._check_bill(bill)
            if not vals.get("journal_id"):
                vals["journal_id"] = self._default_journal(bill).id
            if "line_ids" not in vals:
                vals["line_ids"] = self._default_lines(bill)
            if "support_auth" not in vals:
                vals["support_auth"] = self._default_support_auth(bill)
            if "support_code" not in vals:
                vals["support_code"] = (
                    bill.l10n_ec_sri_support_code or DEFAULT_SUPPORT_CODE
                )
        return super().create(vals_list)

    # --- issue ----------------------------------------------------------------

    def _rows(self):
        """The retenciones to issue.

        Bases are added up per (kind, SRI code, percentage, tax account, account tags):
        taxes that post to different accounts stay in separate rows, so each credit
        line lands on the account of its own tax.
        """
        groups = {}
        for line in self.line_ids:
            for tax, base in (
                (line.income_tax_id, line.base),
                (line.vat_tax_id, line.vat_amount),
            ):
                if not tax or not base:
                    continue
                kind, code = builder.retention_code(tax)
                rate = normalize_rate(abs(tax.amount))
                repartition, account = self._tax_account(tax)
                key = (kind, code, rate, account.id, tuple(repartition.tag_ids.ids))
                row = groups.setdefault(
                    key,
                    {
                        "tax": tax,
                        "repartition": repartition,
                        "account": account,
                        "kind": kind,
                        "code": code,
                        "rate": rate,
                        "base": 0.0,
                    },
                )
                row["base"] += base
        rows = sorted(
            groups.values(),
            key=lambda r: (r["kind"], r["code"], r["rate"], r["account"].id),
        )
        for row in rows:
            base = builder.dec(row["base"])
            row["base"] = float(base)
            row["amount"] = float(withheld_amount(base, row["rate"]))
        return rows

    def _tax_account(self, tax):
        repartition = tax.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == "tax"
        )[:1]
        account = repartition.account_id or tax.tax_group_id.tax_payable_account_id
        if not account:
            raise UserError(
                self.env._("Tax %s has no account for the withheld amount.", tax.name)
            )
        return repartition, account

    def _move_vals(self, rows):
        bill = self.move_id
        payable = bill._l10n_ec_withhold_payable_lines()[:1]
        if not payable:
            raise UserError(self.env._("%s has no payable line.", bill.display_name))
        partner = bill.partner_id
        total = sum(row["amount"] for row in rows)
        lines = [
            (
                0,
                0,
                {
                    "account_id": payable.account_id.id,
                    "partner_id": partner.id,
                    "name": self.env._("Withholding of %s", bill.display_name),
                    "debit": total,
                    "credit": 0.0,
                },
            )
        ]
        for row in rows:
            repartition, account = row["repartition"], row["account"]
            label = row["tax"].description or row["tax"].name
            lines.append(
                (
                    0,
                    0,
                    {
                        "account_id": account.id,
                        "partner_id": partner.id,
                        "name": "%s - %s" % (label, bill.display_name),
                        "debit": 0.0,
                        "credit": row["amount"],
                        "tax_tag_ids": [(6, 0, repartition.tag_ids.ids)],
                    },
                )
            )
        return {
            "move_type": "entry",
            "journal_id": self.journal_id.id,
            "date": self.date,
            "partner_id": partner.id,
            "ref": self.env._("Withholding of %s", bill.display_name),
            "l10n_ec_withhold_origin_id": bill.id,
            "l10n_ec_sri_support_code": self.support_code,
            "l10n_ec_sri_support_auth": (self.support_auth or "").strip() or False,
            "line_ids": lines,
        }

    def _row_vals(self, rows, move):
        """Values of the SRI rows; created with sudo, billers only read them."""
        return [
            {
                "move_id": move.id,
                "sequence": sequence,
                "tax_id": row["tax"].id,
                "kind": row["kind"],
                "code": row["code"],
                "base": row["base"],
                "rate": float(row["rate"]),
            }
            for sequence, row in enumerate(rows, start=1)
        ]

    def _lock_bill(self):
        """Serialize the wizards of one bill and re-read it once the lock is ours."""
        bill = self.move_id
        # Read the name before locking: after a failed statement nothing may touch the
        # ORM until the savepoint has rolled back.
        name = bill.display_name
        try:
            # The savepoint keeps the transaction usable when the lock is busy, and
            # ``log_exceptions=False`` keeps that expected error out of the server log.
            with self.env.cr.savepoint():
                self.env.cr.execute(
                    "SELECT id FROM account_move WHERE id = %s FOR UPDATE NOWAIT",
                    (bill.id,),
                    log_exceptions=False,
                )
        except psycopg2.errors.LockNotAvailable:
            raise UserError(
                self.env._(
                    "%s is being withheld by another user. Try again in a moment.",
                    name,
                )
            ) from None
        bill.invalidate_recordset()

    def _check_support_auth(self):
        auth = (self.support_auth or "").strip()
        if auth and not (
            auth.isascii() and auth.isdigit() and len(auth) in SUPPORT_AUTH_LENGTHS
        ):
            raise UserError(
                self.env._(
                    "The supporting authorization number must have 10, 37 or 49 digits."
                )
            )

    def action_confirm(self):
        self.ensure_one()
        self._lock_bill()
        bill = self.move_id
        self._check_bill(bill)
        if not self.journal_id._l10n_ec_is_withhold_journal(self.company_id):
            raise UserError(
                self.env._(
                    "Choose a miscellaneous journal with SRI invoicing enabled "
                    "to issue the withholding."
                )
            )
        self._check_support_auth()
        bill._l10n_ec_sri_check_ready()
        rows = self._rows()
        if not rows:
            raise UserError(
                self.env._("Select at least one withholding tax (income tax or VAT).")
            )
        total = sum(row["amount"] for row in rows)
        if bill.currency_id.compare_amounts(bill.amount_residual, total) < 0:
            raise UserError(
                self.env._(
                    "%(bill)s has only %(residual)s open payable, less than the "
                    "%(total)s withheld.",
                    bill=bill.display_name,
                    residual=bill.amount_residual,
                    total=total,
                )
            )
        move = self.env["account.move"].create(self._move_vals(rows))
        self.env["l10n_ec.sri.withhold.line"].sudo().create(self._row_vals(rows, move))
        move.action_post()
        return {
            "type": "ir.actions.act_window",
            "name": move.display_name,
            "res_model": "account.move",
            "view_mode": "form",
            "res_id": move.id,
        }


class SriWithholdWizardLine(models.TransientModel):
    _name = "l10n_ec.sri.withhold.wizard.line"
    _description = "Withholding Wizard Line"

    wizard_id = fields.Many2one(
        "l10n_ec.sri.withhold.wizard", required=True, ondelete="cascade"
    )
    company_id = fields.Many2one(related="wizard_id.company_id")
    currency_id = fields.Many2one(related="wizard_id.currency_id")
    name = fields.Char(string="Description", readonly=True)
    base = fields.Monetary(currency_field="currency_id", readonly=True)
    vat_amount = fields.Monetary(
        string="VAT", currency_field="currency_id", readonly=True
    )
    income_tax_id = fields.Many2one(
        "account.tax",
        string="Income Tax Withholding",
        domain="[('company_id', '=', company_id), "
        "('tax_group_id.l10n_ec_type', '=', 'withhold_income_purchase')]",
    )
    vat_tax_id = fields.Many2one(
        "account.tax",
        string="VAT Withholding",
        domain="[('company_id', '=', company_id), "
        "('tax_group_id.l10n_ec_type', '=', 'withhold_vat_purchase')]",
    )
