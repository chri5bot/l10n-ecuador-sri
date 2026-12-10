"""One-off migration of the pre-1.1 secrets format to ``sri_ec.secrets``.

Before 16.0.1.1.0 the .p12 password was a Fernet token (key from
``SRI_EC_MASTER_KEY`` as a bare Fernet key, current version in
``SRI_EC_MASTER_KEY_VERSION``, other versions in ``SRI_EC_MASTER_KEY_V<n>``,
each optionally via ``..._FILE``) and the .p12 itself was a plain attachment. Both
are re-encrypted with the new keyring. Nothing here is used at runtime.

Where the old key lives (first match wins):

* ``SRI_EC_LEGACY_MASTER_KEY`` (+ ``_VERSION``, ``_V<n>``, ``_FILE``), or
* ``SRI_EC_MASTER_KEY`` when it still holds a bare Fernet key (then the new keyring
  must come from ``SRI_EC_MASTER_KEY_FILE``).
"""

import logging
import os

from cryptography.fernet import Fernet, InvalidToken

from sri_ec import secrets

_logger = logging.getLogger(__name__)

NEW_ENV = "SRI_EC_MASTER_KEY"
LEGACY_ENV = "SRI_EC_LEGACY_MASTER_KEY"
DEFAULT_VERSION = "1"


class LegacyMigrationError(Exception):
    """The old data cannot be converted; the upgrade must stop."""


def _is_fernet_key(value):
    try:
        Fernet(value.strip().encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError):
        return False
    return ":" not in value


def _read(environ, name):
    value = environ.get(name)
    if value:
        return value.strip()
    path = environ.get(name + "_FILE")
    if path:
        try:
            with open(path, encoding="ascii") as handle:
                return handle.read().strip()
        except (OSError, UnicodeDecodeError):
            raise LegacyMigrationError(
                "the legacy master key file cannot be read"
            ) from None
    return None


def legacy_fernet(environ, version):
    """Fernet for the old key of ``version`` or ``None`` when it is not configured."""
    for prefix in (LEGACY_ENV, NEW_ENV):
        current = environ.get(prefix + "_VERSION") or DEFAULT_VERSION
        raw = _read(environ, "%s_V%s" % (prefix, version))
        if raw is None and version == current:
            raw = _read(environ, prefix)
            if prefix == NEW_ENV and raw is not None and not _is_fernet_key(raw):
                raw = None  # the variable already holds the new keyring
        if raw:
            try:
                return Fernet(raw.encode("ascii"))
            except (ValueError, TypeError, UnicodeEncodeError):
                raise LegacyMigrationError(
                    "the legacy master key (version %s) is not a valid Fernet key"
                    % version
                ) from None
    return None


def new_keyring(environ):
    """Keyring of the new format; a legacy bare Fernet key in the env is ignored."""
    env = dict(environ)
    value = env.get(NEW_ENV, "")
    if value.strip() and _is_fernet_key(value):
        env.pop(NEW_ENV)
    try:
        return secrets.load_keyring(env)
    except secrets.SecretsError as exc:
        raise LegacyMigrationError(
            "the new master key is not configured (%s)" % exc
        ) from None


def is_legacy_token(token):
    try:
        secrets.token_version(token)
    except secrets.TokenFormatError:
        return True
    return False


def _legacy_password(environ, token, version):
    fernet = legacy_fernet(environ, version or DEFAULT_VERSION)
    if fernet is None:
        raise LegacyMigrationError(
            "the legacy master key (version %s) is needed to migrate the certificate "
            "passwords: set %s (+ %s_VERSION) to the old Fernet key"
            % (version or DEFAULT_VERSION, LEGACY_ENV, LEGACY_ENV)
        )
    try:
        return fernet.decrypt(token.encode("ascii"))
    except (InvalidToken, UnicodeEncodeError):
        raise LegacyMigrationError(
            "a stored certificate password does not match the legacy master key"
        ) from None


def migrate_certificates(env, environ=None):
    """Re-encrypt every legacy certificate in place; returns how many were converted."""
    environ = os.environ if environ is None else environ
    Certificate = env["l10n_ec.sri.certificate"].with_context(active_test=False).sudo()
    Attachment = env["ir.attachment"].sudo()
    converted = 0
    keyring = None
    for cert in Certificate.search([]):
        legacy_password = cert.password_encrypted and is_legacy_token(
            cert.password_encrypted
        )
        old_p12 = Attachment.search(
            [
                ("res_model", "=", cert._name),
                ("res_id", "=", cert.id),
                ("res_field", "=", "p12_file"),
            ]
        )
        if not legacy_password and not (old_p12 and not cert.p12_encrypted):
            continue
        if keyring is None:
            keyring = new_keyring(environ)
        vals = {}
        if legacy_password:
            plain = _legacy_password(environ, cert.password_encrypted, cert.key_version)
            vals["password_encrypted"] = secrets.encrypt_bytes(
                plain, cert._secret_context("password"), keyring
            )
        if old_p12 and not cert.p12_encrypted:
            vals["p12_encrypted"] = secrets.encrypt_bytes(
                old_p12[:1].raw or b"", cert._secret_context("p12"), keyring
            )
        cert.with_context(mail_notrack=True).write(vals)
        cert._sync_key_version()  # one label for both ciphertexts, from their tokens
        old_p12.unlink()
        converted += 1
        _logger.info("l10n_ec_sri: certificate %s re-encrypted", cert.id)
    return converted
