from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import UserError
from sri_ec.banks import (
    BankPaymentError,
    PaymentFileRequest,
    PaymentLine,
    payment_file_name,
    write_payment_file,
)

ID_TYPES = {"l10n_ec.ec_dni": "C", "l10n_ec.ec_ruc": "R", "l10n_ec.ec_passport": "P"}
ACCOUNT_TYPES = {"savings": "AHO", "checking": "CTE"}


class BankExportWizard(models.TransientModel):
    """Maps payments to ``sri_ec.banks`` lines and stores the file the core writes."""

    _name = "l10n_ec.bank.export.wizard"
    _description = "Export bank payment file"

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    payment_ids = fields.Many2many("account.payment", string="Payments")
    state = fields.Selection(
        [("draft", "Draft"), ("done", "Done")], default="draft", readonly=True
    )
    error_message = fields.Text(compute="_compute_messages")
    warning_message = fields.Text(compute="_compute_messages")
    attachment_id = fields.Many2one("ir.attachment", readonly=True)
    file_name = fields.Char(related="attachment_id.name")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ids = self.env.context.get("active_ids") or []
        # search, not browse: the record rules hide the payments of other companies.
        payments = self.env["account.payment"].search([("id", "in", ids)])
        self._check_selection(payments)
        res.update(payment_ids=payments.ids, company_id=payments[0].company_id.id)
        return res

    @api.model
    def _check_selection(self, payments):
        if not payments:
            raise UserError(self.env._("Select at least one payment."))
        if any(p.payment_type != "outbound" for p in payments):
            raise UserError(
                self.env._("Only outbound (supplier) payments can be exported.")
            )
        if len(payments.company_id) > 1 or len(payments.journal_id) > 1:
            raise UserError(
                self.env._(
                    "The payments must belong to the same company and the same journal."
                )
            )
        if any(p.state in ("draft", "canceled") for p in payments):
            raise UserError(
                self.env._("Draft or cancelled payments cannot be exported.")
            )
        if not payments.journal_id.bank_account_id.bank_id.l10n_ec_payment_format:
            raise UserError(
                self.env._(
                    "The bank of journal %s has no supported payment file format.",
                    payments.journal_id.display_name,
                )
            )

    def _ordered(self):
        # The model orders payments newest first; the file numbers them in creation order.
        return self.payment_ids.sorted("id")

    def _format(self):
        return (
            self.payment_ids.journal_id.bank_account_id.bank_id.l10n_ec_payment_format
        )

    def _lines(self):
        """The core lines plus the adapter's own errors, as ``(index, field, reason)``."""
        issuer = self.payment_ids.journal_id.bank_account_id.bank_id
        lines, errors = [], []
        for n, payment in enumerate(self._ordered(), 1):
            partner, account = payment.partner_id, payment.partner_bank_id
            id_type = next(
                (
                    code
                    for xmlid, code in ID_TYPES.items()
                    if partner.l10n_latam_identification_type_id == self.env.ref(xmlid)
                ),
                None,
            )
            if not account:
                errors.append(
                    (n, "partner_bank_id", self.env._("has no recipient bank account"))
                )
            elif not account.l10n_ec_account_type:
                errors.append(
                    (
                        n,
                        "account_type",
                        self.env._(
                            "bank account %s has no account type", account.acc_number
                        ),
                    )
                )
            if not id_type:
                errors.append(
                    (
                        n,
                        "id_type",
                        self.env._(
                            "partner %s has an unsupported identification type",
                            partner.name,
                        ),
                    )
                )
            same_bank = self._format() == "pichincha" and account.bank_id == issuer
            code = "" if same_bank else account.bank_id.l10n_ec_ifi_code
            if account and not same_bank and not code:
                errors.append(
                    (
                        n,
                        "bank_code",
                        self.env._(
                            "the bank of account %s has no financial institution code",
                            account.acc_number,
                        ),
                    )
                )
            if payment.currency_id.name != "USD":
                errors.append((n, "currency", self.env._("is not in USD")))
            lines.append(
                PaymentLine(
                    name=partner.name or "",
                    id_type=id_type or "",
                    id_number=partner.vat or "",
                    account_type=ACCOUNT_TYPES.get(account.l10n_ec_account_type, ""),
                    account_number=account.acc_number or "",
                    bank_code=code or "",
                    amount=Decimal(str(payment.amount)),
                    reference=payment.memo or payment.name or "",
                )
            )
        return lines, errors

    def _core_message(self, error):
        """The core's error in the user's language, from its stable code."""
        _ = self.env._
        label = {
            "account_number": self.env._("the account number"),
            "id_number": self.env._("the identification number"),
            "bank_code": self.env._("the financial institution code"),
        }.get(error.field, error.field)
        messages = {
            "not_digits": self.env._("%(field)s can only contain digits", field=label),
            "too_long": self.env._(
                "%(field)s is longer than %(limit)s digits",
                field=label,
                limit=error.limit,
            ),
            "amount_invalid": self.env._(
                "the amount must be positive with at most 2 decimals"
            ),
            "value_too_long": self.env._(
                "the amount is longer than %(limit)s digits", limit=error.limit
            ),
            "id_type_unknown": self.env._("the identification type is not supported"),
            "account_type_unknown": self.env._("the account type is not supported"),
            "bank_code_missing": self.env._(
                "the beneficiary's bank needs a financial institution code"
            ),
            "bank_code_invalid": self.env._(
                "the financial institution code must be at most %(limit)s digits",
                limit=error.limit,
            ),
            "name_empty": self.env._("the beneficiary name is empty"),
            "passport_invalid": self.env._(
                "the passport must be at most %(limit)s letters or digits",
                limit=error.limit,
            ),
        }
        return messages.get(error.code, error.reason)

    def _build(self):
        """Return ``(bytes or None, error strings)``: adapter and core errors together."""
        lines, errors = self._lines()
        seen = {(n, field) for n, field, _ in errors}
        data = None
        try:
            data = write_payment_file(
                PaymentFileRequest(
                    bank=self._format(),
                    lines=tuple(lines),
                    date=fields.Date.context_today(self),
                )
            )
        except BankPaymentError as exc:
            errors += [
                (e.line, e.field, self._core_message(e))
                for e in exc.errors
                if (e.line, e.field) not in seen
            ]
        names = self._ordered().mapped("name")
        messages = [
            "%s: %s" % (names[n - 1], reason) for n, _field, reason in sorted(errors)
        ]
        return (None if errors else data), messages

    @api.depends("payment_ids")
    def _compute_messages(self):
        for wizard in self:
            wizard.error_message = (
                "\n".join(wizard._build()[1]) if wizard.payment_ids else False
            )
            done = wizard.payment_ids.filtered("l10n_ec_bank_export_date")
            wizard.warning_message = (
                self.env._(
                    "Exported before: %s. Exporting again is allowed.",
                    ", ".join(done.mapped("name")),
                )
                if done
                else False
            )

    def action_export(self):
        self.ensure_one()
        self._check_selection(self.payment_ids)
        data, messages = self._build()
        if messages:
            raise UserError("\n".join(messages))
        today = fields.Date.context_today(self)
        company = self.payment_ids.company_id
        prefix = payment_file_name(self._format(), today, 0)[: -len("00.txt")]
        sequence = self.env["l10n_ec.bank.export.sequence"].next_number(company, prefix)
        attachment = self.env["ir.attachment"].create(
            {
                "name": payment_file_name(self._format(), today, sequence),
                "raw": data,
                "mimetype": "text/plain",
                "res_model": "account.payment",
                "res_id": self._ordered()[0].id,
                "company_id": company.id,
            }
        )
        self.payment_ids.write(
            {
                "l10n_ec_bank_export_date": today,
                "l10n_ec_bank_attachment_id": attachment.id,
            }
        )
        self.write({"state": "done", "attachment_id": attachment.id})
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_download(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%d?download=true" % self.attachment_id.id,
            "target": "self",
        }
