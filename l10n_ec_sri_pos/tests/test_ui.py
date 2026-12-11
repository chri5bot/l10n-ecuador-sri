from odoo.tests import tagged

from .common import PosTourCommon


@tagged("post_install", "-at_install")
class TestPosUi(PosTourCommon):
    def test_the_cashier_sells_to_final_consumer_and_identified_customers(self):
        self.start_pos_tour("l10n_ec_sri_pos_tour")
