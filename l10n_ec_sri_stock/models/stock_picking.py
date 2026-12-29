from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..tools import builder

# Fields that make up the document: frozen once the SRI received it.
LOCKED_FIELDS = {
    "partner_id",
    "l10n_ec_sri_carrier_id",
    "l10n_ec_sri_plate",
    "l10n_ec_sri_transport_start",
    "l10n_ec_sri_transport_end",
    "l10n_ec_sri_transfer_reason",
    "l10n_ec_sri_route",
    "l10n_ec_sri_support_move_id",
}
EDITABLE_STATES = ("rejected", "not_authorized")


class StockPicking(models.Model):
    _inherit = "stock.picking"

    l10n_ec_sri_dispatch_enabled = fields.Boolean(
        related="picking_type_id.l10n_ec_sri_dispatch_enabled", string="Dispatch Guide"
    )
    # Transport data of the guía, filled by the warehouse before issuing it.
    l10n_ec_sri_carrier_id = fields.Many2one(
        "res.partner",
        string="Carrier",
        copy=False,
        help="Transportista: a partner with a RUC, cédula or passport.",
    )
    l10n_ec_sri_plate = fields.Char(string="Vehicle Plate", size=20, copy=False)
    l10n_ec_sri_transport_start = fields.Date(string="Transport Start", copy=False)
    l10n_ec_sri_transport_end = fields.Date(string="Transport End", copy=False)
    l10n_ec_sri_transfer_reason = fields.Char(
        string="Transfer Reason",
        default="Venta",
        copy=False,
        help="Motivo de traslado printed on the guide (venta, consignación, "
        "devolución, transformación...).",
    )
    l10n_ec_sri_route = fields.Char(string="Route", copy=False)
    l10n_ec_sri_support_move_id = fields.Many2one(
        "account.move",
        string="Supporting Invoice",
        compute="_compute_l10n_ec_sri_support_move_id",
        store=True,
        readonly=False,
        copy=False,
        domain="[('move_type', '=', 'out_invoice'), ('state', '=', 'posted')]",
        help="Invoice that supports the transfer. It is proposed from the origin of "
        "the delivery (the sales order the invoice was issued from).",
    )
    # What the SRI document was issued with; set once, never renumbered.
    l10n_ec_sri_dispatch_number = fields.Char(
        string="Dispatch Guide No.", copy=False, readonly=True, index=True
    )
    l10n_ec_sri_dispatch_date = fields.Date(
        string="Dispatch Guide Date", copy=False, readonly=True
    )
    l10n_ec_sri_document_id = fields.Many2one(
        "l10n_ec.sri.document",
        string="SRI Document",
        copy=False,
        readonly=True,
        index=True,
    )
    l10n_ec_sri_state = fields.Selection(
        related="l10n_ec_sri_document_id.state",
        string="SRI Status",
        store=True,
        index=True,
    )
    l10n_ec_sri_access_key = fields.Char(
        related="l10n_ec_sri_document_id.access_key", string="Access Key", store=True
    )
    l10n_ec_sri_authorization_number = fields.Char(
        related="l10n_ec_sri_document_id.authorization_number",
        string="Authorization Number",
    )
    l10n_ec_sri_authorization_date = fields.Datetime(
        related="l10n_ec_sri_document_id.authorization_date",
        string="Authorization Date",
    )
    l10n_ec_sri_ride_state = fields.Selection(
        related="l10n_ec_sri_document_id.ride_state", string="RIDE Status"
    )
    l10n_ec_sri_message_ids = fields.One2many(
        related="l10n_ec_sri_document_id.sri_message_ids", string="SRI Messages"
    )
    l10n_ec_sri_error_help = fields.Html(
        string="SRI Errors", compute="_compute_l10n_ec_sri_error_help", sanitize=False
    )
    l10n_ec_sri_dispatch_locked = fields.Boolean(
        string="Dispatch Guide Locked",
        compute="_compute_l10n_ec_sri_dispatch_locked",
        help="The SRI received the guide: its data can no longer change.",
    )

    # --- computes ------------------------------------------------------------------

    @api.depends("l10n_ec_sri_document_id.state")
    def _compute_l10n_ec_sri_dispatch_locked(self):
        for picking in self:
            document = picking.l10n_ec_sri_document_id.sudo()
            picking.l10n_ec_sri_dispatch_locked = bool(
                document and document.state not in EDITABLE_STATES
            )

    @api.depends(
        "l10n_ec_sri_document_id.state",
        "l10n_ec_sri_document_id.answer_batch",
        "l10n_ec_sri_document_id.sri_message_ids",
    )
    def _compute_l10n_ec_sri_error_help(self):
        for picking in self:
            document = picking.l10n_ec_sri_document_id.sudo()
            if document and document.state in ("rejected", "not_authorized", "pending"):
                picking.l10n_ec_sri_error_help = document._error_html()
            else:
                picking.l10n_ec_sri_error_help = False

    @api.depends(
        "origin",
        "partner_id",
        "company_id",
        "picking_type_id.l10n_ec_sri_dispatch_enabled",
    )
    def _compute_l10n_ec_sri_support_move_id(self):
        """Propose the invoice of the origin; never replace one already chosen.

        Any trigger (the dispatch flag of the type among them) recomputes many
        deliveries at once, so a value that still belongs to the delivery's company
        and customer is kept: it may have been set by hand.
        """
        pending = self.browse()
        for picking in self:
            invoice = picking.l10n_ec_sri_support_move_id
            if picking.l10n_ec_sri_document_id or (
                invoice
                and invoice.sudo().company_id == picking.company_id
                and invoice.sudo().commercial_partner_id
                == picking.partner_id.commercial_partner_id
            ):
                continue
            picking.l10n_ec_sri_support_move_id = False
            # Only the deliveries that issue a guía look for an invoice: the others
            # (every other operation type of the database) cost nothing.
            if picking.l10n_ec_sri_dispatch_enabled:
                pending |= picking
        for picking_id, invoice in pending._l10n_ec_sri_default_supports().items():
            self.browse(picking_id).l10n_ec_sri_support_move_id = invoice

    def _l10n_ec_sri_default_supports(self):
        """``{picking id: invoice}`` for the deliveries that have exactly one posted
        customer invoice issued from their origin, to their customer, by their company.

        One search for the whole recordset, matched back in Python, so a large batch
        costs the same as a single delivery.
        """
        pickings = self.filtered(lambda p: p.origin and p.partner_id)
        if not pickings:
            return {}
        invoices = (
            self.env["account.move"]
            .sudo()
            .search(
                [
                    ("move_type", "=", "out_invoice"),
                    ("state", "=", "posted"),
                    ("l10n_latam_document_type_id.code", "=", "01"),
                    ("company_id", "in", pickings.company_id.ids),
                    ("invoice_origin", "in", pickings.mapped("origin")),
                    (
                        "partner_id.commercial_partner_id",
                        "in",
                        pickings.partner_id.commercial_partner_id.ids,
                    ),
                ]
            )
        )
        found = {}
        for invoice in invoices:
            key = (
                invoice.company_id.id,
                invoice.invoice_origin,
                invoice.partner_id.commercial_partner_id.id,
            )
            found[key] = found.get(key, invoices.browse()) | invoice
        proposals = {}
        for picking in pickings:
            candidates = found.get(
                (
                    picking.company_id.id,
                    picking.origin,
                    picking.partner_id.commercial_partner_id.id,
                ),
                invoices.browse(),
            )
            if len(candidates) == 1:
                proposals[picking.id] = candidates
        return proposals

    def _action_done(self):
        result = super()._action_done()
        # The invoice is often posted after the delivery was created (sale_stock makes
        # it on confirmation): look again, but only to fill an empty field.
        todo = self.filtered(
            lambda p: (
                p.l10n_ec_sri_dispatch_enabled
                and not p.l10n_ec_sri_document_id
                and not p.l10n_ec_sri_support_move_id
            )
        )
        for picking_id, invoice in todo._l10n_ec_sri_default_supports().items():
            self.browse(picking_id).l10n_ec_sri_support_move_id = invoice
        return result

    # --- the interface l10n_ec.sri.document uses (see its ``_source``) ----------------

    def _l10n_ec_sri_core_document(self):
        self.ensure_one()
        return builder.build_dispatch_document(self)

    def _l10n_ec_sri_missing_certificate_message(self):
        return self.env._(
            "There is no active SRI signing certificate for %s. Ask an SRI manager to "
            "upload one in Invoicing > Configuration > SRI Ecuador > Certificates.",
            self.company_id.name,
        )

    def _l10n_ec_sri_label(self):
        self.ensure_one()
        return self.l10n_ec_sri_dispatch_number or self.name

    def _l10n_ec_sri_responsible(self):
        self.ensure_one()
        return self.user_id or self.create_uid

    def _l10n_ec_sri_ride_report(self):
        return "l10n_ec_sri_stock.action_report_ride_dispatch"

    def _l10n_ec_sri_ride_name(self):
        self.ensure_one()
        return self.l10n_ec_sri_dispatch_number

    def _l10n_ec_sri_email_template(self):
        self.ensure_one()
        # Empty on companies created before the module was installed, as on invoices.
        return (
            self.company_id.sudo().l10n_ec_sri_dispatch_email_template_id
            or self.env.ref(
                "l10n_ec_sri_stock.mail_template_dispatch_authorized",
                raise_if_not_found=False,
            )
        )

    def _l10n_ec_sri_ride_values(self):
        """Same RIDE data as an invoice: read from the signed XML, never from the live
        records."""
        self.ensure_one()
        return self._l10n_ec_sri_document()._ride_values()

    # --- the lock -------------------------------------------------------------------

    def write(self, vals):
        if LOCKED_FIELDS & set(vals):
            for picking in self:
                if picking.l10n_ec_sri_dispatch_locked:
                    raise UserError(
                        self.env._(
                            "The dispatch guide %(number)s was already sent to the "
                            "SRI or authorized by it: its recipient, carrier and "
                            "transport data can no longer be changed.",
                            number=picking.l10n_ec_sri_dispatch_number,
                        )
                    )
        return super().write(vals)

    # --- cancelling -----------------------------------------------------------------

    def _l10n_ec_sri_check_can_cancel(self):
        """An authorized guía cannot be cancelled: the SRI holds it. It has to be voided
        in the SRI portal and recorded first (a guía the SRI never authorized, or one
        already voided, does not block)."""
        for picking in self:
            if picking.l10n_ec_sri_document_id.sudo().state == "authorized":
                raise UserError(
                    self.env._(
                        "The dispatch guide %s is authorized by the SRI and cannot be "
                        "cancelled. Void it in the SRI portal and record it with Mark "
                        "as voided in SRI first.",
                        picking.l10n_ec_sri_dispatch_number,
                    )
                )

    def action_cancel(self):
        self._l10n_ec_sri_check_can_cancel()
        return super().action_cancel()

    # --- issuing --------------------------------------------------------------------

    def _l10n_ec_sri_check_can_issue(self):
        self.ensure_one()
        if not self.l10n_ec_sri_dispatch_enabled:
            raise UserError(
                self.env._(
                    "Dispatch guides are not enabled for the operation type %s. "
                    "Enable them on the operation type and set their series first.",
                    self.picking_type_id.display_name,
                )
            )
        if self.l10n_ec_sri_document_id.sudo().state == "voided":
            raise UserError(
                self.env._(
                    "The dispatch guide %s was voided in the SRI. It keeps its number "
                    "and cannot be issued again.",
                    self.l10n_ec_sri_dispatch_number,
                )
            )
        if self.l10n_ec_sri_document_id:
            raise UserError(
                self.env._(
                    "%s already has a dispatch guide. Use Retry if the SRI returned it.",
                    self.name,
                )
            )
        if self.state != "done":
            raise UserError(
                self.env._(
                    "The delivery %s must be validated first: the dispatch guide lists "
                    "the quantities that left the warehouse.",
                    self.name,
                )
            )
        certificate = self.company_id.sudo().l10n_ec_sri_certificate_id
        if not certificate:
            raise UserError(self._l10n_ec_sri_missing_certificate_message())
        if certificate.state == "expired":
            raise UserError(
                self.env._(
                    "The SRI signing certificate %s has expired. Upload a renewed one "
                    "before issuing.",
                    certificate.name,
                )
            )

    def _l10n_ec_sri_check_dispatch_rights(self):
        """The view groups only hide the buttons: an RPC call skips them, so the
        lifecycle actions check the groups themselves."""
        user = self.env.user
        if not (
            user.has_group("stock.group_stock_user")
            or user.has_group("l10n_ec_sri.group_sri_manager")
        ):
            raise AccessError(
                self.env._(
                    "Only warehouse users and SRI managers can work with dispatch "
                    "guides."
                )
            )

    def action_l10n_ec_sri_issue_dispatch(self):
        """Number, map, sign and queue the guía de remisión of each delivery."""
        self.check_access("write")
        self._l10n_ec_sri_check_dispatch_rights()
        for picking in self:
            picking._l10n_ec_sri_check_can_issue()
            try:
                # A guide refused by the mapping must not burn a number.
                with self.env.cr.savepoint():
                    picking.sudo().write(
                        {
                            "l10n_ec_sri_dispatch_number": (
                                picking.picking_type_id.sudo()._l10n_ec_sri_next_number()
                            ),
                            "l10n_ec_sri_dispatch_date": fields.Date.context_today(
                                picking
                            ),
                        }
                    )
                    document = self.env["l10n_ec.sri.document"]._create_for_source(
                        picking, {"picking_id": picking.id}
                    )
                    picking.sudo().l10n_ec_sri_document_id = document
            except Exception:
                picking.invalidate_recordset()
                picking.picking_type_id.invalidate_recordset()
                raise
        return True

    # --- buttons --------------------------------------------------------------------

    def _l10n_ec_sri_document(self):
        self.ensure_one()
        if not self.l10n_ec_sri_document_id:
            raise UserError(self.env._("This document has no SRI record."))
        return self.l10n_ec_sri_document_id.sudo()

    def action_l10n_ec_sri_send(self):
        self._l10n_ec_sri_check_dispatch_rights()
        for picking in self:
            picking._l10n_ec_sri_document().action_send()

    def action_l10n_ec_sri_check_authorization(self):
        self._l10n_ec_sri_check_dispatch_rights()
        for picking in self:
            picking._l10n_ec_sri_document().action_check_authorization()

    def action_l10n_ec_sri_retry(self):
        self._l10n_ec_sri_check_dispatch_rights()
        for picking in self:
            picking._l10n_ec_sri_document().action_retry()

    def action_l10n_ec_sri_mark_voided(self):
        self.ensure_one()
        return self._l10n_ec_sri_document().action_open_void_wizard()

    def action_l10n_ec_sri_regenerate_ride(self):
        self._l10n_ec_sri_check_dispatch_rights()
        self.ensure_one()
        return self._l10n_ec_sri_document().action_regenerate_ride()

    def action_l10n_ec_sri_download_xml(self):
        self.ensure_one()
        document = self._l10n_ec_sri_document()
        attachment = document.authorized_attachment_id or document.signed_attachment_id
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % attachment.id,
            "target": "self",
        }
