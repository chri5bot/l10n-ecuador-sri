"""Guía de remisión (codDoc 06) builder: schema version 1.1.0."""

from __future__ import annotations

from lxml import etree

from sri_ec.catalogs import Environment
from sri_ec.documents import DispatchGuide, DispatchItem, Recipient
from sri_ec.xml import _common as c

_VERSIONS = ("1.1.0",)
DEFAULT_VERSION = "1.1.0"


def build_dispatch_guide(
    guide: DispatchGuide,
    environment: Environment | str,
    *,
    version: str = DEFAULT_VERSION,
    numeric_code: str | None = None,
) -> bytes:
    """Serialize ``guide`` as an unsigned guiaRemision XML (UTF-8 bytes)."""
    c.check_version(version, _VERSIONS, "guiaRemision")
    env = c.resolve_environment(environment)
    root = c.new_root("guiaRemision", version)
    c.info_tributaria(root, guide, env, guide.access_key(env, numeric_code))

    info = etree.SubElement(root, "infoGuiaRemision")
    issuer = guide.issuer
    carrier = guide.carrier
    c.sub(info, "dirEstablecimiento", issuer.establishment_address)
    c.sub(info, "dirPartida", guide.departure_address)
    c.sub(info, "razonSocialTransportista", carrier.name)
    c.sub(info, "tipoIdentificacionTransportista", carrier.id_type.value)
    c.sub(info, "rucTransportista", carrier.identification)
    c.sub(info, "rise", carrier.rise)
    # This schema puts obligadoContabilidad before contribuyenteEspecial.
    c.sub(info, "obligadoContabilidad", "SI" if issuer.obligado_contabilidad else "NO")
    c.sub(info, "contribuyenteEspecial", issuer.contribuyente_especial)
    c.sub(info, "fechaIniTransporte", c.fmt_date(guide.transport_start))
    c.sub(info, "fechaFinTransporte", c.fmt_date(guide.transport_end))
    c.sub(info, "placa", guide.plate)

    block = etree.SubElement(root, "destinatarios")
    for recipient in guide.recipients:
        _recipient(block, recipient)
    c.info_adicional(root, guide)
    return c.serialize(root)


def _recipient(parent, recipient: Recipient) -> None:
    node = etree.SubElement(parent, "destinatario")
    c.sub(node, "identificacionDestinatario", recipient.identification)
    c.sub(node, "razonSocialDestinatario", recipient.name)
    c.sub(node, "dirDestinatario", recipient.address)
    c.sub(node, "motivoTraslado", recipient.transfer_reason)
    c.sub(node, "docAduaneroUnico", recipient.customs_document)
    c.sub(node, "codEstabDestino", recipient.destination_establishment)
    c.sub(node, "ruta", recipient.route)
    c.sub(node, "codDocSustento", recipient.support_doc_code)
    c.sub(node, "numDocSustento", recipient.support_doc_number)
    c.sub(node, "numAutDocSustento", recipient.support_authorization)
    if recipient.support_doc_date is not None:
        c.sub(node, "fechaEmisionDocSustento", c.fmt_date(recipient.support_doc_date))
    items = etree.SubElement(node, "detalles")
    for item in recipient.items:
        _item(items, item)


def _item(parent, item: DispatchItem) -> None:
    node = etree.SubElement(parent, "detalle")
    c.sub(node, "codigoInterno", item.internal_code)
    c.sub(node, "codigoAdicional", item.additional_code)
    c.sub(node, "descripcion", item.description)
    c.sub(node, "cantidad", c.fmt_decimal(item.quantity, 6))
    if item.details:
        block = etree.SubElement(node, "detallesAdicionales")
        for detail in item.details:
            etree.SubElement(
                block,
                "detAdicional",
                nombre=c.clean_text(detail.name, name="detAdicional nombre"),
                valor=c.clean_text(detail.value, name="detAdicional valor"),
            )
