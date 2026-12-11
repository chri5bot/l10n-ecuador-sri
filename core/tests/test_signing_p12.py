from datetime import timedelta

import pytest
from cryptography.hazmat.primitives.serialization import pkcs12

import certs
from sri_ec.signing import (
    CertificateError,
    InvalidP12Error,
    SigningError,
    SigningWarning,
    load_p12,
)
from sri_ec.signing import p12 as p12_module

NOW = certs.NOW


@pytest.fixture(scope="module")
def pki():
    return certs.Pki.create()


@pytest.fixture(scope="module")
def key_and_cert(pki):
    return pki.leaf()


def load(data, password=certs.PASSWORD, **kw):
    kw.setdefault("now", NOW)
    return load_p12(data, password, **kw)


class TestLegacyEncryption:
    def test_opens_a_p12_encrypted_with_rc2_and_3des(self, key_and_cert):
        key, cert = key_and_cert
        data = certs.legacy_p12(key, cert)
        if data is None:
            pytest.skip("openssl with the legacy provider is not available")
        identity = load(data)
        assert identity.certificate == cert
        assert identity.ruc == certs.RUC


class TestLoad:
    def test_loads_key_certificate_and_chain(self, pki, key_and_cert):
        key, cert = key_and_cert
        identity = load(certs.p12(key, cert, [pki.ca_cert]))
        assert identity.certificate == cert
        assert identity.chain == (pki.ca_cert,)
        assert identity.private_key.public_key().public_numbers() == (
            key.public_key().public_numbers()
        )
        assert identity.serial_number == 1312833444
        assert identity.not_after == cert.not_valid_after_utc
        assert "CN=JUAN PEREZ" in identity.subject
        assert identity.issuer.startswith("CN=AC DE PRUEBA")

    def test_extracts_ruc_from_the_subject_serial_number(self, key_and_cert):
        identity = load(certs.p12(*key_and_cert))
        assert identity.ruc == certs.RUC
        assert identity.warnings == ()

    def test_extracts_ruc_from_other_subject_attributes(self, pki):
        key, cert = pki.leaf(
            serial_number=None, common_name="ACME S.A. RUC 1799000012001"
        )
        assert load(certs.p12(key, cert)).ruc == "1799000012001"
        key, cert = pki.leaf(serial_number=None, organizational_unit="1799000012001")
        assert load(certs.p12(key, cert)).ruc == "1799000012001"

    def test_accepts_a_cedula_as_identification(self, pki):
        key, cert = pki.leaf(serial_number="1700000019")
        assert load(certs.p12(key, cert)).ruc == "1700000019"

    def test_missing_ruc_warns_but_loads(self, pki):
        key, cert = pki.leaf(serial_number=None)
        with pytest.warns(SigningWarning, match="RUC"):
            identity = load(certs.p12(key, cert))
        assert identity.ruc is None
        assert any("RUC" in w for w in identity.warnings)

    def test_password_may_be_empty(self, pki):
        key, cert = pki.leaf()
        assert load(certs.p12(key, cert, password=None), "").subject

    def test_repr_redacts_secrets(self, key_and_cert):
        identity = load(certs.p12(*key_and_cert))
        text = repr(identity) + str(identity)
        assert "PRIVATE" not in text
        assert certs.PASSWORD not in text
        assert "redacted" in text
        assert "JUAN PEREZ" in text


class TestInvalidBundles:
    def test_wrong_password(self, key_and_cert):
        data = certs.p12(*key_and_cert)
        with pytest.raises(InvalidP12Error, match="password") as err:
            load(data, "not-the-password")
        assert "not-the-password" not in str(err.value)

    def test_not_a_p12(self):
        with pytest.raises(InvalidP12Error):
            load(b"definitely not a p12")

    def test_without_private_key(self, key_and_cert):
        _, cert = key_and_cert
        data = pkcs12.serialize_key_and_certificates(
            None, None, cert, None, pkcs12.serialization.NoEncryption()
        )
        with pytest.raises(InvalidP12Error, match="private key"):
            load(data, "")

    def test_non_rsa_key(self, pki):
        key = certs.ec_key()
        _, cert = pki.leaf(key=key)
        with pytest.raises(CertificateError, match="RSA"):
            load(certs.p12(key, cert))

    def test_short_rsa_key_warns(self, pki):
        key = certs.rsa_key(1024)
        _, cert = pki.leaf(key=key)
        with pytest.warns(SigningWarning, match="2048"):
            identity = load(certs.p12(key, cert))
        assert any("2048" in w for w in identity.warnings)

    def test_errors_share_a_base_class(self):
        assert issubclass(InvalidP12Error, SigningError)
        assert issubclass(CertificateError, SigningError)
        assert issubclass(SigningError, ValueError)


class TestCertificateChecks:
    def test_expired(self, pki):
        key, cert = pki.leaf(
            not_before=NOW - timedelta(days=400), not_after=NOW - timedelta(days=1)
        )
        with pytest.raises(CertificateError, match="expired"):
            load(certs.p12(key, cert))

    def test_not_yet_valid(self, pki):
        key, cert = pki.leaf(not_before=NOW + timedelta(days=1))
        with pytest.raises(CertificateError, match="not valid before"):
            load(certs.p12(key, cert))

    def test_clock_defaults_to_the_present(self, pki, monkeypatch):
        key, cert = pki.leaf()
        monkeypatch.setattr(p12_module, "_utcnow", lambda: NOW + timedelta(days=999))
        with pytest.raises(CertificateError, match="expired"):
            load_p12(certs.p12(key, cert), certs.PASSWORD)

    @pytest.mark.parametrize(
        "flags",
        [{"digital_signature": True}, {"content_commitment": True}],
    )
    def test_signing_key_usages_are_accepted(self, pki, flags):
        key, cert = pki.leaf(key_usage=certs.usage(**flags))
        assert load(certs.p12(key, cert)).certificate == cert

    def test_missing_key_usage_extension_is_accepted(self, pki):
        key, cert = pki.leaf(key_usage=None)
        assert load(certs.p12(key, cert)).certificate == cert

    def test_encryption_only_certificate_is_rejected(self, pki):
        key, cert = pki.leaf(key_usage=certs.usage(key_encipherment=True))
        with pytest.raises(CertificateError, match="digitalSignature"):
            load(certs.p12(key, cert))
