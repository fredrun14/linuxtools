"""Certificats jetables en mémoire (clés EC P-256) et aides partagées des tests."""

import base64
import json
import os
import pwd
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from linuxtools.commands.base import CommandExecutor, CommandResult
from linuxtools.pki.step import Token

# Instant des contrôles : fixe, pour des dates écrites à la main dans les tests.
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
CLIENT = ExtendedKeyUsageOID.CLIENT_AUTH
SERVER = ExtendedKeyUsageOID.SERVER_AUTH

# Compte courant : le seul qu'un test sans root peut servir.
MOI = pwd.getpwuid(os.geteuid()).pw_name
WEEK = timedelta(hours=168)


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
    key: ec.EllipticCurvePrivateKey | None = None,
) -> Issued:
    key = key or ec.generate_private_key(ec.SECP256R1())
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
    key: ec.EllipticCurvePrivateKey | None = None,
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
    return _build(_subject(cns), issuer, extensions, not_before, not_after, key)


def make_bare(cn: str = "sans extension") -> Issued:
    """Certificat auto-signé sans ``BasicConstraints``."""
    return _build(
        _subject([cn]), None, [], NOW - timedelta(days=10), NOW + timedelta(days=10)
    )


@pytest.fixture(scope="session")
def root() -> Issued:
    """Racine privée partagée."""
    return make_ca()


def _folder(path: Path) -> Path:
    """Dossier protégé : droits posés à la main, l'umask du poste n'y joue pas."""
    path.mkdir()
    path.chmod(0o755)
    return path


def _write(path: Path, content: bytes, mode: int = 0o644) -> Path:
    path.write_bytes(content)
    path.chmod(mode)
    return path


def _settings(site: Path, **changes: str | None) -> str:
    """TOML d'un composant ; valeurs écrites en TOML, ``None`` retire la clé."""
    values: dict[str, str | None] = {
        "name": '"npm"',
        "pem": f'"{site}/npm/npm.pem"',
        "owner": f'"{MOI}"',
        "ca_url": '"https://ca.lan:9000"',
        "root": f'"{site}/ca/root.pem"',
    }
    values.update(changes)
    return "".join(f"{k} = {v}\n" for k, v in values.items() if v is not None)


def _toml(site: Path, content: str | None = None) -> Path:
    text = _settings(site) if content is None else content
    return _write(site / "conf" / "npm.toml", text.encode())


class FakeStep(CommandExecutor):
    """Écrit la paire comme ``step`` et retient les commandes lancées."""

    def __init__(
        self,
        issued: Issued,
        *,
        key: bytes | None = None,
        chain: bytes | None = None,
        code: int = 0,
        stderr: str = "",
        reload_code: int = 0,
        reload_stderr: str = "",
    ) -> None:
        self.reload_code, self.reload_stderr = reload_code, reload_stderr
        self.reloads: list[tuple[list[str], str | None, int | None]] = []
        self.key = issued.key_pem if key is None else key
        self.chain = issued.pem if chain is None else chain
        self.code, self.stderr = code, stderr
        self.commands: list[list[str]] = []
        self.presented: tuple[bytes, bytes] | None = None

    @property
    def verbs(self) -> list[str]:
        """Sous-commandes ``step ca`` lancées."""
        return [c[6] for c in self.commands if c[0] == "/usr/bin/env"]

    def run(
        self,
        command: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout: int | None = None,
        *,
        probe: bool = False,
        stdin: str | None = None,
    ) -> CommandResult:
        self.commands.append(command)
        if command[0] != "/usr/bin/env":
            self.reloads.append((command, stdin, timeout))
            code = self.reload_code
            stderr = self.reload_stderr
            return CommandResult(tuple(command), code, "", stderr, code == 0, 0.0)
        outputs: list[str] = []
        if command[6] == "certificate":
            outputs = command[8:10]
        elif command[6] == "rekey":
            self.presented = (
                Path(command[7]).read_bytes(),
                Path(command[8]).read_bytes(),
            )
            outputs = [
                command[command.index(option) + 1]
                for option in ("--out-cert", "--out-key")
            ]
        if not self.code and outputs:
            Path(outputs[0]).write_bytes(self.chain)
            Path(outputs[1]).write_bytes(self.key)
        return CommandResult(
            tuple(command), self.code, "", self.stderr, self.code == 0, 0.0
        )

    def run_streaming(
        self,
        command: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout: int | None = None,
        *,
        merge_stderr: bool = False,
    ) -> CommandResult:
        raise NotImplementedError


def _leaf(
    root: Issued,
    cn: str = "npm",
    *,
    age: timedelta = timedelta(minutes=1),
    lifetime: timedelta = WEEK,
    usages: tuple[object, ...] = (CLIENT,),
) -> Issued:
    """Certificat de composant émis il y a ``age``, valide ``lifetime``."""
    start = datetime.now(UTC).replace(microsecond=0) - age
    return make_leaf(
        root,
        cn,
        usages=usages,  # type: ignore[arg-type]
        not_before=start,
        not_after=start + lifetime,
    )


def _token(root: Issued, name: str = "npm") -> Token:
    """Jeton factice désignant la racine donnée."""
    claims = {
        "sub": name,
        "sans": [name],
        "sha": root.cert.fingerprint(hashes.SHA256()).hex(),
    }
    # En-tête d'un vrai jeton de ``step``. Des parties longues : les tests cherchent
    # chacune dans les sorties, et une courte (« e30 » pour ``{}``) peut figurer par
    # hasard dans une série de certificat.
    header = b'{"alg":"ES256","typ":"JWT"}'
    parts = (header, json.dumps(claims).encode(), b"signature-factice")
    text = ".".join(base64.urlsafe_b64encode(p).rstrip(b"=").decode() for p in parts)
    return Token.parse(text, name)
