import base64
import datetime
import os
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import COMPANY_RUC, P12_PASSWORD, SriCommon, make_p12


@tagged("post_install", "-at_install")
class TestCertificate(SriCommon):
    def test_metadata_is_read_from_the_p12(self):
        cert = self.create_certificate()
        self.assertEqual(cert.ruc, COMPANY_RUC)
        self.assertIn("EMPRESA DE PRUEBA", cert.subject)
        self.assertTrue(cert.issuer)
        self.assertEqual(cert.serial_number, "424242")
        self.assertLess(cert.valid_from, cert.valid_to)
        self.assertTrue(cert.is_active)
        self.assertEqual(cert.state, "valid")

    def test_password_is_stored_encrypted_and_never_returned(self):
        cert = self.create_certificate()
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT password_encrypted, key_version FROM l10n_ec_sri_certificate WHERE id = %s",
            (cert.id,),
        )
        stored, version = self.env.cr.fetchone()
        self.assertNotIn(P12_PASSWORD, stored)
        self.assertTrue(stored.startswith("v1$"))
        self.assertEqual(version, "1")
        self.env.cr.execute(
            "SELECT p12_encrypted FROM l10n_ec_sri_certificate WHERE id = %s",
            (cert.id,),
        )
        self.assertTrue(self.env.cr.fetchone()[0].startswith("v1$"))
        as_manager = cert.with_user(self.manager)
        data = as_manager.read()[0]
        self.assertFalse(data["password"])
        self.assertNotIn(P12_PASSWORD, repr(data))
        self.assertNotIn("password_encrypted", data)

    def test_wrong_password_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "password"):
            self.create_certificate(password="wrong-password")

    def test_wrong_password_message_is_ours_and_actionable(self):
        with self.assertRaises(ValidationError) as ctx:
            self.create_certificate(password="wrong-password")
        message = str(ctx.exception)
        self.assertIn("Check the password", message)
        self.assertNotIn("could not open the .p12", message)

    def test_a_new_certificate_is_not_reported_expired(self):
        cert = self.env["l10n_ec.sri.certificate"].new({"name": "New"})
        self.assertFalse(cert.state)

    def test_the_state_fields_do_not_borrow_the_partner_state_label(self):
        certificate = self.env["l10n_ec.sri.certificate"]._fields["state"]
        document = self.env["l10n_ec.sri.document"]._fields["state"]
        self.assertEqual(certificate.string, "Validity")
        self.assertEqual(document.string, "SRI Status")

    def test_garbage_file_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.create_certificate(p12_file=base64.b64encode(b"not a p12"))

    def test_only_one_active_certificate_per_company(self):
        first = self.create_certificate()
        second = self.create_certificate(name="Second")
        self.assertTrue(second.is_active)
        self.assertFalse(first.is_active)
        self.assertEqual(self.company.l10n_ec_sri_certificate_id, second)
        first.action_activate()
        self.assertFalse(second.is_active)
        self.assertEqual(self.company.l10n_ec_sri_certificate_id, first)

    def test_signing_identity_decrypts_in_memory(self):
        cert = self.create_certificate()
        identity = cert._get_identity()
        self.assertEqual(identity.ruc, COMPANY_RUC)

    def test_ciphertext_column_is_not_a_form_field_for_non_admins(self):
        cert = self.create_certificate()
        with self.assertRaises(AccessError):
            cert.with_user(self.manager).read(["password_encrypted"])

    def test_non_manager_cannot_see_certificates(self):
        cert = self.create_certificate()
        with self.assertRaises(AccessError):
            cert.with_user(self.accountant).read(["name"])
        with self.assertRaises(AccessError):
            self.env["l10n_ec.sri.certificate"].with_user(self.accountant).search([])
        with self.assertRaises(AccessError):
            cert.with_user(self.accountant).read(["p12_file"])

    def test_p12_is_encrypted_and_not_stored_as_an_attachment(self):
        cert = self.create_certificate()
        attachments = (
            self.env["ir.attachment"]
            .sudo()
            .search(
                [
                    ("res_model", "=", "l10n_ec.sri.certificate"),
                    ("res_id", "=", cert.id),
                    ("res_field", "=", "p12_file"),
                ]
            )
        )
        self.assertFalse(attachments)
        self.assertFalse(cert.p12_file)
        self.assertFalse(cert.with_user(self.manager).read(["p12_file"])[0]["p12_file"])
        self.assertEqual(cert.sudo()._unseal("p12_encrypted", "p12")[:1], b"0")

    def test_ciphertext_is_bound_to_its_record(self):
        first = self.create_certificate(name="first")
        second = self.create_certificate(name="second")
        second.sudo().write(
            {
                "password_encrypted": first.sudo().password_encrypted,
                "p12_encrypted": first.sudo().p12_encrypted,
            }
        )
        with self.assertRaises(UserError):
            second._get_password()
        with self.assertRaises(UserError):
            second._get_identity()

    def test_wrong_master_key_fails_cleanly(self):
        cert = self.create_certificate()
        wrong = {"SRI_EC_MASTER_KEY": "1:" + "z" * 48}
        with patch.dict(os.environ, wrong), self.assertRaises(UserError) as ctx:
            cert._get_identity()
        self.assertNotIn(P12_PASSWORD, str(ctx.exception))

    def test_missing_master_key_blocks_saving_a_password(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SRI_EC_MASTER_KEY", None)
            os.environ.pop("SRI_EC_MASTER_KEY_FILE", None)
            with self.assertRaises(UserError) as ctx:
                self.create_certificate()
        self.assertIn("SRI_EC_MASTER_KEY", str(ctx.exception))

    def test_rotation_reencrypts_with_the_current_key_version(self):
        cert = self.create_certificate()
        old_password, old_p12 = cert.password_encrypted, cert.p12_encrypted
        keyring = "1:%s\n2:%s" % ("m" * 48, "n" * 48)
        with patch.dict(os.environ, {"SRI_EC_MASTER_KEY": keyring}):
            cert.with_user(self.manager).action_rotate_encryption()
            self.assertEqual(cert.key_version, "2")
            self.assertTrue(cert.password_encrypted.startswith("v2$"))
            self.assertTrue(cert.p12_encrypted.startswith("v2$"))
            self.assertNotEqual(cert.password_encrypted, old_password)
            self.assertNotEqual(cert.p12_encrypted, old_p12)
            self.assertEqual(cert._get_identity().ruc, COMPANY_RUC)
            before = cert.password_encrypted
            cert.with_user(self.manager).action_rotate_encryption()
            self.assertEqual(cert.password_encrypted, before)  # already current

    def test_password_only_change_under_a_new_key_is_not_rotated(self):
        cert = self.create_certificate()
        keyring = "1:%s\n2:%s" % ("m" * 48, "n" * 48)
        with patch.dict(os.environ, {"SRI_EC_MASTER_KEY": keyring}):
            cert.write({"password": P12_PASSWORD})  # only the password is re-entered
            self.assertTrue(cert.password_encrypted.startswith("v2$"))
            self.assertTrue(cert.p12_encrypted.startswith("v1$"))
            self.assertEqual(cert.key_version, "mixed (1, 2)")  # not "rotated"
            cert.with_user(self.manager).action_rotate_encryption()
            self.assertEqual(cert.key_version, "2")
            self.assertTrue(cert.p12_encrypted.startswith("v2$"))
        with patch.dict(os.environ, {"SRI_EC_MASTER_KEY": "2:" + "n" * 48}):
            self.assertEqual(cert._get_identity().ruc, COMPANY_RUC)  # old key removable

    def test_a_bare_fernet_key_in_the_keyring_variable_fails_closed(self):
        cert = self.create_certificate()
        fernet = "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE="
        with (
            patch.dict(os.environ, {"SRI_EC_MASTER_KEY": fernet}),
            self.assertRaises(UserError) as ctx,
        ):
            cert._get_identity()
        self.assertIn("Fernet", str(ctx.exception))
        self.assertNotIn(fernet, str(ctx.exception))

    def test_rotation_is_for_managers_only(self):
        cert = self.create_certificate()
        with self.assertRaises(AccessError):
            cert.with_user(self.accountant).action_rotate_encryption()

    def test_rotation_without_master_key_is_a_clear_error(self):
        cert = self.create_certificate()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SRI_EC_MASTER_KEY", None)
            os.environ.pop("SRI_EC_MASTER_KEY_FILE", None)
            with self.assertRaises(UserError) as ctx:
                cert.with_user(self.manager).action_rotate_encryption()
        self.assertIn("SRI_EC_MASTER_KEY", str(ctx.exception))

    def test_rotation_action_is_bound_to_the_certificate(self):
        action = self.env.ref("l10n_ec_sri.action_sri_certificate_rotate")
        self.assertEqual(action.binding_model_id.model, "l10n_ec.sri.certificate")
        self.assertEqual(
            action.group_ids, self.env.ref("l10n_ec_sri.group_sri_manager")
        )

    def test_manager_can_manage_certificates(self):
        cert = self.create_certificate()
        self.assertEqual(cert.with_user(self.manager).name, "Test certificate")
        cert.with_user(self.manager).write({"name": "Renamed"})
        self.assertEqual(cert.name, "Renamed")

    def test_multi_company_rule(self):
        other = self.env["res.company"].create({"name": "Other EC"})
        cert = self.create_certificate(company=other)
        visible = self.env["l10n_ec.sri.certificate"].with_user(self.manager).search([])
        self.assertNotIn(cert, visible)

    def test_expiry_state_and_reminders(self):
        cert = self.create_certificate()
        cert.valid_to = datetime.datetime.now() + datetime.timedelta(days=29)
        self.assertEqual(cert._expiry_threshold(), 30)
        cert.valid_to = datetime.datetime.now() + datetime.timedelta(days=6)
        self.assertEqual(cert._expiry_threshold(), 7)
        cert.valid_to = datetime.datetime.now() + datetime.timedelta(days=200)
        self.assertIsNone(cert._expiry_threshold())

    def test_cron_creates_one_activity_per_threshold(self):
        cert = self.create_certificate()
        cert.valid_to = datetime.datetime.now() + datetime.timedelta(days=25)
        cert._cron_check_expiry()
        cert._cron_check_expiry()  # idempotent for the same threshold
        activities = self.env["mail.activity"].search(
            [("res_model", "=", "l10n_ec.sri.certificate"), ("res_id", "=", cert.id)]
        )
        self.assertEqual(len(activities), 1)
        self.assertEqual(cert.last_reminder_threshold, 30)
        cert.valid_to = datetime.datetime.now() + datetime.timedelta(days=3)
        cert._cron_check_expiry()
        self.assertEqual(cert.last_reminder_threshold, 7)
        self.assertEqual(
            self.env["mail.activity"].search_count(
                [
                    ("res_model", "=", "l10n_ec.sri.certificate"),
                    ("res_id", "=", cert.id),
                ]
            ),
            2,
        )

    def test_expired_certificate_is_flagged(self):
        cert = self.create_certificate()
        cert.valid_to = datetime.datetime.now() - datetime.timedelta(days=1)
        self.assertEqual(cert.state, "expired")

    def test_replacing_the_file_refreshes_the_metadata(self):
        cert = self.create_certificate()
        cert.write(
            {
                "p12_file": base64.b64encode(make_p12(ruc="0991234567001")),
                "password": P12_PASSWORD,
            }
        )
        self.assertEqual(cert.ruc, "0991234567001")
