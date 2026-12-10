from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import DispatchCommon


@tagged("post_install", "-at_install")
class TestPickingType(DispatchCommon):
    def test_only_delivery_types_issue_guides(self):
        receipts = self.warehouse.in_type_id
        with self.assertRaisesRegex(ValidationError, "delivery"):
            receipts.write(
                {
                    "l10n_ec_sri_dispatch_enabled": True,
                    "l10n_ec_sri_entity": "001",
                    "l10n_ec_sri_emission": "006",
                }
            )

    def test_the_series_is_three_digits_each(self):
        for entity, emission in (("1", "005"), ("001", "5A"), ("", "005")):
            with self.assertRaisesRegex(ValidationError, "3 digits"):
                self.out_type.write(
                    {"l10n_ec_sri_entity": entity, "l10n_ec_sri_emission": emission}
                )

    def test_two_types_cannot_share_an_emission_point(self):
        other = self.out_type.copy({"name": "Despachos 2", "sequence_code": "OUT2"})
        with self.assertRaisesRegex(ValidationError, "already"):
            other.write(
                {
                    "l10n_ec_sri_dispatch_enabled": True,
                    "l10n_ec_sri_entity": "001",
                    "l10n_ec_sri_emission": "005",
                }
            )
        other.write(
            {
                "l10n_ec_sri_dispatch_enabled": True,
                "l10n_ec_sri_entity": "001",
                "l10n_ec_sri_emission": "006",
            }
        )

    def test_a_disabled_type_keeps_its_series_free(self):
        other = self.out_type.copy({"name": "Despachos 3", "sequence_code": "OUT3"})
        self.assertFalse(other.l10n_ec_sri_dispatch_enabled)
        other.write({"l10n_ec_sri_entity": "001", "l10n_ec_sri_emission": "005"})

    def test_the_last_number_cannot_go_backwards_once_guides_exist(self):
        self.make_guide()
        with self.assertRaisesRegex(ValidationError, "lower"):
            self.out_type.l10n_ec_sri_last_sequential = 0
        self.out_type.l10n_ec_sri_last_sequential = 50
        self.assertEqual(self.out_type.l10n_ec_sri_last_sequential, 50)

    def test_the_series_cannot_change_once_guides_exist(self):
        self.make_guide()
        with self.assertRaisesRegex(ValidationError, "already issued"):
            self.out_type.l10n_ec_sri_emission = "007"

    def test_writing_the_same_series_again_is_harmless(self):
        """Configuration scripts and forms may save the series they already have."""
        self.make_guide()
        self.out_type.write(
            {"l10n_ec_sri_entity": "001", "l10n_ec_sri_emission": "005"}
        )
        self.out_type.l10n_ec_sri_last_sequential = 1
        self.assertEqual(self.out_type.l10n_ec_sri_emission, "005")
