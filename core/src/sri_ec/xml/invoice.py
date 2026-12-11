"""Factura (codDoc 01) builder: schema versions 1.1.0 (default) and 1.0.0."""

from __future__ import annotations

from lxml import etree

from sri_ec.catalogs import Environment
from sri_ec.documents import Invoice
from sri_ec.xml import _common as c

# Decimals allowed in cantidad / precioUnitario per schema version (Ficha técnica 9.17).
_PLACES = {"1.0.0": 2, "1.1.0": 6}
DEFAULT_VERSION = "1.1.0"


def build_invoice(
    invoice: Invoice,
    environment: Environment | str,
    *,
    version: str = DEFAULT_VERSION,
    numeric_code: str | None = None,
) -> bytes:
    """Serialize ``invoice`` as an unsigned factura XML (UTF-8 bytes)."""
    c.check_version(version, _PLACES, "factura")
    env = c.resolve_environment(environment)
    root = c.new_root("factura", version)
    c.info_tributaria(root, invoice, env, invoice.access_key(env, numeric_code))

    info = etree.SubElement(root, "infoFactura")
    c.sub(info, "fechaEmision", c.fmt_date(invoice.issue_date))
    c.issuer_fields(info, invoice)
    c.buyer_fields(info, invoice, address=True)
    c.sub(info, "totalSinImpuestos", c.fmt_money(invoice.total_without_taxes))
    c.sub(info, "totalDescuento", c.fmt_money(invoice.total_discount))
    c.reimbursement_totals(info, invoice)
    c.total_con_impuestos(info, invoice.tax_totals)
    c.sub(info, "propina", c.fmt_money(invoice.tip))
    c.sub(info, "importeTotal", c.fmt_money(invoice.grand_total))
    c.sub(info, "moneda", invoice.currency)
    c.pagos(info, invoice.payments)

    c.detalles(
        root,
        invoice.lines,
        places=_PLACES[version],
        code_tags=("codigoPrincipal", "codigoAuxiliar"),
    )
    c.reembolsos(root, invoice)
    c.info_adicional(root, invoice)
    return c.serialize(root)
