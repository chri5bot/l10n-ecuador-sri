"""Validate comprobante XML against the official SRI XSDs bundled in this package."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

from lxml import etree

from sri_ec.catalogs import DocumentType

_DS_NS = "http://www.w3.org/2000/09/xmldsig#"

# (document type, schema version) -> bundled file. See SOURCES.md for the origin.
SCHEMAS: dict[tuple[str, str], str] = {
    ("01", "1.0.0"): "factura_V1.0.0.xsd",
    ("01", "1.1.0"): "factura_V1.1.0.xsd",
    ("04", "1.1.0"): "NotaCredito_V1.1.0.xsd",
    ("05", "1.0.0"): "NotaDebito_V1.0.0.xsd",
    ("07", "2.0.0"): "ComprobanteRetencion_V2.0.0.xsd",
    ("03", "1.1.0"): "LiquidacionCompra_V1.1.0.xsd",
    ("06", "1.1.0"): "GuiaRemision_V1.1.0.xsd",
}


@dataclass(frozen=True)
class XsdIssue:
    """One schema violation: where it is and what is wrong."""

    line: int
    element: str
    message: str

    def __str__(self) -> str:
        where = f" at {self.element}" if self.element else ""
        return f"line {self.line}{where}: {self.message}"


class XsdValidationError(ValueError):
    """The XML does not conform to the SRI schema; ``issues`` lists every violation."""

    def __init__(self, issues: list[XsdIssue]) -> None:
        self.issues = issues
        super().__init__("\n".join(str(i) for i in issues))


def _code(doc_type: DocumentType | str) -> str:
    return doc_type.value if isinstance(doc_type, DocumentType) else str(doc_type)


@cache
def _compile(filename: str) -> Any:
    path = resources.files("sri_ec.xsd") / filename
    return etree.XMLSchema(etree.parse(str(path)))


def load_schema(doc_type: DocumentType | str, version: str) -> Any:
    """The compiled ``lxml`` schema for a document type and version."""
    code = _code(doc_type)
    try:
        filename = SCHEMAS[(code, version)]
    except KeyError:
        known = ", ".join(f"{c} v{v}" for c, v in sorted(SCHEMAS))
        raise ValueError(
            f"no XSD for document type {code!r} version {version!r} (have: {known})"
        ) from None
    return _compile(filename)


def _parse(xml_bytes: bytes) -> Any:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        return etree.fromstring(xml_bytes, parser)
    except etree.XMLSyntaxError as exc:
        line = exc.lineno or 0
        raise XsdValidationError(
            [XsdIssue(line, "", f"XML is not well-formed: {exc.msg}")]
        ) from None


def _drop_trailing_signature(root: Any) -> None:
    """The official XSDs do not declare ds:Signature, so a signed document is checked
    without its (last-child) signature; any other position stays an error."""
    last = root[-1] if len(root) else None
    if last is not None and last.tag == f"{{{_DS_NS}}}Signature":
        root.remove(last)


def validate(xml_bytes: bytes, doc_type: DocumentType | str, version: str) -> None:
    """Raise :class:`XsdValidationError` unless ``xml_bytes`` conforms to the schema."""
    schema = load_schema(doc_type, version)
    root = _parse(xml_bytes)
    _drop_trailing_signature(root)
    if schema.validate(root):
        return
    raise XsdValidationError(
        [XsdIssue(e.line, e.path or "", e.message) for e in schema.error_log]
    )


def validate_ats(xml_bytes: bytes) -> None:
    """Raise :class:`XsdValidationError` unless ``xml_bytes`` conforms to ``at.xsd``."""
    _validate_file(xml_bytes, "ats.xsd")


def validate_rdep(xml_bytes: bytes) -> None:
    """Raise :class:`XsdValidationError` unless ``xml_bytes`` matches ``rdep.xsd``."""
    _validate_file(xml_bytes, "rdep.xsd")


def _validate_file(xml_bytes: bytes, filename: str) -> None:
    schema = _compile(filename)
    root = _parse(xml_bytes)
    if schema.validate(root):
        return
    raise XsdValidationError(
        [XsdIssue(e.line, e.path or "", e.message) for e in schema.error_log]
    )
