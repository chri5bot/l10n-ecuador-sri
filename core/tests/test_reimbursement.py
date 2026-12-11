"""Reembolso de gastos: factura codDocReembolso 41 and liquidación de compra."""

from datetime import date
from decimal import Decimal as D

import pytest
from lxml import etree

import factories as f
from sri_ec import ride
from sri_ec.catalogs import BuyerIdType, DocumentType, SupplierType
from sri_ec.documents import TaxDetail
from sri_ec.xml import build_invoice, build_purchase_settlement
from sri_ec.xsd.validate import validate

ENV = f.ENVIRONMENT
CODE = f.NUMERIC_CODE


def two():
    """Two reimbursed documents: IVA 15% + IVA 0%, and an ICE-bearing one."""
    return (
        f.reimbursement(),
        f.reimbursement(
            supplier_id_type=BuyerIdType.CEDULA,
            supplier_identification="1700000092",
            supplier_type=SupplierType.PERSONA_NATURAL,
            sequential="000000009",
            taxes=(
                f.iva("0", "0", "30.00", "0.00"),
                TaxDetail("3", "3011", D("0"), D("10.00"), D("1.00")),
            ),
        ),
    )


def invoice_xml(**kw):
    return build_invoice(f.invoice(reimbursements=two(), **kw), ENV, numeric_code=CODE)


# --- the model ----------------------------------------------------------------------


class TestReimbursement:
    def test_totals_are_the_sum_of_its_taxes(self):
        r = two()[1]
        assert r.taxable_base == D("40.00")
        assert r.tax_amount == D("1.00")

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("supplier_identification", "123"),
            ("supplier_id_type", "04"),
            ("supplier_type", "01"),
            ("document_type", "1"),
            ("document_type", "1234"),
            ("establishment", "01"),
            ("emission_point", "5011"),
            ("sequential", "8"),
            ("sequential", "00000000A"),
            ("issue_date", "2026-10-05"),
            ("authorization_number", "123456789"),
            ("authorization_number", "1" * 50),
            ("authorization_number", "12345abcde"),
            ("country_code", "59"),
            ("taxes", ()),
            ("taxes", ("x",)),
        ],
    )
    def test_invalid_fields_are_rejected(self, field, value):
        with pytest.raises(ValueError, match=field):
            f.reimbursement(**{field: value})

    def test_country_is_optional(self):
        assert f.reimbursement(country_code=None).country_code is None

    def test_authorization_follows_the_schema_range(self):
        assert f.reimbursement(authorization_number="1" * 10)
        assert f.reimbursement(authorization_number="1" * 37)
        assert f.reimbursement(authorization_number="1" * 49)


class TestDocumentTotals:
    def test_invoice_without_reimbursements_has_zero_totals(self):
        doc = f.invoice()
        assert doc.reimbursements == ()
        assert doc.reimbursement_total == D("0.00")

    def test_invoice_sums_bases_taxes_and_total(self):
        doc = f.invoice(reimbursements=two())
        assert doc.reimbursement_base == D("173.93")
        assert doc.reimbursement_tax == D("21.09")
        assert doc.reimbursement_total == D("195.02")

    def test_reimbursed_document_cannot_be_issued_after_the_invoice(self):
        late = f.reimbursement(issue_date=date(2026, 10, 13))
        with pytest.raises(ValueError, match="reimbursements"):
            f.invoice(reimbursements=(late,))

    def test_reimbursements_must_be_reimbursement_instances(self):
        with pytest.raises(ValueError, match="reimbursements"):
            f.invoice(reimbursements=("x",))

    def test_settlement_accepts_reimbursements(self):
        doc = f.purchase_settlement(reimbursements=two())
        assert doc.reimbursement_total == D("195.02")


# --- the XML ------------------------------------------------------------------------


class TestInvoiceXml:
    def test_xsd_valid_on_both_versions(self):
        validate(invoice_xml(), DocumentType.FACTURA, "1.1.0")
        old = build_invoice(
            f.invoice_simple(reimbursements=(f.reimbursement(),)),
            ENV,
            version="1.0.0",
            numeric_code=CODE,
        )
        validate(old, DocumentType.FACTURA, "1.0.0")

    def test_info_factura_carries_the_reimbursement_totals_after_the_discount(self):
        info = etree.fromstring(invoice_xml()).find("infoFactura")
        tags = [c.tag for c in info]
        at = tags.index("totalDescuento")
        assert tags[at + 1 : at + 6] == [
            "codDocReembolso",
            "totalComprobantesReembolso",
            "totalBaseImponibleReembolso",
            "totalImpuestoReembolso",
            "totalConImpuestos",
        ]
        assert info.findtext("codDocReembolso") == "41"
        assert info.findtext("totalBaseImponibleReembolso") == "173.93"
        assert info.findtext("totalImpuestoReembolso") == "21.09"
        assert info.findtext("totalComprobantesReembolso") == "195.02"

    def test_reembolsos_block_sits_between_detalles_and_info_adicional(self):
        root = etree.fromstring(invoice_xml())
        tags = [c.tag for c in root]
        assert tags.index("detalles") + 1 == tags.index("reembolsos")
        assert tags.index("reembolsos") + 1 == tags.index("infoAdicional")

    def test_detail_fields_in_schema_order(self):
        root = etree.fromstring(invoice_xml())
        detail = root.findall("reembolsos/reembolsoDetalle")[0]
        assert [c.tag for c in detail] == [
            "tipoIdentificacionProveedorReembolso",
            "identificacionProveedorReembolso",
            "codPaisPagoProveedorReembolso",
            "tipoProveedorReembolso",
            "codDocReembolso",
            "estabDocReembolso",
            "ptoEmiDocReembolso",
            "secuencialDocReembolso",
            "fechaEmisionDocReembolso",
            "numeroautorizacionDocReemb",
            "detalleImpuestos",
        ]
        assert detail.findtext("tipoIdentificacionProveedorReembolso") == "04"
        assert detail.findtext("tipoProveedorReembolso") == "02"
        assert detail.findtext("fechaEmisionDocReembolso") == "05/10/2026"
        tax = detail.find("detalleImpuestos/detalleImpuesto")
        assert [c.tag for c in tax] == [
            "codigo",
            "codigoPorcentaje",
            "tarifa",
            "baseImponibleReembolso",
            "impuestoReembolso",
        ]
        assert tax.findtext("baseImponibleReembolso") == "133.93"
        assert tax.findtext("impuestoReembolso") == "20.09"

    def test_second_document_has_every_tax_row_and_no_country_when_unset(self):
        root = etree.fromstring(
            build_invoice(
                f.invoice(
                    reimbursements=(f.reimbursement(country_code=None), two()[1])
                ),
                ENV,
                numeric_code=CODE,
            )
        )
        first, second = root.findall("reembolsos/reembolsoDetalle")
        assert first.find("codPaisPagoProveedorReembolso") is None
        assert len(second.findall("detalleImpuestos/detalleImpuesto")) == 2

    def test_no_reimbursements_no_tags(self):
        xml = build_invoice(f.invoice(), ENV, numeric_code=CODE).decode()
        assert "Reembolso" not in xml
        assert "<reembolsos>" not in xml

    def test_sums_match_the_detail_rows(self):
        root = etree.fromstring(invoice_xml())
        bases = sum(D(e.text) for e in root.iter("baseImponibleReembolso"))
        taxes = sum(D(e.text) for e in root.iter("impuestoReembolso"))
        info = root.find("infoFactura")
        assert bases == D(info.findtext("totalBaseImponibleReembolso"))
        assert taxes == D(info.findtext("totalImpuestoReembolso"))
        assert bases + taxes == D(info.findtext("totalComprobantesReembolso"))


class TestSettlementXml:
    def test_xsd_valid_with_reimbursements(self):
        xml = build_purchase_settlement(
            f.purchase_settlement(reimbursements=two()), ENV, numeric_code=CODE
        )
        validate(xml, DocumentType.LIQUIDACION_COMPRA, "1.1.0")
        root = etree.fromstring(xml)
        assert root.findtext("infoLiquidacionCompra/codDocReembolso") == "41"
        assert len(root.findall("reembolsos/reembolsoDetalle")) == 2


# --- the RIDE -----------------------------------------------------------------------


class TestRide:
    def test_lists_every_reimbursed_document(self):
        v = ride.ride_values(invoice_xml())
        assert v["reimbursement"]["total"] == "195.02"
        rows = v["reimbursement"]["rows"]
        assert [r["number"] for r in rows] == ["001-501-000000008", "001-501-000000009"]
        first = rows[0]
        assert first["document"] == "FACTURA"
        assert first["supplier_id_type"] == "RUC"
        assert first["supplier_identification"] == "1760999920001"
        assert first["date"] == "05/10/2026"
        assert first["authorization"].startswith("0510202601")
        assert first["base"] == "133.93"
        assert first["tax"] == "20.09"
        assert rows[1]["base"] == "40.00"
        assert rows[1]["tax"] == "1.00"

    def test_absent_without_reimbursements(self):
        v = ride.ride_values(build_invoice(f.invoice(), ENV, numeric_code=CODE))
        assert v["reimbursement"] is None


class TestAgainstTheAtsCatalogo:
    """S11d: the reimbursed documents are reported in the ATS, so they follow it."""

    def test_a_supplier_cannot_be_consumidor_final(self):
        # ATS Tabla 2 has no consumidor final for a purchase; the identification 9999...
        # only exists for sales.
        with pytest.raises(ValueError, match="supplier_id_type"):
            f.reimbursement(
                supplier_id_type=BuyerIdType.CONSUMIDOR_FINAL,
                supplier_identification="9999999999999",
            )

    @pytest.mark.parametrize("code", ["09", "13", "294", "364"])
    def test_every_catalogo_document_type_is_accepted(self, code):
        assert f.reimbursement(document_type=code).document_type == code

    @pytest.mark.parametrize("code", ["00", "06", "07", "99", "100"])
    def test_a_type_outside_the_catalogo_is_rejected(self, code):
        with pytest.raises(ValueError, match="document_type"):
            f.reimbursement(document_type=code)
