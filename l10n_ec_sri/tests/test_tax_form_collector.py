"""The collector maps posted Odoo records to the lines of the core tax-form engine."""

from decimal import Decimal

from odoo import fields
from odoo.tests import tagged
from sri_ec.tax_forms import FORM_103, FORM_104, compute_form

from ..tools.tax_forms import (
    TaxFormCollector,
    aml_ids,
    compute_collected,
    lines_from_json,
    lines_to_json,
)
from .common import WithholdCommon

D = Decimal


@tagged("post_install", "-at_install")
class TestTaxFormCollector(WithholdCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The shared fixtures pick "the first" tax of a group; these tests need one
        # whose tags they know.
        cls.sale_exempt = cls._tax_named("VAT 0% EX", "sale")  # 431 / 441
        cls.buy_zero = cls._tax_named("VAT 0% 517 02 IR C", "purchase")  # 507 / 517
        cls.buy_not_subject = cls._tax_named(  # 531 / 541
            "VAT 0% 541 02 IR C N O", "purchase"
        )
        cls.buy_15 = cls._tax_named("VAT 15% 510 01", "purchase")  # 500 / 510 / 520
        cls.other = cls.setup_other_company(name="Otra Compañía EC")["company"]

    @classmethod
    def _tax_named(cls, name, use):
        tax = (
            cls.env["account.tax"]
            .with_context(active_test=False)
            .search(
                [
                    ("company_id", "=", cls.company.id),
                    ("type_tax_use", "=", use),
                    ("name", "=", name),
                ]
            )
        )
        assert len(tax) == 1, name
        tax.active = True
        return tax

    # -- helpers ---------------------------------------------------------------------

    def collect(self, form="104", company=None, year=2026, month=10):
        return TaxFormCollector(company or self.company, form, year, month).collect()

    def result(self, form="104", **kwargs):
        collected = self.collect(form, **kwargs)
        return compute_collected(collected), collected

    def sale(self, **values):
        values.setdefault("invoice_date", "2026-10-12")
        return self.make_invoice(**values)

    def bill(self, **values):
        values.setdefault("invoice_date", "2026-10-05")
        return self.make_bill(**values)

    def refund(self, move, quantity=1, number=None):
        """A posted credit note of ``move`` for ``quantity`` units of each line."""
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=move.ids)
            .create(
                {
                    "reason": "Devolución",
                    "journal_id": move.journal_id.id,
                    "l10n_latam_document_type_id": self.env.ref("l10n_ec.ec_dt_04").id,
                }
            )
        )
        credit = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        credit.invoice_line_ids.write({"quantity": quantity})
        credit.write({"invoice_date": "2026-10-20", "date": "2026-10-20"})
        if number:
            credit.l10n_latam_document_number = number
        credit.action_post()
        return credit

    @staticmethod
    def aml_ids(entry):
        return aml_ids(entry.contributions)

    def moves_of(self, entry):
        return self.env["account.move.line"].browse(self.aml_ids(entry)).move_id

    # -- sales (Odoo 19 negates the sales tags) --------------------------------------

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

    def test_traceability_points_at_the_move_lines_that_fed_a_casillero(self):
        invoice = self.sale(
            lines=[
                {"price_unit": 100.0, "quantity": 1, "tax_ids": self.tax_15},
                {"price_unit": 50.0, "quantity": 1, "tax_ids": self.tax_15},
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
                {"price_unit": 40.0, "quantity": 1, "tax_ids": self.tax_0},
                {"price_unit": 25.0, "quantity": 1, "tax_ids": self.sale_exempt},
            ]
        )
        result, _collected = self.result()
        self.assertEqual(result.value("415"), D("40.00"))
        self.assertEqual(result.value("441"), D("25.00"))
        self.assertEqual(result.value("421"), D("0.00"))
        self.assertEqual(result.value("419"), D("40.00"))

    def test_a_credit_note_nets_the_net_casilleros_and_not_the_gross_ones(self):
        invoice = self.sale()
        credit = self.refund(invoice)
        result, _collected = self.result()
        self.assertEqual(result.value("401"), D("200.00"))
        self.assertEqual(result.value("411"), D("100.00"))
        self.assertEqual(result.value("421"), D("15.00"))
        self.assertEqual(self.moves_of(result.entry("411")), invoice | credit)

    # -- purchases -------------------------------------------------------------------

    def test_a_purchase_with_tax_credit_and_a_zero_rated_one(self):
        self.bill(
            lines=[
                {"price_unit": 100.0, "quantity": 1, "tax_ids": self.buy_15},
                {"price_unit": 60.0, "quantity": 1, "tax_ids": self.buy_zero},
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
        self.refund(bill, number="002-001-000000099")
        result, _collected = self.result()
        self.assertEqual(result.value("500"), D("200.00"))
        self.assertEqual(result.value("510"), D("100.00"))
        self.assertEqual(result.value("520"), D("15.00"))

    # -- what is left out ------------------------------------------------------------

    def test_draft_cancelled_other_period_and_other_company_are_left_out(self):
        self.sale(post=False)
        cancelled = self.sale()
        cancelled.button_draft()
        cancelled.button_cancel()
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
        invoice = self.sale()
        self.process(invoice.l10n_ec_sri_document_id)
        invoice.l10n_ec_sri_document_id.mark_voided(fields.Date.today(), "Portal SRI")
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
        invoice = self.sale(
            lines=[
                {
                    "price_unit": 100.0,
                    "quantity": 1,
                    "tax_ids": self.untagged(self.tax_15),
                }
            ]
        )
        result, collected = self.result()
        self.assertEqual(result.value("401"), D("100.00"))
        self.assertEqual(result.value("411"), D("100.00"))
        self.assertEqual(result.value("421"), D("15.00"))
        self.assertEqual(self.moves_of(result.entry("421")), invoice)
        self.assertTrue(any("sin etiquetas" in w for w in collected.warnings))

    def test_untagged_zero_rated_exempt_and_not_subject_taxes(self):
        self.sale(
            lines=[
                {
                    "price_unit": 10.0,
                    "quantity": 1,
                    "tax_ids": self.untagged(self.tax_0),
                },
                {
                    "price_unit": 30.0,
                    "quantity": 1,
                    "tax_ids": self.untagged(self.sale_exempt),
                },
            ]
        )
        self.bill(
            lines=[
                {
                    "price_unit": 70.0,
                    "quantity": 1,
                    "tax_ids": self.untagged(self.buy_zero),
                },
                {
                    "price_unit": 20.0,
                    "quantity": 1,
                    "tax_ids": self.untagged(self.buy_not_subject),
                },
                {
                    "price_unit": 80.0,
                    "quantity": 1,
                    "tax_ids": self.untagged(self.buy_15),
                },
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
        tax = self.untagged(self.tax_15)
        invoice = self.sale(
            lines=[{"price_unit": 100.0, "quantity": 2, "tax_ids": tax}]
        )
        self.refund(invoice)
        result, _collected = self.result()
        self.assertEqual(result.value("401"), D("200.00"))
        self.assertEqual(result.value("411"), D("100.00"))
        self.assertEqual(result.value("421"), D("15.00"))

    # -- withholdings issued with the wizard (103 and 104 casilleros 7xx) ---------

    def issue(self, income=None, vat=None, **bill_values):
        bill = self.bill(**bill_values)
        action = self.withhold(bill, income=income, vat=vat, date="2026-10-20")
        return bill, self.env["account.move"].browse(action["res_id"])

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
        entry.l10n_ec_sri_document_id.mark_voided(fields.Date.today(), "Portal SRI")
        self.assertEqual(self.result("103")[0].value("353"), D("0.00"))
        self.assertEqual(self.result("104")[0].value("725"), D("0.00"))

    def test_odoo_19_tags_the_retained_half_of_323O_with_372_and_we_do_not_trust_it(
        self,
    ):
        tax = self._wh_tax("withhold_income_purchase", ats="323O")
        self.assertTrue(tax)
        credit_line_tags = tax.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == "tax"
        ).tag_ids.mapped("name")
        self.assertEqual(credit_line_tags, ["372 (Reporte 103)"])  # the Odoo defect
        self.issue(income=tax)
        result, collected = self.result("103")
        self.assertEqual(result.value("3230"), D("200.00"))
        self.assertEqual(result.value("372"), D("0.00"))
        self.assertEqual(result.value("373"), D("0.00"))
        self.assertTrue(any("323O" in w for w in collected.warnings))

    # -- withholding taxes applied in the bill lines ------------------------------------

    def test_a_withholding_tax_in_the_bill_lines_is_mapped_by_its_code(self):
        bill = self.bill(
            lines=[
                {
                    "price_unit": 100.0,
                    "quantity": 1,
                    "tax_ids": self.tax_buy_15 | self.wh_income,
                }
            ]
        )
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
        self.bill(
            lines=[{"price_unit": 1000.0, "quantity": 1, "tax_ids": tax}],
        )
        result, collected = self.result("103")
        self.assertEqual(result.value("411"), D("1000.00"))
        self.assertEqual(result.value("461"), D("220.00"))
        self.assertEqual(collected.warnings, [])

    def test_a_vat_withholding_tax_in_the_bill_lines_uses_its_tag(self):
        self.bill(
            lines=[
                {
                    "price_unit": 100.0,
                    "quantity": 1,
                    "tax_ids": self.tax_buy_15 | self.wh_vat30,
                }
            ]
        )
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
