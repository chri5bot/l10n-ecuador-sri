"""Authenticated encryption of secrets with a versioned master keyring.

One format for every adapter (Odoo 16, Odoo 19, future hosts):

* AES-256-GCM, key derived per keyring version with HKDF-SHA256.
* Token: ``v<version>$<urlsafe-b64(nonce | ciphertext | tag)>``.
* The caller-provided ``context`` (e.g. ``l10n_ec.sri.certificate:<db_uuid>:<id>``)
  is bound as associated data, so a ciphertext cannot be moved to another record or
  database. The key version is bound too.

Keyring sources, in order: ``SRI_EC_MASTER_KEY`` (env) or the file named by
``SRI_EC_MASTER_KEY_FILE`` (must not be readable by group/others). Both hold lines
``<version>:<secret>``; the last line is the current version, older lines only decrypt
data written before a rotation. Plaintext and key material never appear in errors or
``repr``.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import stat
from collections.abc import Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ENV_KEY = "SRI_EC_MASTER_KEY"
ENV_KEY_FILE = "SRI_EC_MASTER_KEY_FILE"
MIN_SECRET_LENGTH = 32
NONCE_SIZE = 12
TAG_SIZE = 16

_VERSION_RE = re.compile(r"[A-Za-z0-9_-]{1,16}")
# A Fernet key (the pre-1.1 Odoo 16 format): 32 bytes, urlsafe base64, 44 characters.
_FERNET_RE = re.compile(r"[A-Za-z0-9_-]{43}=")
_AAD_PREFIX = b"sri-ec/secrets/v1\x00"
_HKDF_INFO = b"sri-ec/secrets/v1/key/"


class SecretsError(Exception):
    """Base class of every error raised by this module."""


class KeyringError(SecretsError):
    """The keyring is missing, malformed or its file is unsafe."""


class LegacyKeyError(KeyringError):
    """The value looks like a legacy Fernet key, not a versioned keyring."""


class TokenFormatError(SecretsError):
    """The value is not a token produced by :func:`encrypt`."""


class UnknownKeyVersionError(SecretsError):
    """The token names a key version that the keyring does not hold."""


class DecryptionError(SecretsError):
    """Wrong key, wrong context or tampered token (indistinguishable by design)."""


class Keyring:
    """Immutable set of ``version -> secret`` with a designated current version."""

    __slots__ = ("_keys", "_current", "_derived")

    def __init__(self, keys: Mapping[str, str], current: str) -> None:
        if current not in keys:
            raise KeyringError("The current key version is not in the keyring.")
        for version, secret in keys.items():
            if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
                raise KeyringError(
                    "Invalid master key version: use 1-16 ASCII letters, digits, "
                    "'-' or '_'."
                )
            if not isinstance(secret, str) or len(secret) < MIN_SECRET_LENGTH:
                raise KeyringError(
                    f"Invalid master key for version {version}: the secret needs at "
                    f"least {MIN_SECRET_LENGTH} characters."
                )
        self._keys = dict(keys)
        self._current = current
        self._derived: dict = {}

    @property
    def current_version(self) -> str:
        return self._current

    @property
    def versions(self) -> tuple[str, ...]:
        return tuple(self._keys)

    def has(self, version: str) -> bool:
        return version in self._keys

    def aead(self, version: str) -> AESGCM:
        if version not in self._keys:
            raise UnknownKeyVersionError(
                "The master key version {} is not configured (available: {}).".format(
                    version, ", ".join(self._keys)
                )
            )
        if version not in self._derived:
            derived = HKDF(
                algorithm=hashes.SHA256(),
                length=32,
                salt=None,
                info=_HKDF_INFO + version.encode("ascii"),
            ).derive(self._keys[version].encode("utf-8"))
            self._derived[version] = AESGCM(derived)
        return self._derived[version]

    def __repr__(self) -> str:
        return (
            f"Keyring(versions={self.versions!r}, current={self._current!r}, "
            "keys=<redacted>)"
        )

    __str__ = __repr__


def parse_keyring(text: str) -> Keyring:
    """Parse ``<version>:<secret>`` lines (blank lines and ``#`` comments ignored)."""
    keys: dict = {}
    current = None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        version, sep, secret = line.partition(":")
        version = version.strip()
        secret = secret.strip()
        if not sep and _FERNET_RE.fullmatch(line):
            raise LegacyKeyError(
                f"Invalid master key line {number}: this looks like a legacy Fernet "
                "key. Remove it from the keyring variable (it is only valid in "
                "SRI_EC_LEGACY_MASTER_KEY during the 16.0.1.1.0 migration) and "
                "provide a '<version>:<secret>' keyring."
            )
        if not sep or not _VERSION_RE.fullmatch(version):
            raise KeyringError(
                f"Invalid master key line {number}: use '<version>:<secret>' "
                "(version: letters, digits, '-' or '_')."
            )
        if len(secret) < MIN_SECRET_LENGTH:
            raise KeyringError(
                f"Invalid master key line {number}: the secret needs at least "
                f"{MIN_SECRET_LENGTH} characters."
            )
        if version in keys:
            raise KeyringError(
                f"Invalid master key: version {version} appears more than once."
            )
        keys[version] = secret
        current = version
    if current is None:
        raise KeyringError(
            f"No master key configured. Set {ENV_KEY} or {ENV_KEY_FILE}."
        )
    return Keyring(keys, current)


def _read_key_file(path: str) -> str:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as exc:
        raise KeyringError(
            "Cannot read the master key file: %s" % (exc.strerror or "error")
        ) from None
    try:
        mode = os.fstat(fd).st_mode
        if os.name != "nt" and mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise KeyringError(
                "The master key file must be readable only by its owner "
                "(chmod 0600 or 0400)."
            )
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            return handle.read()
    except UnicodeDecodeError:
        raise KeyringError("The master key file is not valid UTF-8.") from None
    except OSError as exc:
        raise KeyringError(
            "Cannot read the master key file: %s" % (exc.strerror or "error")
        ) from None
    finally:
        if fd >= 0:
            os.close(fd)


def load_keyring(environ: Mapping[str, str] | None = None) -> Keyring:
    """Keyring from ``SRI_EC_MASTER_KEY`` or ``SRI_EC_MASTER_KEY_FILE``."""
    env = os.environ if environ is None else environ
    text = env.get(ENV_KEY, "")
    if not text.strip():
        path = env.get(ENV_KEY_FILE, "")
        if not path.strip():
            raise KeyringError(
                f"No master key configured. Set {ENV_KEY} or {ENV_KEY_FILE}."
            )
        text = _read_key_file(path.strip())
    return parse_keyring(text)


# --- tokens ------------------------------------------------------------------


def _aad(version: str, context: str) -> bytes:
    return _AAD_PREFIX + version.encode("ascii") + b"\x00" + context.encode("utf-8")


def _split(token: str) -> tuple[str, bytes]:
    if not isinstance(token, str):
        raise TokenFormatError("Unrecognized encrypted value.")
    head, sep, body = token.partition("$")
    if not sep or not head.startswith("v") or not _VERSION_RE.fullmatch(head[1:]):
        raise TokenFormatError("Unrecognized encrypted value.")
    try:
        raw = base64.urlsafe_b64decode(body.encode("ascii"))
    except (binascii.Error, ValueError):
        raise TokenFormatError("Unrecognized encrypted value.") from None
    if len(raw) < NONCE_SIZE + TAG_SIZE:
        raise TokenFormatError("Unrecognized encrypted value.")
    return head[1:], raw


def token_version(token: str) -> str:
    """Key version named by ``token`` (no decryption)."""
    return _split(token)[0]


def is_current(token: str, keyring: Keyring | None = None) -> bool:
    ring = keyring or load_keyring()
    return token_version(token) == ring.current_version


def all_current(tokens, keyring: Keyring | None = None) -> bool:
    """True when every non-empty token is under the current key version."""
    ring = keyring or load_keyring()
    return all(is_current(token, ring) for token in tokens if token)


def version_label(*tokens):
    """One display value for the key version of several ciphertexts.

    The shared version when all non-empty tokens agree, ``mixed (1, 2)`` when they do
    not (e.g. only the password was re-entered after a key change), ``False`` when
    there is no token at all.
    """
    versions = sorted({token_version(token) for token in tokens if token})
    if not versions:
        return False
    if len(versions) == 1:
        return versions[0]
    return "mixed ({})".format(", ".join(versions))


def encrypt_bytes(data: bytes, context: str, keyring: Keyring | None = None) -> str:
    ring = keyring or load_keyring()
    version = ring.current_version
    nonce = os.urandom(NONCE_SIZE)
    sealed = ring.aead(version).encrypt(nonce, bytes(data), _aad(version, context))
    return "v{}${}".format(
        version,
        base64.urlsafe_b64encode(nonce + sealed).decode("ascii"),
    )


def decrypt_bytes(token: str, context: str, keyring: Keyring | None = None) -> bytes:
    version, raw = _split(token)
    ring = keyring or load_keyring()
    aead = ring.aead(version)
    try:
        return aead.decrypt(raw[:NONCE_SIZE], raw[NONCE_SIZE:], _aad(version, context))
    except InvalidTag:
        raise DecryptionError(
            "The value cannot be decrypted: wrong master key, wrong context or "
            "tampered data."
        ) from None


def encrypt(
    plaintext: str | bytes, context: str, keyring: Keyring | None = None
) -> str:
    data = plaintext.encode("utf-8") if isinstance(plaintext, str) else plaintext
    return encrypt_bytes(data, context, keyring)


def decrypt(token: str, context: str, keyring: Keyring | None = None) -> str:
    try:
        return decrypt_bytes(token, context, keyring).decode("utf-8")
    except UnicodeDecodeError:
        raise DecryptionError("The decrypted value is not text.") from None


def rotate(token: str, context: str, keyring: Keyring | None = None) -> str:
    """Re-encrypt ``token`` under the current key version (same context)."""
    ring = keyring or load_keyring()
    return encrypt_bytes(decrypt_bytes(token, context, ring), context, ring)


def build_context(model: str, db_uuid: str, record_id, field: str = "") -> str:
    """Associated-data string binding a ciphertext to one record of one database.

    ``:`` is the separator, so it cannot appear inside a component.
    """
    parts = [str(model), str(db_uuid), str(record_id)] + ([field] if field else [])
    if any(":" in part or not part for part in parts):
        raise ValueError("Context components must be non-empty and contain no ':'.")
    return ":".join(parts)
