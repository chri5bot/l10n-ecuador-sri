"""Nota de débito (codDoc 05) builder: schema version 1.0.0."""

from __future__ import annotations

from lxml import etree

from sri_ec.catalogs import Environment
from sri_ec.documents import DebitNote
from sri_ec.xml import _common as c

_VERSIONS = ("1.0.0",)
DEFAULT_VERSION = "1.0.0"


def build_debit_note(
    note: DebitNote,
    environment: Environment | str,
    *,
    version: str = DEFAULT_VERSION,
    numeric_code: str | None = None,
) -> bytes:
    """Serialize ``note`` as an unsigned notaDebito XML (UTF-8 bytes)."""
    c.check_version(version, _VERSIONS, "notaDebito")
    if not note.taxes:
        raise c.XmlBuildError("notaDebito needs at least one tax (impuestos)")
    env = c.resolve_environment(environment)
    root = c.new_root("notaDebito", version)
    c.info_tributaria(root, note, env, note.access_key(env, numeric_code))

    info = etree.SubElement(root, "infoNotaDebito")
    c.sub(info, "fechaEmision", c.fmt_date(note.issue_date))
    c.sub(info, "dirEstablecimiento", note.issuer.establishment_address)
    c.buyer_fields(info, note)
    c.sub(info, "contribuyenteEspecial", note.issuer.contribuyente_especial)
    c.sub(
        info,
        "obligadoContabilidad",
        "SI" if note.issuer.obligado_contabilidad else "NO",
    )
    c.sub(info, "codDocModificado", note.modified_doc_type.value)
    c.sub(info, "numDocModificado", note.modified_doc_number)
    c.sub(info, "fechaEmisionDocSustento", c.fmt_date(note.modified_doc_date))
    c.sub(info, "totalSinImpuestos", c.fmt_money(note.total_without_taxes))
    taxes = etree.SubElement(info, "impuestos")
    for tax in note.taxes:
        c.tax_detail(etree.SubElement(taxes, "impuesto"), tax)
    c.sub(info, "valorTotal", c.fmt_money(note.grand_total))
    c.pagos(info, note.payments)

    motives = etree.SubElement(root, "motivos")
    for motive in note.motives:
        node = etree.SubElement(motives, "motivo")
        c.sub(node, "razon", motive.reason)
        c.sub(node, "valor", c.fmt_money(motive.amount))
    c.info_adicional(root, note)
    return c.serialize(root)
