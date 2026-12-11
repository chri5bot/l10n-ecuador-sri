"""Liquidación de compra (codDoc 03) builder: schema version 1.1.0."""

from __future__ import annotations

from decimal import Decimal

from lxml import etree

from sri_ec.catalogs import Environment
from sri_ec.documents import PurchaseSettlement
from sri_ec.xml import _common as c

_VERSIONS = ("1.1.0",)
DEFAULT_VERSION = "1.1.0"


def build_purchase_settlement(
    doc: PurchaseSettlement,
    environment: Environment | str,
    *,
    version: str = DEFAULT_VERSION,
    numeric_code: str | None = None,
) -> bytes:
    """Serialize ``doc`` as an unsigned liquidacionCompra XML (UTF-8 bytes)."""
    c.check_version(version, _VERSIONS, "liquidacionCompra")
    env = c.resolve_environment(environment)
    root = c.new_root("liquidacionCompra", version)
    c.info_tributaria(root, doc, env, doc.access_key(env, numeric_code))

    info = etree.SubElement(root, "infoLiquidacionCompra")
    c.sub(info, "fechaEmision", c.fmt_date(doc.issue_date))
    c.issuer_fields(info, doc)
    supplier = doc.supplier
    c.sub(info, "tipoIdentificacionProveedor", supplier.id_type.value)
    c.sub(info, "razonSocialProveedor", supplier.name)
    c.sub(info, "identificacionProveedor", supplier.identification)
    c.sub(info, "direccionProveedor", supplier.address)
    c.sub(info, "totalSinImpuestos", c.fmt_money(doc.total_without_taxes))
    c.sub(info, "totalDescuento", c.fmt_money(doc.total_discount))
    c.reimbursement_totals(info, doc)
    _total_con_impuestos(info, doc)
    c.sub(info, "importeTotal", c.fmt_money(doc.grand_total))
    c.sub(info, "moneda", doc.currency)
    c.pagos(info, doc.payments)

    c.detalles(
        root,
        doc.lines,
        places=6,
        code_tags=("codigoPrincipal", "codigoAuxiliar"),
    )
    c.reembolsos(root, doc)
    c.info_adicional(root, doc)
    return c.serialize(root)


def _total_con_impuestos(info, doc: PurchaseSettlement) -> None:
    """totalImpuesto rows with ``tarifa`` (the ficha requires it for a settlement).

    The rate is the one every line of the group shares; when the lines of one group
    disagree (IVA diferenciado) the optional element is left out.
    """
    rates: dict[tuple[str, str], set[Decimal]] = {}
    for line in doc.lines:
        for tax in line.taxes:
            rates.setdefault((tax.code, tax.percentage_code), set()).add(tax.rate)

    block = etree.SubElement(info, "totalConImpuestos")
    for total in doc.tax_totals:
        node = etree.SubElement(block, "totalImpuesto")
        c.sub(node, "codigo", total.code)
        c.sub(node, "codigoPorcentaje", total.percentage_code)
        c.sub(node, "baseImponible", c.fmt_money(total.taxable_base))
        group = rates[(total.code, total.percentage_code)]
        if len(group) == 1:
            c.sub(node, "tarifa", c.fmt_money(next(iter(group))))
        c.sub(node, "valor", c.fmt_money(total.amount))
