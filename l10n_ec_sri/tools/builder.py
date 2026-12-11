"""Maps Odoo invoices, credit notes and debit notes to ``sri_ec`` dataclasses.

The core owns every SRI rule; this module only reads records and converts amounts. Money
goes through ``str`` so floats never reach the core.
"""

import re
from decimal import ROUND_HALF_UP, Decimal

from odoo.exceptions import UserError
from sri_ec.catalogs import (
    CONSUMIDOR_FINAL_MAX_TOTAL,
    DEFAULT_SUPPORT_CODE,
    BuyerIdType,
    DocumentType,
    RetentionTax,
    RimpeLegend,
    SupplierType,
    TaxCode,
    expected_income_withholding_rate,
    iva_retention_code,
)
from sri_ec.documents import (
    AdditionalField,
    Buyer,
    CreditNote,
    DebitMotive,
    DebitNote,
    Invoice,
    InvoiceLine,
    Issuer,
    Payment,
    PurchaseSettlement,
    Reimbursement,
    SupportingDocument,
    TaxDetail,
    WithheldTax,
    Withholding,
    normalize_rate,
)
from sri_ec.taxmap import TaxMappingError, resolve_tax

IDENTIFICATION_TYPES = {
    "ruc": BuyerIdType.RUC,
    "cedula": BuyerIdType.CEDULA,
    "passport": BuyerIdType.PASAPORTE,
    "ec_passport": BuyerIdType.PASAPORTE,
    "foreign": BuyerIdType.EXTERIOR,
}
RIMPE = {
    "emprendedor": RimpeLegend.EMPRENDEDOR,
    "negocio_popular": RimpeLegend.NEGOCIO_POPULAR,
}
CENT = Decimal("0.01")


def dec(value, places=2):
    """A float/str/Decimal as a Decimal with ``places`` decimals (half up)."""
    quantum = Decimal(1).scaleb(-places)
    return Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)


def _text(value, limit=300):
    return re.sub(r"\s+", " ", value or "").strip()[:limit]


def _address(partner):
    parts = [partner.street, partner.street2, partner.city]
    return _text(", ".join(p for p in parts if p)) or None


# Public names for the companion addons (l10n_ec_sri_stock).
clean_text = _text
partner_address = _address


def build_issuer_for(company, establishment_partner, env):
    """The core ``Issuer`` of ``company``; ``establishment_partner`` gives the address of
    the emission point (the journal's or the warehouse's), or is empty."""
    company = company.sudo()
    ruc = re.sub(r"\D", "", company.vat or "")
    if len(ruc) != 13:
        raise UserError(env._("The company needs a valid 13-digit RUC in its Tax ID."))
    main_address = _address(company.partner_id)
    if not main_address:
        raise UserError(
            env._("The company needs a street address to issue SRI documents.")
        )
    return Issuer(
        ruc=ruc,
        legal_name=_text(company.name),
        trade_name=_text(company.l10n_ec_sri_trade_name) or None,
        main_address=main_address,
        establishment_address=(
            _address(establishment_partner) if establishment_partner else None
        ),
        obligado_contabilidad=company.l10n_ec_sri_obligado_contabilidad,
        contribuyente_especial=company.l10n_ec_sri_contribuyente_especial or None,
        agente_retencion=company.l10n_ec_sri_agente_retencion or None,
        rimpe=RIMPE.get(company.l10n_ec_sri_rimpe),
        provider_ruc=company.l10n_ec_sri_provider_ruc or None,
    )


def build_issuer(move):
    return build_issuer_for(
        move.company_id, move.journal_id.l10n_ec_emission_address_id, move.env
    )


def build_buyer(move, supplier=False):
    """The receptor of ``move``: the customer, or the supplier of a settlement."""
    partner = move.partner_id.commercial_partner_id
    vat = (partner.vat or "").strip()
    if not vat and supplier:
        raise UserError(
            move.env._(
                "Supplier %s has no identification (RUC, cédula or passport); "
                "it is required to issue a purchase settlement.",
                partner.display_name,
            )
        )
    if not vat:
        raise UserError(
            move.env._(
                "Customer %s has no identification (RUC, cédula or passport); "
                "it is required to invoice electronically.",
                partner.display_name,
            )
        )
    email = move.partner_id.email or partner.email
    common = {
        "address": _address(partner),
        "email": _text(email) or None,
        "phone": _text(partner.phone) or None,
    }
    if vat == "9" * 13:
        return Buyer(BuyerIdType.CONSUMIDOR_FINAL, vat, "CONSUMIDOR FINAL", **common)
    kind = partner._l10n_ec_get_identification_type()
    id_type = IDENTIFICATION_TYPES.get(kind)
    if id_type is None:
        raise UserError(
            move.env._(
                "The identification type of %s is not valid for the SRI. "
                "Use RUC, cédula, passport or foreign ID.",
                partner.display_name,
            )
        )
    return Buyer(id_type, vat, _text(partner.name), **common)


def identification_type(partner):
    """The core ``BuyerIdType`` of ``partner``, or None when it has no SRI equivalent."""
    return IDENTIFICATION_TYPES.get(partner._l10n_ec_get_identification_type())


def _additional(buyer, gran_contribuyente=""):
    pairs = (
        ("Email", buyer.email),
        ("Telefono", buyer.phone),
        ("Direccion", buyer.address),
        ("Gran Contribuyente", _text(gran_contribuyente)),
    )
    return tuple(AdditionalField(name, value) for name, value in pairs if value)


def _tax_error(env, exc):
    """The (translatable) message of a core tax-mapping error."""
    if exc.kind == "invalid_iva_code":
        return env._(
            "Tax %(tax)s: %(code)s is not an IVA code of the SRI.",
            tax=exc.name,
            code=exc.code,
        )
    if exc.kind == "ice_code_required":
        return env._("Tax %s is an ICE tax: set its SRI ICE code on the tax.", exc.name)
    return env._(
        "Tax %s has no SRI equivalent. Use an Ecuadorian IVA/ICE tax or set its "
        "tax group type.",
        exc.name,
    )


def _tax_detail(tax, base, amount):
    try:
        resolved = resolve_tax(
            tax.tax_group_id.l10n_ec_type,
            tax.amount,
            tax.amount_type,
            percentage_override=tax.l10n_ec_sri_percentage_code,
            ice_code=tax.l10n_ec_sri_ice_code,
            name=tax.name,
        )
    except TaxMappingError as exc:
        raise UserError(_tax_error(tax.env, exc)) from None
    return TaxDetail(
        code=resolved.code,
        percentage_code=resolved.percentage_code,
        rate=dec(resolved.rate),
        taxable_base=dec(base),
        amount=dec(amount),
    )


def _compute_taxes(line, price_unit, quantity):
    return line.tax_ids.compute_all(
        price_unit,
        currency=line.currency_id,
        quantity=quantity,
        product=line.product_id,
        partner=line.partner_id,
    )


def _line_taxes(line):
    discounted = line.price_unit * (1 - (line.discount or 0.0) / 100.0)
    result = _compute_taxes(line, discounted, line.quantity)
    details = []
    for item in result["taxes"]:
        tax = line.tax_ids.browse(item["id"])
        details.append(_tax_detail(tax, item["base"], item["amount"]))
    if not details:
        raise UserError(
            line.env._(
                "Line '%s' needs an IVA tax (0%%, 5%%, 15%%, no objeto or exento) "
                "to be sent to the SRI.",
                _text(line.name, 60),
            )
        )
    return tuple(details)


def product_lines(move):
    """The product lines of ``move`` (records), in line order."""
    return move.invoice_line_ids.filtered(lambda line: line.display_type == "product")


def _core_line(line):
    quantity = dec(line.quantity, 6)
    full = _compute_taxes(line, line.price_unit, line.quantity)
    unit_price = dec(Decimal(str(full["total_excluded"])) / quantity, 6)
    net = dec(line.price_subtotal)
    gross = dec(quantity * unit_price)
    if net > gross:  # rounding of a very small price: raise the unit price
        unit_price = dec(net / quantity, 6)
        gross = dec(quantity * unit_price)
    code = (line.product_id.default_code or str(line.product_id.id or "000"))[:25]
    return InvoiceLine(
        main_code=code,
        description=_text(line.name) or _text(line.product_id.name) or "-",
        quantity=quantity,
        unit_price=unit_price,
        discount=max(gross - net, dec(0)),
        taxes=_line_taxes(line),
    )


def build_lines_by_id(move):
    """``{invoice line id: core InvoiceLine}`` of the product lines, in line order.

    The ids keep every core line tied to its record, so callers never pair two
    independently filtered sequences.
    """
    lines = {line.id: _core_line(line) for line in product_lines(move)}
    if not lines:
        raise UserError(move.env._("The document has no lines."))
    return lines


def build_lines(move):
    return tuple(build_lines_by_id(move).values())


def _payment(move, total):
    method = move.l10n_ec_sri_payment_id.code or "01"
    term = None
    if (
        move.invoice_date
        and move.invoice_date_due
        and move.invoice_date_due > move.invoice_date
    ):
        term = (move.invoice_date_due - move.invoice_date).days
    return Payment(
        method=method,
        total=total,
        term=term,
        time_unit="dias" if term else None,
    )


def _series(move):
    number = move.l10n_latam_document_number or ""
    match = re.fullmatch(r"(\d{3})-(\d{3})-(\d{9})", number)
    if not match:
        raise UserError(
            move.env._(
                "The document number %s does not look like 001-001-000000001.", number
            )
        )
    return match.group(1), match.group(2), int(match.group(3))


def _origin(move):
    origin = move.reversed_entry_id or move.debit_origin_id
    if not origin or not origin.l10n_latam_document_number:
        raise UserError(
            move.env._(
                "A credit or debit note must reference the original invoice with its number."
            )
        )
    code = origin.l10n_latam_document_type_id.code
    modified_type = (
        DocumentType(code)
        if code in {t.value for t in DocumentType}
        else DocumentType.FACTURA
    )
    return origin.l10n_latam_document_number, origin.invoice_date, modified_type


def _grouped_taxes(lines):
    groups = {}
    for line in lines:
        for tax in line.taxes:
            key = (tax.code, tax.percentage_code)
            base, amount, rate = groups.get(key, (dec(0), dec(0), tax.rate))
            groups[key] = (base + tax.taxable_base, amount + tax.amount, rate)
    return tuple(
        TaxDetail(code=c, percentage_code=p, rate=r, taxable_base=b, amount=a)
        for (c, p), (b, a, r) in groups.items()
    )


def check_income_rate(tax, code):
    """Refuse an income withholding whose rate the SRI would reject (message 52)."""
    expected = expected_income_withholding_rate(code)
    rate = normalize_rate(abs(tax.amount))
    if expected is not None and rate != expected:
        raise UserError(
            tax.env._(
                "Withholding code %(code)s uses %(rate)s%%, but the SRI expects "
                "%(expected)s%%. Update the tax rate before issuing.",
                code=code,
                rate="%.2f" % rate,
                expected="%.2f" % expected,
            )
        )


def retention_code(tax):
    """``(kind, SRI code)`` of an Odoo withholding tax (Table 20)."""
    group = tax.tax_group_id.l10n_ec_type
    if group == "withhold_vat_purchase":
        try:
            return RetentionTax.IVA.value, iva_retention_code(
                Decimal(repr(abs(tax.amount)))
            )
        except ValueError as exc:
            raise UserError(
                tax.env._("Tax %(tax)s: %(error)s", tax=tax.name, error=exc)
            ) from None
    if group == "withhold_income_purchase":
        code = (tax.l10n_ec_code_ats or "").strip()
        if not code:
            raise UserError(
                tax.env._(
                    "Tax %s has no ATS code: set it in the tax form, it is the "
                    "withholding code the SRI expects.",
                    tax.name,
                )
            )
        check_income_rate(tax, code)
        return RetentionTax.RENTA.value, code
    raise UserError(tax.env._("Tax %s is not a purchase withholding tax.", tax.name))


def _supporting_document(move):
    """The vendor bill that originates the withholding, as a core docSustento."""
    bill = move.l10n_ec_withhold_origin_id
    doc_type = bill.l10n_latam_document_type_id
    number = (bill.l10n_latam_document_number or "").strip()
    if not doc_type or not number:
        raise UserError(
            move.env._(
                "Set the document type and number of the bill %s.", bill.display_name
            )
        )
    lines = build_lines(bill)
    net = sum((line.net for line in lines), dec(0))
    taxes = _grouped_taxes(lines)
    total = net + sum((tax.amount for tax in taxes), dec(0))
    if abs(float(total) - bill.amount_total) >= 0.005:
        raise UserError(
            move.env._(
                "The SRI total (%(sri)s) differs from the Odoo total (%(odoo)s). "
                "Set the company tax rounding method to 'Round per Line'.",
                sri=total,
                odoo=bill.amount_total,
            )
        )
    return SupportingDocument(
        support_code=move.l10n_ec_sri_support_code or DEFAULT_SUPPORT_CODE,
        doc_code=doc_type.code,
        number=number,
        issue_date=bill.invoice_date,
        accounting_date=bill.date,
        authorization_number=move.l10n_ec_sri_support_auth or None,
        total_without_taxes=net,
        total=total,
        taxes=taxes,
        withholdings=tuple(
            WithheldTax(
                tax=line.kind,
                code=line.code,
                base=dec(line.base),
                rate=normalize_rate(line.rate),
                amount=dec(line.amount),
            )
            for line in move.l10n_ec_withhold_line_ids
        ),
        payments=(
            Payment(method=bill.l10n_ec_sri_payment_id.code or "01", total=total),
        ),
    )


def build_withholding_document(move):
    """The core ``Withholding`` of a withholding entry (codDoc 07)."""
    match = re.search(r"(\d{3})-(\d{3})-(\d{9})$", move.name or "")
    if not match:
        raise UserError(
            move.env._(
                "The document number %s does not look like 001-001-000000001.",
                move.name,
            )
        )
    buyer = build_buyer(move)
    partner = move.partner_id.commercial_partner_id
    try:
        return Withholding(
            issuer=build_issuer(move),
            subject=buyer,
            issue_date=move.date,
            establishment=match.group(1),
            emission_point=match.group(2),
            sequential=int(match.group(3)),
            documents=(_supporting_document(move),),
            related_party=bool(partner.l10n_ec_sri_related_party),
            subject_type=(
                ("02" if partner.is_company else "01")
                if buyer.id_type is BuyerIdType.EXTERIOR
                else None
            ),
            additional=_additional(
                buyer, move.company_id.l10n_ec_sri_gran_contribuyente
            ),
        )
    except ValueError as exc:
        raise UserError(
            move.env._("The document cannot be sent to the SRI: %s", exc)
        ) from None


def build_reimbursement(record):
    """The core ``Reimbursement`` of an ``l10n_ec.sri.reimbursement`` record."""
    env = record.env
    try:
        taxes = tuple(
            _tax_detail(row.tax_id, row.base, row.amount) for row in record.tax_ids
        )
        return Reimbursement(
            supplier_id_type=BuyerIdType(record.supplier_id_type),
            supplier_identification=(record.supplier_identification or "").strip(),
            supplier_type=SupplierType(record.supplier_type),
            document_type=record.document_type,
            establishment=record.establishment or "",
            emission_point=record.emission_point or "",
            sequential=record.sequential or "",
            issue_date=record.issue_date,
            authorization_number=(record.authorization_number or "").strip(),
            taxes=taxes,
            country_code=(record.country_code or "").strip() or None,
        )
    except ValueError as exc:
        raise UserError(
            env._(
                "Reimbursed document %(number)s: %(error)s",
                number="%s-%s-%s"
                % (record.establishment, record.emission_point, record.sequential),
                error=exc,
            )
        ) from None


def build_reimbursements(move):
    """The reimbursed documents of ``move`` (factura or liquidación)."""
    return tuple(build_reimbursement(r) for r in move.l10n_ec_reimbursement_ids)


def build_settlement_document(move):
    """The core ``PurchaseSettlement`` of a vendor bill (codDoc 03).

    The supplier is a person who cannot issue a factura; the company issues the
    document in its name. Only IVA taxes are allowed by the schema.
    """
    supplier = build_buyer(move, supplier=True)
    establishment, emission, sequential = _series(move)
    lines = build_lines(move)
    for line in lines:
        for tax in line.taxes:
            if tax.code != TaxCode.IVA.value:
                raise UserError(
                    move.env._(
                        "A purchase settlement only takes IVA taxes: line '%s' has "
                        "another kind of tax (ICE or IRBPNR). Remove it to issue "
                        "the settlement.",
                        _text(line.description, 60),
                    )
                )
    taxes = sum((t.amount for line in lines for t in line.taxes), dec(0))
    total = sum((line.net for line in lines), dec(0)) + taxes
    try:
        return PurchaseSettlement(
            issuer=build_issuer(move),
            supplier=supplier,
            issue_date=move.invoice_date,
            establishment=establishment,
            emission_point=emission,
            sequential=sequential,
            lines=lines,
            payments=(_payment(move, total),),
            additional=_additional(
                supplier, move.company_id.l10n_ec_sri_gran_contribuyente
            ),
            reimbursements=build_reimbursements(move),
        )
    except ValueError as exc:
        raise UserError(
            move.env._("The document cannot be sent to the SRI: %s", exc)
        ) from None


def build_document(move):
    """The core document (``Invoice``, ``CreditNote``, ``DebitNote``,
    ``PurchaseSettlement`` or ``Withholding``) of ``move``."""
    if move.l10n_ec_withhold_origin_id:
        return build_withholding_document(move)
    code = move.l10n_latam_document_type_id.code
    if code == "03":
        return build_settlement_document(move)
    issuer = build_issuer(move)
    buyer = build_buyer(move)
    establishment, emission, sequential = _series(move)
    common = {
        "issuer": issuer,
        "buyer": buyer,
        "issue_date": move.invoice_date,
        "establishment": establishment,
        "emission_point": emission,
        "sequential": sequential,
        "additional": _additional(
            buyer, move.company_id.l10n_ec_sri_gran_contribuyente
        ),
    }
    lines = build_lines(move)
    taxes = sum((t.amount for line in lines for t in line.taxes), dec(0))
    total = sum((line.net for line in lines), dec(0)) + taxes
    try:
        if code == "01":
            if buyer.is_consumidor_final and total > CONSUMIDOR_FINAL_MAX_TOTAL:
                raise UserError(
                    move.env._(
                        "A final consumer (consumidor final) cannot be invoiced for "
                        "more than USD %(limit)s and this document is USD %(total)s. "
                        "Identify the customer with their RUC, cédula or passport.",
                        limit=CONSUMIDOR_FINAL_MAX_TOTAL,
                        total=total,
                    )
                )
            return Invoice(
                lines=lines,
                payments=(_payment(move, total),),
                reimbursements=build_reimbursements(move),
                **common,
            )
        if move.l10n_ec_reimbursement_ids:
            raise UserError(
                move.env._(
                    "Reimbursed documents can only be declared on an invoice or a "
                    "purchase settlement, not on a credit or debit note."
                )
            )
        number, date, modified_type = _origin(move)
        if code == "04":
            return CreditNote(
                lines=lines,
                modified_doc_number=number,
                modified_doc_date=date,
                modified_doc_type=modified_type,
                reason=_text(move.ref) or "Devolución",
                **common,
            )
        if code == "05":
            motives = tuple(
                DebitMotive(_text(line.description), line.net) for line in lines
            )
            return DebitNote(
                motives=motives,
                taxes=_grouped_taxes(lines),
                payments=(_payment(move, total),),
                modified_doc_number=number,
                modified_doc_date=date,
                modified_doc_type=modified_type,
                **common,
            )
    except ValueError as exc:
        raise UserError(
            move.env._("The document cannot be sent to the SRI: %s", exc)
        ) from None
    raise UserError(move.env._("Document type %s is not supported yet.", code))
