"""Comprobante de retención (codDoc 07) builder: schema version 2.0.0."""

from __future__ import annotations

from lxml import etree

from sri_ec.catalogs import Environment
from sri_ec.documents import SupportingDocument, Withholding
from sri_ec.xml import _common as c

SUPPORTED_VERSIONS = ("2.0.0",)
DEFAULT_VERSION = "2.0.0"


def build_withholding(
    doc: Withholding,
    environment: Environment | str,
    *,
    version: str = DEFAULT_VERSION,
    numeric_code: str | None = None,
) -> bytes:
    """Serialize ``doc`` as an unsigned comprobanteRetencion XML (UTF-8 bytes)."""
    c.check_version(version, SUPPORTED_VERSIONS, "comprobanteRetencion")
    env = c.resolve_environment(environment)
    root = c.new_root("comprobanteRetencion", version)
    c.info_tributaria(root, doc, env, doc.access_key(env, numeric_code))

    info = etree.SubElement(root, "infoCompRetencion")
    c.sub(info, "fechaEmision", c.fmt_date(doc.issue_date))
    c.issuer_fields(info, doc)
    subject = doc.subject
    c.sub(info, "tipoIdentificacionSujetoRetenido", subject.id_type.value)
    c.sub(info, "tipoSujetoRetenido", doc.subject_type)
    c.sub(info, "parteRel", "SI" if doc.related_party else "NO")
    c.sub(info, "razonSocialSujetoRetenido", subject.name)
    c.sub(info, "identificacionSujetoRetenido", subject.identification)
    period = doc.fiscal_period
    c.sub(info, "periodoFiscal", f"{period.month:02d}/{period.year:04d}")

    block = etree.SubElement(root, "docsSustento")
    for supporting in doc.documents:
        _supporting_document(block, supporting)
    c.info_adicional(root, doc)
    return c.serialize(root)


def _supporting_document(parent, doc: SupportingDocument) -> None:
    node = etree.SubElement(parent, "docSustento")
    c.sub(node, "codSustento", doc.support_code)
    c.sub(node, "codDocSustento", doc.doc_code)
    c.sub(node, "numDocSustento", doc.number_digits)
    c.sub(node, "fechaEmisionDocSustento", c.fmt_date(doc.issue_date))
    if doc.accounting_date is not None:
        c.sub(node, "fechaRegistroContable", c.fmt_date(doc.accounting_date))
    c.sub(node, "numAutDocSustento", doc.authorization_number)
    c.sub(node, "pagoLocExt", doc.payment_location)
    c.sub(node, "tipoRegi", doc.regime_type)
    c.sub(node, "paisEfecPago", doc.payment_country)
    c.sub(node, "aplicConvDobTrib", doc.double_taxation)
    c.sub(node, "pagExtSujRetNorLeg", doc.legal_norm_payment)
    c.sub(node, "pagoRegFis", doc.fiscal_regime_payment)
    c.sub(node, "totalSinImpuestos", c.fmt_money(doc.total_without_taxes))
    c.sub(node, "importeTotal", c.fmt_money(doc.total))

    taxes = etree.SubElement(node, "impuestosDocSustento")
    for tax in doc.taxes:
        row = etree.SubElement(taxes, "impuestoDocSustento")
        c.sub(row, "codImpuestoDocSustento", tax.code)
        c.sub(row, "codigoPorcentaje", tax.percentage_code)
        c.sub(row, "baseImponible", c.fmt_money(tax.taxable_base))
        c.sub(row, "tarifa", c.fmt_money(tax.rate))
        c.sub(row, "valorImpuesto", c.fmt_money(tax.amount))

    withheld = etree.SubElement(node, "retenciones")
    for item in doc.withholdings:
        row = etree.SubElement(withheld, "retencion")
        c.sub(row, "codigo", item.tax.value)
        c.sub(row, "codigoRetencion", item.code)
        c.sub(row, "baseImponible", c.fmt_money(item.base))
        c.sub(row, "porcentajeRetener", c.fmt_money(item.rate))
        c.sub(row, "valorRetenido", c.fmt_money(item.amount))
    c.pagos(node, doc.payments)
