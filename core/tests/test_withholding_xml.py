import os
from datetime import date
from pathlib import Path

import pytest
from lxml import etree

import factories as f
from sri_ec.catalogs import BuyerIdType, DocumentType
from sri_ec.documents import AdditionalField, Buyer
from sri_ec.xml import XmlBuildError, build_withholding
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
    return build_withholding(f.withholding(**kw), ENV, numeric_code=CODE)


def parse(xml):
    return etree.fromstring(xml)


def test_matches_golden_file_and_validates_against_the_official_xsd():
    xml = build()
    validate(xml, DocumentType.COMPROBANTE_RETENCION, "2.0.0")
    golden(FIXTURES / "withholding_2_0_0.xml", xml)


def test_output_is_deterministic_utf8():
    xml = build()
    assert xml == build()
    assert xml.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    assert "Núñez".encode() in xml


def test_structure_and_element_order():
    root = parse(build())
    assert root.tag == "comprobanteRetencion"
    assert (root.get("id"), root.get("version")) == ("comprobante", "2.0.0")
    assert [c.tag for c in root] == [
        "infoTributaria",
        "infoCompRetencion",
        "docsSustento",
        "infoAdicional",
    ]
    assert root.findtext("infoTributaria/codDoc") == "07"
    assert [c.tag for c in root.find("infoCompRetencion")] == [
        "fechaEmision",
        "dirEstablecimiento",
        "contribuyenteEspecial",
        "obligadoContabilidad",
        "tipoIdentificacionSujetoRetenido",
        "parteRel",
        "razonSocialSujetoRetenido",
        "identificacionSujetoRetenido",
        "periodoFiscal",
    ]


def test_info_comp_retencion_values():
    info = parse(build(related_party=True)).find("infoCompRetencion")
    assert info.findtext("fechaEmision") == "12/10/2026"
    assert info.findtext("tipoIdentificacionSujetoRetenido") == "04"
    assert info.findtext("parteRel") == "SI"
    assert info.findtext("razonSocialSujetoRetenido") == "Prueba Núñez Cinco"
    assert info.findtext("identificacionSujetoRetenido") == "1700000019001"
    assert info.findtext("periodoFiscal") == "10/2026"
    assert info.findtext("contribuyenteEspecial") == "5368"


def test_not_related_party_and_fiscal_period():
    info = parse(build(fiscal_period=date(2026, 9, 30))).find("infoCompRetencion")
    assert info.findtext("parteRel") == "NO"
    assert info.findtext("periodoFiscal") == "09/2026"


def test_access_key_inside_the_xml_has_code_07():
    root = parse(build())
    key = root.findtext("infoTributaria/claveAcceso")
    assert key[8:10] == "07"
    assert key == f.withholding().access_key(ENV, CODE)


def test_supporting_document_block():
    doc = parse(build()).find("docsSustento/docSustento")
    assert [c.tag for c in doc] == [
        "codSustento",
        "codDocSustento",
        "numDocSustento",
        "fechaEmisionDocSustento",
        "fechaRegistroContable",
        "numAutDocSustento",
        "pagoLocExt",
        "totalSinImpuestos",
        "importeTotal",
        "impuestosDocSustento",
        "retenciones",
        "pagos",
    ]
    assert doc.findtext("numDocSustento") == "002001000000015"
    assert doc.findtext("fechaEmisionDocSustento") == "05/10/2026"
    assert doc.findtext("fechaRegistroContable") == "06/10/2026"
    assert doc.findtext("pagoLocExt") == "01"
    assert doc.findtext("totalSinImpuestos") == "125.90"
    assert doc.findtext("importeTotal") == "144.79"


def test_supporting_taxes_and_withholdings():
    doc = parse(build()).find("docsSustento/docSustento")
    (tax,) = doc.findall("impuestosDocSustento/impuestoDocSustento")
    assert [(c.tag, c.text) for c in tax] == [
        ("codImpuestoDocSustento", "2"),
        ("codigoPorcentaje", "4"),
        ("baseImponible", "125.90"),
        ("tarifa", "15.00"),
        ("valorImpuesto", "18.89"),
    ]
    rows = doc.findall("retenciones/retencion")
    assert [[c.text for c in r] for r in rows] == [
        ["1", "346", "125.90", "1.75", "2.20"],
        ["2", "1", "18.89", "30.00", "5.67"],
    ]
    assert [c.tag for c in rows[0]] == [
        "codigo",
        "codigoRetencion",
        "baseImponible",
        "porcentajeRetener",
        "valorRetenido",
    ]


def test_payments_carry_only_form_and_total():
    (pago,) = parse(build()).findall("docsSustento/docSustento/pagos/pago")
    assert [(c.tag, c.text) for c in pago] == [("formaPago", "20"), ("total", "144.79")]


def test_optional_supporting_fields_are_omitted():
    doc = f.supporting_document(accounting_date=None, authorization_number=None)
    root = parse(build(documents=(doc,)))
    node = root.find("docsSustento/docSustento")
    assert node.find("fechaRegistroContable") is None
    assert node.find("numAutDocSustento") is None


def test_foreign_payment_fields_follow_the_schema_order():
    doc = f.supporting_document(
        payment_location="02",
        regime_type="01",
        payment_country="593",
        double_taxation="NO",
        legal_norm_payment="NO",
        fiscal_regime_payment="NO",
    )
    xml = build(documents=(doc,))
    node = parse(xml).find("docsSustento/docSustento")
    tags = [c.tag for c in node][6:12]
    assert tags == [
        "pagoLocExt",
        "tipoRegi",
        "paisEfecPago",
        "aplicConvDobTrib",
        "pagExtSujRetNorLeg",
        "pagoRegFis",
    ]
    validate(xml, DocumentType.COMPROBANTE_RETENCION, "2.0.0")


def test_exterior_subject_emits_the_subject_type():
    foreign = Buyer(BuyerIdType.EXTERIOR, "AB12345", "Foreign Co.")
    xml = build(subject=foreign, subject_type="02")
    info = parse(xml).find("infoCompRetencion")
    tags = [c.tag for c in info]
    assert tags.index("tipoSujetoRetenido") == tags.index("parteRel") - 1
    assert info.findtext("tipoSujetoRetenido") == "02"
    validate(xml, DocumentType.COMPROBANTE_RETENCION, "2.0.0")


def test_several_supporting_documents():
    second = f.supporting_document(number="002-001-000000016")
    xml = build(documents=(f.supporting_document(), second))
    docs = parse(xml).findall("docsSustento/docSustento")
    assert [d.findtext("numDocSustento") for d in docs] == [
        "002001000000015",
        "002001000000016",
    ]
    validate(xml, DocumentType.COMPROBANTE_RETENCION, "2.0.0")


def test_provider_ruc_and_additional_fields():
    root = parse(build(additional=(AdditionalField("Email", "a@example.com"),)))
    fields = {
        e.get("nombre"): e.text for e in root.findall("infoAdicional/campoAdicional")
    }
    assert fields == {"Email": "a@example.com", "RUC Proveedor": f.PROVIDER_RUC}


def test_no_additional_block_without_fields():
    xml = build(additional=(), issuer=f.issuer(provider_ruc=None))
    assert parse(xml).find("infoAdicional") is None


def test_unsupported_version():
    with pytest.raises(XmlBuildError, match="2.0.0"):
        build_withholding(f.withholding(), ENV, version="1.0.0")


def test_invalid_environment():
    with pytest.raises(XmlBuildError, match="environment"):
        build_withholding(f.withholding(), "9")


def test_numeric_code_is_derived_when_missing():
    root = parse(build_withholding(f.withholding(), ENV))
    key = root.findtext("infoTributaria/claveAcceso")
    assert key == f.withholding().access_key(ENV)


class TestRejectedByTheXsd:
    def check(self, mutate, expect):
        root = parse(build())
        mutate(root)
        xml = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        with pytest.raises(XsdValidationError, match=expect):
            validate(xml, DocumentType.COMPROBANTE_RETENCION, "2.0.0")

    def test_missing_period(self):
        def drop(root):
            node = root.find("infoCompRetencion/periodoFiscal")
            node.getparent().remove(node)

        self.check(drop, "periodoFiscal")

    def test_supporting_number_with_dashes(self):
        def dashes(root):
            root.find("docsSustento/docSustento/numDocSustento").text = "002-001-15"

        self.check(dashes, "numDocSustento")

    def test_bad_withholding_tax_code(self):
        def bad(root):
            root.find(
                "docsSustento/docSustento/retenciones/retencion/codigo"
            ).text = "3"

        self.check(bad, "codigo")

    def test_too_many_decimals(self):
        def three(root):
            root.find(
                "docsSustento/docSustento/retenciones/retencion/valorRetenido"
            ).text = "2.205"

        self.check(three, "valorRetenido")
