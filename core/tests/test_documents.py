from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal as D

import pytest

from sri_ec.access_key import parse_access_key
from sri_ec.catalogs import BuyerIdType, DocumentType, Environment, RimpeLegend
from sri_ec.documents import (
    AdditionalField,
    Buyer,
    CreditNote,
    DebitMotive,
    DebitNote,
    Invoice,
    InvoiceLine,
    Issuer,
    Payment,
    TaxDetail,
)


def make_issuer(**kw):
    base = {
        "ruc": "1799000012001",
        "legal_name": "Empresa de Pruebas S.A.",
        "main_address": "Calle Falsa 123 y Calle Inventada",
    }
    base.update(kw)
    return Issuer(**base)


def make_buyer(**kw):
    base = {
        "id_type": BuyerIdType.RUC,
        "identification": "1700000019001",
        "name": "PRUEBAS SERVICIO DE RENTAS INTERNAS",
    }
    base.update(kw)
    return Buyer(**base)


def iva12(base, amount):
    return TaxDetail(
        code="2", percentage_code="2", rate=D("12"), taxable_base=base, amount=amount
    )


def make_line(**kw):
    base = {
        "main_code": "A-1",
        "description": "Widget",
        "quantity": D("2"),
        "unit_price": D("50.00"),
        "taxes": (iva12(D("100.00"), D("12.00")),),
    }
    base.update(kw)
    return InvoiceLine(**base)


def make_invoice(**kw):
    base = {
        "issuer": make_issuer(),
        "buyer": make_buyer(),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "001",
        "sequential": 7,
        "lines": (make_line(),),
        "payments": (Payment(method="20", total=D("112.00")),),
    }
    base.update(kw)
    return Invoice(**base)


CF = {
    "id_type": BuyerIdType.CONSUMIDOR_FINAL,
    "identification": "9999999999999",
    "name": "CONSUMIDOR FINAL",
}


class TestIssuer:
    def test_minimal_issuer_and_defaults(self):
        issuer = make_issuer()
        assert issuer.obligado_contabilidad is False
        assert issuer.rimpe is None
        assert issuer.provider_ruc is None

    def test_full_issuer(self):
        issuer = make_issuer(
            trade_name="Suministros",
            establishment_address="Sucursal Norte",
            obligado_contabilidad=True,
            contribuyente_especial="5368",
            agente_retencion="1",
            rimpe=RimpeLegend.EMPRENDEDOR,
            provider_ruc="1790012345001",
        )
        assert issuer.rimpe is RimpeLegend.EMPRENDEDOR

    def test_is_frozen(self):
        with pytest.raises(FrozenInstanceError):
            make_issuer().ruc = "1"

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("ruc", "123"),
            ("ruc", "17990000120AB"),
            ("legal_name", ""),
            ("legal_name", "x" * 301),
            ("main_address", "  "),
            ("contribuyente_especial", "12"),
            ("contribuyente_especial", "1" * 14),
            ("provider_ruc", "12"),
            ("rimpe", "CONTRIBUYENTE RÉGIMEN RIMPE"),
        ],
    )
    def test_rejects_invalid_values(self, field, value):
        with pytest.raises(ValueError, match=field):
            make_issuer(**{field: value})


class TestBuyer:
    def test_consumidor_final_valid(self):
        assert make_buyer(**CF).is_consumidor_final

    def test_consumidor_final_id_requires_type_07(self):
        with pytest.raises(ValueError, match="9999999999999"):
            make_buyer(id_type=BuyerIdType.RUC, identification="9999999999999")

    def test_type_07_requires_the_13_nines(self):
        with pytest.raises(ValueError, match="9999999999999"):
            make_buyer(**{**CF, "identification": "1700000019"})

    @pytest.mark.parametrize(
        ("id_type", "identification"),
        [
            (BuyerIdType.RUC, "1700000019"),
            (BuyerIdType.CEDULA, "17000000190"),
            (BuyerIdType.CEDULA, "17133285AB"),
            (BuyerIdType.PASAPORTE, ""),
            (BuyerIdType.EXTERIOR, "x" * 21),
        ],
    )
    def test_identification_shape_per_type(self, id_type, identification):
        with pytest.raises(ValueError, match="identification"):
            make_buyer(id_type=id_type, identification=identification)

    def test_passport_and_foreign_ids_are_alphanumeric(self):
        assert make_buyer(id_type=BuyerIdType.PASAPORTE, identification="AB123456")
        assert make_buyer(id_type=BuyerIdType.EXTERIOR, identification="X-99/12")

    def test_id_type_must_be_an_enum(self):
        with pytest.raises(ValueError, match="id_type"):
            make_buyer(id_type="04")

    def test_name_is_required(self):
        with pytest.raises(ValueError, match="name"):
            make_buyer(name="")


class TestTaxDetail:
    def test_valid_iva_detail(self):
        assert iva12(D("100.00"), D("12.00")).amount == D("12.00")

    def test_rate_must_match_the_tariff_code(self):
        with pytest.raises(ValueError, match="rate"):
            TaxDetail("2", "2", D("15"), D("100.00"), D("15.00"))

    def test_differentiated_iva_accepts_any_rate(self):
        assert TaxDetail("2", "8", D("7"), D("100.00"), D("7.00"))

    def test_unknown_iva_code_and_tax_code(self):
        with pytest.raises(ValueError, match="percentage_code"):
            TaxDetail("2", "99", D("12"), D("1.00"), D("0.12"))
        with pytest.raises(ValueError, match="code"):
            TaxDetail("9", "2", D("12"), D("1.00"), D("0.12"))

    def test_amounts_use_two_decimals_and_decimal_type(self):
        with pytest.raises(ValueError, match="amount"):
            iva12(D("100.00"), D("12.001"))
        with pytest.raises(ValueError, match="taxable_base"):
            iva12(100.0, D("12.00"))

    def test_negative_amounts_are_rejected(self):
        with pytest.raises(ValueError, match="amount"):
            iva12(D("100.00"), D("-1.00"))

    def test_ice_codes_skip_the_iva_table(self):
        assert TaxDetail("3", "3011", D("0"), D("10.00"), D("1.60"))


class TestInvoiceLine:
    def test_totals(self):
        line = make_line(discount=D("10.00"), taxes=(iva12(D("90.00"), D("10.80")),))
        assert line.gross == D("100.00")
        assert line.net == D("90.00")

    def test_six_decimals_allowed_for_quantity_and_price(self):
        line = make_line(quantity=D("2.542563"), unit_price=D("25.542365"))
        assert line.gross == D("64.94")

    def test_seven_decimals_rejected(self):
        with pytest.raises(ValueError, match="quantity"):
            make_line(quantity=D("1.0000001"))
        with pytest.raises(ValueError, match="unit_price"):
            make_line(unit_price=D("1.0000001"))

    def test_discount_uses_two_decimals_and_cannot_exceed_gross(self):
        with pytest.raises(ValueError, match="discount"):
            make_line(discount=D("0.001"))
        with pytest.raises(ValueError, match="discount"):
            make_line(discount=D("100.01"))

    def test_quantity_must_be_positive_and_price_not_negative(self):
        with pytest.raises(ValueError, match="quantity"):
            make_line(quantity=D("0"))
        with pytest.raises(ValueError, match="unit_price"):
            make_line(unit_price=D("-1"))

    def test_requires_description_code_and_taxes(self):
        with pytest.raises(ValueError, match="main_code"):
            make_line(main_code="")
        with pytest.raises(ValueError, match="description"):
            make_line(description=" ")
        with pytest.raises(ValueError, match="taxes"):
            make_line(taxes=())

    def test_taxes_list_is_frozen_into_a_tuple(self):
        line = make_line(taxes=[iva12(D("100.00"), D("12.00"))])
        assert isinstance(line.taxes, tuple)


class TestPayment:
    def test_valid_with_term(self):
        payment = Payment(method="01", total=D("5.00"), term=30, time_unit="dias")
        assert payment.term == 30

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"method": "99", "total": D("1.00")},
            {"method": "01", "total": D("1.005")},
            {"method": "01", "total": D("-1.00")},
            {"method": "01", "total": D("1.00"), "term": -1},
            {"method": "01", "total": D("1.00"), "term": 5},
            {"method": "01", "total": D("1.00"), "term": 5, "time_unit": ""},
        ],
    )
    def test_invalid(self, kwargs):
        with pytest.raises(ValueError):
            Payment(**kwargs)


class TestAdditionalField:
    def test_valid(self):
        assert AdditionalField("Email", "a@example.com").name == "Email"

    @pytest.mark.parametrize(
        ("name", "value"), [("", "x"), ("n", ""), ("n" * 301, "x"), ("n", "v" * 301)]
    )
    def test_invalid(self, name, value):
        with pytest.raises(ValueError):
            AdditionalField(name, value)


class TestInvoice:
    def test_computed_totals(self):
        invoice = make_invoice(tip=D("1.00"), payments=(Payment("20", D("113.00")),))
        assert invoice.total_without_taxes == D("100.00")
        assert invoice.total_discount == D("0.00")
        assert invoice.grand_total == D("113.00")
        (total,) = invoice.tax_totals
        assert (total.code, total.percentage_code) == ("2", "2")
        assert (total.taxable_base, total.amount) == (D("100.00"), D("12.00"))

    def test_tax_totals_group_across_lines(self):
        zero = TaxDetail("2", "0", D("0"), D("10.00"), D("0.00"))
        invoice = make_invoice(
            lines=(
                make_line(),
                make_line(),
                make_line(unit_price=D("10.00"), quantity=D("1"), taxes=(zero,)),
            ),
            payments=(Payment("20", D("234.00")),),
        )
        groups = {(t.code, t.percentage_code): t for t in invoice.tax_totals}
        assert groups[("2", "2")].taxable_base == D("200.00")
        assert groups[("2", "2")].amount == D("24.00")
        assert groups[("2", "0")].taxable_base == D("10.00")
        assert invoice.grand_total == D("234.00")

    def test_discount_total(self):
        line = make_line(discount=D("10.00"), taxes=(iva12(D("90.00"), D("10.80")),))
        invoice = make_invoice(lines=(line,), payments=(Payment("20", D("100.80")),))
        assert invoice.total_discount == D("10.00")
        assert invoice.total_without_taxes == D("90.00")

    def test_payments_must_cover_the_total(self):
        with pytest.raises(ValueError, match="payments"):
            make_invoice(payments=(Payment("20", D("100.00")),))

    def test_split_payments_are_summed(self):
        invoice = make_invoice(
            payments=(Payment("01", D("12.00")), Payment("19", D("100.00")))
        )
        assert invoice.grand_total == D("112.00")

    def test_requires_lines_and_payments(self):
        with pytest.raises(ValueError, match="lines"):
            make_invoice(lines=())
        with pytest.raises(ValueError, match="payments"):
            make_invoice(payments=())

    def test_consumidor_final_up_to_50_usd(self):
        line = make_line(
            unit_price=D("44.64"),
            quantity=D("1"),
            taxes=(iva12(D("44.64"), D("5.36")),),
        )
        invoice = make_invoice(
            buyer=make_buyer(**CF),
            lines=(line,),
            payments=(Payment("01", D("50.00")),),
        )
        assert invoice.grand_total == D("50.00")

    def test_consumidor_final_above_50_usd_is_rejected(self):
        with pytest.raises(ValueError, match="50"):
            make_invoice(buyer=make_buyer(**CF))

    def test_sequential_and_series_validation(self):
        assert make_invoice(sequential="000000007").sequential == "000000007"
        assert make_invoice().sequential == "000000007"
        for kw in (
            {"sequential": 0},
            {"establishment": "1"},
            {"emission_point": "0001"},
        ):
            with pytest.raises(ValueError):
                make_invoice(**kw)

    def test_issue_date_must_be_a_date(self):
        with pytest.raises(ValueError, match="issue_date"):
            make_invoice(issue_date="2026-10-12")

    def test_additional_fields_limit(self):
        fields = tuple(AdditionalField(f"n{i}", "v") for i in range(15))
        assert len(make_invoice(additional=fields).additional) == 15
        with pytest.raises(ValueError, match="additional"):
            make_invoice(additional=fields + (AdditionalField("extra", "v"),))

    def test_tip_validation(self):
        with pytest.raises(ValueError, match="tip"):
            make_invoice(tip=D("-1.00"))

    def test_access_key_is_deterministic_and_parseable(self):
        invoice = make_invoice()
        key = invoice.access_key(Environment.PRUEBAS)
        assert key == invoice.access_key(Environment.PRUEBAS)
        parsed = parse_access_key(key)
        assert parsed.doc_type is DocumentType.FACTURA
        assert parsed.ruc == "1799000012001"
        assert parsed.sequential == "000000007"
        assert parsed.issue_date == date(2026, 10, 12)
        assert parse_access_key(invoice.access_key("2")).environment is (
            Environment.PRODUCCION
        )


def make_credit_note(**kw):
    base = {
        "issuer": make_issuer(),
        "buyer": make_buyer(),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "001",
        "sequential": 3,
        "lines": (make_line(),),
        "modified_doc_number": "001-001-000000007",
        "modified_doc_date": date(2026, 10, 1),
        "reason": "DEVOLUCIÓN",
    }
    base.update(kw)
    return CreditNote(**base)


class TestCreditNote:
    def test_defaults_to_modifying_an_invoice(self):
        note = make_credit_note()
        assert note.modified_doc_type is DocumentType.FACTURA
        assert note.grand_total == D("112.00")
        assert note.doc_type is DocumentType.NOTA_CREDITO

    def test_cannot_target_consumidor_final(self):
        with pytest.raises(ValueError, match="consumidor final"):
            make_credit_note(buyer=make_buyer(**CF))

    @pytest.mark.parametrize("number", ["1-1-1", "001-001-00000007", "001001000000007"])
    def test_modified_number_format(self, number):
        with pytest.raises(ValueError, match="modified_doc_number"):
            make_credit_note(modified_doc_number=number)

    def test_reason_is_required_and_bounded(self):
        with pytest.raises(ValueError, match="reason"):
            make_credit_note(reason="")
        with pytest.raises(ValueError, match="reason"):
            make_credit_note(reason="x" * 301)

    def test_modified_doc_type_must_be_a_document_type(self):
        with pytest.raises(ValueError, match="modified_doc_type"):
            make_credit_note(modified_doc_type="01")

    def test_modified_date_must_not_follow_the_note(self):
        with pytest.raises(ValueError, match="modified_doc_date"):
            make_credit_note(modified_doc_date=date(2026, 10, 13))

    def test_access_key_uses_document_type_04(self):
        key = make_credit_note().access_key(Environment.PRUEBAS)
        assert parse_access_key(key).doc_type is DocumentType.NOTA_CREDITO


def make_debit_note(**kw):
    base = {
        "issuer": make_issuer(),
        "buyer": make_buyer(),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "001",
        "sequential": 2,
        "modified_doc_number": "001-001-000000007",
        "modified_doc_date": date(2026, 10, 1),
        "motives": (DebitMotive("Late fee", D("50.00")),),
        "taxes": (iva12(D("50.00"), D("6.00")),),
        "payments": (Payment("20", D("56.00")),),
    }
    base.update(kw)
    return DebitNote(**base)


class TestDebitNote:
    def test_totals(self):
        note = make_debit_note()
        assert note.total_without_taxes == D("50.00")
        assert note.grand_total == D("56.00")
        assert note.doc_type is DocumentType.NOTA_DEBITO

    def test_cannot_target_consumidor_final(self):
        with pytest.raises(ValueError, match="consumidor final"):
            make_debit_note(buyer=make_buyer(**CF))

    def test_requires_motives_and_payments(self):
        with pytest.raises(ValueError, match="motives"):
            make_debit_note(motives=())
        with pytest.raises(ValueError, match="payments"):
            make_debit_note(payments=())

    def test_payments_must_cover_the_total(self):
        with pytest.raises(ValueError, match="payments"):
            make_debit_note(payments=(Payment("20", D("50.00")),))

    def test_motive_validation(self):
        with pytest.raises(ValueError, match="reason"):
            DebitMotive("", D("1.00"))
        with pytest.raises(ValueError, match="amount"):
            DebitMotive("x", D("1.001"))

    def test_tax_totals_group_taxes(self):
        note = make_debit_note(
            taxes=(iva12(D("30.00"), D("3.60")), iva12(D("20.00"), D("2.40"))),
        )
        (total,) = note.tax_totals
        assert (total.taxable_base, total.amount) == (D("50.00"), D("6.00"))

    def test_access_key_uses_document_type_05(self):
        key = make_debit_note().access_key("1")
        assert parse_access_key(key).doc_type is DocumentType.NOTA_DEBITO


class TestTypeGuards:
    def test_non_finite_decimals_are_rejected(self):
        with pytest.raises(ValueError, match="finite"):
            Payment("01", D("NaN"))

    def test_collections_must_hold_the_right_types(self):
        with pytest.raises(ValueError, match="TaxDetail"):
            make_line(taxes=("iva",))

    def test_buyer_identification_must_be_a_string(self):
        with pytest.raises(ValueError, match="identification"):
            make_buyer(identification=1700000019001)

    def test_payment_term_must_be_a_non_negative_integer(self):
        with pytest.raises(ValueError, match="term"):
            Payment("01", D("1.00"), term=1.5, time_unit="dias")
        with pytest.raises(ValueError, match="term"):
            Payment("01", D("1.00"), term=-1, time_unit="dias")

    def test_document_parties_must_be_typed(self):
        with pytest.raises(ValueError, match="issuer"):
            make_invoice(issuer="me")
        with pytest.raises(ValueError, match="buyer"):
            make_invoice(buyer="you")

    def test_modified_doc_date_must_be_a_date(self):
        with pytest.raises(ValueError, match="modified_doc_date"):
            make_credit_note(modified_doc_date="2026-10-01")
