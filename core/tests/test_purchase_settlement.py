"""Liquidación de compra de bienes y prestación de servicios 1.1.0 (codDoc 03)."""

import os
from decimal import Decimal as D
from pathlib import Path

import pytest
from lxml import etree

import factories as f
from sri_ec.access_key import parse_access_key
from sri_ec.catalogs import BuyerIdType, DocumentType
from sri_ec.documents import AdditionalField, Buyer, InvoiceLine, Payment, TaxDetail
from sri_ec.xml import XmlBuildError, build_purchase_settlement
from sri_ec.xsd.validate import XsdValidationError, validate

FIXTURES = Path(__file__).parent / "fixtures" / "xml"
ENV = f.ENVIRONMENT
CODE = f.NUMERIC_CODE


def golden(path, actual):
    """Compare with the golden file; a refresh run rewrites it and never passes."""
    if os.environ.get("UPDATE_GOLDEN"):
        path.write_bytes(actual)
        pytest.skip(f"{path.name} rewritten: rerun without UPDATE_GOLDEN to compare")
    assert actual == path.read_bytes()


def build(**kw):
    return build_purchase_settlement(
        f.purchase_settlement(**kw), ENV, numeric_code=CODE
    )


def parse(xml):
    return etree.fromstring(xml)


# --- the model ---------------------------------------------------------------------


class TestModel:
    def test_document_type_is_03(self):
        assert f.purchase_settlement().doc_type is DocumentType.LIQUIDACION_COMPRA

    def test_totals(self):
        doc = f.purchase_settlement()
        assert doc.total_without_taxes == D("243.21")
        assert doc.total_discount == D("50.00")
        assert doc.grand_total == D("249.69")
        assert [(t.code, t.percentage_code, t.amount) for t in doc.tax_totals] == [
            ("2", "0", D("0.00")),
            ("2", "4", D("6.48")),
        ]

    def test_access_key_has_code_03_and_the_series(self):
        key = f.purchase_settlement().access_key(ENV, CODE)
        parsed = parse_access_key(key)
        assert parsed.doc_type is DocumentType.LIQUIDACION_COMPRA
        assert key[8:10] == "03"
        assert key[24:30] == "001002"  # estab + ptoEmi
        assert key[30:39] == "000000009"

    def test_supplier_is_exposed_as_the_buyer_of_the_shared_checks(self):
        doc = f.purchase_settlement()
        assert doc.buyer is doc.supplier

    def test_consumidor_final_cannot_be_the_supplier(self):
        cf = Buyer(BuyerIdType.CONSUMIDOR_FINAL, "9999999999999", "CONSUMIDOR FINAL")
        with pytest.raises(ValueError, match="consumidor final"):
            f.purchase_settlement(supplier=cf)

    def test_supplier_must_be_a_buyer(self):
        with pytest.raises(ValueError, match="supplier"):
            f.purchase_settlement(supplier="Juan")

    def test_foreign_supplier_is_allowed(self):
        foreign = Buyer(BuyerIdType.EXTERIOR, "AB12345", "Foreign Co.")
        assert f.purchase_settlement(supplier=foreign).supplier is foreign

    def test_needs_at_least_one_line(self):
        with pytest.raises(ValueError, match="lines"):
            f.purchase_settlement(lines=())

    @pytest.mark.parametrize(
        "tax",
        [
            TaxDetail("3", "3011", D("10"), D("10.00"), D("1.00")),
            TaxDetail("5", "5001", D("0"), D("10.00"), D("0.02")),
        ],
    )
    def test_only_iva_is_allowed_on_a_line(self, tax):
        line = InvoiceLine("X", "Bien con otro impuesto", D("1"), D("10"), (tax,))
        with pytest.raises(ValueError, match="IVA"):
            f.purchase_settlement(lines=(line,), payments=(Payment("01", D("11")),))

    def test_payments_must_add_up_to_the_total(self):
        with pytest.raises(ValueError, match="payments add up to"):
            f.purchase_settlement(payments=(Payment("01", D("100.00")),))

    def test_needs_a_payment(self):
        with pytest.raises(ValueError, match="payments"):
            f.purchase_settlement(payments=())

    def test_header_checks_apply(self):
        with pytest.raises(ValueError, match="establishment"):
            f.purchase_settlement(establishment="1")
        with pytest.raises(ValueError, match="additional"):
            f.purchase_settlement(
                additional=tuple(AdditionalField(f"n{i}", "v") for i in range(16))
            )

    def test_currency_is_validated(self):
        with pytest.raises(ValueError, match="currency"):
            f.purchase_settlement(currency="")

    def test_issue_date_must_be_a_date(self):
        with pytest.raises(ValueError, match="issue_date"):
            f.purchase_settlement(issue_date="2026-10-12")


# --- the XML -----------------------------------------------------------------------


def test_matches_golden_file_and_validates_against_the_official_xsd():
    xml = build()
    validate(xml, DocumentType.LIQUIDACION_COMPRA, "1.1.0")
    golden(FIXTURES / "purchase_settlement_1_1_0.xml", xml)


def test_output_is_deterministic_utf8():
    xml = build()
    assert xml == build()
    assert xml.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    assert "Muñoz".encode() in xml


def test_structure_and_element_order():
    root = parse(build())
    assert root.tag == "liquidacionCompra"
    assert (root.get("id"), root.get("version")) == ("comprobante", "1.1.0")
    assert [c.tag for c in root] == [
        "infoTributaria",
        "infoLiquidacionCompra",
        "detalles",
        "infoAdicional",
    ]
    assert root.findtext("infoTributaria/codDoc") == "03"
    assert [c.tag for c in root.find("infoLiquidacionCompra")] == [
        "fechaEmision",
        "dirEstablecimiento",
        "contribuyenteEspecial",
        "obligadoContabilidad",
        "tipoIdentificacionProveedor",
        "razonSocialProveedor",
        "identificacionProveedor",
        "direccionProveedor",
        "totalSinImpuestos",
        "totalDescuento",
        "totalConImpuestos",
        "importeTotal",
        "moneda",
        "pagos",
    ]


def test_info_values():
    info = parse(build()).find("infoLiquidacionCompra")
    assert info.findtext("fechaEmision") == "12/10/2026"
    assert info.findtext("tipoIdentificacionProveedor") == "05"
    assert info.findtext("razonSocialProveedor") == "Prueba Muñoz Uno"
    assert info.findtext("identificacionProveedor") == "1700000092"
    assert info.findtext("direccionProveedor") == "Ciudad Ficticia, barrio Central"
    assert info.findtext("totalSinImpuestos") == "243.21"
    assert info.findtext("totalDescuento") == "50.00"
    assert info.findtext("importeTotal") == "249.69"
    assert info.findtext("moneda") == "DOLAR"
    assert info.findtext("contribuyenteEspecial") == "5368"
    assert info.findtext("obligadoContabilidad") == "SI"


def test_total_taxes_carry_the_rate():
    rows = parse(build()).findall(
        "infoLiquidacionCompra/totalConImpuestos/totalImpuesto"
    )
    assert [[(c.tag, c.text) for c in r] for r in rows] == [
        [
            ("codigo", "2"),
            ("codigoPorcentaje", "0"),
            ("baseImponible", "200.00"),
            ("tarifa", "0.00"),
            ("valor", "0.00"),
        ],
        [
            ("codigo", "2"),
            ("codigoPorcentaje", "4"),
            ("baseImponible", "43.21"),
            ("tarifa", "15.00"),
            ("valor", "6.48"),
        ],
    ]


def test_a_total_whose_lines_disagree_on_the_rate_omits_tarifa():
    lines = (
        InvoiceLine(
            "A", "Diferenciado 1", D("1"), D("10"), (f.iva("8", "8", "10.00", "0.80"),)
        ),
        InvoiceLine(
            "B", "Diferenciado 2", D("1"), D("10"), (f.iva("8", "5", "10.00", "0.50"),)
        ),
    )
    payment = (Payment("01", D("21.30")),)
    xml = build(lines=lines, payments=payment)
    (row,) = parse(xml).findall("infoLiquidacionCompra/totalConImpuestos/totalImpuesto")
    assert row.find("tarifa") is None
    assert row.findtext("baseImponible") == "20.00"
    validate(xml, DocumentType.LIQUIDACION_COMPRA, "1.1.0")


def test_lines_use_codigo_principal_and_six_decimals():
    first, second = parse(build()).findall("detalles/detalle")
    assert [c.tag for c in second] == [
        "codigoPrincipal",
        "codigoAuxiliar",
        "descripcion",
        "cantidad",
        "precioUnitario",
        "descuento",
        "precioTotalSinImpuesto",
        "impuestos",
    ]
    assert second.findtext("cantidad") == "3.50"
    assert second.findtext("precioUnitario") == "12.345678"
    assert second.findtext("precioTotalSinImpuesto") == "43.21"
    assert first.find("codigoAuxiliar") is None
    assert first.findtext("descuento") == "50.00"
    (tax,) = second.findall("impuestos/impuesto")
    assert [(c.tag, c.text) for c in tax] == [
        ("codigo", "2"),
        ("codigoPorcentaje", "4"),
        ("tarifa", "15.00"),
        ("baseImponible", "43.21"),
        ("valor", "6.48"),
    ]


def test_payment_with_term():
    pay = Payment("20", D("249.69"), term=15, time_unit="dias")
    (pago,) = parse(build(payments=(pay,))).findall("infoLiquidacionCompra/pagos/pago")
    assert [(c.tag, c.text) for c in pago] == [
        ("formaPago", "20"),
        ("total", "249.69"),
        ("plazo", "15"),
        ("unidadTiempo", "dias"),
    ]


def test_access_key_inside_the_xml():
    root = parse(build())
    key = root.findtext("infoTributaria/claveAcceso")
    assert key == f.purchase_settlement().access_key(ENV, CODE)
    assert key[8:10] == "03"


def test_provider_ruc_and_additional_fields():
    root = parse(build())
    fields = {
        e.get("nombre"): e.text for e in root.findall("infoAdicional/campoAdicional")
    }
    assert fields == {"Email": "compras@example.com", "RUC Proveedor": f.PROVIDER_RUC}


def test_optional_blocks_are_omitted():
    xml = build(
        additional=(),
        issuer=f.issuer(
            provider_ruc=None, establishment_address=None, contribuyente_especial=None
        ),
        supplier=f.supplier(address=None),
    )
    root = parse(xml)
    assert root.find("infoAdicional") is None
    info = root.find("infoLiquidacionCompra")
    assert info.find("dirEstablecimiento") is None
    assert info.find("direccionProveedor") is None
    validate(xml, DocumentType.LIQUIDACION_COMPRA, "1.1.0")


def test_unsupported_version():
    with pytest.raises(XmlBuildError, match="1.1.0"):
        build_purchase_settlement(f.purchase_settlement(), ENV, version="1.0.0")


def test_invalid_environment():
    with pytest.raises(XmlBuildError, match="environment"):
        build_purchase_settlement(f.purchase_settlement(), "9")


def test_numeric_code_is_derived_when_missing():
    root = parse(build_purchase_settlement(f.purchase_settlement(), ENV))
    key = root.findtext("infoTributaria/claveAcceso")
    assert key == f.purchase_settlement().access_key(ENV)


def test_foreign_supplier_validates():
    foreign = Buyer(BuyerIdType.EXTERIOR, "AB12345", "Foreign Co.")
    xml = build(supplier=foreign)
    assert (
        parse(xml).findtext("infoLiquidacionCompra/tipoIdentificacionProveedor") == "08"
    )
    validate(xml, DocumentType.LIQUIDACION_COMPRA, "1.1.0")


class TestRejectedByTheXsd:
    def check(self, mutate, expect):
        root = parse(build())
        mutate(root)
        xml = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        with pytest.raises(XsdValidationError, match=expect):
            validate(xml, DocumentType.LIQUIDACION_COMPRA, "1.1.0")

    def test_missing_supplier_identification(self):
        def drop(root):
            node = root.find("infoLiquidacionCompra/identificacionProveedor")
            node.getparent().remove(node)

        self.check(drop, "identificacionProveedor")

    def test_ice_tax_code(self):
        def bad(root):
            root.find("detalles/detalle/impuestos/impuesto/codigo").text = "3"

        self.check(bad, "codigo")

    def test_three_decimals_in_a_total(self):
        def three(root):
            root.find("infoLiquidacionCompra/importeTotal").text = "249.695"

        self.check(three, "importeTotal")

    def test_id_attribute_is_fixed(self):
        def bad(root):
            root.set("id", "otro")

        self.check(bad, "id")
