"""The ATS cross-check panel of a tax return."""

from odoo.tests import tagged

from .common import WithholdCommon

BILL_AUTH = "0510202601176099992000110010020000000151234567819"


@tagged("post_install", "-at_install")
class TestTaxReturnCrossCheck(WithholdCommon):
    def new_return(self, form):
        ret = (
            self.env["l10n_ec.sri.tax.return"]
            .with_user(self.manager)
            .create(
                {
                    "form": form,
                    "company_id": self.company.id,
                    "year": 2026,
                    "month": "10",
                }
            )
        )
        ret.action_compute()
        return ret

    def authorized_invoice(self, **values):
        values.setdefault("invoice_date", "2026-10-12")
        move = self.make_invoice(**values)
        self.process(move.l10n_ec_sri_document_id)
        return move

    def bill(self, **values):
        """A vendor bill of October 2026, booked on its invoice date.

        Odoo would book it today otherwise, and the ATS rejects a withholding issued before the
        purchase is booked, so the scenario depended on the day.
        """
        values.setdefault("invoice_date", "2026-10-05")
        values.setdefault("date", values["invoice_date"])
        bill = self.make_bill(post=False, **values)
        bill.l10n_ec_sri_bill_auth = BILL_AUTH
        bill.action_post()
        return bill

    def authorized_withholding(self, bill, **kwargs):
        action = self.withhold(bill, date="2026-10-20", **kwargs)
        entry = self.env["account.move"].browse(action["res_id"])
        self.process(entry.l10n_ec_sri_document_id)
        return entry

    @staticmethod
    def kinds(ret):
        return sorted(ret.discrepancy_ids.mapped("kind"))

    def test_a_consistent_period_has_no_discrepancy(self):
        self.authorized_invoice()
        bill = self.bill()
        self.authorized_withholding(bill, income=self.wh_income, vat=self.wh_vat30)
        for form in ("104", "103"):
            ret = self.new_return(form)
            self.assertEqual(ret.crosscheck_state, "ok", form)
            self.assertFalse(ret.discrepancy_ids, form)
            self.assertTrue(ret.crosschecked_on)

    def test_an_invoice_the_ats_leaves_out_is_a_typed_discrepancy(self):
        self.authorized_invoice()
        self.make_invoice(invoice_date="2026-10-13")  # not authorized: not in the ATS
        ret = self.new_return("104")
        self.assertEqual(ret.crosscheck_state, "differences")
        self.assertEqual(self.kinds(ret), ["sales_iva", "sales_taxed_base"])
        base = ret.discrepancy_ids.filtered(lambda d: d.kind == "sales_taxed_base")
        self.assertAlmostEqual(base.form_value, 400.0, places=2)
        self.assertAlmostEqual(base.ats_value, 200.0, places=2)
        self.assertAlmostEqual(base.difference, 200.0, places=2)
        self.assertIn("411", base.casilleros)
        self.assertEqual(base.form, "104")

    def test_a_withholding_the_ats_leaves_out_is_flagged_in_the_103(self):
        bill = self.bill()
        action = self.withhold(bill, income=self.wh_income, date="2026-10-20")
        self.assertTrue(action)  # issued but not authorized by the SRI yet
        ret = self.new_return("103")
        self.assertEqual(ret.crosscheck_state, "differences")
        self.assertEqual(self.kinds(ret), ["income_base", "income_withheld"])

    def test_the_cross_check_can_be_repeated_after_fixing_the_books(self):
        invoice = self.make_invoice(invoice_date="2026-10-13")
        ret = self.new_return("104")
        self.assertEqual(ret.crosscheck_state, "differences")
        self.process(invoice.l10n_ec_sri_document_id)
        ret.action_cross_check()
        self.assertEqual(ret.crosscheck_state, "ok")
        self.assertFalse(ret.discrepancy_ids)

    def test_an_ats_that_cannot_be_built_is_reported_not_raised(self):
        self.company.vat = "1799000012"
        ret = self.new_return("104")
        self.assertEqual(ret.crosscheck_state, "error")
        self.assertIn("RUC", ret.crosscheck_message)
        self.assertFalse(ret.discrepancy_ids)

    def test_the_discrepancy_kind_has_a_readable_label(self):
        self.make_invoice(invoice_date="2026-10-13")
        ret = self.new_return("104")
        labels = dict(
            self.env["l10n_ec.sri.tax.return.discrepancy"]._fields["kind"].selection
        )
        for discrepancy in ret.discrepancy_ids:
            self.assertTrue(labels[discrepancy.kind])
