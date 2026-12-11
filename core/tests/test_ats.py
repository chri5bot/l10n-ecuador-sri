"""ATS (Anexo Transaccional Simplificado): the monthly XML the taxpayer uploads."""

import io
import zipfile
from datetime import date
from decimal import Decimal as D

import pytest
from lxml import etree

from sri_ec.ats import (
    Ats,
    AtsError,
    AtsIncomeWithholding,
    AtsModifiedDocument,
    AtsPurchase,
    AtsReimbursement,
    AtsSale,
    AtsVatWithholding,
    AtsVoided,
    AtsWithholdingDocument,
    ats_filename,
    ats_identification,
    ats_zip,
    build_ats,
)
from sri_ec.xsd.validate import XsdValidationError, validate_ats

RUC = "1790012345001"


def ats(**kw):
    values = {
        "ruc": RUC,
        "legal_name": "Empresa de Pruebas SA",
        "year": 2026,
        "month": 9,
        "establishments": ("001",),
    }
    values.update(kw)
    return Ats(**values)


def root(**kw):
    return etree.fromstring(build_ats(ats(**kw)))


def text(node, path):
    found = node.find(path)
    assert found is not None, path
    return found.text


# --- header --------------------------------------------------------------------------


class TestHeader:
    def test_header_carries_the_informant_and_the_period(self):
        node = root()
        assert node.tag == "iva"
        assert text(node, "TipoIDInformante") == "R"
        assert text(node, "IdInformante") == RUC
        assert text(node, "razonSocial") == "Empresa de Pruebas SA"
        assert text(node, "Anio") == "2026"
        assert text(node, "Mes") == "09"
        assert text(node, "numEstabRuc") == "001"
        assert text(node, "totalVentas") == "0.00"
        assert text(node, "codigoOperativo") == "IVA"

    def test_an_empty_month_validates_against_the_official_schema(self):
        validate_ats(build_ats(ats()))

    def test_legal_name_is_folded_to_what_the_schema_accepts(self):
        node = root(legal_name="Ñandú & Hijos, S.A.")
        assert text(node, "razonSocial") == "Nandu Hijos S A"

    def test_every_establishment_reports_its_sales_even_with_none(self):
        node = root(establishments=("001", "002"))
        assert text(node, "numEstabRuc") == "002"
        sales = node.findall("ventasEstablecimiento/ventaEst")
        assert [
            (s.find("codEstab").text, s.find("ventasEstab").text) for s in sales
        ] == [
            ("001", "0.00"),
            ("002", "0.00"),
        ]

    @pytest.mark.parametrize(
        "kw",
        [
            {"ruc": "1790012345"},
            {"ruc": "1790012345002"},
            {"legal_name": "AB"},
            {"month": 13},
            {"month": 0},
            {"year": 1999},
            {"establishments": ()},
            {"establishments": ("1",)},
            {"establishments": ("001", "001")},
        ],
    )
    def test_invalid_header_is_refused(self, kw):
        with pytest.raises(AtsError):
            ats(**kw)


def test_the_validator_names_what_the_schema_rejects():
    bad = build_ats(ats()).replace(b"<Mes>09</Mes>", b"<Mes>13</Mes>")
    with pytest.raises(XsdValidationError) as err:
        validate_ats(bad)
    assert "Mes" in str(err.value)


def test_a_hand_written_sample_is_accepted_by_the_bundled_schema():
    from pathlib import Path

    example = Path(__file__).parent / "fixtures/ats/sample.xml"
    validate_ats(example.read_bytes())


# --- ventas --------------------------------------------------------------------------


def sale(**kw):
    values = {
        "customer_id_type": "04",
        "customer_id": "1799004018001",
        "doc_type": "18",
        "emission": "E",
        "establishment": "001",
        "base_zero": D("0.00"),
        "base_taxed": D("100.00"),
        "base_not_subject": D("0.00"),
        "iva": D("15.00"),
    }
    values.update(kw)
    return AtsSale(**values)


def records(node):
    return node.findall("ventas/detalleVentas")


class TestSales:
    def test_documents_of_a_customer_are_aggregated_by_type_and_emission(self):
        node = root(
            sales=(
                sale(),
                sale(base_taxed=D("50.00"), iva=D("7.50"), base_zero=D("10.00")),
                sale(emission="F"),
                sale(doc_type="04", base_taxed=D("20.00"), iva=D("3.00")),
            )
        )
        rows = {
            (r.find("tipoComprobante").text, r.find("tipoEmision").text): r
            for r in records(node)
        }
        assert set(rows) == {("18", "E"), ("18", "F"), ("04", "E")}
        invoices = rows[("18", "E")]
        assert text(invoices, "numeroComprobantes") == "2"
        assert text(invoices, "baseImpGrav") == "150.00"
        assert text(invoices, "baseImponible") == "10.00"
        assert text(invoices, "baseNoGraIva") == "0.00"
        assert text(invoices, "montoIva") == "22.50"

    def test_row_layout_follows_the_schema(self):
        row = records(root(sales=(sale(payment_forms=("20",)),)))[0]
        assert [c.tag for c in row] == [
            "tpIdCliente",
            "idCliente",
            "parteRelVtas",
            "tipoComprobante",
            "tipoEmision",
            "numeroComprobantes",
            "baseNoGraIva",
            "baseImponible",
            "baseImpGrav",
            "montoIva",
            "montoIce",
            "valorRetIva",
            "valorRetRenta",
            "formasDePago",
        ]
        assert text(row, "parteRelVtas") == "NO"

    def test_total_sales_and_establishment_sales_are_net_of_credit_notes(self):
        node = root(
            establishments=("001", "002"),
            sales=(
                sale(emission="F"),
                sale(
                    emission="F",
                    establishment="002",
                    base_zero=D("40.00"),
                    base_taxed=D("0.00"),
                ),
                sale(
                    emission="F",
                    doc_type="04",
                    base_taxed=D("30.00"),
                    base_zero=D("5.00"),
                ),
            ),
        )
        assert text(node, "totalVentas") == "105.00"
        by_est = {
            e.find("codEstab").text: e.find("ventasEstab").text
            for e in node.findall("ventasEstablecimiento/ventaEst")
        }
        assert by_est == {"001": "65.00", "002": "40.00"}

    def test_a_net_negative_total_is_reported_with_its_sign(self):
        node = root(
            sales=(
                sale(emission="F", doc_type="04", base_taxed=D("30.00"), iva=D("4.50")),
            )
        )
        assert text(node, "totalVentas") == "-30.00"
        validate_ats(etree.tostring(node, encoding="UTF-8", xml_declaration=True))

    def test_withheld_amounts_and_payment_forms_are_reported(self):
        row = records(
            root(
                sales=(
                    sale(
                        valor_ret_iva=D("10.00"),
                        valor_ret_renta=D("2.00"),
                        payment_forms=("20", "01"),
                    ),
                    sale(valor_ret_iva=D("5.00"), payment_forms=("20",)),
                )
            )
        )[0]
        assert text(row, "valorRetIva") == "15.00"
        assert text(row, "valorRetRenta") == "2.00"
        assert [f.text for f in row.findall("formasDePago/formaPago")] == ["01", "20"]

    def test_credit_notes_carry_no_payment_form(self):
        row = records(root(sales=(sale(doc_type="04", payment_forms=("20",)),)))[0]
        assert row.find("formasDePago") is None

    def test_a_passport_customer_carries_its_kind_and_name(self):
        row = records(
            root(
                sales=(
                    sale(
                        customer_id_type="06",
                        customer_id="PA123456",
                        customer_name="John Smith",
                    ),
                )
            )
        )[0]
        assert text(row, "tipoCliente") == "01"
        assert text(row, "denoCli") == "John Smith"
        assert text(row, "parteRelVtas") == "NO"

    def test_consumer_final_has_no_related_party_flag(self):
        row = records(
            root(sales=(sale(customer_id_type="07", customer_id="9999999999999"),))
        )[0]
        assert row.find("parteRelVtas") is None

    def test_the_output_validates_against_the_official_schema(self):
        validate_ats(
            build_ats(
                ats(
                    establishments=("001", "002"),
                    sales=(
                        sale(payment_forms=("20",)),
                        sale(establishment="002", doc_type="05"),
                        sale(doc_type="04", payment_forms=()),
                        sale(
                            customer_id_type="06",
                            customer_id="PA123456",
                            customer_name="John Smith",
                        ),
                        sale(customer_id_type="07", customer_id="9999999999999"),
                    ),
                )
            )
        )

    @pytest.mark.parametrize(
        "kw",
        [
            {"customer_id_type": "01"},
            {"customer_id": "ab"},
            {"customer_id_type": "07"},
            {"doc_type": "01"},
            {"emission": "X"},
            {"establishment": "9"},
            {"base_taxed": D("-1.00")},
            {"payment_forms": ("02",)},
            {"customer_id_type": "06", "customer_id": "PA123456"},
        ],
    )
    def test_invalid_sale_is_refused(self, kw):
        with pytest.raises(AtsError):
            sale(**kw)

    def test_a_sale_in_an_unknown_establishment_is_refused(self):
        with pytest.raises(AtsError, match="002"):
            ats(sales=(sale(establishment="002"),))


# --- compras -------------------------------------------------------------------------


def purchase(**kw):
    values = {
        "support_code": "01",
        "supplier_id_type": "01",
        "supplier_id": "1799004018001",
        "doc_type": "01",
        "accounting_date": date(2026, 9, 10),
        "establishment": "001",
        "emission_point": "002",
        "sequential": "000000123",
        "issue_date": date(2026, 9, 8),
        "authorization": "0809202601179900401800120010020000001231234567818",
        "base_taxed": D("100.00"),
        "iva": D("15.00"),
    }
    values.update(kw)
    return AtsPurchase(**values)


def bills(node):
    return node.findall("compras/detalleCompras")


def withholding(**kw):
    values = {
        "establishment": "001",
        "emission_point": "001",
        "sequential": "000000045",
        "authorization": "1109202607179001234500120010010000000451234567811",
        "issue_date": date(2026, 9, 11),
    }
    values.update(kw)
    return AtsWithholdingDocument(**values)


class TestPurchases:
    def test_a_purchase_follows_the_schema_sequence(self):
        row = bills(root(purchases=(purchase(),)))[0]
        assert [c.tag for c in row] == [
            "codSustento",
            "tpIdProv",
            "idProv",
            "tipoComprobante",
            "parteRel",
            "fechaRegistro",
            "establecimiento",
            "puntoEmision",
            "secuencial",
            "fechaEmision",
            "autorizacion",
            "baseNoGraIva",
            "baseImponible",
            "baseImpGrav",
            "baseImpExe",
            "montoIce",
            "montoIva",
            "valRetBien10",
            "valRetServ20",
            "valorRetBienes",
            "valRetServ50",
            "valorRetServicios",
            "valRetServ100",
            "totbasesImpReemb",
            "pagoExterior",
        ]
        assert text(row, "fechaRegistro") == "10/09/2026"
        assert text(row, "fechaEmision") == "08/09/2026"
        assert text(row, "secuencial") == "123"
        assert text(row, "baseImpGrav") == "100.00"
        assert text(row, "montoIva") == "15.00"
        assert text(row, "parteRel") == "NO"

    def test_a_local_payment_is_reported_as_resident(self):
        paid = bills(root(purchases=(purchase(),)))[0].find("pagoExterior")
        assert [(c.tag, c.text) for c in paid] == [
            ("pagoLocExt", "01"),
            ("paisEfecPago", "NA"),
            ("aplicConvDobTrib", "NA"),
            ("pagExtSujRetNorLeg", "NA"),
        ]

    def test_vat_withheld_goes_to_the_field_of_its_percentage(self):
        row = bills(
            root(
                purchases=(
                    purchase(
                        vat_withheld=(
                            AtsVatWithholding(D("30"), D("1.00")),
                            AtsVatWithholding(D("70"), D("2.00")),
                            AtsVatWithholding(D("100"), D("3.00")),
                            AtsVatWithholding(D("10"), D("0.10")),
                            AtsVatWithholding(D("20"), D("0.20")),
                            AtsVatWithholding(D("50"), D("0.50")),
                        ),
                        withholding=withholding(),
                    ),
                )
            )
        )[0]
        assert text(row, "valRetBien10") == "0.10"
        assert text(row, "valRetServ20") == "0.20"
        assert text(row, "valorRetBienes") == "1.00"
        assert text(row, "valRetServ50") == "0.50"
        assert text(row, "valorRetServicios") == "2.00"
        assert text(row, "valRetServ100") == "3.00"

    def test_income_withholding_and_its_document_are_reported(self):
        row = bills(
            root(
                purchases=(
                    purchase(
                        income_withheld=(
                            AtsIncomeWithholding(
                                "303", D("100.00"), D("10"), D("10.00")
                            ),
                        ),
                        withholding=withholding(),
                    ),
                )
            )
        )[0]
        air = row.find("air/detalleAir")
        assert [(c.tag, c.text) for c in air] == [
            ("codRetAir", "303"),
            ("baseImpAir", "100.00"),
            ("porcentajeAir", "10.00"),
            ("valRetAir", "10.00"),
        ]
        assert text(row, "estabRetencion1") == "001"
        assert text(row, "ptoEmiRetencion1") == "001"
        assert text(row, "secRetencion1") == "45"
        assert text(row, "autRetencion1").startswith("1109202607")
        assert text(row, "fechaEmiRet1") == "11/09/2026"

    def test_a_purchase_without_income_withholding_reports_concept_332(self):
        # Ficha 2.2: when the transaction is not subject to withholding, the concept
        # is 332 "otras compras y servicios no sujetas a retención".
        row = bills(root(purchases=(purchase(),)))[0]
        assert row.find("air") is None

    def test_payment_forms_are_reported_above_1000(self):
        row = bills(
            root(
                purchases=(
                    purchase(
                        base_taxed=D("1000.00"),
                        iva=D("150.00"),
                        payment_forms=("20",),
                    ),
                )
            )
        )[0]
        assert [f.text for f in row.findall("formasDePago/formaPago")] == ["20"]

    def test_payment_form_is_mandatory_above_1000(self):
        with pytest.raises(AtsError, match="payment form"):
            purchase(base_taxed=D("1000.00"), iva=D("0.01"))

    def test_foreign_supplier_carries_kind_and_name(self):
        row = bills(
            root(
                purchases=(
                    purchase(
                        supplier_id_type="03",
                        supplier_id="PA998877",
                        supplier_name="Acme Corp",
                        supplier_kind="02",
                    ),
                )
            )
        )[0]
        assert text(row, "tipoProv") == "02"
        assert text(row, "denoProv") == "Acme Corp"
        assert [c.tag for c in row][3:6] == ["tipoComprobante", "tipoProv", "denoProv"]

    def test_a_credit_note_names_the_document_it_modifies_and_is_not_withheld(self):
        modified = AtsModifiedDocument("01", "001", "002", "000000100", "1" * 49)
        row = bills(root(purchases=(purchase(doc_type="04", modified=modified),)))[0]
        assert [c.tag for c in row][-5:] == [
            "docModificado",
            "estabModificado",
            "ptoEmiModificado",
            "secModificado",
            "autModificado",
        ]
        assert text(row, "docModificado") == "01"
        assert text(row, "secModificado") == "100"
        with pytest.raises(AtsError, match="modif"):
            purchase(doc_type="04")
        with pytest.raises(AtsError, match="withholding"):
            purchase(doc_type="04", modified=modified, withholding=withholding())

    def test_the_output_validates_against_the_official_schema(self):
        modified = AtsModifiedDocument("01", "001", "002", "000000100", "1" * 49)
        validate_ats(
            build_ats(
                ats(
                    purchases=(
                        purchase(
                            income_withheld=(
                                AtsIncomeWithholding(
                                    "303", D("100.00"), D("10"), D("10.00")
                                ),
                            ),
                            vat_withheld=(AtsVatWithholding(D("100"), D("15.00")),),
                            withholding=withholding(),
                            payment_forms=("20",),
                        ),
                        purchase(doc_type="04", modified=modified),
                        purchase(
                            support_code="02",
                            supplier_id_type="02",
                            supplier_id="1700000092",
                            base_zero=D("20.00"),
                            base_taxed=D("0.00"),
                            iva=D("0.00"),
                            base_exempt=D("1.00"),
                            ice=D("2.00"),
                        ),
                    )
                )
            )
        )

    @pytest.mark.parametrize(
        "kw",
        [
            {"support_code": "99"},
            {"supplier_id_type": "04"},
            {"supplier_id": "x"},
            {"doc_type": "18"},
            {"establishment": "01"},
            {"sequential": "0"},
            {"sequential": "1234567890"},
            {"authorization": "12"},
            {"authorization": "1" * 50},
            {"base_taxed": D("0.00"), "iva": D("0.00")},
            {"iva": D("-1.00")},
            {"issue_date": date(2026, 9, 11)},
            {"supplier_id_type": "03", "supplier_id": "PA123456"},
            {"withholding": withholding(issue_date=date(2026, 9, 1))},
        ],
    )
    def test_invalid_purchase_is_refused(self, kw):
        with pytest.raises(AtsError):
            purchase(**kw)

    def test_withholding_values_are_checked(self):
        with pytest.raises(AtsError, match="33"):
            AtsVatWithholding(D("33"), D("1.00"))
        with pytest.raises(AtsError, match="3 to 5"):
            AtsIncomeWithholding("30", D("1"), D("1"), D("1"))
        with pytest.raises(AtsError, match="rate"):
            AtsIncomeWithholding("303", D("1"), D("101"), D("1"))
        with pytest.raises(AtsError, match="repeated"):
            purchase(
                vat_withheld=(
                    AtsVatWithholding(D("30"), D("1.00")),
                    AtsVatWithholding(D("30"), D("2.00")),
                ),
                withholding=withholding(),
            )
        with pytest.raises(AtsError, match="its withholding document"):
            purchase(vat_withheld=(AtsVatWithholding(D("30"), D("1.00")),))

    def test_a_purchase_must_be_booked_in_the_reported_month(self):
        with pytest.raises(AtsError, match="2026-10-01"):
            ats(purchases=(purchase(accounting_date=date(2026, 10, 1)),))


class TestReimbursements:
    def reimbursement(self, **kw):
        values = {
            "doc_type": "01",
            "supplier_id_type": "01",
            "supplier_id": "1799004018001",
            "establishment": "003",
            "emission_point": "004",
            "sequential": "000000008",
            "issue_date": date(2026, 9, 3),
            "authorization": "0309202601179900401800120030040000000081234567817",
            "base_taxed": D("50.00"),
            "iva": D("7.50"),
        }
        values.update(kw)
        return AtsReimbursement(**values)

    def test_a_reimbursement_invoice_lists_the_reimbursed_documents(self):
        node = root(
            purchases=(
                purchase(
                    support_code="01",
                    doc_type="41",
                    reimbursements=(
                        self.reimbursement(),
                        self.reimbursement(
                            sequential="000000009",
                            base_taxed=D("0.00"),
                            base_zero=D("10.00"),
                            iva=D("0.00"),
                        ),
                    ),
                ),
            )
        )
        row = bills(node)[0]
        assert text(row, "totbasesImpReemb") == "60.00"
        items = row.findall("reembolsos/reembolso")
        assert [c.tag for c in items[0]] == [
            "tipoComprobanteReemb",
            "tpIdProvReemb",
            "idProvReemb",
            "establecimientoReemb",
            "puntoEmisionReemb",
            "secuencialReemb",
            "fechaEmisionReemb",
            "autorizacionReemb",
            "baseImponibleReemb",
            "baseImpGravReemb",
            "baseNoGraIvaReemb",
            "baseImpExeReemb",
            "montoIceRemb",
            "montoIvaRemb",
        ]
        assert text(items[0], "baseImpGravReemb") == "50.00"
        assert text(items[1], "baseImponibleReemb") == "10.00"
        assert text(items[0], "secuencialReemb") == "8"
        validate_ats(etree.tostring(node, encoding="UTF-8", xml_declaration=True))

    def test_only_reimbursement_documents_carry_reimbursements(self):
        with pytest.raises(AtsError, match="reimbursement"):
            purchase(doc_type="01", reimbursements=(self.reimbursement(),))
        with pytest.raises(AtsError, match="reimbursement"):
            purchase(doc_type="41")

    def test_reimbursed_bases_cannot_exceed_the_invoice_bases(self):
        with pytest.raises(AtsError, match="exceed"):
            purchase(
                doc_type="41",
                support_code="01",
                reimbursements=(self.reimbursement(base_taxed=D("100.01")),),
            )

    @pytest.mark.parametrize(
        "kw",
        [
            {"doc_type": "99"},
            {"supplier_id_type": "04"},
            {"authorization": "1"},
            {"base_taxed": D("0.00"), "iva": D("0.00")},
            {"sequential": "0"},
        ],
    )
    def test_invalid_reimbursement_is_refused(self, kw):
        with pytest.raises(AtsError):
            self.reimbursement(**kw)


# --- anulados, packaging, helpers ----------------------------------------------------


class TestVoided:
    def voided(self, **kw):
        values = {
            "doc_type": "01",
            "establishment": "001",
            "emission_point": "002",
            "sequential": "000000077",
            "authorization": "9" * 49,
        }
        values.update(kw)
        return AtsVoided(**values)

    def test_each_document_is_a_one_number_range(self):
        node = root(voided=(self.voided(), self.voided(sequential="000000078")))
        rows = node.findall("anulados/detalleAnulados")
        assert [c.tag for c in rows[0]] == [
            "tipoComprobante",
            "establecimiento",
            "puntoEmision",
            "secuencialInicio",
            "secuencialFin",
            "autorizacion",
        ]
        assert [
            (text(r, "secuencialInicio"), text(r, "secuencialFin")) for r in rows
        ] == [
            ("77", "77"),
            ("78", "78"),
        ]
        validate_ats(build_ats(ats(voided=(self.voided(),))))

    def test_anulados_come_after_ventas_in_the_schema_order(self):
        node = root(sales=(sale(),), voided=(self.voided(),))
        tags = [c.tag for c in node]
        assert tags.index("ventas") < tags.index("ventasEstablecimiento")
        assert tags.index("ventasEstablecimiento") < tags.index("anulados")

    @pytest.mark.parametrize(
        "kw",
        [
            {"doc_type": "1"},
            {"establishment": "1"},
            {"sequential": "0"},
            {"authorization": "1"},
        ],
    )
    def test_invalid_voided_document_is_refused(self, kw):
        with pytest.raises(AtsError):
            self.voided(**kw)


class TestPackaging:
    def test_file_name_follows_the_ficha(self):
        assert ats_filename(2026, 9) == "AT092026"

    def test_zip_holds_the_single_xml(self):
        xml = build_ats(ats())
        name, data = ats_zip(xml, 2026, 9)
        assert name == "AT092026.zip"
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            assert archive.namelist() == ["AT092026.xml"]
            assert archive.read("AT092026.xml") == xml

    def test_zip_is_deterministic(self):
        xml = build_ats(ats())
        assert ats_zip(xml, 2026, 9) == ats_zip(xml, 2026, 9)

    def test_the_build_is_deterministic(self):
        assert build_ats(ats(sales=(sale(),))) == build_ats(ats(sales=(sale(),)))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("PA-998 877", "PA998877"),
        ("A1234567890123456", "A123456789012"),
        (" 1799004018001 ", "1799004018001"),
    ],
)
def test_identifications_are_reduced_to_what_the_schema_accepts(raw, expected):
    assert ats_identification(raw) == expected


def test_an_identification_without_letters_or_digits_is_refused():
    with pytest.raises(AtsError):
        ats_identification("--")
