"""Guía de remisión 1.1.0 (codDoc 06)."""

import os
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from lxml import etree

import factories as f
from sri_ec.access_key import parse_access_key
from sri_ec.catalogs import CARRIER_ID_TYPES, BuyerIdType, DocumentType
from sri_ec.documents import AdditionalField, Carrier, DispatchItem
from sri_ec.xml import XmlBuildError, build_dispatch_guide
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
    return build_dispatch_guide(f.dispatch_guide(**kw), ENV, numeric_code=CODE)


def parse(xml):
    return etree.fromstring(xml)


def test_carrier_id_types_come_from_the_catalog():
    assert [t.name for t in CARRIER_ID_TYPES] == [
        "RUC",
        "CEDULA",
        "PASAPORTE",
        "EXTERIOR",
    ]


# --- the model ------------------------------------------------------------------


class TestCarrier:
    def test_valid_carrier(self):
        c = f.carrier(rise="Contribuyente Régimen Simplificado RISE")
        assert c.rise.startswith("Contribuyente")

    def test_consumidor_final_is_not_a_carrier(self):
        with pytest.raises(ValueError, match="id_type"):
            Carrier(BuyerIdType.CONSUMIDOR_FINAL, "9999999999999", "CONSUMIDOR FINAL")

    def test_identification_is_checked_like_a_buyer(self):
        with pytest.raises(ValueError, match="13 digits"):
            f.carrier(identification="123")

    def test_foreign_carrier_with_a_passport(self):
        assert f.carrier(id_type=BuyerIdType.PASAPORTE, identification="AB123456")

    def test_name_is_required(self):
        with pytest.raises(ValueError, match="name"):
            f.carrier(name=" ")

    def test_rise_is_limited_to_40_characters(self):
        with pytest.raises(ValueError, match="rise"):
            f.carrier(rise="x" * 41)

    def test_id_type_must_be_an_enum(self):
        with pytest.raises(ValueError, match="id_type"):
            f.carrier(id_type="04")


class TestDispatchItem:
    def test_quantity_takes_six_decimals_and_is_positive(self):
        with pytest.raises(ValueError, match="quantity"):
            f.dispatch_item(quantity=D("0"))
        with pytest.raises(ValueError, match="at most 6 decimals"):
            f.dispatch_item(quantity=D("1.1234567"))

    def test_quantity_must_be_decimal(self):
        with pytest.raises(ValueError, match="Decimal"):
            f.dispatch_item(quantity=1.5)

    def test_description_is_required(self):
        with pytest.raises(ValueError, match="description"):
            f.dispatch_item(description="")

    def test_codes_are_limited_to_25_characters(self):
        with pytest.raises(ValueError, match="internal_code"):
            f.dispatch_item(internal_code="x" * 26)
        with pytest.raises(ValueError, match="additional_code"):
            f.dispatch_item(additional_code="x" * 26)

    def test_at_most_three_details(self):
        details = tuple(AdditionalField(f"n{i}", "v") for i in range(4))
        with pytest.raises(ValueError, match="details"):
            f.dispatch_item(details=details)


class TestRecipient:
    def test_needs_items(self):
        with pytest.raises(ValueError, match="items"):
            f.recipient(items=())

    @pytest.mark.parametrize(
        "field", ["identification", "name", "address", "transfer_reason"]
    )
    def test_required_text(self, field):
        with pytest.raises(ValueError, match=field):
            f.recipient(**{field: ""})

    def test_identification_has_at_most_20_characters(self):
        with pytest.raises(ValueError, match="identification"):
            f.recipient(identification="1" * 21)

    def test_support_document_number_is_normalized_with_dashes(self):
        assert f.recipient(support_doc_number="001002000000015").support_doc_number == (
            "001-002-000000015"
        )

    def test_bad_support_document_number(self):
        with pytest.raises(ValueError, match="support_doc_number"):
            f.recipient(support_doc_number="1-2-3")

    def test_support_document_needs_code_number_and_date_together(self):
        for missing in ("support_doc_code", "support_doc_number", "support_doc_date"):
            with pytest.raises(ValueError, match="support document"):
                f.recipient(**{missing: None})

    def test_authorization_without_support_document_is_refused(self):
        with pytest.raises(ValueError, match="support document"):
            f.recipient(
                support_doc_code=None,
                support_doc_number=None,
                support_doc_date=None,
            )

    def test_authorization_is_optional(self):
        assert f.recipient(support_authorization=None).support_authorization is None

    def test_authorization_has_10_to_49_digits(self):
        with pytest.raises(ValueError, match="support_authorization"):
            f.recipient(support_authorization="123")

    def test_support_code_has_two_digits(self):
        with pytest.raises(ValueError, match="support_doc_code"):
            f.recipient(support_doc_code="1")

    def test_support_date_must_be_a_date(self):
        with pytest.raises(ValueError, match="support_doc_date"):
            f.recipient(support_doc_date="2026-10-10")

    def test_destination_establishment_has_three_digits(self):
        with pytest.raises(ValueError, match="destination_establishment"):
            f.recipient(destination_establishment="12")

    def test_route_and_customs_limits(self):
        with pytest.raises(ValueError, match="route"):
            f.recipient(route="x" * 301)
        with pytest.raises(ValueError, match="customs_document"):
            f.recipient(customs_document="x" * 21)


class TestGuide:
    def test_document_type_is_06(self):
        assert f.dispatch_guide().doc_type is DocumentType.GUIA_REMISION

    def test_access_key_has_code_06_and_the_series(self):
        key = f.dispatch_guide().access_key(ENV, CODE)
        parsed = parse_access_key(key)
        assert parsed.doc_type is DocumentType.GUIA_REMISION
        assert key[24:39] == "001002000000005"

    def test_needs_recipients(self):
        with pytest.raises(ValueError, match="recipients"):
            f.dispatch_guide(recipients=())

    def test_carrier_must_be_a_carrier(self):
        with pytest.raises(ValueError, match="carrier"):
            f.dispatch_guide(carrier="Transportes")

    def test_plate_and_departure_are_required(self):
        with pytest.raises(ValueError, match="plate"):
            f.dispatch_guide(plate="")
        with pytest.raises(ValueError, match="departure_address"):
            f.dispatch_guide(departure_address="")
        with pytest.raises(ValueError, match="plate"):
            f.dispatch_guide(plate="x" * 21)

    def test_transport_cannot_start_before_the_issue_date(self):
        # The SRI rejects it with message 82.
        with pytest.raises(ValueError, match="transport_start"):
            f.dispatch_guide(transport_start=date(2026, 10, 11))

    def test_transport_cannot_end_before_it_starts(self):
        with pytest.raises(ValueError, match="transport_end"):
            f.dispatch_guide(transport_end=date(2026, 10, 11))

    def test_one_day_transport_is_fine(self):
        assert f.dispatch_guide(transport_end=date(2026, 10, 12))

    def test_dates_must_be_dates(self):
        with pytest.raises(ValueError, match="transport_start"):
            f.dispatch_guide(transport_start="2026-10-12")

    def test_support_document_cannot_be_after_the_issue_date(self):
        late = f.recipient(support_doc_date=date(2026, 10, 13))
        with pytest.raises(ValueError, match="support_doc_date"):
            f.dispatch_guide(recipients=(late,))

    def test_header_checks_apply(self):
        with pytest.raises(ValueError, match="emission_point"):
            f.dispatch_guide(emission_point="x")
        with pytest.raises(ValueError, match="issuer"):
            f.dispatch_guide(issuer=None)


# --- the XML --------------------------------------------------------------------


def test_matches_golden_file_and_validates_against_the_official_xsd():
    xml = build()
    validate(xml, DocumentType.GUIA_REMISION, "1.1.0")
    golden(FIXTURES / "dispatch_guide_1_1_0.xml", xml)


def test_output_is_deterministic_utf8():
    xml = build()
    assert xml == build()
    assert xml.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    assert "Diésel".encode() in xml


def test_structure_and_element_order():
    root = parse(build())
    assert root.tag == "guiaRemision"
    assert (root.get("id"), root.get("version")) == ("comprobante", "1.1.0")
    assert [c.tag for c in root] == [
        "infoTributaria",
        "infoGuiaRemision",
        "destinatarios",
        "infoAdicional",
    ]
    assert root.findtext("infoTributaria/codDoc") == "06"
    assert [c.tag for c in root.find("infoGuiaRemision")] == [
        "dirEstablecimiento",
        "dirPartida",
        "razonSocialTransportista",
        "tipoIdentificacionTransportista",
        "rucTransportista",
        "obligadoContabilidad",
        "contribuyenteEspecial",
        "fechaIniTransporte",
        "fechaFinTransporte",
        "placa",
    ]


def test_info_guia_remision_values():
    info = parse(build()).find("infoGuiaRemision")
    assert info.findtext("dirEstablecimiento") == "Calle Inventada S/N y Calle Falsa"
    assert info.findtext("dirPartida") == "Calle Inventada 34 y Calle Falsa Esq."
    assert info.findtext("razonSocialTransportista") == "Transportes S.A."
    assert info.findtext("tipoIdentificacionTransportista") == "04"
    assert info.findtext("rucTransportista") == "1799003003001"
    assert info.findtext("obligadoContabilidad") == "SI"
    assert info.findtext("contribuyenteEspecial") == "5368"
    assert info.findtext("fechaIniTransporte") == "12/10/2026"
    assert info.findtext("fechaFinTransporte") == "13/10/2026"
    assert info.findtext("placa") == "ABC1234"


def test_rise_follows_the_carrier_ruc():
    xml = build(carrier=f.carrier(rise="Contribuyente Régimen Simplificado RISE"))
    tags = [c.tag for c in parse(xml).find("infoGuiaRemision")]
    assert tags.index("rise") == tags.index("rucTransportista") + 1
    validate(xml, DocumentType.GUIA_REMISION, "1.1.0")


def test_recipient_with_support_document():
    node = parse(build()).findall("destinatarios/destinatario")[0]
    assert [c.tag for c in node] == [
        "identificacionDestinatario",
        "razonSocialDestinatario",
        "dirDestinatario",
        "motivoTraslado",
        "docAduaneroUnico",
        "codEstabDestino",
        "ruta",
        "codDocSustento",
        "numDocSustento",
        "numAutDocSustento",
        "fechaEmisionDocSustento",
        "detalles",
    ]
    assert node.findtext("identificacionDestinatario") == "1700000100001"
    assert node.findtext("motivoTraslado") == "Venta de maquinaria de impresión"
    assert node.findtext("docAduaneroUnico") == "0010000000001"
    assert node.findtext("codEstabDestino") == "002"
    assert node.findtext("ruta") == "Quito - Cayambe - Otavalo"
    assert node.findtext("codDocSustento") == "01"
    assert node.findtext("numDocSustento") == "001-002-000000015"
    assert node.findtext("fechaEmisionDocSustento") == "10/10/2026"


def test_recipient_without_optional_fields():
    node = parse(build()).findall("destinatarios/destinatario")[1]
    assert [c.tag for c in node] == [
        "identificacionDestinatario",
        "razonSocialDestinatario",
        "dirDestinatario",
        "motivoTraslado",
        "detalles",
    ]


def test_items_and_details():
    first, second = (
        parse(build())
        .findall("destinatarios/destinatario")[0]
        .findall("detalles/detalle")
    )
    assert [c.tag for c in first] == [
        "codigoInterno",
        "codigoAdicional",
        "descripcion",
        "cantidad",
        "detallesAdicionales",
    ]
    assert first.findtext("cantidad") == "10.254632"
    (extra,) = first.findall("detallesAdicionales/detAdicional")
    assert dict(extra.attrib) == {"nombre": "Lote", "valor": "L-2026-10"}
    assert second.find("detallesAdicionales") is None
    assert second.findtext("descripcion") == "Gasolina extra"


def test_whole_quantities_keep_two_decimals():
    last = parse(build()).findall("destinatarios/destinatario")[1]
    assert last.findtext("detalles/detalle/cantidad") == "3.00"


def test_access_key_inside_the_xml():
    root = parse(build())
    key = root.findtext("infoTributaria/claveAcceso")
    assert key == f.dispatch_guide().access_key(ENV, CODE)
    assert key[8:10] == "06"


def test_provider_ruc_and_additional_fields():
    root = parse(build())
    fields = {
        e.get("nombre"): e.text for e in root.findall("infoAdicional/campoAdicional")
    }
    assert fields == {"Email": "despacho@example.com", "RUC Proveedor": f.PROVIDER_RUC}


def test_optional_blocks_are_omitted():
    xml = build(
        additional=(),
        issuer=f.issuer(
            provider_ruc=None, establishment_address=None, contribuyente_especial=None
        ),
    )
    root = parse(xml)
    assert root.find("infoAdicional") is None
    info = root.find("infoGuiaRemision")
    assert info.find("dirEstablecimiento") is None
    assert info.find("contribuyenteEspecial") is None
    validate(xml, DocumentType.GUIA_REMISION, "1.1.0")


def test_foreign_carrier_validates():
    foreign = f.carrier(id_type=BuyerIdType.EXTERIOR, identification="AB-123456")
    xml = build(carrier=foreign)
    assert (
        parse(xml).findtext("infoGuiaRemision/tipoIdentificacionTransportista") == "08"
    )
    validate(xml, DocumentType.GUIA_REMISION, "1.1.0")


def test_unsupported_version():
    with pytest.raises(XmlBuildError, match="1.1.0"):
        build_dispatch_guide(f.dispatch_guide(), ENV, version="1.0.0")


def test_invalid_environment():
    with pytest.raises(XmlBuildError, match="environment"):
        build_dispatch_guide(f.dispatch_guide(), "9")


def test_numeric_code_is_derived_when_missing():
    root = parse(build_dispatch_guide(f.dispatch_guide(), ENV))
    assert root.findtext("infoTributaria/claveAcceso") == f.dispatch_guide().access_key(
        ENV
    )


def test_item_without_codes_builds_and_validates():
    item = DispatchItem("Servicio de traslado", D("1"))
    xml = build(recipients=(f.recipient(items=(item,)),))
    validate(xml, DocumentType.GUIA_REMISION, "1.1.0")


class TestRejectedByTheXsd:
    def check(self, mutate, expect):
        root = parse(build())
        mutate(root)
        xml = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        with pytest.raises(XsdValidationError, match=expect):
            validate(xml, DocumentType.GUIA_REMISION, "1.1.0")

    def test_missing_plate(self):
        def drop(root):
            node = root.find("infoGuiaRemision/placa")
            node.getparent().remove(node)

        self.check(drop, "placa")

    def test_support_number_without_dashes(self):
        def bad(root):
            root.find(
                "destinatarios/destinatario/numDocSustento"
            ).text = "001002000000015"

        self.check(bad, "numDocSustento")

    def test_seven_decimals_in_a_quantity(self):
        def bad(root):
            root.find(
                "destinatarios/destinatario/detalles/detalle/cantidad"
            ).text = "1.1234567"

        self.check(bad, "cantidad")

    def test_fourth_detail(self):
        def bad(root):
            block = root.find(
                "destinatarios/destinatario/detalles/detalle/detallesAdicionales"
            )
            for i in range(3):
                etree.SubElement(block, "detAdicional", nombre=f"n{i}", valor="v")

        self.check(bad, "detAdicional")

    def test_no_recipients(self):
        def drop(root):
            for node in root.findall("destinatarios/destinatario"):
                node.getparent().remove(node)

        self.check(drop, "destinatario")
