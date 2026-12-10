from odoo.tests import tagged

from .common import SriFlowCommon, WithholdCommon

# Query budgets on Odoo 16.0 (measured on a warm registry, deferred writes flushed).
# Baseline: 44 queries to post one single-line customer invoice, including building,
# validating and signing the XML and creating the SRI document, and 26 queries for the
# cron to send 3 documents (about 9 each). The budgets leave a little room.
POST_QUERY_BUDGET = 60
CRON_QUERY_BUDGET_PER_DOCUMENT = 15
# Issuing a withholding (entry, SRI document, reconciliation): 71 queries measured.
WITHHOLD_QUERY_BUDGET = 90


@tagged("post_install", "-at_install")
class TestPerformance(SriFlowCommon):
    def test_post_query_budget(self):
        self.make_invoice()  # warm up registry and ORM caches
        move = self.make_invoice(post=False)
        with self.assertQueryCount(default=POST_QUERY_BUDGET):
            move.action_post()
            self.env.flush_all()  # count the deferred writes too
        self.assertEqual(move.l10n_ec_sri_state, "signed")

    def test_cron_query_budget_per_document(self):
        for _i in range(3):
            self.make_invoice()
        model = self.env["l10n_ec.sri.document"]
        with self.assertQueryCount(default=3 * CRON_QUERY_BUDGET_PER_DOCUMENT):
            model._cron_process()
            self.env.flush_all()


@tagged("post_install", "-at_install")
class TestWithholdingPerformance(WithholdCommon):
    def test_withholding_post_query_budget(self):
        self.withhold(self.make_bill(), income=self.wh_income, vat=self.wh_vat30)
        wizard = self.withhold(
            self.make_bill(),
            income=self.wh_income,
            vat=self.wh_vat30,
            post_wizard=False,
        )
        with self.assertQueryCount(default=WITHHOLD_QUERY_BUDGET):
            action = wizard.action_confirm()
            self.env.flush_all()
        move = self.env["account.move"].browse(action["res_id"])
        self.assertEqual(move.l10n_ec_sri_state, "signed")
