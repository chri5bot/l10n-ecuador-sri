"""Maps a delivered ``stock.picking`` to the core ``DispatchGuide`` (codDoc 06).

The core owns every SRI rule (dates, support document, item limits); this module only
reads records, so the SRI validations it raises are the core's own, shown as user errors.
"""

from decimal import Decimal

from odoo.addons.l10n_ec_sri.tools import builder as sri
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
GUIDE_ID_TYPES = tuple(CARRIER_ID_TYPES)


def _require(picking, value, message):
    if not value:
        raise UserError(message)
    return value


def build_carrier(picking):
    """The transportista: a partner with a RUC, cédula, passport or foreign id."""
    env = picking.env
    partner = _require(
        picking,
        picking.l10n_ec_sri_carrier_id.commercial_partner_id,
        env._("Choose the carrier (transportista) of the dispatch guide."),
    )
    vat = (partner.vat or "").strip()
    id_type = sri.identification_type(partner) if vat else None
    if id_type is None or id_type not in GUIDE_ID_TYPES:
        raise UserError(
            env._(
                "The carrier %s needs a RUC, cédula, passport or foreign "
                "identification to be named in a dispatch guide.",
                partner.display_name,
            )
        )
    return Carrier(id_type, vat, sri.clean_text(partner.name))


def _items(picking):
    """Delivered quantities per product, in the product unit and in the order of the
    moves."""
    totals, descriptions = {}, {}
    for move in picking.move_ids.filtered(lambda m: m.state == "done"):
        if move.quantity <= 0:
            continue
        product = move.product_id
        # The line is in the unit of its move (a dozen): count it in the product's.
        quantity = move.product_uom._compute_quantity(
            move.quantity, product.uom_id, round=False
        )
        totals[product.id] = totals.get(product.id, Decimal(0)) + sri.dec(quantity, 6)
        descriptions.setdefault(
            product.id,
            (
                product.default_code,
                sri.clean_text(
                    product.with_context(display_default_code=False).display_name
                )
                or "-",
            ),
        )
    if not totals:
        raise UserError(
            picking.env._("The delivery %s has no delivered quantities.", picking.name)
        )
    return tuple(
        DispatchItem(
            description=descriptions[pid][1],
            quantity=quantity,
            internal_code=(descriptions[pid][0] or str(pid))[:25],
        )
        for pid, quantity in totals.items()
    )


def _support(picking):
    """``(code, number, date, authorization)`` of the invoice behind the transfer."""
    invoice = picking.l10n_ec_sri_support_move_id
    if not invoice:
        return {}
    number = (invoice.l10n_latam_document_number or "").strip()
    if invoice.state != "posted" or not number:
        raise UserError(
            picking.env._(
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


def build_recipient(picking):
    env = picking.env
    partner = _require(
        picking,
        picking.partner_id,
        env._("The delivery %s has no recipient (customer).", picking.name),
    )
    commercial = partner.commercial_partner_id
    vat = (commercial.vat or "").strip()
    if not vat:
        raise UserError(
            env._(
                "Recipient %s has no identification (RUC, cédula or passport); it "
                "is required in a dispatch guide.",
                commercial.display_name,
            )
        )
    address = sri.partner_address(partner) or sri.partner_address(commercial)
    if not address:
        raise UserError(
            env._("Recipient %s needs an address.", commercial.display_name)
        )
    reason = sri.clean_text(picking.l10n_ec_sri_transfer_reason)
    return Recipient(
        identification=vat,
        name=sri.clean_text(commercial.name),
        address=address,
        transfer_reason=_require(
            picking, reason, env._("Write the transfer reason (motivo de traslado).")
        ),
        items=_items(picking),
        route=sri.clean_text(picking.l10n_ec_sri_route) or None,
        **_support(picking),
    )


def departure_partner(picking):
    """Where the goods leave from: the warehouse address, else the company's."""
    warehouse = picking.picking_type_id.warehouse_id
    return warehouse.partner_id or picking.company_id.partner_id


def build_dispatch_document(picking):
    """The core ``DispatchGuide`` of a done outgoing ``picking`` (codDoc 06)."""
    env = picking.env
    start = _require(
        picking,
        picking.l10n_ec_sri_transport_start,
        env._("Set the transport start date of the dispatch guide."),
    )
    end = _require(
        picking,
        picking.l10n_ec_sri_transport_end,
        env._("Set the transport end date of the dispatch guide."),
    )
    plate = _require(
        picking,
        sri.clean_text(picking.l10n_ec_sri_plate, 20),
        env._("Set the vehicle plate of the dispatch guide."),
    )
    carrier = build_carrier(picking)
    recipient = build_recipient(picking)
    departure = departure_partner(picking)
    departure_address = sri.partner_address(departure)
    if not departure_address:
        raise UserError(
            env._(
                "Set the address of warehouse %s (or of the company): it is the "
                "departure point of the dispatch guide.",
                picking.picking_type_id.warehouse_id.display_name
                or picking.company_id.display_name,
            )
        )
    series = picking.l10n_ec_sri_dispatch_number
    establishment, emission, sequential = series.split("-")
    gran = sri.clean_text(picking.company_id.sudo().l10n_ec_sri_gran_contribuyente)
    try:
        return DispatchGuide(
            issuer=sri.build_issuer_for(picking.company_id, departure, env),
            carrier=carrier,
            departure_address=departure_address,
            plate=plate,
            transport_start=start,
            transport_end=end,
            recipients=(recipient,),
            issue_date=picking.l10n_ec_sri_dispatch_date,
            establishment=establishment,
            emission_point=emission,
            sequential=int(sequential),
            additional=(AdditionalField("Gran Contribuyente", gran),) if gran else (),
        )
    except ValueError as exc:
        raise UserError(
            env._("The document cannot be sent to the SRI: %s", exc)
        ) from None
