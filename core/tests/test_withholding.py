from datetime import date, datetime
from decimal import Decimal as D

import pytest

import factories as f
from sri_ec.access_key import parse_access_key
from sri_ec.catalogs import (
    IVA_RETENTION_PERCENTAGES,
    BuyerIdType,
    DocumentType,
    RetentionTax,
)
from sri_ec.documents import (
    Buyer,
    Payment,
    SupportingDocument,
    WithheldTax,
    Withholding,
    normalize_rate,
    withheld_amount,
)


class TestWithheldTax:
    def test_renta_amount_is_rounded_half_up(self):
        w = WithheldTax("1", "346", D("125.90"), D("1.75"), D("2.20"))
        assert w.tax is RetentionTax.RENTA
        assert w.code == "346"

    def test_half_cent_rounds_up(self):
        # 10.10 * 2.5 / 100 = 0.2525 -> 0.25 ; 10.20 * 2.5 / 100 = 0.255 -> 0.26
        WithheldTax("1", "320", D("10.20"), D("2.5"), D("0.26"))
        with pytest.raises(ValueError, match="valor retenido|amount"):
            WithheldTax("1", "320", D("10.20"), D("2.5"), D("0.25"))

    def test_amount_must_match_base_and_rate(self):
        with pytest.raises(ValueError, match="amount"):
            WithheldTax("1", "346", D("100.00"), D("1.75"), D("1.00"))

    @pytest.mark.parametrize("code", ["323B1", "342A", "3481", "1"])
    def test_alphanumeric_codes_up_to_five_characters(self, code):
        assert WithheldTax("1", code, D("100.00"), D("1"), D("1.00")).code == code

    @pytest.mark.parametrize("code", ["", "ABCDEF", "31 2", "31-2", "3é"])
    def test_invalid_codes(self, code):
        with pytest.raises(ValueError, match="code"):
            WithheldTax("1", code, D("100.00"), D("1"), D("1.00"))

    def test_unknown_tax(self):
        with pytest.raises(ValueError, match="tax"):
            WithheldTax("3", "312", D("100.00"), D("1"), D("1.00"))

    @pytest.mark.parametrize("code,pct", sorted(IVA_RETENTION_PERCENTAGES.items()))
    def test_iva_codes_carry_their_percentage(self, code, pct):
        amount = (D("100.00") * pct / 100).quantize(D("0.01"))
        w = WithheldTax("2", code, D("100.00"), pct, amount)
        assert w.tax is RetentionTax.IVA

    def test_iva_code_must_exist(self):
        with pytest.raises(ValueError, match="IVA retention code"):
            WithheldTax("2", "99", D("100.00"), D("30"), D("30.00"))

    def test_iva_percentage_must_match_the_code(self):
        with pytest.raises(ValueError, match="percentage"):
            WithheldTax("2", "1", D("100.00"), D("70"), D("70.00"))

    def test_isd(self):
        WithheldTax(RetentionTax.ISD, "4580", D("2000.00"), D("5"), D("100.00"))

    def test_rate_bounds_and_precision(self):
        with pytest.raises(ValueError, match="rate"):
            WithheldTax("1", "320", D("100.00"), D("100.01"), D("100.01"))
        with pytest.raises(ValueError, match="rate"):
            WithheldTax("1", "320", D("100.00"), D("1.755"), D("1.76"))

    def test_base_must_be_a_decimal(self):
        with pytest.raises(ValueError, match="base"):
            WithheldTax("1", "320", 100.0, D("1"), D("1.00"))


class TestSupportingDocument:
    def test_totals_and_withheld(self):
        doc = f.supporting_document()
        assert doc.total_withheld == D("7.87")
        assert doc.number == "002-001-000000015"
        assert doc.number_digits == "002001000000015"

    def test_number_accepts_fifteen_digits(self):
        doc = f.supporting_document(number="002001000000015")
        assert doc.number == "002-001-000000015"

    @pytest.mark.parametrize(
        "number", ["2-1-15", "002-001-15", "abc", "0020010000000151"]
    )
    def test_invalid_number(self, number):
        with pytest.raises(ValueError, match="number"):
            f.supporting_document(number=number)

    def test_total_must_add_up(self):
        with pytest.raises(ValueError, match="total"):
            f.supporting_document(
                total=D("150.00"), payments=(Payment("20", D("150.00")),)
            )

    def test_payments_must_add_up_to_the_total(self):
        with pytest.raises(ValueError, match="payments"):
            f.supporting_document(payments=(Payment("20", D("100.00")),))

    def test_payments_cannot_carry_terms(self):
        with pytest.raises(ValueError, match="term"):
            f.supporting_document(
                payments=(Payment("20", D("144.79"), term=30, time_unit="dias"),)
            )

    def test_needs_taxes_withholdings_and_payments(self):
        for field in ("taxes", "withholdings", "payments"):
            with pytest.raises(ValueError, match=field):
                f.supporting_document(**{field: ()})

    def test_withheld_base_cannot_exceed_the_total(self):
        big = WithheldTax("1", "320", D("200.00"), D("1"), D("2.00"))
        with pytest.raises(ValueError, match="base"):
            f.supporting_document(withholdings=(big,))

    @pytest.mark.parametrize("code", ["1", "123", "A1"])
    def test_support_code_is_two_digits(self, code):
        with pytest.raises(ValueError, match="support_code"):
            f.supporting_document(support_code=code)

    @pytest.mark.parametrize("code", ["", "1234", "ab"])
    def test_doc_code_is_one_to_three_digits(self, code):
        with pytest.raises(ValueError, match="doc_code"):
            f.supporting_document(doc_code=code)

    def test_authorization_number_digits(self):
        for bad in ("123", "x" * 10, "1" * 50):
            with pytest.raises(ValueError, match="authorization_number"):
                f.supporting_document(authorization_number=bad)
        assert (
            f.supporting_document(authorization_number=None).authorization_number
            is None
        )

    def test_dates(self):
        with pytest.raises(ValueError, match="issue_date"):
            f.supporting_document(issue_date="2026-10-05")
        with pytest.raises(ValueError, match="accounting_date"):
            f.supporting_document(accounting_date="2026-10-05")

    def test_local_payment_rejects_foreign_fields(self):
        with pytest.raises(ValueError, match="foreign"):
            f.supporting_document(regime_type="01")

    def test_foreign_payment_requires_its_fields(self):
        with pytest.raises(ValueError, match="regime_type"):
            f.supporting_document(payment_location="02")
        doc = f.supporting_document(
            payment_location="02",
            regime_type="01",
            payment_country="593",
            double_taxation="NO",
            legal_norm_payment="NO",
            fiscal_regime_payment="NO",
        )
        assert doc.payment_location == "02"

    def test_foreign_payment_requires_legal_norm_when_no_double_taxation(self):
        with pytest.raises(ValueError, match="legal_norm_payment"):
            f.supporting_document(
                payment_location="02",
                regime_type="01",
                double_taxation="NO",
                fiscal_regime_payment="NO",
            )

    def test_payment_country_digits(self):
        with pytest.raises(ValueError, match="payment_country"):
            f.supporting_document(
                payment_location="02",
                regime_type="01",
                payment_country="59",
                double_taxation="SI",
                fiscal_regime_payment="NO",
            )

    @pytest.mark.parametrize("country", ["593 ", "59a", "", 593, "٥٩٣", "59300", "-59"])
    def test_payment_country_rejects_bad_values(self, country):
        with pytest.raises(ValueError, match="payment_country"):
            f.supporting_document(
                payment_location="02",
                regime_type="01",
                payment_country=country,
                double_taxation="SI",
                fiscal_regime_payment="NO",
            )

    def test_payment_country_accepts_three_or_four_digits(self):
        for country in ("593", "5930"):
            doc = f.supporting_document(
                payment_location="02",
                regime_type="01",
                payment_country=country,
                double_taxation="SI",
                fiscal_regime_payment="NO",
            )
            assert doc.payment_country == country

    def test_legal_norm_is_optional_with_double_taxation_agreement(self):
        doc = f.supporting_document(
            payment_location="02",
            regime_type="01",
            double_taxation="SI",
            fiscal_regime_payment="NO",
        )
        assert doc.legal_norm_payment is None

    def test_unknown_payment_location(self):
        with pytest.raises(ValueError, match="payment_location"):
            f.supporting_document(payment_location="03")

    @pytest.mark.parametrize(
        "field", ["double_taxation", "legal_norm_payment", "fiscal_regime_payment"]
    )
    def test_yes_no_fields(self, field):
        kw = {
            "payment_location": "02",
            "regime_type": "01",
            "double_taxation": "NO",
            "legal_norm_payment": "NO",
            "fiscal_regime_payment": "NO",
        }
        kw[field] = "MAYBE"
        with pytest.raises(ValueError, match=field):
            f.supporting_document(**kw)

    def test_items_are_typed(self):
        with pytest.raises(ValueError, match="WithheldTax"):
            f.supporting_document(withholdings=("x",))


class TestWithholding:
    def test_basics(self):
        w = f.withholding()
        assert w.doc_type is DocumentType.COMPROBANTE_RETENCION
        assert w.sequential == "000000007"
        assert w.fiscal_period == date(2026, 10, 1)
        assert w.total_withheld == D("7.87")

    def test_fiscal_period_is_normalized_to_the_month(self):
        w = f.withholding(fiscal_period=date(2026, 9, 17))
        assert w.fiscal_period == date(2026, 9, 1)

    def test_access_key_uses_code_07(self):
        key = f.withholding().access_key(f.ENVIRONMENT, f.NUMERIC_CODE)
        parsed = parse_access_key(key)
        assert parsed.doc_type is DocumentType.COMPROBANTE_RETENCION
        assert key[8:10] == "07"

    def test_needs_documents(self):
        with pytest.raises(ValueError, match="documents"):
            f.withholding(documents=())

    def test_subject_cannot_be_consumidor_final(self):
        cf = Buyer(BuyerIdType.CONSUMIDOR_FINAL, "9999999999999", "CONSUMIDOR FINAL")
        with pytest.raises(ValueError, match="consumidor final"):
            f.withholding(subject=cf)

    def test_foreign_subject_needs_a_subject_type(self):
        foreign = Buyer(BuyerIdType.EXTERIOR, "AB12345", "Foreign Co.")
        with pytest.raises(ValueError, match="subject_type"):
            f.withholding(subject=foreign)
        assert f.withholding(subject=foreign, subject_type="02").subject_type == "02"

    def test_subject_type_values(self):
        with pytest.raises(ValueError, match="subject_type"):
            f.withholding(subject_type="03")

    def test_related_party_is_boolean(self):
        with pytest.raises(ValueError, match="related_party"):
            f.withholding(related_party="SI")

    def test_supporting_document_cannot_be_after_the_issue_date(self):
        late = f.supporting_document(issue_date=date(2026, 10, 20))
        with pytest.raises(ValueError, match="issue_date"):
            f.withholding(documents=(late,))

    def test_contribuyente_especial_fits_the_withholding_schema(self):
        with pytest.raises(ValueError, match="contribuyente_especial"):
            f.withholding(issuer=f.issuer(contribuyente_especial="123456"))

    def test_documents_are_typed(self):
        with pytest.raises(ValueError, match="SupportingDocument"):
            f.withholding(documents=("x",))

    def test_fiscal_period_must_be_a_date(self):
        with pytest.raises(ValueError, match="fiscal_period"):
            f.withholding(fiscal_period="10/2026")


def test_supporting_document_is_exported():
    import sri_ec.documents as documents

    assert documents.SupportingDocument is SupportingDocument
    assert documents.Withholding is Withholding
    assert callable(documents.withheld_amount)


class TestNormalizeRate:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (1.125, "1.13"),  # half up, never banker's rounding
            (0.125, "0.13"),
            (2.675, "2.68"),  # the float 2.675 is below the half in binary
            (10.0, "10.00"),
            (D("1.124"), "1.12"),
            ("2.5", "2.50"),
            (30, "30.00"),
        ],
    )
    def test_rate_is_quantized_to_two_decimals_half_up(self, value, expected):
        rate = normalize_rate(value)
        assert rate == D(expected)
        assert rate.as_tuple().exponent == -2

    def test_amount_uses_the_normalized_rate(self):
        assert withheld_amount(D("100.00"), normalize_rate(1.125)) == D("1.13")


class TestWithheldAmount:
    @pytest.mark.parametrize(
        "base,rate,expected",
        [
            ("125.90", "1.75", "2.20"),
            ("10.20", "2.5", "0.26"),  # 0.255 rounds half up
            ("10.10", "2.5", "0.25"),  # 0.2525
            ("30.00", "30", "9.00"),
            ("0.00", "10", "0.00"),
            ("200.00", "100", "200.00"),
        ],
    )
    def test_base_times_rate_rounded_half_up(self, base, rate, expected):
        assert withheld_amount(D(base), D(rate)) == D(expected)

    def test_result_has_two_decimals(self):
        assert withheld_amount(D("1"), D("10")).as_tuple().exponent == -2

    def test_withheld_tax_uses_the_same_rule(self):
        WithheldTax(
            "1", "320", D("10.20"), D("2.5"), withheld_amount(D("10.20"), D("2.5"))
        )
        with pytest.raises(ValueError, match="amount"):
            WithheldTax("1", "320", D("10.20"), D("2.5"), D("0.25"))


class TestPlainDates:
    def test_fiscal_period_rejects_a_datetime(self):
        with pytest.raises(ValueError, match="fiscal_period"):
            f.withholding(fiscal_period=datetime(2026, 9, 17, 10, 30))

    def test_fiscal_period_is_a_first_of_month_plain_date(self):
        w = f.withholding(fiscal_period=date(2026, 9, 17))
        assert type(w.fiscal_period) is date
        assert w.fiscal_period == date(2026, 9, 1)

    def test_issue_date_rejects_a_datetime(self):
        with pytest.raises(ValueError, match="issue_date"):
            f.withholding(issue_date=datetime(2026, 10, 12, 8, 0))

    @pytest.mark.parametrize("name", ["issue_date", "accounting_date"])
    def test_supporting_document_dates_reject_a_datetime(self, name):
        with pytest.raises(ValueError, match=name):
            f.supporting_document(**{name: datetime(2026, 10, 5, 8, 0)})


class TestEmptyCollections:
    @pytest.mark.parametrize("name", ["taxes", "withholdings", "payments"])
    def test_supporting_document_needs_rows(self, name):
        with pytest.raises(ValueError, match=name):
            f.supporting_document(**{name: ()})


class TestIncomeRateParity:
    def test_a_known_code_with_the_wrong_rate_is_rejected(self):
        with pytest.raises(ValueError, match="312.*1.75%.*2.00%"):
            WithheldTax("1", "312", D("100.00"), D("1.75"), D("1.75"))

    def test_a_known_code_with_the_table_rate_is_accepted(self):
        assert WithheldTax("1", "312", D("100.00"), D("2"), D("2.00")).rate == D("2")

    def test_an_unknown_code_is_not_checked(self):
        assert WithheldTax("1", "320", D("100.00"), D("2.5"), D("2.50")).rate == D(
            "2.5"
        )

    def test_the_vat_and_isd_rows_do_not_use_the_income_table(self):
        assert WithheldTax("6", "312", D("100.00"), D("1.75"), D("1.75")).rate == D(
            "1.75"
        )
