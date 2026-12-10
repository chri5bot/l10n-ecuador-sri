"""Map Odoo records to the pure-Python core dataclasses (no SRI rules live here)."""

import re
from decimal import ROUND_HALF_UP, Decimal

from odoo import _
from odoo.exceptions import UserError
from sri_ec.catalogs import (
    CONSUMIDOR_FINAL_ID,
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

CENT = Decimal("0.01")
MAX_TEXT = 300
_NUMBER = re.compile(r"(\d{3})-(\d{3})-(\d{9})$")

RIMPE = {
    "emprendedor": RimpeLegend.EMPRENDEDOR,
    "negocio_popular": RimpeLegend.NEGOCIO_POPULAR,
}
ID_TYPES = {
    "ruc": BuyerIdType.RUC,
    "cedula": BuyerIdType.CEDULA,
    "passport": BuyerIdType.PASAPORTE,
    "ec_passport": BuyerIdType.PASAPORTE,
    "foreign": BuyerIdType.EXTERIOR,
}


# --- small helpers ----------------------------------------------------------------


def money(value):
    """A float from Odoo as a 2-decimal ``Decimal`` (half-up, like the core)."""
    return Decimal(repr(round(float(value), 6))).quantize(CENT, ROUND_HALF_UP)


def decimal6(value):
    return Decimal("%.6f" % float(value))


def clip(text, size=MAX_TEXT):
    return " ".join((text or "").split())[:size] or None


def address_of(partner):
    parts = [partner.street, partner.street2, partner.city]
    return clip(", ".join(p for p in parts if p))


def split_number(name, what):
    found = _NUMBER.search(name or "")
    if not found:
        raise UserError(
            _("%(what)s has no valid SRI number (001-001-000000001): %(name)s")
            % {"what": what, "name": name or "/"}
        )
    return found.groups()


# --- issuer / buyer ---------------------------------------------------------------


def issuer_for(company, establishment_partner):
    """The core ``Issuer`` of ``company``; ``establishment_partner`` gives the address of
    the emission point (the journal's or the warehouse's), else the main address."""
    ruc = re.sub(r"\D", "", company.vat or "")
    partner = company.partner_id
    main = address_of(partner)
    if not main:
        raise UserError(_("Set the address of the company %s.", company.name))
    return Issuer(
        ruc=ruc,
        legal_name=clip(company.name),
        main_address=main,
        establishment_address=(
            address_of(establishment_partner) if establishment_partner else main
        ),
        obligado_contabilidad=company.l10n_ec_sri_obligado_contabilidad,
        contribuyente_especial=company.l10n_ec_sri_contribuyente_especial or None,
        agente_retencion=company.l10n_ec_sri_agente_retencion or None,
        rimpe=RIMPE.get(company.l10n_ec_sri_rimpe),
        provider_ruc=company.l10n_ec_sri_provider_ruc or None,
    )


def issuer(move):
    return issuer_for(move.company_id, move.journal_id.l10n_ec_emission_address_id)


def buyer(move, supplier=False):
    """The receptor of ``move``: the customer, or the supplier of a settlement."""
    partner = move.partner_id.commercial_partner_id
    vat = (partner.vat or "").strip()
    if not vat and supplier:
        raise UserError(
            _(
                "Supplier %s has no identification (RUC, cédula or passport); "
                "it is required to issue a purchase settlement.",
                partner.name,
            )
        )
    if not vat:
        raise UserError(
            _("Set the identification (RUC, cédula, passport) of %s.", partner.name)
        )
    if vat == CONSUMIDOR_FINAL_ID:
        id_type = BuyerIdType.CONSUMIDOR_FINAL
    else:
        id_type = ID_TYPES.get(partner._l10n_ec_get_identification_type())
        if id_type is None:
            raise UserError(_("Set the identification type of %s.", partner.name))
    return Buyer(
        id_type=id_type,
        identification=vat,
        name=clip(partner.name),
        address=address_of(partner),
        email=clip(partner.email),
        phone=clip(partner.phone or partner.mobile),
    )


def additional_fields(move):
    partner = move.partner_id.commercial_partner_id
    fields = []
    if partner.email:
        fields.append(AdditionalField("Email", clip(partner.email)))
    if partner.phone or partner.mobile:
        fields.append(
            AdditionalField("Teléfono", clip(partner.phone or partner.mobile))
        )
    resolution = move.company_id.l10n_ec_sri_gran_contribuyente
    if resolution:
        fields.append(AdditionalField("Gran Contribuyente", clip(resolution)))
    return tuple(fields)


# --- taxes and lines --------------------------------------------------------------


def _tax_error(exc):
    """The (translatable) message of a core tax-mapping error."""
    if exc.kind == "invalid_iva_code":
        return _(
            "Tax %(tax)s: %(code)s is not an IVA code of the SRI.",
            tax=exc.name,
            code=exc.code,
        )
    if exc.kind == "ice_code_required":
        return _(
            "Tax %s is an ICE tax: set its SRI ICE code (Table 18) in the tax form, "
            "field 'SRI ICE Code'.",
            exc.name,
        )
    return _(
        "Tax %s has no SRI equivalent. Use an Ecuadorian IVA/ICE tax or set its "
        "tax group type.",
        exc.name,
    )


def _sri_tax(tax):
    """``(tax code, percentage code, rate)`` of an Odoo tax (shared core rules)."""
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
        raise UserError(_tax_error(exc)) from None
    return resolved.code, resolved.percentage_code, resolved.rate.quantize(CENT)


def _line(line, move):
    if not line.tax_ids:
        raise UserError(
            _(
                "Line '%s' has no tax. Use IVA 0%%, 'No objeto' or 'Exento' "
                "explicitly: the SRI requires a tax on every line."
            )
            % (line.name or line.product_id.display_name)
        )
    qty = decimal6(line.quantity)
    base = line.tax_ids.compute_all(
        line.price_unit,
        currency=move.currency_id,
        quantity=line.quantity,
        product=line.product_id,
        partner=move.partner_id,
    )["total_excluded"]
    unit_price = (
        (Decimal("%.6f" % base) / qty).quantize(Decimal("0.000001"), ROUND_HALF_UP)
        if qty
        else Decimal(0)
    )
    net = money(line.price_subtotal)
    gross = (qty * unit_price).quantize(CENT, ROUND_HALF_UP)
    discount = gross - net
    if discount < 0:
        discount = Decimal("0.00")
        unit_price = (net / qty).quantize(Decimal("0.000001"), ROUND_HALF_UP)
    computed = line.tax_ids.compute_all(
        line.price_unit * (1 - (line.discount or 0.0) / 100.0),
        currency=move.currency_id,
        quantity=line.quantity,
        product=line.product_id,
        partner=move.partner_id,
    )
    taxes = []
    for entry in computed["taxes"]:
        tax = (
            line.tax_ids.browse(entry["id"])
            if entry["id"] in line.tax_ids.ids
            else (line.env["account.tax"].browse(entry["id"]))
        )
        code, percentage, rate = _sri_tax(tax)
        taxes.append(
            TaxDetail(
                code=code,
                percentage_code=percentage,
                rate=rate,
                taxable_base=money(entry["base"]),
                amount=money(entry["amount"]),
            )
        )
    if not taxes:  # price-included or zero-rated taxes always return an entry
        raise UserError(_("Line '%s' produced no tax detail.") % line.name)
    description = clip(line.name or line.product_id.display_name) or "-"
    return InvoiceLine(
        main_code=clip(line.product_id.default_code or "S/N", 25),
        description=description,
        quantity=qty,
        unit_price=unit_price,
        discount=discount,
        taxes=tuple(taxes),
    )


def product_lines_by_id(move):
    """``{invoice line id: core InvoiceLine}`` of the product lines, in line order.

    The ids keep every core line tied to its record, so callers never pair two
    independently filtered sequences.
    """
    lines = move.invoice_line_ids.filtered(
        lambda ln: not ln.display_type or ln.display_type == "product"
    )
    if not lines:
        raise UserError(_("The document has no product lines."))
    return {line.id: _line(line, move) for line in lines}


def product_lines(move):
    return tuple(product_lines_by_id(move).values())


# --- payments / totals ------------------------------------------------------------


def payments(move, total):
    method = move.l10n_ec_sri_payment_id.code or "01"
    term = unit = None
    if move.invoice_date_due and move.invoice_date:
        days = (move.invoice_date_due - move.invoice_date).days
        if days > 0:
            term, unit = days, "dias"
    return (Payment(method=method, total=total, term=term, time_unit=unit),)


def _check_total(move, total):
    if abs(float(total) - move.amount_total) >= 0.005:
        raise UserError(
            _(
                "The SRI total (%(sri)s) differs from the Odoo total (%(odoo)s). "
                "Set the company tax rounding method to 'Round per Line'."
            )
            % {"sri": total, "odoo": move.amount_total}
        )


def _lines_total(lines):
    net = sum((ln.net for ln in lines), Decimal("0.00"))
    tax = sum((t.amount for ln in lines for t in ln.taxes), Decimal("0.00"))
    return net + tax


def _reference(move, origin):
    if not origin:
        raise UserError(
            _("Select the invoice that this document modifies (%s).", move.name)
        )
    number = "-".join(split_number(origin.name, origin.display_name))
    code = origin.l10n_latam_document_type_id.code
    try:
        doc_type = DocumentType(code)
    except ValueError:
        doc_type = DocumentType.FACTURA
    return doc_type, number, origin.invoice_date


# --- withholdings (comprobante de retención) --------------------------------------


def check_income_rate(tax, code):
    """Refuse an income withholding whose rate the SRI would reject (message 52)."""
    expected = expected_income_withholding_rate(code)
    rate = normalize_rate(abs(tax.amount))
    if expected is not None and rate != expected:
        raise UserError(
            _(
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
                _("Tax %(tax)s: %(error)s", tax=tax.name, error=exc)
            ) from None
    if group == "withhold_income_purchase":
        code = (tax.l10n_ec_code_ats or "").strip()
        if not code:
            raise UserError(
                _(
                    "Tax %s has no ATS code: set it in the tax form, it is the "
                    "withholding code the SRI expects.",
                    tax.name,
                )
            )
        check_income_rate(tax, code)
        return RetentionTax.RENTA.value, code
    raise UserError(_("Tax %s is not a purchase withholding tax.", tax.name))


def supporting_document(move):
    """The vendor bill that originates the withholding, as a core docSustento."""
    bill = move.l10n_ec_withhold_origin_id
    doc_type = bill.l10n_latam_document_type_id
    if not doc_type or not bill.l10n_latam_document_number:
        raise UserError(
            _("Set the document type and number of the bill %s.", bill.display_name)
        )
    lines = product_lines(bill)
    net = sum((ln.net for ln in lines), Decimal("0.00"))
    taxes = {}
    for line in lines:
        for tax in line.taxes:
            key = (tax.code, tax.percentage_code)
            known = taxes.get(key)
            taxes[key] = (
                TaxDetail(
                    tax.code,
                    tax.percentage_code,
                    tax.rate,
                    known.taxable_base + tax.taxable_base,
                    known.amount + tax.amount,
                )
                if known
                else tax
            )
    total = net + sum((t.amount for t in taxes.values()), Decimal("0.00"))
    _check_total(bill, total)
    method = bill.l10n_ec_sri_payment_id.code or "01"
    return SupportingDocument(
        support_code=move.l10n_ec_sri_support_code or DEFAULT_SUPPORT_CODE,
        doc_code=doc_type.code,
        number=bill.l10n_latam_document_number.strip(),
        issue_date=bill.invoice_date,
        accounting_date=bill.date,
        authorization_number=move.l10n_ec_sri_support_auth or None,
        total_without_taxes=net,
        total=total,
        taxes=tuple(taxes.values()),
        withholdings=tuple(
            WithheldTax(
                tax=ln.kind,
                code=ln.code,
                base=money(ln.base),
                rate=normalize_rate(ln.rate),
                amount=money(ln.amount),
            )
            for ln in move.l10n_ec_withhold_line_ids
        ),
        payments=(Payment(method=method, total=total),),
    )


def withholding(move):
    """The core ``Withholding`` of a posted withholding entry."""
    common = {
        "issuer": issuer(move),
        "subject": buyer(move),
        "issue_date": move.date,
        "additional": additional_fields(move),
    }
    estab, point, sequential = split_number(move.name, move.display_name)
    partner = move.partner_id.commercial_partner_id
    subject = common["subject"]
    return Withholding(
        establishment=estab,
        emission_point=point,
        sequential=int(sequential),
        documents=(supporting_document(move),),
        related_party=bool(partner.l10n_ec_sri_related_party),
        subject_type=(
            ("02" if partner.is_company else "01")
            if subject.id_type is BuyerIdType.EXTERIOR
            else None
        ),
        **common,
    )


# --- reimbursements ---------------------------------------------------------------


def core_reimbursement(record):
    """The core ``Reimbursement`` of an ``l10n_ec.sri.reimbursement`` record."""
    try:
        taxes = []
        for row in record.tax_ids:
            code, percentage_code, rate = _sri_tax(row.tax_id)
            taxes.append(
                TaxDetail(
                    code, percentage_code, rate, money(row.base), money(row.amount)
                )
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
            taxes=tuple(taxes),
            country_code=(record.country_code or "").strip() or None,
        )
    except ValueError as exc:
        raise UserError(
            _(
                "Reimbursed document %(number)s: %(error)s",
                number="%s-%s-%s"
                % (record.establishment, record.emission_point, record.sequential),
                error=exc,
            )
        ) from None


def reimbursements(move):
    """The reimbursed documents of ``move`` (factura or liquidación)."""
    return tuple(core_reimbursement(r) for r in move.l10n_ec_reimbursement_ids)


# --- documents --------------------------------------------------------------------


def settlement(move):
    """The core ``PurchaseSettlement`` of a vendor bill (codDoc 03).

    The supplier is a person who cannot issue a factura; the company issues the
    document in its name. The schema only allows IVA taxes.
    """
    supplier = buyer(move, supplier=True)
    estab, point, sequential = split_number(move.name, move.display_name)
    lines = product_lines(move)
    for line in lines:
        for tax in line.taxes:
            if tax.code != TaxCode.IVA.value:
                raise UserError(
                    _(
                        "A purchase settlement only takes IVA taxes: line '%s' has "
                        "another kind of tax (ICE or IRBPNR). Remove it to issue "
                        "the settlement.",
                        line.description[:60],
                    )
                )
    total = _lines_total(lines)
    _check_total(move, total)
    return PurchaseSettlement(
        issuer=issuer(move),
        supplier=supplier,
        issue_date=move.invoice_date,
        establishment=estab,
        emission_point=point,
        sequential=int(sequential),
        lines=lines,
        payments=payments(move, total),
        additional=additional_fields(move),
        reimbursements=reimbursements(move),
    )


def build(move, code):
    """The core document of ``move`` (``code`` is its SRI codDoc)."""
    if move.currency_id.name != "USD":
        raise UserError(_("SRI documents must be issued in USD."))
    if code == DocumentType.LIQUIDACION_COMPRA.value:
        try:
            return settlement(move)
        except ValueError as exc:
            raise UserError(
                _("The document is not valid for the SRI: %s", exc)
            ) from None
    if code == DocumentType.COMPROBANTE_RETENCION.value:
        try:
            return withholding(move)
        except ValueError as exc:
            raise UserError(
                _("The document is not valid for the SRI: %s", exc)
            ) from None
    estab, point, sequential = split_number(move.name, move.display_name)
    common = {
        "issuer": issuer(move),
        "buyer": buyer(move),
        "issue_date": move.invoice_date,
        "establishment": estab,
        "emission_point": point,
        "sequential": int(sequential),
        "additional": additional_fields(move),
    }
    try:
        if code == "01":
            lines = product_lines(move)
            total = _lines_total(lines)
            _check_total(move, total)
            if (
                common["buyer"].is_consumidor_final
                and total > CONSUMIDOR_FINAL_MAX_TOTAL
            ):
                raise UserError(
                    _(
                        "A final consumer (consumidor final) cannot be invoiced for "
                        "more than USD %(limit)s and this document is USD %(total)s. "
                        "Identify the customer with their RUC, cédula or passport.",
                        limit=CONSUMIDOR_FINAL_MAX_TOTAL,
                        total=total,
                    )
                )
            return Invoice(
                lines=lines,
                payments=payments(move, total),
                reimbursements=reimbursements(move),
                **common,
            )
        if move.l10n_ec_reimbursement_ids:
            raise UserError(
                _(
                    "Reimbursed documents can only be declared on an invoice or a "
                    "purchase settlement, not on a credit or debit note."
                )
            )
        if code == "04":
            doc_type, number, date = _reference(move, move.reversed_entry_id)
            return CreditNote(
                lines=product_lines(move),
                modified_doc_type=doc_type,
                modified_doc_number=number,
                modified_doc_date=date,
                reason=clip(move.ref) or _("Credit note"),
                **common,
            )
        if code == "05":
            doc_type, number, date = _reference(move, move.debit_origin_id)
            lines = product_lines(move)
            motives = tuple(DebitMotive(ln.description, ln.net) for ln in lines)
            grouped = {}
            for line in lines:
                for tax in line.taxes:
                    base, amount, ref = grouped.get(
                        (tax.code, tax.percentage_code),
                        (Decimal("0.00"), Decimal("0.00"), tax),
                    )
                    grouped[(tax.code, tax.percentage_code)] = (
                        base + tax.taxable_base,
                        amount + tax.amount,
                        ref,
                    )
            taxes = tuple(
                TaxDetail(c, p, ref.rate, base, amount)
                for (c, p), (base, amount, ref) in grouped.items()
            )
            total = sum((m.amount for m in motives), Decimal("0.00")) + sum(
                (t.amount for t in taxes), Decimal("0.00")
            )
            _check_total(move, total)
            return DebitNote(
                motives=motives,
                taxes=taxes,
                payments=payments(move, total),
                modified_doc_type=doc_type,
                modified_doc_number=number,
                modified_doc_date=date,
                **common,
            )
    except ValueError as exc:
        raise UserError(_("The document is not valid for the SRI: %s", exc)) from None
    raise UserError(_("Unsupported SRI document type %s.", code))
