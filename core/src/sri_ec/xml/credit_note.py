"""Nota de crédito (codDoc 04) builder: schema version 1.1.0."""

from __future__ import annotations

from lxml import etree

from sri_ec.catalogs import Environment
from sri_ec.documents import CreditNote
from sri_ec.xml import _common as c

_PLACES = {"1.1.0": 6}
DEFAULT_VERSION = "1.1.0"


def build_credit_note(
    note: CreditNote,
    environment: Environment | str,
    *,
    version: str = DEFAULT_VERSION,
    numeric_code: str | None = None,
) -> bytes:
    """Serialize ``note`` as an unsigned notaCredito XML (UTF-8 bytes)."""
    c.check_version(version, _PLACES, "notaCredito")
    env = c.resolve_environment(environment)
    root = c.new_root("notaCredito", version)
    c.info_tributaria(root, note, env, note.access_key(env, numeric_code))

    info = etree.SubElement(root, "infoNotaCredito")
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
    c.sub(info, "valorModificacion", c.fmt_money(note.grand_total))
    c.sub(info, "moneda", "DOLAR")
    c.total_con_impuestos(info, note.tax_totals)
    c.sub(info, "motivo", note.reason)

    c.detalles(
        root,
        note.lines,
        places=_PLACES[version],
        code_tags=("codigoInterno", "codigoAdicional"),
    )
    c.info_adicional(root, note)
    return c.serialize(root)
