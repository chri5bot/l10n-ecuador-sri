import importlib.util
import os
import tempfile
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet

from odoo.tests import tagged

from sri_ec import secrets

from ..lib import legacy_secrets
from . import certs
from .common import SriCommon

NEW_KEYRING = "2:" + "q" * 48
MIGRATION = (
    Path(__file__).parent.parent / "migrations" / "16.0.1.1.0" / "post-migrate.py"
)


@tagged("post_install", "-at_install")
class TestLegacySecretsMigration(SriCommon):
    def setUp(self):
        super().setUp()
        self.legacy_key = Fernet.generate_key().decode()

    def _legacy_certificate(self, key=None, version="1"):
        """A certificate stored the way 16.0.1.0.x stored it (Fernet + plain attachment)."""
        cert = self.make_certificate()
        token = Fernet((key or self.legacy_key).encode()).encrypt(
            certs.PASSWORD.encode()
        )
        cert.sudo().write(
            {
                "password_encrypted": token.decode(),
                "key_version": version,
                "p12_encrypted": False,
            }
        )
        self.env["ir.attachment"].sudo().create(
            {
                "name": "p12_file",
                "res_model": cert._name,
                "res_id": cert.id,
                "res_field": "p12_file",
                "raw": certs.make_p12(335),
            }
        )
        return cert

    def _old_attachments(self, cert):
        return (
            self.env["ir.attachment"]
            .sudo()
            .search(
                [
                    ("res_model", "=", cert._name),
                    ("res_id", "=", cert.id),
                    ("res_field", "=", "p12_file"),
                ]
            )
        )

    def _file(self, text):
        handle, path = tempfile.mkstemp()  # created 0600
        with os.fdopen(handle, "w") as out:
            out.write(text)
        self.addCleanup(os.unlink, path)
        return path

    def _env(self, **values):
        base = {"SRI_EC_MASTER_KEY": NEW_KEYRING}
        base.update(values)
        return base

    def test_fernet_password_and_plain_p12_are_converted(self):
        cert = self._legacy_certificate()
        environ = self._env(SRI_EC_LEGACY_MASTER_KEY=self.legacy_key)
        self.assertEqual(legacy_secrets.migrate_certificates(self.env, environ), 1)
        cert.invalidate_recordset()
        self.assertTrue(cert.password_encrypted.startswith("v2$"))
        self.assertTrue(cert.p12_encrypted.startswith("v2$"))
        self.assertEqual(cert.key_version, "2")
        self.assertFalse(self._old_attachments(cert))
        with mock.patch.dict(os.environ, {"SRI_EC_MASTER_KEY": NEW_KEYRING}):
            self.assertEqual(cert.sudo()._get_password(), certs.PASSWORD)
            self.assertEqual(cert.sudo()._get_identity().ruc, certs.RUC)

    def test_legacy_key_in_the_old_variables(self):
        """The old key may still be in SRI_EC_MASTER_KEY (+ _VERSION)."""
        cert = self._legacy_certificate(version="3")
        environ = {
            "SRI_EC_MASTER_KEY": self.legacy_key,
            "SRI_EC_MASTER_KEY_VERSION": "3",
            "SRI_EC_MASTER_KEY_FILE": self._file(NEW_KEYRING + "\n"),
        }
        self.assertEqual(legacy_secrets.migrate_certificates(self.env, environ), 1)
        cert.invalidate_recordset()
        self.assertTrue(cert.password_encrypted.startswith("v2$"))
        ring = secrets.parse_keyring(NEW_KEYRING)
        self.assertEqual(
            secrets.decrypt(
                cert.password_encrypted, cert._secret_context("password"), ring
            ),
            certs.PASSWORD,
        )
        self.assertTrue(
            secrets.decrypt_bytes(cert.p12_encrypted, cert._secret_context("p12"), ring)
        )

    def test_p12_only_migration_labels_both_ciphertexts(self):
        """A new-format password under v1 and a plain attachment .p12 (migrated to v2)."""
        cert = self.make_certificate()  # password v1$ + p12 v1$ (MASTER_KEY)
        old_p12 = certs.make_p12(335)
        cert.sudo().write({"p12_encrypted": False})
        self.env["ir.attachment"].sudo().create(
            {
                "name": "p12_file",
                "res_model": cert._name,
                "res_id": cert.id,
                "res_field": "p12_file",
                "raw": old_p12,
            }
        )
        ring = "1:%s\n2:%s" % ("m" * 48, "q" * 48)
        self.assertEqual(
            legacy_secrets.migrate_certificates(self.env, {"SRI_EC_MASTER_KEY": ring}),
            1,
        )
        cert.invalidate_recordset()
        self.assertTrue(cert.password_encrypted.startswith("v1$"))
        self.assertTrue(cert.p12_encrypted.startswith("v2$"))
        self.assertEqual(cert.key_version, "mixed (1, 2)")
        self.assertFalse(self._old_attachments(cert))

    def test_old_version_key_is_found_by_its_variable(self):
        cert = self._legacy_certificate(version="1")
        environ = self._env(
            SRI_EC_LEGACY_MASTER_KEY=Fernet.generate_key().decode(),
            SRI_EC_LEGACY_MASTER_KEY_VERSION="2",
            SRI_EC_LEGACY_MASTER_KEY_V1=self.legacy_key,
        )
        self.assertEqual(legacy_secrets.migrate_certificates(self.env, environ), 1)
        cert.invalidate_recordset()
        self.assertTrue(cert.password_encrypted.startswith("v2$"))

    def test_migration_is_idempotent(self):
        self._legacy_certificate()
        environ = self._env(SRI_EC_LEGACY_MASTER_KEY=self.legacy_key)
        self.assertEqual(legacy_secrets.migrate_certificates(self.env, environ), 1)
        self.assertEqual(legacy_secrets.migrate_certificates(self.env, environ), 0)

    def test_new_format_certificates_need_no_keys(self):
        self.make_certificate()
        self.assertEqual(legacy_secrets.migrate_certificates(self.env, {}), 0)

    def test_missing_legacy_key_stops_the_upgrade_without_changes(self):
        cert = self._legacy_certificate()
        before = cert.password_encrypted
        with self.assertRaises(legacy_secrets.LegacyMigrationError) as ctx:
            legacy_secrets.migrate_certificates(self.env, self._env())
        self.assertIn("SRI_EC_LEGACY_MASTER_KEY", str(ctx.exception))
        self.assertEqual(cert.password_encrypted, before)
        self.assertTrue(self._old_attachments(cert))

    def test_wrong_legacy_key_is_reported_without_leaking(self):
        self._legacy_certificate()
        wrong = Fernet.generate_key().decode()
        with self.assertRaises(legacy_secrets.LegacyMigrationError) as ctx:
            legacy_secrets.migrate_certificates(
                self.env, self._env(SRI_EC_LEGACY_MASTER_KEY=wrong)
            )
        self.assertNotIn(wrong, str(ctx.exception))
        self.assertNotIn(certs.PASSWORD, str(ctx.exception))

    def test_missing_new_keyring_is_reported(self):
        self._legacy_certificate()
        with self.assertRaises(legacy_secrets.LegacyMigrationError):
            legacy_secrets.migrate_certificates(
                self.env, {"SRI_EC_LEGACY_MASTER_KEY": self.legacy_key}
            )

    def test_malformed_legacy_key_is_reported(self):
        self._legacy_certificate()
        with self.assertRaises(legacy_secrets.LegacyMigrationError):
            legacy_secrets.migrate_certificates(
                self.env, self._env(SRI_EC_LEGACY_MASTER_KEY="not-fernet")
            )

    def test_legacy_key_from_a_file(self):
        self._legacy_certificate()
        environ = self._env(
            SRI_EC_LEGACY_MASTER_KEY_FILE=self._file(self.legacy_key + "\n")
        )
        self.assertEqual(legacy_secrets.migrate_certificates(self.env, environ), 1)
        with self.assertRaises(legacy_secrets.LegacyMigrationError):
            legacy_secrets.legacy_fernet(
                {"SRI_EC_LEGACY_MASTER_KEY_FILE": "/nonexistent/file"}, "1"
            )

    def test_archived_certificates_are_converted_too(self):
        cert = self._legacy_certificate()
        cert.sudo().active = False
        environ = self._env(SRI_EC_LEGACY_MASTER_KEY=self.legacy_key)
        self.assertEqual(legacy_secrets.migrate_certificates(self.env, environ), 1)

    def _migration_module(self):
        spec = importlib.util.spec_from_file_location("post_migrate", MIGRATION)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_ice_codes_move_to_their_own_field(self):
        group = self.env["account.tax.group"].create(
            {"name": "ICE", "l10n_ec_type": "ice"}
        )
        ice = self.tax_iva15.copy({"name": "ICE 10%", "tax_group_id": group.id})
        ice.l10n_ec_sri_percentage_code = "3011"  # the pre-1.1 location
        iva = self.tax_iva0.copy({"name": "Exento"})
        iva.l10n_ec_sri_percentage_code = "7"
        too_long = ice.copy({"name": "Odd ICE"})
        too_long.l10n_ec_sri_percentage_code = "30111"
        self.env.flush_all()
        module = self._migration_module()
        self.assertEqual(module.move_ice_codes(self.env.cr), 1)
        self.env.invalidate_all()
        self.assertEqual(ice.l10n_ec_sri_ice_code, "3011")
        self.assertFalse(ice.l10n_ec_sri_percentage_code)
        self.assertEqual(iva.l10n_ec_sri_percentage_code, "7")  # IVA overrides stay
        self.assertFalse(iva.l10n_ec_sri_ice_code)
        self.assertEqual(too_long.l10n_ec_sri_percentage_code, "30111")
        self.assertEqual(module.move_ice_codes(self.env.cr), 0)  # idempotent

    def test_post_migrate_script_runs_the_conversion(self):
        cert = self._legacy_certificate()
        module = self._migration_module()
        environ = {
            "SRI_EC_MASTER_KEY": NEW_KEYRING,
            "SRI_EC_LEGACY_MASTER_KEY": self.legacy_key,
        }
        self.env.flush_all()
        with mock.patch.dict(os.environ, environ):
            module.migrate(self.env.cr, None)  # fresh install: nothing to do
            self.assertTrue(secrets.is_current(secrets.encrypt("x", "c")))
            self.assertFalse(cert.password_encrypted.startswith("v"))
            module.migrate(self.env.cr, "16.0.1.0.0")
        cert.invalidate_recordset()
        self.assertTrue(cert.password_encrypted.startswith("v2$"))
