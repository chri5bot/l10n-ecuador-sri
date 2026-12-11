import os
import stat

import pytest

from sri_ec import secrets as sec

SECRET1 = "a" * 40
SECRET2 = "b" * 40
CTX = "l10n_ec.sri.certificate:db-uuid:7"


def ring(*pairs):
    return sec.Keyring(dict(pairs), pairs[-1][0])


def test_roundtrip_and_token_format():
    kr = ring(("1", SECRET1))
    token = sec.encrypt("hunter2", CTX, keyring=kr)
    assert token.startswith("v1$")
    assert "hunter2" not in token
    assert sec.decrypt(token, CTX, keyring=kr) == "hunter2"


def test_nonce_is_random():
    kr = ring(("1", SECRET1))
    assert sec.encrypt("x", CTX, keyring=kr) != sec.encrypt("x", CTX, keyring=kr)


def test_unicode_and_bytes_roundtrip():
    kr = ring(("1", SECRET1))
    assert sec.decrypt(
        sec.encrypt("contraseña ñ", CTX, keyring=kr), CTX, keyring=kr
    ) == ("contraseña ñ")
    blob = bytes(range(256))
    token = sec.encrypt_bytes(blob, CTX, keyring=kr)
    assert sec.decrypt_bytes(token, CTX, keyring=kr) == blob


def test_wrong_key_fails():
    token = sec.encrypt("pw", CTX, keyring=ring(("1", SECRET1)))
    with pytest.raises(sec.DecryptionError):
        sec.decrypt(token, CTX, keyring=ring(("1", SECRET2)))


def test_wrong_context_fails():
    kr = ring(("1", SECRET1))
    token = sec.encrypt("pw", CTX, keyring=kr)
    with pytest.raises(sec.DecryptionError):
        sec.decrypt(token, "l10n_ec.sri.certificate:db-uuid:8", keyring=kr)


def test_tampered_token_fails():
    kr = ring(("1", SECRET1))
    head, _, body = sec.encrypt("pw", CTX, keyring=kr).partition("$")
    flipped = body[:-2] + ("AA" if body[-2:] != "AA" else "BB")
    with pytest.raises(sec.DecryptionError):
        sec.decrypt(head + "$" + flipped, CTX, keyring=kr)


@pytest.mark.parametrize(
    "bad", ["", "garbage", "v1", "v1$", "x1$abcd", "v1$!!!", "v1$QQ"]
)
def test_malformed_tokens(bad):
    with pytest.raises(sec.TokenFormatError):
        sec.decrypt(bad, CTX, keyring=ring(("1", SECRET1)))


def test_unknown_version():
    token = sec.encrypt("pw", CTX, keyring=ring(("1", SECRET1)))
    with pytest.raises(sec.UnknownKeyVersionError) as exc:
        sec.decrypt(token, CTX, keyring=ring(("2", SECRET2)))
    assert "1" in str(exc.value)


def test_version_swap_is_detected():
    kr = ring(("1", SECRET1), ("2", SECRET1))  # same secret, different version
    token = sec.encrypt("pw", CTX, keyring=ring(("1", SECRET1)))
    forged = "v2$" + token.partition("$")[2]
    with pytest.raises(sec.DecryptionError):
        sec.decrypt(forged, CTX, keyring=kr)


def test_rotate_reencrypts_with_current_version():
    old = ring(("1", SECRET1))
    token = sec.encrypt("pw", CTX, keyring=old)
    both = ring(("1", SECRET1), ("2", SECRET2))
    rotated = sec.rotate(token, CTX, keyring=both)
    assert rotated.startswith("v2$")
    assert sec.decrypt(rotated, CTX, keyring=ring(("2", SECRET2))) == "pw"
    assert sec.token_version(rotated) == "2"


def test_rotate_keeps_context_binding():
    both = ring(("1", SECRET1), ("2", SECRET2))
    token = sec.encrypt("pw", CTX, keyring=ring(("1", SECRET1)))
    with pytest.raises(sec.DecryptionError):
        sec.rotate(token, "other", keyring=both)


def test_is_current():
    both = ring(("1", SECRET1), ("2", SECRET2))
    token = sec.encrypt("pw", CTX, keyring=ring(("1", SECRET1)))
    assert not sec.is_current(token, keyring=both)
    assert sec.is_current(sec.rotate(token, CTX, keyring=both), keyring=both)


def test_repr_never_shows_key_material():
    kr = ring(("1", SECRET1), ("2", SECRET2))
    text = repr(kr) + str(kr)
    assert SECRET1 not in text and SECRET2 not in text
    assert "current='2'" in text


# --- keyring sources -----------------------------------------------------------


def test_env_keyring_last_line_is_current():
    kr = sec.load_keyring({"SRI_EC_MASTER_KEY": f"1:{SECRET1}\n# old\n2:{SECRET2}\n"})
    assert kr.current_version == "2"
    assert kr.versions == ("1", "2")


def test_secret_may_contain_colons():
    kr = sec.load_keyring({"SRI_EC_MASTER_KEY": "1:" + "x:y" * 20})
    assert kr.current_version == "1"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        SECRET1,
        "1:short",
        "a b:" + SECRET1,
        ":" + SECRET1,
        f"1:{SECRET1}\n1:{SECRET2}",
    ],
)
def test_invalid_keyrings(value):
    with pytest.raises(sec.KeyringError) as exc:
        sec.load_keyring({"SRI_EC_MASTER_KEY": value})
    assert SECRET1 not in str(exc.value)


def test_missing_keyring_names_variables():
    with pytest.raises(sec.KeyringError) as exc:
        sec.load_keyring({})
    assert "SRI_EC_MASTER_KEY" in str(exc.value)


def test_keyring_from_file(tmp_path):
    path = tmp_path / "keys"
    path.write_text(f"1:{SECRET1}\n")
    path.chmod(0o600)
    kr = sec.load_keyring({"SRI_EC_MASTER_KEY_FILE": str(path)})
    assert kr.current_version == "1"


def test_env_wins_over_file(tmp_path):
    path = tmp_path / "keys"
    path.write_text(f"1:{SECRET1}\n")
    path.chmod(0o600)
    kr = sec.load_keyring(
        {
            "SRI_EC_MASTER_KEY": "2:" + SECRET2,
            "SRI_EC_MASTER_KEY_FILE": str(path),
        }
    )
    assert kr.versions == ("2",)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o666])
def test_file_with_loose_permissions_is_refused(tmp_path, mode):
    path = tmp_path / "keys"
    path.write_text(f"1:{SECRET1}\n")
    path.chmod(mode)
    with pytest.raises(sec.KeyringError) as exc:
        sec.load_keyring({"SRI_EC_MASTER_KEY_FILE": str(path)})
    assert "0600" in str(exc.value)
    assert SECRET1 not in str(exc.value)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_0400_file_is_accepted(tmp_path):
    path = tmp_path / "keys"
    path.write_text(f"1:{SECRET1}\n")
    path.chmod(stat.S_IRUSR)
    assert sec.load_keyring({"SRI_EC_MASTER_KEY_FILE": str(path)}).versions == ("1",)


def test_missing_file_is_a_keyring_error(tmp_path):
    with pytest.raises(sec.KeyringError):
        sec.load_keyring({"SRI_EC_MASTER_KEY_FILE": str(tmp_path / "nope")})


def test_default_keyring_reads_process_environment(monkeypatch):
    monkeypatch.delenv("SRI_EC_MASTER_KEY_FILE", raising=False)
    monkeypatch.setenv("SRI_EC_MASTER_KEY", "1:" + SECRET1)
    token = sec.encrypt("pw", CTX)
    assert sec.decrypt(token, CTX) == "pw"


def test_errors_share_a_base_class():
    for cls in (
        sec.KeyringError,
        sec.TokenFormatError,
        sec.UnknownKeyVersionError,
        sec.DecryptionError,
    ):
        assert issubclass(cls, sec.SecretsError)


def test_build_context_is_stable_and_unambiguous():
    assert (
        sec.build_context("l10n_ec.sri.certificate", "uuid-1", 7, "password")
        == "l10n_ec.sri.certificate:uuid-1:7:password"
    )
    assert sec.build_context("m", "u", 1) == "m:u:1"
    assert sec.build_context("m", "u", 1, "p12") != sec.build_context(
        "m", "u", 1, "password"
    )
    with pytest.raises(ValueError):
        sec.build_context("m", "u:v", 1)


def test_parse_keyring_strips_the_secret():
    kr = sec.parse_keyring(f"1: {SECRET1}  \n2:\t{SECRET2}\t")
    token = sec.encrypt("x", CTX, keyring=kr)
    same = sec.parse_keyring(f"1:{SECRET1}\n2:{SECRET2}")
    assert sec.decrypt(token, CTX, keyring=same) == "x"


def test_secret_made_of_whitespace_is_too_short():
    with pytest.raises(sec.KeyringError):
        sec.parse_keyring("1:" + " " * 3 + "a" * 10 + " " * 30)


def test_token_version_with_trailing_newline_is_a_format_error():
    token = "v1\n$" + "A" * 40
    with pytest.raises(sec.TokenFormatError):
        sec.token_version(token)
    with pytest.raises(sec.TokenFormatError):
        sec.decrypt(token, CTX, keyring=ring(("1", SECRET1)))


@pytest.mark.parametrize("version", ["1\n", "", "a b", "é", "x" * 17, "٣"])
def test_keyring_rejects_invalid_version_names(version):
    with pytest.raises(sec.KeyringError):
        sec.Keyring({version: SECRET1}, version)


def test_keyring_rejects_short_secrets_without_leaking_them():
    with pytest.raises(sec.KeyringError) as exc:
        sec.Keyring({"1": "short"}, "1")
    assert "short" not in str(exc.value)


def test_keyring_rejects_non_text_secrets():
    with pytest.raises(sec.KeyringError):
        sec.Keyring({"1": 12345}, "1")


def test_a_bare_fernet_key_gets_an_explicit_error():
    fernet = "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE="
    assert len(fernet) == 44
    with pytest.raises(sec.LegacyKeyError) as exc:
        sec.parse_keyring(fernet)
    assert "Fernet" in str(exc.value)
    assert fernet not in str(exc.value)
    assert isinstance(exc.value, sec.KeyringError)


def test_version_label_is_the_shared_version_or_mixed():
    kr1 = ring(("1", SECRET1))
    kr2 = ring(("1", SECRET1), ("2", SECRET2))
    old = sec.encrypt("a", CTX, keyring=kr1)
    new = sec.encrypt("b", CTX, keyring=kr2)
    assert sec.version_label(old, old) == "1"
    assert sec.version_label(new, False, None) == "2"
    assert sec.version_label(old, new) == "mixed (1, 2)"
    assert sec.version_label(False, None) is False


def test_all_current_needs_every_token_current():
    kr1 = ring(("1", SECRET1))
    kr2 = ring(("1", SECRET1), ("2", SECRET2))
    old = sec.encrypt("a", CTX, keyring=kr1)
    new = sec.encrypt("b", CTX, keyring=kr2)
    assert sec.all_current([new, new], kr2)
    assert not sec.all_current([old, new], kr2)
    assert sec.all_current([new, False], kr2)
    assert sec.all_current([], kr2)
