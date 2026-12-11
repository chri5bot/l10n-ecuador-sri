"""Throwaway CA, leaf certificates and .p12 bundles generated at test time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

PASSWORD = "s3cret-Pässword"
NOW = datetime(2026, 10, 12, 12, 0, tzinfo=timezone.utc)
RUC = "1799000012001"


def rsa_key(bits: int = 2048):
    return rsa.generate_private_key(public_exponent=65537, key_size=bits)


@dataclass
class Pki:
    ca_key: object
    ca_cert: x509.Certificate

    @classmethod
    def create(cls) -> Pki:
        key = rsa_key()
        name = x509.Name(
            [
                x509.NameAttribute(NameOID.COUNTRY_NAME, "EC"),
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ENTIDAD DE PRUEBA"),
                x509.NameAttribute(NameOID.COMMON_NAME, "AC DE PRUEBA"),
            ]
        )
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(1)
            .not_valid_before(NOW - timedelta(days=3650))
            .not_valid_after(NOW + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(key, hashes.SHA256())
        )
        return cls(key, cert)

    def leaf(
        self,
        *,
        key=None,
        common_name: str = "JUAN PEREZ",
        serial_number: str | None = RUC,
        organizational_unit: str | None = None,
        not_before: datetime | None = None,
        not_after: datetime | None = None,
        key_usage: x509.KeyUsage | None | str = "default",
        serial: int = 1312833444,
    ) -> tuple[object, x509.Certificate]:
        key = key or rsa_key()
        attrs = [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "EC"),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        ]
        if serial_number:
            attrs.append(x509.NameAttribute(NameOID.SERIAL_NUMBER, serial_number))
        if organizational_unit:
            attrs.append(
                x509.NameAttribute(
                    NameOID.ORGANIZATIONAL_UNIT_NAME, organizational_unit
                )
            )
        builder = (
            x509.CertificateBuilder()
            .subject_name(x509.Name(attrs))
            .issuer_name(self.ca_cert.subject)
            .public_key(key.public_key())
            .serial_number(serial)
            .not_valid_before(not_before or NOW - timedelta(days=30))
            .not_valid_after(not_after or NOW + timedelta(days=335))
        )
        if key_usage == "default":
            key_usage = usage(digital_signature=True, content_commitment=True)
        if key_usage is not None:
            builder = builder.add_extension(key_usage, True)
        return key, builder.sign(self.ca_key, hashes.SHA256())


def usage(**flags) -> x509.KeyUsage:
    names = (
        "digital_signature",
        "content_commitment",
        "key_encipherment",
        "data_encipherment",
        "key_agreement",
        "key_cert_sign",
        "crl_sign",
        "encipher_only",
        "decipher_only",
    )
    return x509.KeyUsage(**{n: flags.get(n, False) for n in names})


def p12(key, cert, chain=(), password: str | None = PASSWORD) -> bytes:
    encryption = (
        serialization.BestAvailableEncryption(password.encode())
        if password
        else serialization.NoEncryption()
    )
    return pkcs12.serialize_key_and_certificates(
        b"firma", key, cert, list(chain) or None, encryption
    )


def ec_key():
    return ec.generate_private_key(ec.SECP256R1())


def legacy_p12(key, cert, password: str = PASSWORD) -> bytes | None:
    """A .p12 using the legacy RC2-40 / 3DES encryption many Ecuadorian CAs still
    issue. Needs the ``openssl`` binary; returns None when it cannot build one."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    if shutil.which("openssl") is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "key.pem").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        (root / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        done = subprocess.run(
            [
                "openssl", "pkcs12", "-export", "-legacy",
                "-certpbe", "PBE-SHA1-RC2-40", "-keypbe", "PBE-SHA1-3DES",
                "-inkey", str(root / "key.pem"), "-in", str(root / "cert.pem"),
                "-out", str(root / "out.p12"), "-passout", "env:P12_PASS",
            ],
            env={"P12_PASS": password, "PATH": "/usr/bin:/bin"},
            capture_output=True,
        )  # fmt: skip
        if done.returncode != 0:
            return None
        return (root / "out.p12").read_bytes()
