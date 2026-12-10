"""Maps a delivered ``stock.picking`` to the core ``DispatchGuide`` (codDoc 06).

The core owns every SRI rule (dates, support document, item limits); this module only
reads records, so the SRI validations it raises are the core's own, shown as user errors.
"""

from decimal import Decimal

from odoo import _
from odoo.addons.l10n_ec_sri.models import mapping as sri
from odoo.exceptions import UserError
from sri_ec.catalogs import CARRIER_ID_TYPES
from sri_ec.documents import (
    AdditionalField,
    Carrier,
    DispatchGuide,
    DispatchItem,
    Recipient,
)

SUPPORT_INVOICE = "01"  # codDocSustento of a factura (Tabla 3)


def _require(value, message):
    if not value:
        raise UserError(message)
    return value


def carrier(picking):
    """The transportista: a partner with a RUC, cédula, passport or foreign id."""
    partner = _require(
        picking.l10n_ec_sri_carrier_id.commercial_partner_id,
        _("Choose the carrier (transportista) of the dispatch guide."),
    )
    vat = (partner.vat or "").strip()
    id_type = (
        sri.ID_TYPES.get(partner._l10n_ec_get_identification_type()) if vat else None
    )
    if id_type is None or id_type not in CARRIER_ID_TYPES:
        raise UserError(
            _(
                "The carrier %s needs a RUC, cédula, passport or foreign "
                "identification to be named in a dispatch guide.",
                partner.display_name,
            )
        )
    return Carrier(id_type, vat, sri.clip(partner.name))


def items(picking):
    """Delivered quantities per product, in the product unit and in the order of the
    moves."""
    totals, descriptions = {}, {}
    for move in picking.move_ids.filtered(lambda m: m.state == "done"):
        if move.quantity_done <= 0:
            continue
        product = move.product_id
        # The line is in the unit of its move (a dozen): count it in the product's.
        quantity = move.product_uom._compute_quantity(
            move.quantity_done, product.uom_id, round=False
        )
        totals[product.id] = totals.get(product.id, Decimal(0)) + sri.decimal6(quantity)
        descriptions.setdefault(
            product.id,
            (
                product.default_code,
                sri.clip(product.with_context(display_default_code=False).display_name)
                or "-",
            ),
        )
    if not totals:
        raise UserError(_("The delivery %s has no delivered quantities.", picking.name))
    return tuple(
        DispatchItem(
            description=descriptions[pid][1],
            quantity=quantity,
            internal_code=(descriptions[pid][0] or str(pid))[:25],
        )
        for pid, quantity in totals.items()
    )


def support(picking):
    """The ``Recipient`` keywords of the invoice behind the transfer, if any."""
    invoice = picking.l10n_ec_sri_support_move_id
    if not invoice:
        return {}
    number = (invoice.l10n_latam_document_number or "").strip()
    if invoice.state != "posted" or not number:
        raise UserError(
            _(
                "The supporting invoice %s is not posted or has no number yet.",
                invoice.display_name,
            )
        )
    authorization = (
        invoice.l10n_ec_sri_authorization_number
        if invoice.l10n_ec_sri_state == "authorized"
        else None
    )
    return {
        "support_doc_code": SUPPORT_INVOICE,
        "support_doc_number": number,
        "support_doc_date": invoice.invoice_date,
        "support_authorization": authorization or None,
    }


def recipient(picking):
    partner = _require(
        picking.partner_id,
        _("The delivery %s has no recipient (customer).", picking.name),
    )
    commercial = partner.commercial_partner_id
    vat = (commercial.vat or "").strip()
    if not vat:
        raise UserError(
            _(
                "Recipient %s has no identification (RUC, cédula or passport); it "
                "is required in a dispatch guide.",
                commercial.display_name,
            )
        )
    address = sri.address_of(partner) or sri.address_of(commercial)
    if not address:
        raise UserError(_("Recipient %s needs an address.", commercial.display_name))
    reason = sri.clip(picking.l10n_ec_sri_transfer_reason)
    return Recipient(
        identification=vat,
        name=sri.clip(commercial.name),
        address=address,
        transfer_reason=_require(
            reason, _("Write the transfer reason (motivo de traslado).")
        ),
        items=items(picking),
        route=sri.clip(picking.l10n_ec_sri_route),
        **support(picking),
    )


def departure_partner(picking):
    """Where the goods leave from: the warehouse address, else the company's."""
    warehouse = picking.picking_type_id.warehouse_id
    return warehouse.partner_id or picking.company_id.partner_id


def dispatch_guide(picking):
    """The core ``DispatchGuide`` of a done outgoing ``picking`` (codDoc 06)."""
    start = _require(
        picking.l10n_ec_sri_transport_start,
        _("Set the transport start date of the dispatch guide."),
    )
    end = _require(
        picking.l10n_ec_sri_transport_end,
        _("Set the transport end date of the dispatch guide."),
    )
    plate = _require(
        sri.clip(picking.l10n_ec_sri_plate, 20),
        _("Set the vehicle plate of the dispatch guide."),
    )
    transporter = carrier(picking)
    destinatary = recipient(picking)
    departure = departure_partner(picking)
    departure_address = sri.address_of(departure)
    if not departure_address:
        raise UserError(
            _(
                "Set the address of warehouse %s (or of the company): it is the "
                "departure point of the dispatch guide.",
                picking.picking_type_id.warehouse_id.display_name
                or picking.company_id.display_name,
            )
        )
    establishment, emission, sequential = picking.l10n_ec_sri_dispatch_number.split("-")
    gran = sri.clip(picking.company_id.l10n_ec_sri_gran_contribuyente)
    try:
        return DispatchGuide(
            issuer=sri.issuer_for(picking.company_id, departure),
            carrier=transporter,
            departure_address=departure_address,
            plate=plate,
            transport_start=start,
            transport_end=end,
            recipients=(destinatary,),
            issue_date=picking.l10n_ec_sri_dispatch_date,
            establishment=establishment,
            emission_point=emission,
            sequential=int(sequential),
            additional=(AdditionalField("Gran Contribuyente", gran),) if gran else (),
        )
    except ValueError as exc:
        raise UserError(_("The document cannot be sent to the SRI: %s", exc)) from None
