from decimal import Decimal as D

import pytest
from lxml import etree

import factories as f
from sri_ec import ride
from sri_ec.catalogs import Environment
from sri_ec.documents import InvoiceLine, Payment, WithheldTax
from sri_ec.xml import (
    build_credit_note,
    build_debit_note,
    build_dispatch_guide,
    build_invoice,
    build_purchase_settlement,
    build_withholding,
)

ENV = Environment.PRUEBAS


def values_of(doc, builder):
    return ride.ride_values(builder(doc, ENV))


def test_invoice_values():
    v = values_of(f.invoice(), build_invoice)
    assert v["title"] == "FACTURA"
    assert v["number"] == "001-002-000000015"
    assert v["environment"] == "PRUEBAS"
    assert len(v["access_key"]) == 49 or v["access_key"]
    assert v["issuer"]["ruc"] == "1799000012001"
    assert v["issuer"]["obligado"] == "SI"
    assert v["issuer"]["especial"] == "5368"
    assert v["issuer"]["rimpe"]
    assert v["buyer"]["id_type"] == "RUC"
    assert v["buyer"]["name"] == "PRUEBAS SERVICIO DE RENTAS INTERNAS"
    assert v["issue_date"] == "12/10/2026"
    assert [line["code"] for line in v["lines"]] == ["LAP-14", "SRV-200"]
    assert v["lines"][0]["discount"] == "50.00"
    assert ("SUBTOTAL 15%", "850.00") in v["subtotals"]
    assert ("IVA 15%", "127.50") in v["taxes"]
    assert v["discount"] == "50.00"
    assert v["total"] == "1020.71"
    assert ("RUC Proveedor", f.PROVIDER_RUC) in v["additional"]
    assert v["payments"][1]["term"] == "30 dias"
    assert v["modified"] is None
    assert v["withholding"] is None


def test_zero_bases_and_zero_taxes_are_hidden():
    v = values_of(f.invoice(), build_invoice)
    labels = [label for label, _ in v["subtotals"]]
    assert "SUBTOTAL 0%" in labels  # base 43.21 is not zero
    assert all(label != "IVA 0%" for label, _ in v["taxes"])


def test_accents_survive_the_xml_roundtrip():
    v = values_of(f.invoice(), build_invoice)
    assert "Perú" in v["issuer"]["main_address"]


def test_credit_note_values():
    v = values_of(f.credit_note(), build_credit_note)
    assert v["title"] == "NOTA DE CRÉDITO"
    assert v["modified"] == {
        "type": "FACTURA",
        "number": "001-002-000000015",
        "date": "10/10/2026",
    }
    assert v["reason"] == "Devolución de mercadería"
    assert v["discount"] is None
    assert v["total"] == "517.50"


def test_debit_note_values():
    v = values_of(f.debit_note(), build_debit_note)
    assert v["title"] == "NOTA DE DÉBITO"
    assert v["motives"] == [
        ("Interés por mora", "10.00"),
        ("Gastos de cobranza", "5.00"),
    ]
    assert v["lines"] == []
    assert v["subtotals"][0] == ("SUBTOTAL SIN IMPUESTOS", "15.00")
    assert ("IVA 15%", "2.25") in v["taxes"]
    assert v["total"] == "17.25"


def test_gran_contribuyente_is_pulled_out_of_additional_fields():
    from sri_ec.documents import AdditionalField

    doc = f.invoice(
        additional=(
            AdditionalField("Gran Contribuyente", "NAC-DNCRASC20-00000001"),
            AdditionalField("Email", "a@example.com"),
        )
    )
    v = values_of(doc, build_invoice)
    assert v["issuer"]["gran_contribuyente"] == "NAC-DNCRASC20-00000001"
    assert ("Gran Contribuyente", "NAC-DNCRASC20-00000001") not in v["additional"]


def test_simple_invoice_without_legends():
    v = values_of(f.invoice_simple(), build_invoice)
    assert v["issuer"]["obligado"] == "NO"
    assert v["issuer"]["especial"] == ""
    assert v["buyer"]["id_type"] == "CONSUMIDOR FINAL"
    assert v["tip"] is None


def test_tip_is_shown_when_present():
    xml = build_invoice(f.invoice(), ENV)
    root = etree.fromstring(xml)
    root.find("infoFactura/propina").text = "1.50"
    v = ride.ride_values(etree.tostring(root))
    assert v["tip"] == "1.50"


def test_authorization_envelope_is_unwrapped():
    voucher = build_invoice(f.invoice(), ENV).decode("utf-8")
    envelope = etree.Element("autorizacion")
    etree.SubElement(envelope, "estado").text = "AUTORIZADO"
    etree.SubElement(envelope, "comprobante").text = etree.CDATA(voucher)
    wrapped = ride.ride_values(etree.tostring(envelope, encoding="UTF-8"))
    assert wrapped == ride.ride_values(voucher.encode("utf-8"))


@pytest.mark.parametrize(
    "xml",
    [
        b"not xml",
        b"<unknown/>",
        b"<autorizacion><estado>X</estado></autorizacion>",
        b"<autorizacion><comprobante><![CDATA[<<>]]></comprobante></autorizacion>",
    ],
)
def test_invalid_input_raises_ride_error(xml):
    with pytest.raises(ride.RideError):
        ride.ride_values(xml)


def test_other_iva_rates_have_labels():
    line = InvoiceLine(
        main_code="X",
        description="x",
        quantity=D("1"),
        unit_price=D("10"),
        taxes=(f.iva("6", "0", "10.00", "0.00"),),
    )
    doc = f.invoice_simple(
        lines=(line,), payments=(Payment(method="01", total=D("10.00")),)
    )
    v = values_of(doc, build_invoice)
    assert ("SUBTOTAL No objeto de IVA", "10.00") in v["subtotals"]


def test_authorization_from_the_host_is_shown_in_ecuador_time():
    from datetime import datetime

    v = ride.ride_values(
        build_invoice(f.invoice(), ENV),
        authorization_number="1210202601170000002700110010020000000012858217213",
        authorization_date=datetime(2026, 10, 12, 20, 9, 50),  # naive UTC
    )
    assert v["authorization_number"].startswith("12102026")
    assert v["authorization_date"] == "12/10/2026 15:09:50"


def test_unauthorized_documents_have_no_authorization():
    v = values_of(f.invoice(), build_invoice)
    assert v["authorization_number"] == ""
    assert v["authorization_date"] == ""


def test_authorization_is_read_from_the_envelope():
    voucher = build_invoice(f.invoice(), ENV).decode("utf-8")
    envelope = etree.Element("autorizacion")
    etree.SubElement(envelope, "estado").text = "AUTORIZADO"
    etree.SubElement(envelope, "numeroAutorizacion").text = "ABC123"
    etree.SubElement(envelope, "fechaAutorizacion").text = "2026-10-12T15:09:50-05:00"
    etree.SubElement(envelope, "comprobante").text = etree.CDATA(voucher)
    v = ride.ride_values(etree.tostring(envelope, encoding="UTF-8"))
    assert v["authorization_number"] == "ABC123"
    assert v["authorization_date"] == "12/10/2026 15:09:50"


def test_host_values_win_over_the_envelope():
    from datetime import datetime

    voucher = build_invoice(f.invoice(), ENV).decode("utf-8")
    envelope = etree.Element("autorizacion")
    etree.SubElement(envelope, "numeroAutorizacion").text = "FROM-ENVELOPE"
    etree.SubElement(envelope, "comprobante").text = etree.CDATA(voucher)
    v = ride.ride_values(
        etree.tostring(envelope),
        authorization_number="FROM-HOST",
        authorization_date=datetime(2026, 10, 12, 20, 0, 0),
    )
    assert v["authorization_number"] == "FROM-HOST"
    assert v["authorization_date"] == "12/10/2026 15:00:00"


def test_unparseable_envelope_date_is_left_empty():
    voucher = build_invoice(f.invoice(), ENV).decode("utf-8")
    envelope = etree.Element("autorizacion")
    etree.SubElement(envelope, "fechaAutorizacion").text = "yesterday"
    etree.SubElement(envelope, "comprobante").text = etree.CDATA(voucher)
    assert ride.ride_values(etree.tostring(envelope))["authorization_date"] == ""


def test_render_retry_policy_is_bounded_and_backs_off():
    from datetime import timedelta

    assert ride.RIDE_MAX_ATTEMPTS == 5
    delays = [ride.retry_delay(n) for n in range(1, 6)]
    assert delays == sorted(delays)
    assert delays[0] == timedelta(minutes=5)
    assert max(delays) <= timedelta(hours=2)
    assert ride.retry_delay(0) == timedelta(minutes=5)


def test_should_retry_only_below_the_limit():
    assert ride.should_retry(0)
    assert ride.should_retry(ride.RIDE_MAX_ATTEMPTS - 1)
    assert not ride.should_retry(ride.RIDE_MAX_ATTEMPTS)
    assert not ride.should_retry(ride.RIDE_MAX_ATTEMPTS + 3)


def test_withholding_values():
    v = values_of(f.withholding(), build_withholding)
    assert v["title"] == "COMPROBANTE DE RETENCIÓN"
    assert v["kind"] == "comprobanteRetencion"
    assert v["number"] == "001-002-000000007"
    assert v["issue_date"] == "12/10/2026"
    assert v["issuer"]["ruc"] == "1799000012001"
    assert v["issuer"]["obligado"] == "SI"
    assert v["buyer"] == {
        "id_type": "RUC",
        "identification": "1700000019001",
        "name": "Prueba Núñez Cinco",
        "address": "",
    }
    assert v["withholding"]["period"] == "10/2026"
    assert v["withholding"]["related_party"] == "NO"
    assert v["withholding"]["rows"] == [
        {
            "document": "FACTURA",
            "number": "002-001-000000015",
            "date": "05/10/2026",
            "period": "10/2026",
            "base": "125.90",
            "tax": "RENTA",
            "code": "346",
            "rate": "1.75",
            "amount": "2.20",
        },
        {
            "document": "FACTURA",
            "number": "002-001-000000015",
            "date": "05/10/2026",
            "period": "10/2026",
            "base": "18.89",
            "tax": "IVA",
            "code": "1",
            "rate": "30.00",
            "amount": "5.67",
        },
    ]
    assert v["total"] == "7.87"
    assert ("RUC Proveedor", f.PROVIDER_RUC) in v["additional"]
    assert v["lines"] == [] and v["payments"] == [] and v["modified"] is None


def test_withholding_rows_cover_every_supporting_document_and_tax():
    second = f.supporting_document(
        number="002-001-000000016",
        doc_code="99",
        withholdings=(WithheldTax("6", "4580", D("100.00"), D("5"), D("5.00")),),
    )
    doc = f.withholding(documents=(f.supporting_document(), second))
    v = values_of(doc, build_withholding)
    rows = v["withholding"]["rows"]
    assert [r["number"] for r in rows] == ["002-001-000000015"] * 2 + [
        "002-001-000000016"
    ]
    assert rows[-1]["tax"] == "ISD"
    assert rows[-1]["document"] == "99"  # unknown codes are printed as they are
    assert v["total"] == "12.87"


def test_withholding_authorization_envelope_is_unwrapped():
    xml = build_withholding(f.withholding(), ENV, numeric_code=f.NUMERIC_CODE)
    envelope = (
        "<autorizacion><numeroAutorizacion>123</numeroAutorizacion>"
        f"<comprobante><![CDATA[{xml.decode()}]]></comprobante></autorizacion>"
    ).encode()
    v = ride.ride_values(envelope)
    assert v["authorization_number"] == "123"
    assert v["title"] == "COMPROBANTE DE RETENCIÓN"


def test_purchase_settlement_values():
    v = values_of(f.purchase_settlement(), build_purchase_settlement)
    assert v["title"] == "LIQUIDACIÓN DE COMPRA DE BIENES Y PRESTACIÓN DE SERVICIOS"
    assert v["kind"] == "liquidacionCompra"
    assert v["number"] == "001-002-000000009"
    assert v["issue_date"] == "12/10/2026"
    assert v["issuer"]["ruc"] == "1799000012001"
    assert v["issuer"]["obligado"] == "SI"
    assert v["buyer"] == {
        "id_type": "CÉDULA",
        "identification": "1700000092",
        "name": "Prueba Muñoz Uno",
        "address": "Ciudad Ficticia, barrio Central",
    }
    assert [line["code"] for line in v["lines"]] == ["MAIZ-QQ", "SRV-FLETE"]
    assert v["lines"][0]["discount"] == "50.00"
    assert ("SUBTOTAL 15%", "43.21") in v["subtotals"]
    assert ("SUBTOTAL 0%", "200.00") in v["subtotals"]
    assert ("SUBTOTAL SIN IMPUESTOS", "243.21") in v["subtotals"]
    assert ("IVA 15%", "6.48") in v["taxes"]
    assert v["discount"] == "50.00"
    assert v["tip"] is None
    assert v["total"] == "249.69"
    assert v["payments"][0]["name"] == "SIN UTILIZACION DEL SISTEMA FINANCIERO"
    assert ("RUC Proveedor", f.PROVIDER_RUC) in v["additional"]
    assert v["modified"] is None and v["withholding"] is None


def test_dispatch_guide_values():
    v = values_of(f.dispatch_guide(), build_dispatch_guide)
    assert v["title"] == "GUÍA DE REMISIÓN"
    assert v["kind"] == "guiaRemision"
    assert v["number"] == "001-002-000000005"
    assert v["issue_date"] == "12/10/2026"
    assert v["issuer"]["address"] == "Calle Inventada S/N y Calle Falsa"
    assert v["issuer"]["obligado"] == "SI"
    assert v["issuer"]["especial"] == "5368"
    assert v["buyer"] == {
        "id_type": "RUC",
        "identification": "1799003003001",
        "name": "Transportes S.A.",
        "address": "",
    }
    first, second = v["dispatch"]["recipients"]
    assert v["dispatch"]["carrier_rise"] == ""
    assert v["dispatch"]["departure_address"] == "Calle Inventada 34 y Calle Falsa Esq."
    assert v["dispatch"]["start"] == "12/10/2026"
    assert v["dispatch"]["end"] == "13/10/2026"
    assert v["dispatch"]["plate"] == "ABC1234"
    assert first["identification"] == "1700000100001"
    assert first["name"] == "Prueba Apellido Nombre Dos"
    assert first["address"] == "Calle Falsa S/N Redondel"
    assert first["reason"] == "Venta de maquinaria de impresión"
    assert first["route"] == "Quito - Cayambe - Otavalo"
    assert first["customs_document"] == "0010000000001"
    assert first["destination_establishment"] == "002"
    assert first["support"] == {
        "type": "FACTURA",
        "number": "001-002-000000015",
        "date": "10/10/2026",
        "authorization": "1010202601179900001200110020010000000151234567819",
    }
    assert first["lines"][0] == {
        "code": "125BJC-01",
        "additional_code": "1234D56789-A",
        "description": "Diésel premium",
        "quantity": "10.254632",
        "details": [("Lote", "L-2026-10")],
    }
    assert second["support"] is None
    assert second["lines"][0]["quantity"] == "3.00"
    assert second["lines"][0]["details"] == []
    assert ("RUC Proveedor", f.PROVIDER_RUC) in v["additional"]
    assert v["lines"] == [] and v["payments"] == [] and v["total"] == ""
    assert v["modified"] is None and v["withholding"] is None


def test_dispatch_guide_with_rise_and_unknown_support_code():
    guide = f.dispatch_guide(
        carrier=f.carrier(rise="Contribuyente Régimen Simplificado RISE"),
        recipients=(f.recipient(support_doc_code="99"),),
    )
    v = values_of(guide, build_dispatch_guide)
    assert v["dispatch"]["carrier_rise"] == "Contribuyente Régimen Simplificado RISE"
    assert v["dispatch"]["recipients"][0]["support"]["type"] == "99"


def test_dispatch_guide_without_a_usable_access_key_has_no_issue_date():
    xml = build_dispatch_guide(f.dispatch_guide(), ENV)
    root = etree.fromstring(xml)
    root.find("infoTributaria/claveAcceso").text = "x"
    assert ride.ride_values(etree.tostring(root))["issue_date"] == ""
