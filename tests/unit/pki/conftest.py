"""Fabrique de certificats jetables, en mémoire (clés EC P-256)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

# Instant des contrôles : fixe, pour des dates écrites à la main dans les tests.
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
CLIENT = ExtendedKeyUsageOID.CLIENT_AUTH
SERVER = ExtendedKeyUsageOID.SERVER_AUTH


@dataclass(frozen=True)
class Issued:
    """Certificat émis et sa clé privée."""

    cert: x509.Certificate
    key: ec.EllipticCurvePrivateKey

    @property
    def pem(self) -> bytes:
        return self.cert.public_bytes(serialization.Encoding.PEM)

    @property
    def key_pem(self) -> bytes:
        return self.key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )


def _subject(cns: Sequence[str]) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn) for cn in cns])


def _build(
    subject: x509.Name,
    issuer: Issued | None,
    extensions: Sequence[tuple[x509.ExtensionType, bool]],
    not_before: datetime,
    not_after: datetime,
) -> Issued:
    key = ec.generate_private_key(ec.SECP256R1())
    signer = issuer.key if issuer else key
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer.cert.subject if issuer else subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(not_after)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
            critical=False,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()),
            critical=False,
        )
    )
    for extension, critical in extensions:
        builder = builder.add_extension(extension, critical=critical)
    return Issued(builder.sign(signer, hashes.SHA256()), key)


def make_ca(
    cn: str = "Racine de test",
    *,
    issuer: Issued | None = None,
    usages: Sequence[x509.ObjectIdentifier] | None = None,
    not_before: datetime = NOW - timedelta(days=3650),
    not_after: datetime = NOW + timedelta(days=3650),
    ca: bool = True,
    path_length: int | None = None,
    key_cert_sign: bool = True,
    extra: Sequence[tuple[x509.ExtensionType, bool]] = (),
) -> Issued:
    """CA racine (sans ``issuer``) ou intermédiaire."""
    extensions: list[tuple[x509.ExtensionType, bool]] = [
        (x509.BasicConstraints(ca=ca, path_length=path_length), True),
        *extra,
        (
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=key_cert_sign,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            True,
        ),
    ]
    if usages is not None:
        extensions.append((x509.ExtendedKeyUsage(usages), False))
    return _build(_subject([cn]), issuer, extensions, not_before, not_after)


def make_leaf(
    issuer: Issued,
    cn: str | None = "npm",
    *,
    cns: Sequence[str] | None = None,
    names: Sequence[x509.GeneralName] | None = None,
    usages: Sequence[x509.ObjectIdentifier] | None = (SERVER,),
    not_before: datetime = NOW - timedelta(days=10),
    not_after: datetime = NOW + timedelta(days=10),
    extra: Sequence[tuple[x509.ExtensionType, bool]] = (),
) -> Issued:
    """Certificat de composant ; par défaut un seul nom DNS égal au ``CN``."""
    if cns is None:
        cns = [] if cn is None else [cn]
    if names is None:
        names = [x509.DNSName(item) for item in cns]
    extensions: list[tuple[x509.ExtensionType, bool]] = [
        (x509.BasicConstraints(ca=False, path_length=None), True),
        *extra,
    ]
    if names:
        extensions.append((x509.SubjectAlternativeName(names), False))
    if usages is not None:
        extensions.append((x509.ExtendedKeyUsage(usages), False))
    return _build(_subject(cns), issuer, extensions, not_before, not_after)


def make_bare(cn: str = "sans extension") -> Issued:
    """Certificat auto-signé sans ``BasicConstraints``."""
    return _build(
        _subject([cn]), None, [], NOW - timedelta(days=10), NOW + timedelta(days=10)
    )


@pytest.fixture(scope="session")
def root() -> Issued:
    """Racine privée partagée."""
    return make_ca()
