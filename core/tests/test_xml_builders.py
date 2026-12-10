import os
from decimal import Decimal as D
from pathlib import Path

import pytest
from lxml import etree

import factories as f
from sri_ec.catalogs import DocumentType, Environment
from sri_ec.documents import AdditionalField, InvoiceLine, Payment
from sri_ec.xml import (
    XmlBuildError,
    build_credit_note,
    build_debit_note,
    build_invoice,
)
from sri_ec.xsd.validate import XsdValidationError, validate

FIXTURES = Path(__file__).parent / "fixtures" / "xml"
ENV = f.ENVIRONMENT
CODE = f.NUMERIC_CODE


def golden(name: str, actual: bytes) -> None:
    path = FIXTURES / name
    if os.environ.get("UPDATE_GOLDEN"):
        path.write_bytes(actual)
        pytest.skip(f"{name} rewritten: rerun without UPDATE_GOLDEN to compare")
    assert actual == path.read_bytes(), f"{name} differs (UPDATE_GOLDEN=1 to refresh)"


def parse(xml: bytes):
    return etree.fromstring(xml)


def text(root, path: str) -> str:
    return root.findtext(path)


def additional(root) -> dict:
    return {
        e.get("nombre"): e.text for e in root.findall("infoAdicional/campoAdicional")
    }


def invoice_xml(version="1.1.0", **kw):
    return build_invoice(f.invoice(**kw), ENV, version=version, numeric_code=CODE)


# --- golden files + official XSD ------------------------------------------------------

GOLDEN = {
    "invoice_1_1_0.xml": (
        lambda: build_invoice(f.invoice(), ENV, numeric_code=CODE),
        DocumentType.FACTURA,
        "1.1.0",
    ),
    "invoice_1_0_0.xml": (
        lambda: build_invoice(
            f.invoice_simple(), ENV, version="1.0.0", numeric_code=CODE
        ),
        DocumentType.FACTURA,
        "1.0.0",
    ),
    "invoice_consumidor_final_1_1_0.xml": (
        lambda: build_invoice(f.invoice_simple(), ENV, numeric_code=CODE),
        DocumentType.FACTURA,
        "1.1.0",
    ),
    "invoice_reimbursement_1_1_0.xml": (
        lambda: build_invoice(
            f.invoice(reimbursements=(f.reimbursement(),)), ENV, numeric_code=CODE
        ),
        DocumentType.FACTURA,
        "1.1.0",
    ),
    "credit_note_1_1_0.xml": (
        lambda: build_credit_note(f.credit_note(), ENV, numeric_code=CODE),
        DocumentType.NOTA_CREDITO,
        "1.1.0",
    ),
    "debit_note_1_0_0.xml": (
        lambda: build_debit_note(f.debit_note(), ENV, numeric_code=CODE),
        DocumentType.NOTA_DEBITO,
        "1.0.0",
    ),
}


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_matches_golden_file_and_validates_against_the_official_xsd(name):
    build, doc_type, version = GOLDEN[name]
    xml = build()
    validate(xml, doc_type, version)
    golden(name, xml)


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_output_is_deterministic_utf8(name):
    build = GOLDEN[name][0]
    xml = build()
    assert xml == build()
    assert xml.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    assert any(byte > 127 for byte in xml)  # accents are literal UTF-8
    assert b"&#" not in xml


# --- invoice --------------------------------------------------------------------------


class TestInvoice:
    def test_root_carries_id_and_version(self):
        root = parse(invoice_xml())
        assert root.tag == "factura"
        assert root.get("id") == "comprobante"
        assert root.get("version") == "1.1.0"
        assert parse(invoice_xml("1.0.0")).get("version") == "1.0.0"

    def test_info_tributaria(self):
        root = parse(invoice_xml())
        doc = f.invoice()
        assert [c.tag for c in root.find("infoTributaria")] == [
            "ambiente",
            "tipoEmision",
            "razonSocial",
            "nombreComercial",
            "ruc",
            "claveAcceso",
            "codDoc",
            "estab",
            "ptoEmi",
            "secuencial",
            "dirMatriz",
            "agenteRetencion",
            "contribuyenteRimpe",
        ]
        assert text(root, "infoTributaria/ambiente") == "1"
        assert text(root, "infoTributaria/tipoEmision") == "1"
        assert text(root, "infoTributaria/codDoc") == "01"
        assert text(root, "infoTributaria/secuencial") == "000000015"
        assert text(root, "infoTributaria/claveAcceso") == doc.access_key(ENV, CODE)
        assert text(root, "infoTributaria/agenteRetencion") == "1"
        assert (
            text(root, "infoTributaria/contribuyenteRimpe")
            == "CONTRIBUYENTE RÉGIMEN RIMPE"
        )

    def test_optional_legends_are_omitted(self):
        root = parse(build_invoice(f.invoice_simple(), ENV, numeric_code=CODE))
        tags = [c.tag for c in root.find("infoTributaria")]
        assert "nombreComercial" not in tags
        assert "agenteRetencion" not in tags
        assert "contribuyenteRimpe" not in tags
        info = [c.tag for c in root.find("infoFactura")]
        assert "dirEstablecimiento" not in info
        assert "contribuyenteEspecial" not in info
        assert text(root, "infoFactura/obligadoContabilidad") == "NO"

    def test_info_factura_values(self):
        root = parse(invoice_xml())
        assert text(root, "infoFactura/fechaEmision") == "12/10/2026"
        assert text(root, "infoFactura/obligadoContabilidad") == "SI"
        assert text(root, "infoFactura/contribuyenteEspecial") == "5368"
        assert text(root, "infoFactura/tipoIdentificacionComprador") == "04"
        assert text(root, "infoFactura/totalSinImpuestos") == "893.21"
        assert text(root, "infoFactura/totalDescuento") == "50.00"
        assert text(root, "infoFactura/propina") == "0.00"
        assert text(root, "infoFactura/importeTotal") == "1020.71"
        assert text(root, "infoFactura/moneda") == "DOLAR"

    def test_tax_totals_and_payments(self):
        root = parse(invoice_xml())
        totals = [
            (
                t.findtext("codigo"),
                t.findtext("codigoPorcentaje"),
                t.findtext("baseImponible"),
                t.findtext("valor"),
            )
            for t in root.findall("infoFactura/totalConImpuestos/totalImpuesto")
        ]
        assert totals == [
            ("2", "4", "850.00", "127.50"),
            ("2", "0", "43.21", "0.00"),
        ]
        pays = root.findall("infoFactura/pagos/pago")
        assert [p.findtext("formaPago") for p in pays] == ["01", "20"]
        assert pays[0].find("plazo") is None
        assert pays[1].findtext("plazo") == "30"
        assert pays[1].findtext("unidadTiempo") == "dias"

    def test_lines(self):
        root = parse(invoice_xml())
        first, second = root.findall("detalles/detalle")
        assert first.findtext("codigoPrincipal") == "LAP-14"
        assert first.findtext("codigoAuxiliar") == "7861234567890"
        assert (
            first.findtext("descripcion") == 'Laptop 14" Pro & accesorios <promoción>'
        )
        assert first.findtext("cantidad") == "2.00"
        assert first.findtext("precioUnitario") == "450.00"
        assert first.findtext("descuento") == "50.00"
        assert first.findtext("precioTotalSinImpuesto") == "850.00"
        tax = first.find("impuestos/impuesto")
        assert [c.tag for c in tax] == [
            "codigo",
            "codigoPorcentaje",
            "tarifa",
            "baseImponible",
            "valor",
        ]
        assert tax.findtext("tarifa") == "15.00"
        assert second.find("codigoAuxiliar") is None
        assert second.findtext("cantidad") == "3.50"
        assert second.findtext("precioUnitario") == "12.345678"
        assert second.findtext("descuento") == "0.00"
        assert second.findtext("precioTotalSinImpuesto") == "43.21"

    def test_version_1_0_0_rounds_quantity_and_price_to_two_decimals(self):
        root = parse(invoice_xml("1.0.0"))
        second = root.findall("detalles/detalle")[1]
        assert second.findtext("cantidad") == "3.50"
        assert second.findtext("precioUnitario") == "12.35"  # 12.345678 half up
        assert second.findtext("precioTotalSinImpuesto") == "43.21"
        validate(invoice_xml("1.0.0"), DocumentType.FACTURA, "1.0.0")

    def test_unsupported_version(self):
        with pytest.raises(XmlBuildError, match="2.0.0"):
            invoice_xml("2.0.0")

    def test_environment_accepts_the_code(self):
        a = build_invoice(f.invoice(), "1", numeric_code=CODE)
        assert a == invoice_xml()
        prod = parse(
            build_invoice(f.invoice(), Environment.PRODUCCION, numeric_code=CODE)
        )
        assert text(prod, "infoTributaria/ambiente") == "2"

    def test_invalid_environment(self):
        with pytest.raises(XmlBuildError, match="environment"):
            build_invoice(f.invoice(), "3")

    def test_numeric_code_is_derived_when_missing(self):
        doc = f.invoice()
        root = parse(build_invoice(doc, ENV))
        assert text(root, "infoTributaria/claveAcceso") == doc.access_key(ENV)


# --- infoAdicional --------------------------------------------------------------------


class TestAdditionalInfo:
    def test_provider_ruc_is_always_added_last(self):
        fields = additional(parse(invoice_xml()))
        assert list(fields) == ["Email", "Dirección", "RUC Proveedor"]
        assert fields["RUC Proveedor"] == f.PROVIDER_RUC

    def test_provider_ruc_alone_creates_the_block(self):
        doc = f.invoice(additional=())
        assert additional(parse(build_invoice(doc, ENV, numeric_code=CODE))) == {
            "RUC Proveedor": f.PROVIDER_RUC
        }

    def test_no_block_without_fields(self):
        root = parse(build_invoice(f.invoice_simple(), ENV, numeric_code=CODE))
        assert root.find("infoAdicional") is None

    def test_same_provider_field_is_not_duplicated(self):
        doc = f.invoice(additional=(AdditionalField("RUC Proveedor", f.PROVIDER_RUC),))
        fields = parse(build_invoice(doc, ENV, numeric_code=CODE)).findall(
            "infoAdicional/campoAdicional"
        )
        assert len(fields) == 1

    def test_conflicting_provider_field_is_rejected(self):
        doc = f.invoice(additional=(AdditionalField("RUC Proveedor", "1111111111001"),))
        with pytest.raises(XmlBuildError, match="RUC Proveedor"):
            build_invoice(doc, ENV, numeric_code=CODE)

    def test_fifteen_fields_fit_without_provider(self):
        extra = tuple(AdditionalField(f"Campo {i}", "x") for i in range(15))
        doc = f.invoice_simple(additional=extra)
        xml = build_invoice(doc, ENV, numeric_code=CODE)
        validate(xml, DocumentType.FACTURA, "1.1.0")
        assert len(additional(parse(xml))) == 15

    def test_provider_field_counts_towards_the_limit(self):
        extra = tuple(AdditionalField(f"Campo {i}", "x") for i in range(15))
        with pytest.raises(XmlBuildError, match="15"):
            build_invoice(f.invoice(additional=extra), ENV, numeric_code=CODE)


# --- escaping and sanitizing ----------------------------------------------------------


class TestText:
    def test_special_characters_are_escaped(self):
        xml = invoice_xml()
        assert b'Laptop 14" Pro &amp; accesorios &lt;promoci' in xml
        assert b"<promoci" not in xml

    def test_control_characters_and_newlines_are_cleaned(self):
        doc = f.invoice(
            buyer=f.buyer(name="ACME\x00 S.A.\nMatriz", address="Calle 1\r\nPiso 2")
        )
        xml = build_invoice(doc, ENV, numeric_code=CODE)
        root = parse(xml)
        assert text(root, "infoFactura/razonSocialComprador") == "ACME S.A. Matriz"
        assert text(root, "infoFactura/direccionComprador") == "Calle 1 Piso 2"
        validate(xml, DocumentType.FACTURA, "1.1.0")

    def test_additional_field_names_and_values_are_cleaned(self):
        doc = f.invoice(additional=(AdditionalField("Nota\n1", "a\tb\x01c"),))
        assert (
            additional(parse(build_invoice(doc, ENV, numeric_code=CODE)))["Nota 1"]
            == "a bc"
        )

    def test_text_that_is_only_control_characters_is_rejected(self):
        doc = f.invoice(buyer=f.buyer(name="\x00\x01"))
        with pytest.raises(XmlBuildError, match="razonSocialComprador"):
            build_invoice(doc, ENV, numeric_code=CODE)


# --- credit note ----------------------------------------------------------------------


class TestCreditNote:
    def build(self, **kw):
        return build_credit_note(f.credit_note(**kw), ENV, numeric_code=CODE)

    def test_structure(self):
        root = parse(self.build())
        assert root.tag == "notaCredito"
        assert root.get("id") == "comprobante"
        assert root.get("version") == "1.1.0"
        assert text(root, "infoTributaria/codDoc") == "04"
        assert [c.tag for c in root.find("infoNotaCredito")] == [
            "fechaEmision",
            "dirEstablecimiento",
            "tipoIdentificacionComprador",
            "razonSocialComprador",
            "identificacionComprador",
            "contribuyenteEspecial",
            "obligadoContabilidad",
            "codDocModificado",
            "numDocModificado",
            "fechaEmisionDocSustento",
            "totalSinImpuestos",
            "valorModificacion",
            "moneda",
            "totalConImpuestos",
            "motivo",
        ]

    def test_reference_and_totals(self):
        root = parse(self.build())
        assert text(root, "infoNotaCredito/codDocModificado") == "01"
        assert text(root, "infoNotaCredito/numDocModificado") == "001-002-000000015"
        assert text(root, "infoNotaCredito/fechaEmisionDocSustento") == "10/10/2026"
        assert text(root, "infoNotaCredito/totalSinImpuestos") == "450.00"
        assert text(root, "infoNotaCredito/valorModificacion") == "517.50"
        assert text(root, "infoNotaCredito/motivo") == "Devolución de mercadería"

    def test_lines_use_internal_codes(self):
        line = parse(self.build()).find("detalles/detalle")
        assert [c.tag for c in line][:2] == ["codigoInterno", "codigoAdicional"]
        assert line.findtext("codigoInterno") == "LAP-14"
        assert line.findtext("cantidad") == "1.00"

    def test_provider_ruc_is_included(self):
        assert additional(parse(self.build()))["RUC Proveedor"] == f.PROVIDER_RUC

    def test_unsupported_version(self):
        with pytest.raises(XmlBuildError, match="1.0.0"):
            build_credit_note(f.credit_note(), ENV, version="1.0.0")


# --- debit note -----------------------------------------------------------------------


class TestDebitNote:
    def build(self, **kw):
        return build_debit_note(f.debit_note(**kw), ENV, numeric_code=CODE)

    def test_structure(self):
        root = parse(self.build())
        assert root.tag == "notaDebito"
        assert root.get("version") == "1.0.0"
        assert text(root, "infoTributaria/codDoc") == "05"
        assert [c.tag for c in root.find("infoNotaDebito")][-4:] == [
            "totalSinImpuestos",
            "impuestos",
            "valorTotal",
            "pagos",
        ]

    def test_motives_taxes_and_total(self):
        root = parse(self.build())
        motives = [
            (m.findtext("razon"), m.findtext("valor"))
            for m in root.findall("motivos/motivo")
        ]
        assert motives == [
            ("Interés por mora", "10.00"),
            ("Gastos de cobranza", "5.00"),
        ]
        assert text(root, "infoNotaDebito/totalSinImpuestos") == "15.00"
        assert text(root, "infoNotaDebito/valorTotal") == "17.25"
        tax = root.find("infoNotaDebito/impuestos/impuesto")
        assert tax.findtext("tarifa") == "15.00"
        assert tax.findtext("valor") == "2.25"

    def test_requires_at_least_one_tax(self):
        with pytest.raises(XmlBuildError, match="tax"):
            self.build(taxes=(), payments=(Payment(method="20", total=D("15.00")),))

    def test_unsupported_version(self):
        with pytest.raises(XmlBuildError, match="1.1.0"):
            build_debit_note(f.debit_note(), ENV, version="1.1.0")


# --- negative XSD cases ---------------------------------------------------------------


class TestRejectedByTheXsd:
    def check(self, mutate, expect: str):
        root = parse(invoice_xml())
        mutate(root)
        xml = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        with pytest.raises(XsdValidationError, match=expect):
            validate(xml, DocumentType.FACTURA, "1.1.0")

    def test_missing_required_element(self):
        def drop(root):
            node = root.find("infoTributaria/claveAcceso")
            node.getparent().remove(node)

        self.check(drop, "claveAcceso|codDoc")

    def test_too_many_additional_fields(self):
        def grow(root):
            block = root.find("infoAdicional")
            for i in range(14):
                etree.SubElement(
                    block, "campoAdicional", nombre=f"extra {i}"
                ).text = "x"

        self.check(grow, "campoAdicional")

    def test_wrong_decimals(self):
        def three(root):
            root.find("infoFactura/totalDescuento").text = "50.005"

        self.check(three, "totalDescuento")

    def test_newline_in_text(self):
        def newline(root):
            root.find("infoFactura/razonSocialComprador").text = "A\nB"

        self.check(newline, "razonSocialComprador")

    def test_wrong_id_attribute(self):
        self.check(lambda root: root.set("id", "otro"), "id")


def test_amounts_never_use_exponent_notation():
    line = InvoiceLine(
        main_code="X",
        description="Bulk",
        quantity=D("1000000"),
        unit_price=D("0.000001"),
        taxes=(f.iva("0", "0", "1.00", "0.00"),),
    )
    doc = f.invoice_simple(
        lines=(line,), payments=(Payment(method="01", total=D("1.00")),)
    )
    xml = build_invoice(doc, ENV, numeric_code=CODE)
    assert b"E+" not in xml and b"E-" not in xml
    assert parse(xml).findtext("detalles/detalle/cantidad") == "1000000.00"
    assert parse(xml).findtext("detalles/detalle/precioUnitario") == "0.000001"
