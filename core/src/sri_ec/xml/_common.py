"""Building blocks shared by every comprobante builder.

Output is deterministic: no timestamps, a fixed element order that follows the official
XSD sequences, two-space indentation and a UTF-8 declaration.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from lxml import etree

from sri_ec.catalogs import REIMBURSEMENT_DOC_CODE, EmissionType, Environment
from sri_ec.documents import TaxTotal
from sri_ec.documents import _Document as Document

MAX_ADDITIONAL_FIELDS = 15  # Ficha técnica 9.11
PROVIDER_FIELD = "RUC Proveedor"  # Annex 26

# Characters that are illegal in XML 1.0, plus the C1 controls and the noncharacters
# U+FFFE/U+FFFF; none of them can appear in an SRI document.
_STRIPPED = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff￾￿]")
_WHITESPACE = re.compile(r"\s+")
_TWO_PLACES = Decimal("0.01")


class XmlBuildError(ValueError):
    """A document cannot be turned into a valid SRI XML."""


# --- text and numbers -----------------------------------------------------------------


def clean_text(value: str, *, name: str = "text") -> str:
    """Normalize text for an SRI field.

    Control characters are dropped and every run of whitespace, newlines included
    (the XSD patterns reject ``\\n``), becomes one space. The result is NFC.
    """
    cleaned = _WHITESPACE.sub(" ", _STRIPPED.sub("", value)).strip()
    if not cleaned:
        raise XmlBuildError(f"{name} is empty after removing invalid characters")
    return unicodedata.normalize("NFC", cleaned)


def fmt_money(value: Decimal) -> str:
    """Two decimals, ROUND_HALF_UP, never exponent notation."""
    return format(value.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP), "f")


def fmt_decimal(value: Decimal, places: int) -> str:
    """Round to ``places`` decimals (half up) and keep at least two."""
    quantum = Decimal(1).scaleb(-places)
    whole, _, fraction = format(
        value.quantize(quantum, rounding=ROUND_HALF_UP), "f"
    ).partition(".")
    return f"{whole}.{fraction.rstrip('0').ljust(2, '0')}"


def fmt_date(value: date) -> str:
    return f"{value.day:02d}/{value.month:02d}/{value.year:04d}"


# --- element helpers ------------------------------------------------------------------


def sub(parent: Any, tag: str, value: str | None, *, clean: bool = True) -> Any:
    """Append ``<tag>value</tag>``; ``None`` skips the element."""
    if value is None:
        return None
    node = etree.SubElement(parent, tag)
    node.text = clean_text(value, name=tag) if clean else value
    return node


def check_version(version: str, supported: Any, what: str) -> None:
    if version not in supported:
        known = ", ".join(sorted(supported))
        raise XmlBuildError(f"{what} version {version!r} is not supported ({known})")


def new_root(tag: str, version: str) -> Any:
    root = etree.Element(tag)
    root.set("id", "comprobante")
    root.set("version", version)
    return root


def serialize(root: Any) -> bytes:
    body = etree.tostring(root, pretty_print=True, encoding="UTF-8")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + body


def resolve_environment(environment: Environment | str) -> Environment:
    try:
        return Environment(environment)
    except ValueError:
        raise XmlBuildError(f"environment must be 1 or 2: {environment!r}") from None


# --- shared blocks --------------------------------------------------------------------


def info_tributaria(
    root: Any, doc: Document, environment: Environment, access_key: str
) -> None:
    issuer = doc.issuer
    block = etree.SubElement(root, "infoTributaria")
    sub(block, "ambiente", environment.value)
    sub(block, "tipoEmision", EmissionType.NORMAL.value)
    sub(block, "razonSocial", issuer.legal_name)
    sub(block, "nombreComercial", issuer.trade_name)
    sub(block, "ruc", issuer.ruc)
    sub(block, "claveAcceso", access_key)
    sub(block, "codDoc", doc.doc_type.value)
    sub(block, "estab", doc.establishment)
    sub(block, "ptoEmi", doc.emission_point)
    sub(block, "secuencial", str(doc.sequential))
    sub(block, "dirMatriz", issuer.main_address)
    sub(block, "agenteRetencion", issuer.agente_retencion)
    sub(block, "contribuyenteRimpe", issuer.rimpe.value if issuer.rimpe else None)


def issuer_fields(info: Any, doc: Document) -> None:
    """dirEstablecimiento, contribuyenteEspecial and obligadoContabilidad."""
    issuer = doc.issuer
    sub(info, "dirEstablecimiento", issuer.establishment_address)
    sub(info, "contribuyenteEspecial", issuer.contribuyente_especial)
    sub(info, "obligadoContabilidad", "SI" if issuer.obligado_contabilidad else "NO")


def buyer_fields(info: Any, doc: Document, *, address: bool = False) -> None:
    buyer = doc.buyer
    sub(info, "tipoIdentificacionComprador", buyer.id_type.value)
    sub(info, "razonSocialComprador", buyer.name)
    sub(info, "identificacionComprador", buyer.identification)
    if address:
        sub(info, "direccionComprador", buyer.address)


def reimbursement_totals(info: Any, doc: Any) -> None:
    """codDocReembolso 41 and the three totals, only when something was reimbursed."""
    if not doc.reimbursements:
        return
    sub(info, "codDocReembolso", REIMBURSEMENT_DOC_CODE)
    sub(info, "totalComprobantesReembolso", fmt_money(doc.reimbursement_total))
    sub(info, "totalBaseImponibleReembolso", fmt_money(doc.reimbursement_base))
    sub(info, "totalImpuestoReembolso", fmt_money(doc.reimbursement_tax))


def reembolsos(root: Any, doc: Any) -> None:
    """The ``reembolsos`` block: one ``reembolsoDetalle`` per reimbursed document."""
    if not doc.reimbursements:
        return
    block = etree.SubElement(root, "reembolsos")
    for item in doc.reimbursements:
        node = etree.SubElement(block, "reembolsoDetalle")
        sub(node, "tipoIdentificacionProveedorReembolso", item.supplier_id_type.value)
        sub(node, "identificacionProveedorReembolso", item.supplier_identification)
        sub(node, "codPaisPagoProveedorReembolso", item.country_code)
        sub(node, "tipoProveedorReembolso", item.supplier_type.value)
        sub(node, "codDocReembolso", item.document_type)
        sub(node, "estabDocReembolso", item.establishment)
        sub(node, "ptoEmiDocReembolso", item.emission_point)
        sub(node, "secuencialDocReembolso", item.sequential)
        sub(node, "fechaEmisionDocReembolso", fmt_date(item.issue_date))
        sub(node, "numeroautorizacionDocReemb", item.authorization_number)
        taxes = etree.SubElement(node, "detalleImpuestos")
        for tax in item.taxes:
            row = etree.SubElement(taxes, "detalleImpuesto")
            sub(row, "codigo", tax.code)
            sub(row, "codigoPorcentaje", tax.percentage_code)
            sub(row, "tarifa", fmt_money(tax.rate))
            sub(row, "baseImponibleReembolso", fmt_money(tax.taxable_base))
            sub(row, "impuestoReembolso", fmt_money(tax.amount))


def total_con_impuestos(parent: Any, totals: tuple[TaxTotal, ...]) -> None:
    block = etree.SubElement(parent, "totalConImpuestos")
    for total in totals:
        node = etree.SubElement(block, "totalImpuesto")
        sub(node, "codigo", total.code)
        sub(node, "codigoPorcentaje", total.percentage_code)
        sub(node, "baseImponible", fmt_money(total.taxable_base))
        sub(node, "valor", fmt_money(total.amount))


def pagos(parent: Any, payments: Any) -> None:
    block = etree.SubElement(parent, "pagos")
    for payment in payments:
        node = etree.SubElement(block, "pago")
        sub(node, "formaPago", payment.method)
        sub(node, "total", fmt_money(payment.total))
        if payment.term is not None:
            sub(node, "plazo", str(payment.term))
            sub(node, "unidadTiempo", payment.time_unit)


def tax_detail(parent: Any, tax: Any) -> None:
    sub(parent, "codigo", tax.code)
    sub(parent, "codigoPorcentaje", tax.percentage_code)
    sub(parent, "tarifa", fmt_money(tax.rate))
    sub(parent, "baseImponible", fmt_money(tax.taxable_base))
    sub(parent, "valor", fmt_money(tax.amount))


def detalles(root: Any, lines: Any, *, places: int, code_tags: tuple[str, str]) -> None:
    main_tag, aux_tag = code_tags
    block = etree.SubElement(root, "detalles")
    for line in lines:
        node = etree.SubElement(block, "detalle")
        sub(node, main_tag, line.main_code)
        sub(node, aux_tag, line.aux_code)
        sub(node, "descripcion", line.description)
        sub(node, "cantidad", fmt_decimal(line.quantity, places))
        sub(node, "precioUnitario", fmt_decimal(line.unit_price, places))
        sub(node, "descuento", fmt_money(line.discount))
        sub(node, "precioTotalSinImpuesto", fmt_money(line.net))
        taxes = etree.SubElement(node, "impuestos")
        for tax in line.taxes:
            tax_detail(etree.SubElement(taxes, "impuesto"), tax)


def info_adicional(root: Any, doc: Document) -> None:
    """campoAdicional entries, plus ``RUC Proveedor`` when the issuer has one."""
    fields = [
        (clean_text(f.name, name="campoAdicional nombre"), f.value)
        for f in doc.additional
    ]
    provider = doc.issuer.provider_ruc
    if provider:
        known = [v for n, v in fields if n.casefold() == PROVIDER_FIELD.casefold()]
        if any(v != provider for v in known):
            raise XmlBuildError(
                f"additional field {PROVIDER_FIELD!r} conflicts with the issuer "
                "provider RUC"
            )
        if not known:
            fields.append((PROVIDER_FIELD, provider))
    if len(fields) > MAX_ADDITIONAL_FIELDS:
        raise XmlBuildError(
            f"infoAdicional accepts at most {MAX_ADDITIONAL_FIELDS} fields "
            f"(got {len(fields)}, including {PROVIDER_FIELD} when set)"
        )
    if not fields:
        return
    block = etree.SubElement(root, "infoAdicional")
    for name, value in fields:
        node = etree.SubElement(block, "campoAdicional", nombre=name)
        node.text = clean_text(value, name="campoAdicional")
