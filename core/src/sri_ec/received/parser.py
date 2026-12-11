"""Read a received voucher (bare XML or the SRI ``<autorizacion>`` wrapper)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from lxml import etree

from sri_ec.access_key import is_valid_access_key
from sri_ec.catalogs import DocumentType

from .model import (
    MalformedVoucherError,
    ModifiedDocument,
    ReceivedLine,
    ReceivedTax,
    ReceivedTaxTotal,
    ReceivedVoucher,
    UnsupportedVoucherError,
)

TOLERANCE = Decimal("0.01")
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)

# root element -> (document type, info element, supported versions)
_ROOTS = {
    "factura": (
        DocumentType.FACTURA,
        "infoFactura",
        ("1.0.0", "1.1.0", "2.0.0", "2.1.0"),
    ),
    "notaCredito": (
        DocumentType.NOTA_CREDITO,
        "infoNotaCredito",
        ("1.0.0", "1.1.0"),
    ),
    "notaDebito": (DocumentType.NOTA_DEBITO, "infoNotaDebito", ("1.0.0",)),
}
_TOTAL_FIELD = {
    DocumentType.FACTURA: "importeTotal",
    DocumentType.NOTA_CREDITO: "valorModificacion",
    DocumentType.NOTA_DEBITO: "valorTotal",
}


def parse_received_voucher(source: bytes | str) -> ReceivedVoucher:
    """Parse a supplier voucher; raises a :class:`ReceivedVoucherError` subclass.

    Totals are cross-checked and any mismatch lands in ``discrepancies``.
    """
    root = _parse_xml(source, "voucher")
    authorization_number = None
    if _name(root) == "autorizacion":
        authorization_number = _text(root, "numeroAutorizacion")
        inner = root.find("comprobante")
        if inner is None or not (inner.text or "").strip():
            raise MalformedVoucherError("authorization has no comprobante")
        root = _parse_xml(inner.text.strip(), "comprobante")
    return _read(root, authorization_number)


def _parse_xml(source: bytes | str, what: str):
    if isinstance(source, str):
        source = source.encode("utf-8")
    try:
        return etree.fromstring(source, _PARSER)
    except etree.XMLSyntaxError as exc:
        raise MalformedVoucherError(f"{what} is not well-formed XML: {exc}") from exc


def _name(el) -> str:
    return etree.QName(el).localname


def _text(parent, tag: str) -> str | None:
    el = parent.find(tag)
    if el is None or el.text is None or not el.text.strip():
        return None
    return el.text.strip()


def _required(parent, tag: str) -> str:
    value = _text(parent, tag)
    if value is None:
        raise MalformedVoucherError(f"missing {tag}")
    return value


def _decimal(parent, tag: str, default: Decimal | None = None) -> Decimal:
    raw = _text(parent, tag)
    if raw is None:
        if default is None:
            raise MalformedVoucherError(f"missing {tag}")
        return default
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise MalformedVoucherError(f"{tag} is not a number: {raw!r}") from None
    if not value.is_finite():
        raise MalformedVoucherError(f"{tag} is not a number: {raw!r}")
    return value


def _date(parent, tag: str) -> date:
    raw = _required(parent, tag)
    try:
        return datetime.strptime(raw, "%d/%m/%Y").date()
    except ValueError:
        raise MalformedVoucherError(
            f"{tag} is not a dd/mm/yyyy date: {raw!r}"
        ) from None


def _read(root, authorization_number: str | None) -> ReceivedVoucher:
    name = _name(root)
    if name not in _ROOTS:
        raise UnsupportedVoucherError(f"unsupported voucher root element: {name!r}")
    doc_type, info_tag, versions = _ROOTS[name]
    version = root.get("version")
    if version not in versions:
        raise UnsupportedVoucherError(
            f"unsupported {name} version: {version!r} (expected one of {versions})"
        )
    tributaria = root.find("infoTributaria")
    info = root.find(info_tag)
    if tributaria is None or info is None:
        raise MalformedVoucherError(f"missing infoTributaria or {info_tag}")
    if _required(tributaria, "codDoc") != doc_type.value:
        raise MalformedVoucherError(f"codDoc does not match the {name} root")
    access_key = _required(tributaria, "claveAcceso")
    if not is_valid_access_key(access_key):
        raise MalformedVoucherError(f"invalid access key: {access_key!r}")

    lines, tax_totals = _lines_and_taxes(root, info, doc_type)
    total_without_taxes = _decimal(info, "totalSinImpuestos")
    total = _decimal(info, _TOTAL_FIELD[doc_type])
    tip = _decimal(info, "propina", Decimal(0))
    iva_refund = _iva_refund(info)
    return ReceivedVoucher(
        doc_type=doc_type,
        version=version,
        access_key=access_key,
        issuer_ruc=_required(tributaria, "ruc"),
        issuer_name=_required(tributaria, "razonSocial"),
        issuer_trade_name=_text(tributaria, "nombreComercial"),
        issuer_address=_required(tributaria, "dirMatriz"),
        establishment_address=_text(info, "dirEstablecimiento"),
        establishment=_required(tributaria, "estab"),
        emission_point=_required(tributaria, "ptoEmi"),
        sequential=_required(tributaria, "secuencial"),
        issue_date=_date(info, "fechaEmision"),
        buyer_id_type=_text(info, "tipoIdentificacionComprador"),
        buyer_identification=_required(info, "identificacionComprador"),
        buyer_name=_required(info, "razonSocialComprador"),
        lines=lines,
        tax_totals=tax_totals,
        total_without_taxes=total_without_taxes,
        total=total,
        modified_document=_modified(info, doc_type),
        authorization_number=authorization_number,
        discrepancies=_cross_check(
            lines, tax_totals, total_without_taxes, total, tip, iva_refund
        ),
        iva_refund=iva_refund,
    )


def _modified(info, doc_type: DocumentType) -> ModifiedDocument | None:
    if doc_type is DocumentType.FACTURA:
        return None
    raw_type = _required(info, "codDocModificado")
    try:
        modified_type = DocumentType(raw_type)
    except ValueError:
        raise MalformedVoucherError(f"unknown codDocModificado: {raw_type!r}") from None
    return ModifiedDocument(
        doc_type=modified_type,
        number=_required(info, "numDocModificado"),
        issue_date=_date(info, "fechaEmisionDocSustento"),
    )


def _tax(el) -> ReceivedTax:
    has_rate = _text(el, "tarifa") is not None
    return ReceivedTax(
        code=_required(el, "codigo"),
        percentage_code=_required(el, "codigoPorcentaje"),
        rate=_decimal(el, "tarifa") if has_rate else None,
        base=_decimal(el, "baseImponible"),
        amount=_decimal(el, "valor"),
    )


def _children(parent, tag: str):
    container = parent.find(tag)
    return list(container) if container is not None else []


def _lines_and_taxes(root, info, doc_type: DocumentType):
    if doc_type is DocumentType.NOTA_DEBITO:
        lines = tuple(_reason_line(m) for m in _children(root, "motivos"))
        totals = _group([_tax(t) for t in _children(info, "impuestos")])
    else:
        lines = tuple(_line(d) for d in _children(root, "detalles"))
        totals = tuple(
            ReceivedTaxTotal(
                code=_required(t, "codigo"),
                percentage_code=_required(t, "codigoPorcentaje"),
                base=_decimal(t, "baseImponible"),
                amount=_decimal(t, "valor"),
            )
            for t in _children(info, "totalConImpuestos")
        )
    if not lines:
        raise MalformedVoucherError("voucher has no lines")
    return lines, totals


def _group(taxes) -> tuple[ReceivedTaxTotal, ...]:
    grouped: dict[tuple[str, str], tuple[Decimal, Decimal]] = {}
    for t in taxes:
        base, amount = grouped.get((t.code, t.percentage_code), (Decimal(0),) * 2)
        grouped[(t.code, t.percentage_code)] = (base + t.base, amount + t.amount)
    return tuple(
        ReceivedTaxTotal(code, pct, base, amount)
        for (code, pct), (base, amount) in grouped.items()
    )


def _line(el) -> ReceivedLine:
    return ReceivedLine(
        main_code=_text(el, "codigoPrincipal") or _text(el, "codigoInterno"),
        auxiliary_code=_text(el, "codigoAuxiliar") or _text(el, "codigoAdicional"),
        description=_required(el, "descripcion"),
        quantity=_decimal(el, "cantidad"),
        unit_price=_decimal(el, "precioUnitario"),
        discount=_decimal(el, "descuento", Decimal(0)),
        subtotal=_decimal(el, "precioTotalSinImpuesto"),
        taxes=tuple(_tax(t) for t in _children(el, "impuestos")),
    )


def _reason_line(el) -> ReceivedLine:
    value = _decimal(el, "valor")
    return ReceivedLine(
        main_code=None,
        auxiliary_code=None,
        description=_required(el, "razon"),
        quantity=Decimal(1),
        unit_price=value,
        discount=Decimal(0),
        subtotal=value,
    )


def _iva_refund(info) -> Decimal:
    """Sum of the voucher's valorDevolucionIva values (ficha v2.34, annex 20)."""
    total = Decimal(0)
    for el in info.iter("valorDevolucionIva"):
        try:
            total += Decimal((el.text or "").strip())
        except ArithmeticError as exc:
            message = f"invalid valorDevolucionIva: {el.text!r}"
            raise MalformedVoucherError(message) from exc
    return total


def _cross_check(
    lines, tax_totals, total_without_taxes, total, tip, iva_refund
) -> tuple[str, ...]:
    found = []
    lines_sum = sum((line.subtotal for line in lines), Decimal(0))
    if abs(lines_sum - total_without_taxes) > TOLERANCE:
        found.append(
            f"lines add up to {lines_sum}"
            f" but totalSinImpuestos is {total_without_taxes}"
        )
    taxes_sum = sum((t.amount for t in tax_totals), Decimal(0))
    expected = total_without_taxes + taxes_sum + tip - iva_refund
    if abs(expected - total) > TOLERANCE:
        found.append(
            f"subtotal {total_without_taxes} + taxes {taxes_sum}"
            f" + tip {tip} - IVA refund {iva_refund} is {expected}"
            f" but the total is {total}"
        )
    return tuple(found)
