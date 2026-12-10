"""The collector maps posted Odoo records to the lines of the core tax-form engine."""

from decimal import Decimal

from odoo.tests import tagged
from sri_ec.tax_forms import FORM_103, FORM_104, compute_form

from ..models.tax_forms import (
    TaxFormCollector,
    aml_ids,
    compute_collected,
    lines_from_json,
    lines_to_json,
)
from .common import TaxFormCommon
from .test_voiding import VoidingMixin

D = Decimal


@tagged("post_install", "-at_install")
class TestTaxFormCollector(TaxFormCommon, VoidingMixin):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The shared fixtures pick "the first" tax of a group; these tests need one
        # whose tags they know.
        cls.sale_exempt = cls.named_tax("IVA 0% (441, No Objeto/Exentas)", "sale")
        cls.buy_zero = cls.named_tax("IVA 0% (517, 02 Costo IR)", "purchase")  # 507/517
        cls.buy_not_subject = cls.named_tax(  # 531 / 541
            "No Objeto IVA 0% (541, 02 Costo IR)", "purchase"
        )
        cls.buy_15 = cls.named_tax("IVA 15% (510, 01 Crédito IVA)", "purchase")
        cls.other = cls.company_data_2["company"]

    # -- helpers ---------------------------------------------------------------------

    def collect(self, form="104", company=None, year=2026, month=10):
        return TaxFormCollector(company or self.company, form, year, month).collect()

    def result(self, form="104", **kwargs):
        collected = self.collect(form, **kwargs)
        return compute_collected(collected), collected

    @staticmethod
    def aml_ids(entry):
        return aml_ids(entry.contributions)

    def moves_of(self, entry):
        return self.env["account.move.line"].browse(self.aml_ids(entry)).move_id

    # -- sales (Odoo 16 does not negate the sales tags, the balance gives the sign) ----

    def test_a_taxed_sale_fills_gross_net_tax_and_the_totals(self):
        invoice = self.sale()  # 2 x 100 at 15 %
        result, _collected = self.result()
        self.assertEqual(result.value("401"), D("200.00"))
        self.assertEqual(result.value("411"), D("200.00"))
        self.assertEqual(result.value("421"), D("30.00"))
        self.assertEqual(result.value("409"), D("200.00"))
        self.assertEqual(result.value("419"), D("200.00"))
        self.assertEqual(result.value("429"), D("30.00"))
        self.assertEqual(self.moves_of(result.entry("411")), invoice)
        self.assertEqual(self.moves_of(result.entry("421")), invoice)
        self.assertEqual(result.value("500"), D("0.00"))

    def test_the_tags_of_odoo_16_carry_a_sign_prefix_that_does_not_matter(self):
        self.sale()
        names = self.env["account.move.line"].search(
            [("move_id.move_type", "=", "out_invoice"), ("tax_tag_ids", "!=", False)]
        )
        names = names.mapped("tax_tag_ids.name")
        self.assertIn("+411 (Reporte 104)", names)
        result, _collected = self.result()
        self.assertEqual(result.value("411"), D("200.00"))

    def test_traceability_points_at_the_move_lines_that_fed_a_casillero(self):
        invoice = self.sale(
            lines=[
                (100.0, 1.0, self.tax_iva15, 0.0),
                (50.0, 1.0, self.tax_iva15, 0.0),
            ]
        )
        result, _collected = self.result()
        base_lines = invoice.invoice_line_ids
        self.assertEqual(self.aml_ids(result.entry("411")), set(base_lines.ids))
        tax_lines = invoice.line_ids.filtered("tax_line_id")
        self.assertEqual(self.aml_ids(result.entry("421")), set(tax_lines.ids))

    def test_zero_rated_and_not_subject_sales_use_their_own_casilleros(self):
        self.sale(
            lines=[
                (40.0, 1.0, self.tax_iva0, 0.0),
                (25.0, 1.0, self.sale_exempt, 0.0),
            ]
        )
        result, _collected = self.result()
        self.assertEqual(result.value("415"), D("40.00"))
        self.assertEqual(result.value("441"), D("25.00"))
        self.assertEqual(result.value("421"), D("0.00"))
        self.assertEqual(result.value("419"), D("40.00"))

    def test_a_credit_note_nets_the_net_casilleros_and_not_the_gross_ones(self):
        invoice = self.sale()
        credit = self.sale_refund(invoice)
        result, _collected = self.result()
        self.assertEqual(result.value("401"), D("200.00"))
        self.assertEqual(result.value("411"), D("100.00"))
        self.assertEqual(result.value("421"), D("15.00"))
        self.assertEqual(self.moves_of(result.entry("411")), invoice | credit)

    # -- purchases -------------------------------------------------------------------

    def test_a_purchase_with_tax_credit_and_a_zero_rated_one(self):
        self.bill(
            lines=[
                (100.0, 1.0, self.buy_15),
                (60.0, 1.0, self.buy_zero),
            ]
        )
        result, _collected = self.result()
        self.assertEqual(result.value("500"), D("100.00"))
        self.assertEqual(result.value("510"), D("100.00"))
        self.assertEqual(result.value("520"), D("15.00"))
        self.assertEqual(result.value("507"), D("60.00"))
        self.assertEqual(result.value("517"), D("60.00"))
        self.assertEqual(result.value("519"), D("160.00"))
        self.assertEqual(result.value("529"), D("15.00"))

    def test_a_vendor_credit_note_subtracts_from_the_net_purchases(self):
        bill = self.bill()
        self.bill_refund(bill)
        result, _collected = self.result()
        self.assertEqual(result.value("500"), D("200.00"))
        self.assertEqual(result.value("510"), D("100.00"))
        self.assertEqual(result.value("520"), D("15.00"))

    # -- what is left out ------------------------------------------------------------

    def test_draft_cancelled_other_period_and_other_company_are_left_out(self):
        self.sale(post=False)
        self.sale(post=False).button_cancel()
        self.sale(invoice_date="2026-09-30")
        self.sale(invoice_date="2026-11-01")
        counted = self.sale()
        self.other_company_sale()
        result, _collected = self.result()
        self.assertEqual(result.value("411"), D("200.00"))
        self.assertEqual(self.moves_of(result.entry("411")), counted)
        theirs, _collected = self.result(company=self.other)
        self.assertEqual(theirs.value("411"), D("1000.00"))
        self.assertEqual(theirs.value("421"), D("150.00"))

    def other_company_sale(self):
        tax = self.env["account.tax"].search(
            [
                ("company_id", "=", self.other.id),
                ("type_tax_use", "=", "sale"),
                ("tax_group_id.l10n_ec_type", "=", "vat15"),
            ],
            limit=1,
            order="id",
        )
        journal = self.env["account.journal"].search(
            [("company_id", "=", self.other.id), ("type", "=", "sale")], limit=1
        )
        move = (
            self.env["account.move"]
            .with_company(self.other)
            .create(
                {
                    "move_type": "out_invoice",
                    "journal_id": journal.id,
                    "partner_id": self.buyer.id,
                    "invoice_date": "2026-10-12",
                    "l10n_latam_document_type_id": self.env.ref("l10n_ec.ec_dt_01").id,
                    "l10n_latam_document_number": "001-001-000000001",
                    "invoice_line_ids": [
                        (
                            0,
                            0,
                            {
                                "name": "Servicio",
                                "price_unit": 1000.0,
                                "quantity": 1,
                                "tax_ids": [(6, 0, tax.ids)],
                            },
                        )
                    ],
                }
            )
        )
        move.action_post()
        return move

    def test_a_sale_voided_in_the_sri_portal_is_left_out(self):
        invoice = self.authorized_invoice()
        self.void(invoice.l10n_ec_sri_document_id)
        result, _collected = self.result()
        self.assertEqual(result.value("411"), D("0.00"))

    # -- the fallback for taxes without tags -----------------------------------------

    def untagged(self, tax):
        copy = tax.copy({"name": "%s sin etiquetas" % tax.name})
        (copy.invoice_repartition_line_ids | copy.refund_repartition_line_ids).write(
            {"tag_ids": [(5, 0, 0)]}
        )
        return copy

    def test_a_sale_tax_without_tags_is_mapped_by_its_group_and_flagged(self):
        invoice = self.sale(lines=[(100.0, 1.0, self.untagged(self.tax_iva15), 0.0)])
        result, collected = self.result()
        self.assertEqual(result.value("401"), D("100.00"))
        self.assertEqual(result.value("411"), D("100.00"))
        self.assertEqual(result.value("421"), D("15.00"))
        self.assertEqual(self.moves_of(result.entry("421")), invoice)
        self.assertTrue(any("sin etiquetas" in w for w in collected.warnings))

    def test_untagged_zero_rated_exempt_and_not_subject_taxes(self):
        self.sale(
            lines=[
                (10.0, 1.0, self.untagged(self.tax_iva0), 0.0),
                (30.0, 1.0, self.untagged(self.sale_exempt), 0.0),
            ]
        )
        self.bill(
            lines=[
                (70.0, 1.0, self.untagged(self.buy_zero)),
                (20.0, 1.0, self.untagged(self.buy_not_subject)),
                (80.0, 1.0, self.untagged(self.buy_15)),
            ]
        )
        result, _collected = self.result()
        self.assertEqual(result.value("415"), D("10.00"))
        self.assertEqual(result.value("441"), D("30.00"))
        self.assertEqual(result.value("517"), D("70.00"))
        self.assertEqual(result.value("541"), D("20.00"))
        self.assertEqual(result.value("510"), D("80.00"))
        self.assertEqual(result.value("520"), D("12.00"))

    def test_an_untagged_credit_note_is_netted_too(self):
        tax = self.untagged(self.tax_iva15)
        invoice = self.sale(lines=[(100.0, 2.0, tax, 0.0)])
        self.sale_refund(invoice)
        result, _collected = self.result()
        self.assertEqual(result.value("401"), D("200.00"))
        self.assertEqual(result.value("411"), D("100.00"))
        self.assertEqual(result.value("421"), D("15.00"))

    # -- withholdings issued with the wizard (103 and 104 casilleros 7xx) ---------

    def test_the_103_takes_base_and_withheld_by_retention_code(self):
        _bill, entry = self.issue(income=self.wh_income)  # 303 at 10 % of 200
        result, collected = self.result("103")
        self.assertEqual(result.value("303"), D("200.00"))
        self.assertEqual(result.value("353"), D("20.00"))
        self.assertEqual(result.value("349"), D("200.00"))
        self.assertEqual(result.value("499"), D("20.00"))
        code = result.by_code["303"]
        self.assertEqual((code.base, code.withheld), (D("200.00"), D("20.00")))
        self.assertEqual(self.moves_of(result.entry("353")), entry)
        self.assertEqual(collected.warnings, [])

    def test_the_103_is_not_fed_twice_by_the_tags_of_the_withholding_entry(self):
        self.issue(income=self.wh_income, vat=self.wh_vat30)
        result, _collected = self.result("103")
        self.assertEqual(result.value("499"), D("20.00"))

    def test_the_104_takes_the_vat_withheld_to_suppliers_by_percentage(self):
        _bill, entry = self.issue(vat=self.wh_vat30)  # 30 % of 30 of IVA
        result, _collected = self.result("104")
        self.assertEqual(result.value("725"), D("9.00"))
        self.assertEqual(result.value("799"), D("9.00"))
        self.assertEqual(self.moves_of(result.entry("725")), entry)

    def test_a_withholding_voided_in_the_sri_portal_is_left_out(self):
        _bill, entry = self.issue(income=self.wh_income, vat=self.wh_vat30)
        self.process(entry.l10n_ec_sri_document_id)
        self.void(entry.l10n_ec_sri_document_id)
        self.assertEqual(self.result("103")[0].value("353"), D("0.00"))
        self.assertEqual(self.result("104")[0].value("725"), D("0.00"))

    def test_323O_goes_by_its_code_to_the_2026_casillero_with_base_only(self):
        tax = self._wh_tax("withhold_income_purchase", ats="323O")
        self.assertTrue(tax)
        credit_line_tags = tax.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == "tax"
        ).tag_ids.mapped("name")
        self.assertEqual(credit_line_tags, ["+373 (Reporte 103)"])  # the pre-2026 one
        self.issue(income=tax)
        result, collected = self.result("103")
        self.assertEqual(result.value("3230"), D("200.00"))
        self.assertEqual(result.value("373"), D("0.00"))
        self.assertTrue(any("323O" in w for w in collected.warnings))

    def test_343B_goes_by_its_code_to_the_2026_casilleros(self):
        tax = self._wh_tax("withhold_income_purchase", ats="343B")
        self.assertTrue(tax)
        bill = self.bill(lines=[(100.0, 1.0, self.tax_buy_iva15 | tax)])
        result, collected = self.result("103")
        self.assertEqual(result.value("3430"), D("100.00"))
        self.assertEqual(result.value("3450"), D("1.00"))
        self.assertEqual(result.value("343"), D("0.00"))  # the pre-2026 casillero
        self.assertEqual(self.moves_of(result.entry("3450")), bill)
        self.assertEqual(collected.warnings, [])

    # -- withholding taxes applied in the bill lines ------------------------------------

    def test_a_withholding_tax_in_the_bill_lines_is_mapped_by_its_code(self):
        bill = self.bill(lines=[(100.0, 1.0, self.tax_buy_iva15 | self.wh_income)])
        result, collected = self.result("103")
        self.assertEqual(result.value("303"), D("100.00"))
        self.assertEqual(result.value("353"), D("10.00"))
        self.assertEqual(self.moves_of(result.entry("353")), bill)
        # the 104 does not read the 103 tags of the same line
        self.assertEqual(self.result("104")[0].value("510"), D("100.00"))
        self.assertEqual(collected.warnings, [])

    def test_a_payment_abroad_falls_back_to_the_tags_of_its_tax(self):
        tax = self._wh_tax("withhold_income_purchase", ats="509")
        self.assertTrue(tax)
        self.bill(lines=[(1000.0, 1.0, tax)])
        result, collected = self.result("103")
        self.assertEqual(result.value("411"), D("1000.00"))
        self.assertEqual(result.value("461"), D("220.00"))
        self.assertEqual(collected.warnings, [])

    def test_a_vat_withholding_tax_in_the_bill_lines_uses_its_tag(self):
        self.bill(lines=[(100.0, 1.0, self.tax_buy_iva15 | self.wh_vat30)])
        result, _collected = self.result("104")
        self.assertEqual(result.value("725"), D("30.00"))  # Odoo: 30 % of the base

    # -- plumbing --------------------------------------------------------------------

    def test_lines_survive_a_json_round_trip(self):
        self.sale()
        self.issue(income=self.wh_income)
        collected = self.collect("103")
        again = lines_from_json(lines_to_json(collected.lines))
        self.assertEqual(again, collected.lines)
        expected = compute_form(FORM_103, 2026, 10, collected.lines)
        self.assertEqual(
            compute_collected(collected).value("499"), expected.value("499")
        )

    def test_the_collector_requires_a_known_form_and_period(self):
        with self.assertRaises(ValueError):
            TaxFormCollector(self.company, "105", 2026, 10)
        with self.assertRaises(ValueError):
            TaxFormCollector(self.company, "104", 2026, 13)
        self.assertIs(self.collect("104").catalog, FORM_104)

    def test_manual_casilleros_are_fed_to_the_engine(self):
        self.sale()
        collected = self.collect("104")
        result = compute_collected(collected, {"601": D("10"), "484": D("0")})
        self.assertEqual(result.value("601"), D("10.00"))
        self.assertTrue(result.entry("601").typed_in)
        self.assertEqual(result.value("485"), D("30.00"))
