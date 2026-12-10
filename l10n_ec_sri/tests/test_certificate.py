import os
from datetime import timedelta
from unittest import mock

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from . import certs
from .common import SriCommon, base64_b64


@tagged("post_install", "-at_install")
class TestCertificate(SriCommon):
    def test_upload_computes_metadata(self):
        cert = self.make_certificate()
        self.assertIn("JUAN PEREZ", cert.subject)
        self.assertIn("AC DE PRUEBA", cert.issuer)
        self.assertEqual(cert.serial_number, "1312833444")
        self.assertEqual(cert.ruc, certs.RUC)
        self.assertGreater(cert.valid_to, fields.Datetime.now())
        self.assertEqual(cert.state, "valid")

    def test_password_is_write_only(self):
        cert = self.make_certificate()
        self.assertFalse(cert.password)
        self.assertNotIn(certs.PASSWORD, str(cert.read()))

    def test_database_holds_ciphertext_only(self):
        cert = self.make_certificate()
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT password_encrypted, key_version FROM l10n_ec_sri_certificate "
            "WHERE id = %s",
            [cert.id],
        )
        stored, version = self.env.cr.fetchone()
        self.assertTrue(stored)
        self.assertNotIn(certs.PASSWORD, stored)
        self.assertEqual(version, "1")
        self.assertTrue(stored.startswith("v1$"))
        self.assertEqual(cert.sudo()._get_password(), certs.PASSWORD)

    def test_password_never_appears_in_logs(self):
        with self.assertLogs("odoo", level="DEBUG") as logs:
            import logging

            logging.getLogger("odoo").debug("marker")
            self.make_certificate()
        self.assertNotIn(certs.PASSWORD, "\n".join(logs.output))

    def test_wrong_password_is_rejected_without_leaking_it(self):
        with self.assertRaises(ValidationError) as ctx:
            self.make_certificate(password="wrong-password")
        self.assertNotIn("wrong-password", str(ctx.exception))

    def test_wrong_password_message_is_ours_and_actionable(self):
        with self.assertRaises(ValidationError) as ctx:
            self.make_certificate(password="wrong-password")
        message = str(ctx.exception)
        self.assertIn("Check the password", message)
        self.assertNotIn("could not open the .p12", message)

    def test_a_new_certificate_is_not_reported_expired(self):
        cert = self.env["l10n_ec.sri.certificate"].new({"name": "New"})
        self.assertFalse(cert.state)
        self.assertEqual(cert.days_left, 0)

    def test_the_state_fields_do_not_borrow_the_partner_state_label(self):
        certificate = self.env["l10n_ec.sri.certificate"]._fields["state"]
        document = self.env["l10n_ec.sri.document"]._fields["state"]
        self.assertEqual(certificate.string, "Validity")
        self.assertEqual(document.string, "SRI Status")

    def test_missing_master_key_blocks_saving_a_password(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SRI_EC_MASTER_KEY", None)
            os.environ.pop("SRI_EC_MASTER_KEY_FILE", None)
            with self.assertRaises(UserError) as ctx:
                self.make_certificate()
        self.assertIn("SRI_EC_MASTER_KEY", str(ctx.exception))

    def test_only_one_active_certificate_per_company(self):
        first = self.make_certificate(name="first")
        second = self.make_certificate(name="second")
        self.assertFalse(first.active)
        self.assertTrue(second.active)
        self.assertEqual(self.company._l10n_ec_sri_get_certificate(), second)

    def test_company_without_certificate(self):
        self.assertFalse(self.company._l10n_ec_sri_get_certificate())

    def test_non_manager_cannot_read_certificate(self):
        cert = self.make_certificate()
        user = self.sri_biller
        with self.assertRaises(AccessError):
            cert.with_user(user).read(["name"])
        with self.assertRaises(AccessError):
            cert.with_user(user).read(["p12_file"])

    def test_p12_is_stored_encrypted_and_not_as_an_attachment(self):
        cert = self.make_certificate()
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT p12_encrypted FROM l10n_ec_sri_certificate WHERE id = %s",
            [cert.id],
        )
        stored = self.env.cr.fetchone()[0]
        self.assertTrue(stored.startswith("v1$"))
        self.assertNotIn(b"PKCS", stored.encode())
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
        self.assertEqual(cert.sudo()._get_p12_bytes()[:1], b"0")  # DER SEQUENCE

    def test_p12_file_is_write_only(self):
        cert = self.make_certificate()
        self.assertFalse(cert.p12_file)
        self.assertFalse(
            cert.with_user(self.sri_manager).read(["p12_file"])[0]["p12_file"]
        )
        with self.assertRaises(AccessError):
            cert.with_user(self.sri_biller).read(["p12_encrypted"])

    def test_ciphertext_is_bound_to_its_record(self):
        first = self.make_certificate(name="first")
        second = self.make_certificate(name="second")
        # Move the stored secrets of one record onto the other: they must not open.
        first_sudo, second_sudo = first.sudo(), second.sudo()
        second_sudo.write(
            {
                "password_encrypted": first_sudo.password_encrypted,
                "p12_encrypted": first_sudo.p12_encrypted,
            }
        )
        with self.assertRaises(UserError):
            second_sudo._get_password()
        with self.assertRaises(UserError):
            second_sudo._get_identity()

    def test_wrong_master_key_fails_cleanly(self):
        cert = self.make_certificate()
        with mock.patch.dict(os.environ, {"SRI_EC_MASTER_KEY": "1:" + "z" * 48}):
            with self.assertRaises(UserError) as ctx:
                cert.sudo()._get_identity()
        self.assertNotIn(certs.PASSWORD, str(ctx.exception))

    def test_rotation_reencrypts_with_the_current_key_version(self):
        cert = self.make_certificate()
        old_password, old_p12 = cert.password_encrypted, cert.p12_encrypted
        keyring = "1:%s\n2:%s" % ("m" * 48, "n" * 48)
        with mock.patch.dict(os.environ, {"SRI_EC_MASTER_KEY": keyring}):
            cert.with_user(self.sri_manager).action_rotate_encryption()
            self.assertEqual(cert.key_version, "2")
            self.assertTrue(cert.password_encrypted.startswith("v2$"))
            self.assertTrue(cert.p12_encrypted.startswith("v2$"))
            self.assertNotEqual(cert.password_encrypted, old_password)
            self.assertNotEqual(cert.p12_encrypted, old_p12)
            self.assertEqual(cert.sudo()._get_identity().ruc, certs.RUC)
            before = cert.password_encrypted
            cert.with_user(self.sri_manager).action_rotate_encryption()
            self.assertEqual(cert.password_encrypted, before)  # already current

    def test_password_only_change_under_a_new_key_is_not_rotated(self):
        cert = self.make_certificate()
        keyring = "1:%s\n2:%s" % ("m" * 48, "n" * 48)
        with mock.patch.dict(os.environ, {"SRI_EC_MASTER_KEY": keyring}):
            cert.write({"password": certs.PASSWORD})  # only the password is re-entered
            self.assertTrue(cert.password_encrypted.startswith("v2$"))
            self.assertTrue(cert.p12_encrypted.startswith("v1$"))
            self.assertEqual(cert.key_version, "mixed (1, 2)")  # not "rotated"
            cert.with_user(self.sri_manager).action_rotate_encryption()
            self.assertEqual(cert.key_version, "2")
            self.assertTrue(cert.p12_encrypted.startswith("v2$"))
        only_v2 = {"SRI_EC_MASTER_KEY": "2:" + "n" * 48}
        with mock.patch.dict(os.environ, only_v2):  # the old key can now be removed
            self.assertEqual(cert.sudo()._get_identity().ruc, certs.RUC)

    def test_file_only_change_under_a_new_key_is_not_rotated(self):
        cert = self.make_certificate()
        keyring = "1:%s\n2:%s" % ("m" * 48, "n" * 48)
        with mock.patch.dict(os.environ, {"SRI_EC_MASTER_KEY": keyring}):
            cert.write({"p12_file": base64_b64(certs.make_p12(335))})
            self.assertTrue(cert.password_encrypted.startswith("v1$"))
            self.assertEqual(cert.key_version, "mixed (1, 2)")

    def test_a_bare_fernet_key_in_the_keyring_variable_fails_closed(self):
        cert = self.make_certificate()
        fernet = "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE="
        env = {"SRI_EC_MASTER_KEY": fernet}
        with mock.patch.dict(os.environ, env), self.assertRaises(UserError) as ctx:
            cert.sudo()._get_identity()
        self.assertIn("Fernet", str(ctx.exception))
        self.assertNotIn(fernet, str(ctx.exception))

    def test_rotation_is_for_managers_only(self):
        cert = self.make_certificate()
        with self.assertRaises(AccessError):
            cert.with_user(self.sri_biller).action_rotate_encryption()

    def test_rotation_without_master_key_is_a_clear_error(self):
        cert = self.make_certificate()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SRI_EC_MASTER_KEY", None)
            os.environ.pop("SRI_EC_MASTER_KEY_FILE", None)
            with self.assertRaises(UserError) as ctx:
                cert.with_user(self.sri_manager).action_rotate_encryption()
        self.assertIn("SRI_EC_MASTER_KEY", str(ctx.exception))

    def test_rotation_action_is_bound_to_the_certificate(self):
        action = self.env.ref("l10n_ec_sri.action_sri_certificate_rotate")
        self.assertEqual(action.binding_model_id.model, "l10n_ec.sri.certificate")
        self.assertEqual(
            action.groups_id, self.env.ref("l10n_ec_sri.group_sri_manager")
        )

    def test_manager_reads_but_never_gets_the_secret(self):
        cert = self.make_certificate()
        data = cert.with_user(self.sri_manager).read(["name", "subject", "password"])[0]
        self.assertFalse(data["password"])
        self.assertIn("JUAN PEREZ", data["subject"])

    def test_multi_company_rule(self):
        other = self.company_data_2["company"]
        cert = self.make_certificate(company=other)
        visible = self.env["l10n_ec.sri.certificate"].with_user(self.sri_manager)
        self.assertNotIn(cert, visible.search([]))

    def test_changing_password_reencrypts_and_revalidates(self):
        cert = self.make_certificate()
        before = cert.password_encrypted
        with self.assertRaises(ValidationError):
            cert.write({"password": "nope"})
        cert.write({"password": certs.PASSWORD})
        self.assertNotEqual(cert.password_encrypted, before)  # new nonce

    def test_replacing_the_file_needs_the_matching_password(self):
        cert = self.make_certificate()
        other = base64_b64(certs.make_p12(password="other-pass"))
        with self.assertRaises(ValidationError):
            cert.write({"p12_file": other})
        cert.write({"p12_file": other, "password": "other-pass"})
        self.assertEqual(cert.sudo()._get_password(), "other-pass")

    def test_expired_certificate_cannot_be_uploaded(self):
        with self.assertRaises(ValidationError):
            self.make_certificate(days_valid=-1)


@tagged("post_install", "-at_install")
class TestCertificateExpiryAlerts(SriCommon):
    def _alerts(self, cert):
        return cert.message_ids.filtered(lambda m: m.message_type == "notification")

    def test_state_expiring(self):
        self.assertEqual(self.make_certificate(days_valid=20).state, "expiring")

    def test_no_alert_when_far_from_expiry(self):
        cert = self.make_certificate(days_valid=200)
        self.env["l10n_ec.sri.certificate"]._cron_check_expiry()
        self.assertFalse(self._alerts(cert))

    def test_alert_at_60_30_7_days_once_each(self):
        cert = self.make_certificate(days_valid=59)
        model = self.env["l10n_ec.sri.certificate"]
        model._cron_check_expiry()
        model._cron_check_expiry()  # idempotent: same threshold, no second alert
        self.assertEqual(len(self._alerts(cert)), 1)
        self.assertEqual(cert.last_alert_days, 60)
        cert.valid_to = fields.Datetime.now() + timedelta(days=29)
        model._cron_check_expiry()
        self.assertEqual(cert.last_alert_days, 30)
        cert.valid_to = fields.Datetime.now() + timedelta(days=6)
        model._cron_check_expiry()
        self.assertEqual(cert.last_alert_days, 7)
        self.assertEqual(len(self._alerts(cert)), 3)

    def test_alert_notifies_managers_with_an_activity(self):
        cert = self.make_certificate(days_valid=5)
        self.env["l10n_ec.sri.certificate"]._cron_check_expiry()
        activity = cert.activity_ids
        self.assertIn(self.sri_manager, activity.user_id)

    def test_expired_certificate_alerts_with_zero(self):
        cert = self.make_certificate(days_valid=5)
        cert.valid_to = fields.Datetime.now() - timedelta(days=1)
        self.env["l10n_ec.sri.certificate"]._cron_check_expiry()
        self.assertEqual(cert.last_alert_days, -1)
        self.assertEqual(cert.state, "expired")

    def test_uploading_a_new_file_resets_the_alert_level(self):
        cert = self.make_certificate(days_valid=5)
        self.env["l10n_ec.sri.certificate"]._cron_check_expiry()
        cert.write(
            {"p12_file": base64_b64(certs.make_p12(300)), "password": certs.PASSWORD}
        )
        self.assertFalse(cert.last_alert_days)
