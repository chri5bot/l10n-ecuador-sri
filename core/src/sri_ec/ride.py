"""Data for the RIDE (printed representation), read from the signed XML itself.

Reading the XML that the SRI authorized (instead of the live host records) guarantees
the printed document says exactly what was authorized, even if the customer or the
company changed afterwards. Both adapters render the RIDE from this dict.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from lxml import etree

from sri_ec.catalogs import PAYMENT_FORMS

TITLES = {
    "factura": "FACTURA",
    "notaCredito": "NOTA DE CRÉDITO",
    "notaDebito": "NOTA DE DÉBITO",
    "comprobanteRetencion": "COMPROBANTE DE RETENCIÓN",
    "liquidacionCompra": "LIQUIDACIÓN DE COMPRA DE BIENES Y PRESTACIÓN DE SERVICIOS",
    "guiaRemision": "GUÍA DE REMISIÓN",
}
INFO_TAGS = {"comprobanteRetencion": "infoCompRetencion"}
# Supporting documents of a retención (ATS table 4); other codes are printed as is.
SUPPORT_DOC_NAMES = {
    "01": "FACTURA",
    "02": "NOTA DE VENTA RISE",
    "03": "LIQUIDACIÓN DE COMPRA",
    "04": "NOTA DE CRÉDITO",
    "05": "NOTA DE DÉBITO",
    "41": "COMPROBANTE DE VENTA EMITIDO POR REEMBOLSO",
}
RETENTION_TAXES = {"1": "RENTA", "2": "IVA", "6": "ISD"}
BUYER_ID_TYPES = {
    "04": "RUC",
    "05": "CÉDULA",
    "06": "PASAPORTE",
    "07": "CONSUMIDOR FINAL",
    "08": "IDENTIFICACIÓN DEL EXTERIOR",
}
DOC_NAMES = {
    "01": "FACTURA",
    "04": "NOTA DE CRÉDITO",
    "05": "NOTA DE DÉBITO",
    "03": "LIQUIDACIÓN DE COMPRA",
    "06": "GUÍA DE REMISIÓN",
    "07": "COMPROBANTE DE RETENCIÓN",
}
# IVA codigoPorcentaje -> (subtotal label, IVA amount label or None when no IVA is due)
IVA_LABELS = {
    "0": ("SUBTOTAL 0%", None),
    "2": ("SUBTOTAL 12%", "IVA 12%"),
    "3": ("SUBTOTAL 14%", "IVA 14%"),
    "4": ("SUBTOTAL 15%", "IVA 15%"),
    "5": ("SUBTOTAL 5%", "IVA 5%"),
    "6": ("SUBTOTAL No objeto de IVA", None),
    "7": ("SUBTOTAL Exento de IVA", None),
    "8": ("SUBTOTAL IVA diferenciado", "IVA diferenciado"),
    "10": ("SUBTOTAL 13%", "IVA 13%"),
}
ECUADOR_TZ = timezone(timedelta(hours=-5))
# Rendering the PDF can fail for reasons outside the document (wkhtmltopdf, base URL):
# the authorization stands and the adapters retry a bounded number of times.
RIDE_MAX_ATTEMPTS = 5
_RETRY_BASE = timedelta(minutes=5)
_RETRY_CAP = timedelta(hours=2)
GRAN_CONTRIBUYENTE = "Gran Contribuyente"
PROVIDER_FIELD = "RUC Proveedor"


# Receptor fields by document: (id type, identification, name, address).
_PARTY_TAGS = {
    "comprobanteRetencion": (
        "tipoIdentificacionSujetoRetenido",
        "identificacionSujetoRetenido",
        "razonSocialSujetoRetenido",
        "",
    ),
    "liquidacionCompra": (
        "tipoIdentificacionProveedor",
        "identificacionProveedor",
        "razonSocialProveedor",
        "direccionProveedor",
    ),
    "guiaRemision": (
        "tipoIdentificacionTransportista",
        "rucTransportista",
        "razonSocialTransportista",
        "",
    ),
}
_BUYER_TAGS = (
    "tipoIdentificacionComprador",
    "identificacionComprador",
    "razonSocialComprador",
    "direccionComprador",
)


def _text(node, path, default=""):
    found = node.find(path) if node is not None and path else None
    return (found.text or "").strip() if found is not None and found.text else default


def _money(node, path):
    return f"{float(_text(node, path, '0') or 0):.2f}"


def _tax_rows(total_nodes):
    """Subtotal and tax rows; zero bases (and zero taxes) are left out."""
    subtotals, taxes = [], []
    for node in total_nodes:
        code = _text(node, "codigo")
        pct = _text(node, "codigoPorcentaje")
        base = float(_text(node, "baseImponible", "0") or 0)
        amount = float(_text(node, "valor", "0") or 0)
        if code == "2":
            label, tax_label = IVA_LABELS.get(pct, ("SUBTOTAL IVA", "IVA"))
            if base:
                subtotals.append((label, f"{base:.2f}"))
            if tax_label and amount:
                taxes.append((tax_label, f"{amount:.2f}"))
        elif amount:
            taxes.append(("ICE" if code == "3" else "IRBPNR", f"{amount:.2f}"))
    return subtotals, taxes


def retry_delay(attempts):
    """Wait before the next render attempt after ``attempts`` failures (5 min, x3)."""
    delay = _RETRY_BASE * (3 ** max(attempts - 1, 0))
    return min(delay, _RETRY_CAP)


def should_retry(attempts):
    """True while the failed render attempts are below the bound."""
    return attempts < RIDE_MAX_ATTEMPTS


class RideError(ValueError):
    """The XML is not a supported SRI document."""


def _parse(xml):
    try:
        return etree.fromstring(xml)
    except etree.XMLSyntaxError:
        raise RideError("The document is not well-formed XML.") from None


def _unwrap(root):
    """``(comprobante root, authorization number, authorization date)``."""
    number, date = "", ""
    if etree.QName(root).localname == "autorizacion":
        number = (root.findtext("numeroAutorizacion") or "").strip()
        date = (root.findtext("fechaAutorizacion") or "").strip()
        voucher = root.findtext("comprobante")
        if not voucher or not voucher.strip():
            raise RideError("The authorization envelope has no comprobante.")
        root = _parse(voucher.strip().encode("utf-8"))
    if etree.QName(root).localname not in TITLES:
        raise RideError("Unsupported document type for the RIDE.")
    return root, number, date


def _format_ect(moment):
    return moment.astimezone(ECUADOR_TZ).strftime("%d/%m/%Y %H:%M:%S")


def _authorization_date(host_date, envelope_date):
    """Authorization moment printed in Ecuador time; host value wins."""
    if host_date is not None:
        if host_date.tzinfo is None:
            host_date = host_date.replace(tzinfo=timezone.utc)
        return _format_ect(host_date)
    if envelope_date:
        try:
            parsed = datetime.fromisoformat(envelope_date)
        except ValueError:
            return ""
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=ECUADOR_TZ)
        return _format_ect(parsed)
    return ""


def _withholding_values(root, info):
    """Period data plus one row per retención of every supporting document."""
    period = _text(info, "periodoFiscal")
    rows, total = [], Decimal(0)
    for doc in root.findall("docsSustento/docSustento"):
        code = _text(doc, "codDocSustento")
        digits = _text(doc, "numDocSustento")
        number = (
            f"{digits[:3]}-{digits[3:6]}-{digits[6:]}" if len(digits) == 15 else digits
        )
        for item in doc.findall("retenciones/retencion"):
            total += Decimal(_text(item, "valorRetenido", "0") or "0")
            tax = _text(item, "codigo")
            rows.append(
                {
                    "document": SUPPORT_DOC_NAMES.get(code, code),
                    "number": number,
                    "date": _text(doc, "fechaEmisionDocSustento"),
                    "period": period,
                    "base": _money(item, "baseImponible"),
                    "tax": RETENTION_TAXES.get(tax, tax),
                    "code": _text(item, "codigoRetencion"),
                    "rate": _money(item, "porcentajeRetener"),
                    "amount": _money(item, "valorRetenido"),
                }
            )
    return {
        "period": period,
        "related_party": _text(info, "parteRel", "NO"),
        "rows": rows,
        "total": total,
    }


def _key_date(tributaria):
    """dd/mm/aaaa from the access key: a guía de remisión has no fechaEmision tag."""
    key = _text(tributaria, "claveAcceso")
    if len(key) < 8 or not key[:8].isdigit():
        return ""
    return f"{key[:2]}/{key[2:4]}/{key[4:8]}"


def _dispatch_values(root, info):
    """Transport data plus one entry per destinatario with its goods."""
    recipients = []
    for node in root.findall("destinatarios/destinatario"):
        code = _text(node, "codDocSustento")
        support = None
        if code:
            support = {
                "type": SUPPORT_DOC_NAMES.get(code, code),
                "number": _text(node, "numDocSustento"),
                "date": _text(node, "fechaEmisionDocSustento"),
                "authorization": _text(node, "numAutDocSustento"),
            }
        recipients.append(
            {
                "identification": _text(node, "identificacionDestinatario"),
                "name": _text(node, "razonSocialDestinatario"),
                "address": _text(node, "dirDestinatario"),
                "reason": _text(node, "motivoTraslado"),
                "route": _text(node, "ruta"),
                "customs_document": _text(node, "docAduaneroUnico"),
                "destination_establishment": _text(node, "codEstabDestino"),
                "support": support,
                "lines": [
                    {
                        "code": _text(d, "codigoInterno"),
                        "additional_code": _text(d, "codigoAdicional"),
                        "description": _text(d, "descripcion"),
                        "quantity": _text(d, "cantidad"),
                        "details": [
                            (a.get("nombre"), a.get("valor"))
                            for a in d.findall("detallesAdicionales/detAdicional")
                        ],
                    }
                    for d in node.findall("detalles/detalle")
                ],
            }
        )
    return {
        "carrier_rise": _text(info, "rise"),
        "departure_address": _text(info, "dirPartida"),
        "start": _text(info, "fechaIniTransporte"),
        "end": _text(info, "fechaFinTransporte"),
        "plate": _text(info, "placa"),
        "recipients": recipients,
    }


def _sum(node, tag):
    """Two-decimal sum of ``tag`` over the detalleImpuesto rows of ``node``."""
    rows = node.findall("detalleImpuestos/detalleImpuesto")
    return f"{sum(Decimal(_text(r, tag, '0') or '0') for r in rows):.2f}"


def _reimbursement_values(root, info):
    """Total plus one row per reimbursed document, or ``None`` without any."""
    nodes = root.findall("reembolsos/reembolsoDetalle")
    if not nodes:
        return None
    rows = []
    for node in nodes:
        code = _text(node, "codDocReembolso")
        rows.append(
            {
                "document": SUPPORT_DOC_NAMES.get(code, code),
                "supplier_id_type": BUYER_ID_TYPES.get(
                    _text(node, "tipoIdentificacionProveedorReembolso"), ""
                ),
                "supplier_identification": _text(
                    node, "identificacionProveedorReembolso"
                ),
                "number": "-".join(
                    (
                        _text(node, "estabDocReembolso"),
                        _text(node, "ptoEmiDocReembolso"),
                        _text(node, "secuencialDocReembolso"),
                    )
                ),
                "date": _text(node, "fechaEmisionDocReembolso"),
                "authorization": _text(node, "numeroautorizacionDocReemb"),
                "base": _sum(node, "baseImponibleReembolso"),
                "tax": _sum(node, "impuestoReembolso"),
            }
        )
    return {"total": _money(info, "totalComprobantesReembolso"), "rows": rows}


def ride_values(xml, *, authorization_number="", authorization_date=None):
    """A plain dict with everything the RIDE template prints.

    ``xml``: the signed comprobante or the authorization envelope returned by the SRI.
    ``authorization_number`` / ``authorization_date`` (naive datetimes are UTC) come
    from the host record and win over the envelope; the date is printed in Ecuador
    time.
    """
    root, envelope_number, envelope_date = _unwrap(_parse(xml))
    kind = etree.QName(root).localname
    tributaria = root.find("infoTributaria")
    info = root.find(INFO_TAGS.get(kind) or "info" + kind[0].upper() + kind[1:])
    additional = [
        (n.get("nombre"), (n.text or "").strip())
        for n in root.findall("infoAdicional/campoAdicional")
    ]
    gran = [value for name, value in additional if name == GRAN_CONTRIBUYENTE]
    extras = [(n, v) for n, v in additional if n != GRAN_CONTRIBUYENTE]
    withheld = kind == "comprobanteRetencion"
    party_tags = _PARTY_TAGS.get(kind, _BUYER_TAGS)
    values = {
        "title": TITLES[kind],
        "kind": kind,
        "environment": "PRODUCCIÓN"
        if _text(tributaria, "ambiente") == "2"
        else "PRUEBAS",
        "emission": "NORMAL",
        "number": "-".join(
            (
                _text(tributaria, "estab"),
                _text(tributaria, "ptoEmi"),
                _text(tributaria, "secuencial").zfill(9),
            )
        ),
        "access_key": _text(tributaria, "claveAcceso"),
        "authorization_number": authorization_number or envelope_number,
        "authorization_date": _authorization_date(authorization_date, envelope_date),
        "issuer": {
            "legal_name": _text(tributaria, "razonSocial"),
            "trade_name": _text(tributaria, "nombreComercial"),
            "ruc": _text(tributaria, "ruc"),
            "main_address": _text(tributaria, "dirMatriz"),
            "address": _text(info, "dirEstablecimiento"),
            "obligado": _text(info, "obligadoContabilidad") or "NO",
            "especial": _text(info, "contribuyenteEspecial"),
            "agente": _text(tributaria, "agenteRetencion"),
            "rimpe": _text(tributaria, "contribuyenteRimpe"),
            "gran_contribuyente": gran[0] if gran else "",
        },
        "issue_date": _text(info, "fechaEmision") or _key_date(tributaria),
        "buyer": {
            "id_type": BUYER_ID_TYPES.get(_text(info, party_tags[0]), ""),
            "identification": _text(info, party_tags[1]),
            "name": _text(info, party_tags[2]),
            "address": _text(info, party_tags[3]),
        },
        "additional": extras,
        "payments": [
            {
                "name": PAYMENT_FORMS.get(_text(p, "formaPago"), _text(p, "formaPago")),
                "total": _money(p, "total"),
                "term": (
                    f"{_text(p, 'plazo')} {_text(p, 'unidadTiempo')}"
                    if _text(p, "plazo")
                    else ""
                ),
            }
            for p in info.findall("pagos/pago")
        ],
        "modified": None,
        "withholding": None,
        "dispatch": None,
        "reimbursement": None,
        "reason": "",
        "lines": [],
        "motives": [],
        "subtotals": [],
        "taxes": [],
        "discount": None,
        "tip": None,
    }
    if withheld:
        values["withholding"] = _withholding_values(root, info)
        values["total"] = f"{values['withholding'].pop('total'):.2f}"
        return values
    if kind == "guiaRemision":
        values["dispatch"] = _dispatch_values(root, info)
        values["total"] = ""
        return values
    if kind in ("notaCredito", "notaDebito"):
        values["modified"] = {
            "type": DOC_NAMES.get(_text(info, "codDocModificado"), ""),
            "number": _text(info, "numDocModificado"),
            "date": _text(info, "fechaEmisionDocSustento"),
        }
    if kind == "notaDebito":
        values["motives"] = [
            (_text(m, "razon"), _money(m, "valor"))
            for m in root.findall("motivos/motivo")
        ]
        values["subtotals"] = [
            ("SUBTOTAL SIN IMPUESTOS", _money(info, "totalSinImpuestos"))
        ]
        subtotals, taxes = _tax_rows(info.findall("impuestos/impuesto"))
        values["subtotals"] += subtotals
        values["taxes"] = taxes
        values["total"] = _money(info, "valorTotal")
        return values
    code_tag = "codigoInterno" if kind == "notaCredito" else "codigoPrincipal"
    values["lines"] = [
        {
            "code": _text(d, code_tag),
            "description": _text(d, "descripcion"),
            "quantity": _text(d, "cantidad"),
            "unit_price": _text(d, "precioUnitario"),
            "discount": _money(d, "descuento"),
            "total": _money(d, "precioTotalSinImpuesto"),
        }
        for d in root.findall("detalles/detalle")
    ]
    subtotals, taxes = _tax_rows(info.findall("totalConImpuestos/totalImpuesto"))
    values["subtotals"] = subtotals + [
        ("SUBTOTAL SIN IMPUESTOS", _money(info, "totalSinImpuestos"))
    ]
    values["taxes"] = taxes
    if kind in ("factura", "liquidacionCompra"):
        values["discount"] = _money(info, "totalDescuento")
        tip = float(_text(info, "propina", "0") or 0)
        values["tip"] = f"{tip:.2f}" if tip else None
        values["total"] = _money(info, "importeTotal")
        values["reimbursement"] = _reimbursement_values(root, info)
    else:
        values["reason"] = _text(info, "motivo")
        values["total"] = _money(info, "valorModificacion")
    return values
