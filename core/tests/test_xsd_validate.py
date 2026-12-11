import pytest
from lxml import etree

import factories as f
from sri_ec.catalogs import DocumentType
from sri_ec.xml import build_invoice
from sri_ec.xsd.validate import XsdValidationError, validate

DS = "http://www.w3.org/2000/09/xmldsig#"


@pytest.fixture
def invoice_xml() -> bytes:
    return build_invoice(f.invoice(), f.ENVIRONMENT, numeric_code=f.NUMERIC_CODE)


def mutate(xml: bytes, fn) -> bytes:
    root = etree.fromstring(xml)
    fn(root)
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True)


def test_valid_document_passes(invoice_xml):
    validate(invoice_xml, DocumentType.FACTURA, "1.1.0")


def test_doc_type_may_be_the_code(invoice_xml):
    validate(invoice_xml, "01", "1.1.0")


def test_missing_required_element_names_element_and_line(invoice_xml):
    def drop(root):
        node = root.find("infoFactura/totalSinImpuestos")
        node.getparent().remove(node)

    with pytest.raises(XsdValidationError) as err:
        validate(mutate(invoice_xml, drop), DocumentType.FACTURA, "1.1.0")
    issue = err.value.issues[0]
    assert issue.line > 0
    assert "totalSinImpuestos" in issue.message  # what the schema expected
    assert issue.element == "/factura/infoFactura/totalDescuento"  # what it found
    assert str(err.value).startswith(f"line {issue.line} at /factura/infoFactura")


def test_lists_every_issue(invoice_xml):
    def break_two(root):
        root.find("infoTributaria/ambiente").text = "9"
        root.find("infoFactura/fechaEmision").text = "2026-10-12"

    with pytest.raises(XsdValidationError) as err:
        validate(mutate(invoice_xml, break_two), DocumentType.FACTURA, "1.1.0")
    assert len(err.value.issues) >= 2


def test_malformed_xml_is_a_validation_error():
    with pytest.raises(XsdValidationError, match="not well-formed"):
        validate(b"<factura><oops>", DocumentType.FACTURA, "1.1.0")


def test_wrong_root_is_rejected(invoice_xml):
    with pytest.raises(XsdValidationError):
        validate(invoice_xml, DocumentType.NOTA_CREDITO, "1.1.0")


def test_unknown_schema_version_is_a_value_error(invoice_xml):
    with pytest.raises(ValueError, match="no XSD"):
        validate(invoice_xml, DocumentType.FACTURA, "9.9.9")


def test_a_trailing_signature_is_ignored(invoice_xml):
    """The official XSDs do not declare ds:Signature; signed XML must still pass."""

    def sign(root):
        etree.SubElement(root, f"{{{DS}}}Signature")

    validate(mutate(invoice_xml, sign), DocumentType.FACTURA, "1.1.0")


def test_a_misplaced_signature_is_not_ignored(invoice_xml):
    def sign_in_the_middle(root):
        root.insert(1, etree.Element(f"{{{DS}}}Signature"))

    with pytest.raises(XsdValidationError):
        validate(mutate(invoice_xml, sign_in_the_middle), DocumentType.FACTURA, "1.1.0")


@pytest.mark.parametrize(
    ("doc_type", "version"),
    [
        (DocumentType.FACTURA, "1.0.0"),
        (DocumentType.FACTURA, "1.1.0"),
        (DocumentType.NOTA_CREDITO, "1.1.0"),
        (DocumentType.NOTA_DEBITO, "1.0.0"),
        (DocumentType.COMPROBANTE_RETENCION, "2.0.0"),
        (DocumentType.LIQUIDACION_COMPRA, "1.1.0"),
        (DocumentType.GUIA_REMISION, "1.1.0"),
    ],
)
def test_every_official_schema_loads(doc_type, version):
    from sri_ec.xsd.validate import load_schema

    assert load_schema(doc_type, version) is not None
