from odoo import fields, models
from odoo.addons.l10n_ec.models.res_partner import verify_final_consumer
from odoo.exceptions import UserError
from sri_ec.catalogs import CONSUMIDOR_FINAL_MAX_TOTAL

REFUND_REASON = "Devolución en punto de venta"


class PosOrder(models.Model):
    _inherit = "pos.order"

    l10n_ec_sri_number = fields.Char(
        related="account_move.l10n_latam_document_number", string="Invoice Number"
    )
    l10n_ec_sri_state = fields.Selection(
        related="account_move.l10n_ec_sri_state", string="SRI Status"
    )
    l10n_ec_sri_access_key = fields.Char(
        related="account_move.l10n_ec_sri_access_key", string="Access Key"
    )
    l10n_ec_sri_environment = fields.Selection(
        related="account_move.l10n_ec_sri_document_id.environment",
        string="SRI Environment",
    )

    def _process_saved_order(self, draft):
        """On an SRI point of sale a paid order is always invoiced: whatever the client
        sent, the invoice (and so the SRI document) is created with it, or the order is
        not stored at all."""
        self.ensure_one()
        if (
            not draft
            and self.state != "cancel"
            and self.config_id._l10n_ec_sri_enabled()
        ):
            self._l10n_ec_sri_prepare()
        return super()._process_saved_order(draft)

    def _l10n_ec_sri_prepare(self):
        self.refunded_order_id._l10n_ec_check_refundable()
        self._l10n_ec_check_not_mixed()
        if not self.partner_id:
            self.partner_id = self.env.ref("l10n_ec.ec_final_consumer")
        self._l10n_ec_check_customer()
        self.to_invoice = True

    def _l10n_ec_check_not_mixed(self):
        """An SRI voucher is either an invoice or a credit note, never both."""
        quantities = self.lines.mapped("qty")
        if any(qty > 0 for qty in quantities) and any(qty < 0 for qty in quantities):
            raise UserError(
                self.env._(
                    "An order cannot mix returns and new products. Record the return "
                    "and the new sale separately."
                )
            )

    def _l10n_ec_check_customer(self):
        partner = self.partner_id
        if not partner.vat:
            raise UserError(
                self.env._(
                    "This customer needs a cédula, RUC or passport for the invoice."
                )
            )
        if (
            verify_final_consumer(partner.vat)
            and self.currency_id.compare_amounts(
                self.amount_total, float(CONSUMIDOR_FINAL_MAX_TOTAL)
            )
            > 0
        ):
            raise UserError(
                self.env._(
                    "Sales to consumidor final cannot exceed USD 50. Identify the "
                    "customer with a cédula, RUC or passport."
                )
            )

    def _prepare_invoice_vals(self):
        vals = super()._prepare_invoice_vals()
        if self.config_id._l10n_ec_sri_enabled() and len(self) == 1:
            method = self._l10n_ec_main_payment_method()
            if method.l10n_ec_sri_payment_id:
                vals["l10n_ec_sri_payment_id"] = method.l10n_ec_sri_payment_id.id
            if vals.get("reversed_entry_id"):
                vals["ref"] = REFUND_REASON
        return vals

    def _l10n_ec_main_payment_method(self):
        """The payment method that moved the most money, net of the change given back
        (a negative payment of the cash method), compared by absolute value so a refund
        takes the method that gave back the most; the first payment wins a tie."""
        paid = {}
        for payment in self.payment_ids.sorted("id"):
            method = payment.payment_method_id
            paid[method] = paid.get(method, 0.0) + payment.amount
        currency = self.currency_id
        best = self.env["pos.payment.method"]
        for method, amount in paid.items():
            if not best or currency.compare_amounts(abs(amount), abs(paid[best])) > 0:
                best = method
        return best

    def _l10n_ec_check_refundable(self):
        """Since 2026 the SRI accepts no credit note on an invoice to consumidor final."""
        for order in self:
            partner = (order.account_move or order).partner_id
            if (
                order.config_id._l10n_ec_sri_enabled()
                and partner.vat
                and verify_final_consumer(partner.vat)
            ):
                raise UserError(
                    self.env._(
                        "Since 2026 the SRI does not allow voiding or issuing credit "
                        "notes on invoices to consumidor final."
                    )
                )

    def _refund(self):
        self._l10n_ec_check_refundable()
        return super()._refund()
