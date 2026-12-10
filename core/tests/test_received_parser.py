"""S3: parse a received supplier voucher into frozen dataclasses."""

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from sri_ec.catalogs import DocumentType
from sri_ec.received import (
    MalformedVoucherError,
    ReceivedVoucher,
    ReceivedVoucherError,
    UnsupportedVoucherError,
    parse_received_voucher,
)

FIXTURES = Path(__file__).parent / "fixtures" / "received"
D = Decimal

CASES = [
    ("invoice_1_0_0", DocumentType.FACTURA, "1.0.0"),
    ("invoice_1_1_0", DocumentType.FACTURA, "1.1.0"),
    ("invoice_2_0_0", DocumentType.FACTURA, "2.0.0"),
    ("invoice_2_1_0", DocumentType.FACTURA, "2.1.0"),
    ("credit_note_1_0_0", DocumentType.NOTA_CREDITO, "1.0.0"),
    ("credit_note_1_1_0", DocumentType.NOTA_CREDITO, "1.1.0"),
    ("debit_note_1_0_0", DocumentType.NOTA_DEBITO, "1.0.0"),
]


def load(name: str, wrapped: bool = False) -> bytes:
    suffix = ".authorized.xml" if wrapped else ".xml"
    return (FIXTURES / (name + suffix)).read_bytes()


@pytest.mark.parametrize(("name", "doc_type", "version"), CASES)
def test_every_supported_type_and_version_parses_bare_and_wrapped(
    name, doc_type, version
):
    bare = parse_received_voucher(load(name))
    wrapped = parse_received_voucher(load(name, wrapped=True))
    assert bare.doc_type is doc_type
    assert bare.version == version
    assert bare.is_consistent, bare.discrepancies
    assert bare.discrepancies == ()
    assert bare.issuer_ruc == "1790012345001"
    # the wrapper only adds the SRI authorization data
    assert dataclasses.replace(wrapped, authorization_number=None) == bare
    assert wrapped.authorization_number == bare.access_key


def test_invoice_fields():
    v = parse_received_voucher(load("invoice_1_1_0"))
    assert v.access_key == "1210202601179001234500110010020000000121234567813"
    assert v.issuer_ruc == "1790012345001"
    assert v.issuer_name == "Proveedora de Pruebas S.A."
    assert v.issuer_trade_name == "Pruebas Insumos"
    assert v.issuer_address == "Calle Falsa 456 y Calle Inventada, Quito"
    assert v.establishment_address == "Calle Inventada 12-34 y Calle Falsa, Quito"
    assert (v.establishment, v.emission_point, v.sequential) == (
        "001",
        "002",
        "000000012",
    )
    assert v.number == "001-002-000000012"
    assert v.issue_date == date(2026, 10, 12)
    assert v.buyer_id_type == "04"
    assert v.buyer_identification == "1700000019001"
    assert v.buyer_name == "COMPRADOR DE PRUEBA S.A."
    assert v.total_without_taxes == D("100.00") + D("60.00") - D("10.00")
    assert v.total == D("172.50")
    assert v.modified_document is None
    first, second = v.lines
    assert first.main_code == "ITEM-1"
    assert first.auxiliary_code == "AUX-1"
    assert first.description == "Insumo de oficina 1 & accesorios"
    assert (first.quantity, first.unit_price) == (D("2.00"), D("50.00"))
    assert (first.discount, first.subtotal) == (D("10.00"), D("90.00"))
    assert second.auxiliary_code is None
    (tax,) = first.taxes
    assert (tax.code, tax.percentage_code) == ("2", "4")
    assert (tax.rate, tax.base, tax.amount) == (D("15.00"), D("90.00"), D("13.50"))
    (total_tax,) = v.tax_totals
    assert (total_tax.code, total_tax.percentage_code) == ("2", "4")
    assert (total_tax.base, total_tax.amount) == (D("150.00"), D("22.50"))


def test_credit_note_references_the_modified_document():
    v = parse_received_voucher(load("credit_note_1_1_0"))
    assert v.total == D("230.00")
    ref = v.modified_document
    assert ref.doc_type is DocumentType.FACTURA
    assert ref.number == "001-002-000000015"
    assert ref.issue_date == date(2026, 10, 10)
    assert v.lines[0].main_code == "ITEM-1"  # codigoInterno
    assert v.lines[0].auxiliary_code == "AUX-1"  # codigoAdicional


def test_debit_note_reasons_become_lines_and_taxes_become_totals():
    v = parse_received_voucher(load("debit_note_1_0_0"))
    assert v.total == D("17.25")
    assert v.modified_document.number == "001-002-000000015"
    assert [(x.description, x.subtotal) for x in v.lines] == [
        ("Interes por mora", D("10.00")),
        ("Gastos de cobranza", D("5.00")),
    ]
    assert all(x.quantity == 1 and not x.taxes for x in v.lines)
    (total_tax,) = v.tax_totals
    assert (total_tax.base, total_tax.amount) == (D("15.00"), D("2.25"))


def test_accepts_text_input_and_the_authorization_wrapper_as_str():
    text = load("invoice_1_0_0", wrapped=True).decode("utf-8")
    assert parse_received_voucher(text).number == "001-002-000000011"


def test_result_is_frozen():
    v = parse_received_voucher(load("invoice_1_0_0"))
    assert isinstance(v, ReceivedVoucher)
    with pytest.raises(dataclasses.FrozenInstanceError):
        v.total = D("0")  # type: ignore[misc]


def test_totals_mismatch_is_reported_not_hidden():
    xml = load("invoice_1_0_0").replace(
        b"<importeTotal>112.00</importeTotal>", b"<importeTotal>113.00</importeTotal>"
    )
    v = parse_received_voucher(xml)
    assert not v.is_consistent
    assert len(v.discrepancies) == 1
    assert "113.00" in v.discrepancies[0]


def test_line_sum_mismatch_is_reported():
    xml = load("invoice_1_0_0").replace(
        b"<totalSinImpuestos>100.00</totalSinImpuestos>",
        b"<totalSinImpuestos>90.00</totalSinImpuestos>",
    )
    assert not parse_received_voucher(xml).is_consistent


def test_one_cent_of_rounding_is_tolerated():
    xml = load("invoice_1_0_0").replace(
        b"<importeTotal>112.00</importeTotal>", b"<importeTotal>112.01</importeTotal>"
    )
    assert parse_received_voucher(xml).is_consistent


def test_debit_note_reasons_not_adding_up_is_reported():
    xml = load("debit_note_1_0_0").replace(
        b"<valor>10.00</valor>", b"<valor>11.00</valor>", 1
    )
    assert not parse_received_voucher(xml).is_consistent


@pytest.mark.parametrize(
    "xml",
    [
        b"<retencion version='1.0.0'/>",
        b"<comprobanteRetencion version='2.0.0'/>",
    ],
)
def test_unknown_root_is_a_typed_error(xml):
    with pytest.raises(UnsupportedVoucherError, match="root"):
        parse_received_voucher(xml)


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        ("invoice_1_0_0", b'version="1.0.0"', b'version="9.9.9"'),
        ("credit_note_1_1_0", b'version="1.1.0"', b'version="2.0.0"'),
        ("debit_note_1_0_0", b'version="1.0.0"', b'version="1.1.0"'),
    ],
)
def test_unknown_version_is_a_typed_error(name, old, new):
    xml = load(name).replace(old, new, 1)
    with pytest.raises(UnsupportedVoucherError, match="version"):
        parse_received_voucher(xml)


def test_missing_version_is_a_typed_error():
    xml = load("invoice_1_0_0").replace(b' version="1.0.0"', b"", 1)
    with pytest.raises(UnsupportedVoucherError):
        parse_received_voucher(xml)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"<ruc>1790012345001</ruc>", b""),
        (b"<fechaEmision>12/10/2026</fechaEmision>", b""),
        (b"<fechaEmision>12/10/2026</fechaEmision>", b"<fechaEmision>x</fechaEmision>"),
        (b"<importeTotal>112.00</importeTotal>", b"<importeTotal>abc</importeTotal>"),
        (b"<codDoc>01</codDoc>", b"<codDoc>04</codDoc>"),
        (b"<estab>001</estab>", b""),
        (b"<importeTotal>112.00</importeTotal>", b"<importeTotal>NaN</importeTotal>"),
        (b"<importeTotal>112.00</importeTotal>", b""),
        (b"<detalles>", b"<detalles><detalle/>"),
        (b"<totalConImpuestos>", b"<totalConImpuestos><totalImpuesto/>"),
    ],
)
def test_malformed_content_raises_and_never_returns_a_partial_result(old, new):
    xml = load("invoice_1_0_0").replace(old, new, 1)
    with pytest.raises(MalformedVoucherError):
        parse_received_voucher(xml)


def test_invalid_access_key_is_malformed():
    xml = load("invoice_1_0_0").replace(b"818</claveAcceso>", b"819</claveAcceso>")
    with pytest.raises(MalformedVoucherError, match="access key"):
        parse_received_voucher(xml)


@pytest.mark.parametrize(
    "xml",
    [
        b"",
        b"not xml",
        b"<autorizacion><estado>AUTORIZADO</estado></autorizacion>",
        b"<autorizacion><comprobante>   </comprobante></autorizacion>",
        b"<autorizacion><comprobante>not xml</comprobante></autorizacion>",
    ],
)
def test_unreadable_input_is_malformed(xml):
    with pytest.raises(MalformedVoucherError):
        parse_received_voucher(xml)


def test_errors_share_a_base_class():
    assert issubclass(MalformedVoucherError, ReceivedVoucherError)
    assert issubclass(UnsupportedVoucherError, ReceivedVoucherError)
    assert issubclass(ReceivedVoucherError, ValueError)


def test_external_entities_are_not_resolved():
    evil = (
        b'<?xml version="1.0"?><!DOCTYPE factura [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        b'<factura version="1.0.0">&x;</factura>'
    )
    with pytest.raises(ReceivedVoucherError):
        parse_received_voucher(evil)


def test_note_with_unknown_modified_document_type_is_malformed():
    xml = load("credit_note_1_1_0").replace(
        b"<codDocModificado>01</codDocModificado>",
        b"<codDocModificado>99</codDocModificado>",
    )
    with pytest.raises(MalformedVoucherError, match="codDocModificado"):
        parse_received_voucher(xml)


def test_voucher_without_lines_is_malformed():
    xml = load("debit_note_1_0_0")
    start, end = xml.index(b"<motivos>"), xml.index(b"</motivos>")
    with pytest.raises(MalformedVoucherError, match="no lines"):
        parse_received_voucher(xml[:start] + b"<motivos>" + xml[end:])


def test_iva_refund_is_subtracted_from_the_expected_total():
    # Ficha v2.34, annex 20: valorDevolucionIva is subtracted from the final total.
    xml = load("invoice_1_1_0").decode("utf-8")
    xml = xml.replace(
        "<valor>22.50</valor>\n      </totalImpuesto>",
        "<valor>22.50</valor>\n        <valorDevolucionIva>22.50</valorDevolucionIva>\n"
        "      </totalImpuesto>",
        1,
    ).replace(
        "<importeTotal>172.50</importeTotal>", "<importeTotal>150.00</importeTotal>"
    )
    voucher = parse_received_voucher(xml.encode("utf-8"))
    assert voucher.iva_refund == D("22.50")
    assert voucher.total == D("150.00")
    assert voucher.is_consistent, voucher.discrepancies


def test_iva_refund_defaults_to_zero_when_absent():
    assert parse_received_voucher(load("invoice_1_1_0")).iva_refund == D("0")


def test_an_unreadable_iva_refund_is_malformed():
    xml = (
        load("invoice_1_1_0")
        .decode("utf-8")
        .replace(
            "<valor>22.50</valor>\n      </totalImpuesto>",
            "<valor>22.50</valor>\n        <valorDevolucionIva>x</valorDevolucionIva>\n"
            "      </totalImpuesto>",
            1,
        )
    )
    with pytest.raises(MalformedVoucherError, match="valorDevolucionIva"):
        parse_received_voucher(xml.encode("utf-8"))
