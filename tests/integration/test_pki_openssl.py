"""Module ``pki`` face au vrai ``openssl`` et aux autorités de la machine."""

import contextlib
import os
import select
import subprocess
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.pki import Authority, Expected, Usage, check, fetch_presented
from linuxtools.pki.certificate import OPENSSL, PUBLIC_BUNDLES
from tests.unit.pki.conftest import Issued, make_ca, make_leaf

pytestmark = pytest.mark.integration


def test_public_charge_les_autorites_de_la_machine() -> None:
    # Arrange
    assert any(path.is_file() for path in PUBLIC_BUNDLES)

    # Act : toute alerte devient une erreur
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        autorite = Authority.public()

    # Assert
    assert len(autorite.roots) > 10


_DEBUT = datetime.now(UTC) - timedelta(days=1)
_FIN = _DEBUT + timedelta(days=2)


@dataclass(frozen=True)
class Pki:
    """Racine jetable et certificat serveur ``npm`` légitime."""

    racine: Issued
    feuille: Issued

    @property
    def attendu(self) -> Expected:
        return Expected("npm", Usage.SERVER, Authority("test", (self.racine.cert,)))


@pytest.fixture
def pki() -> Pki:
    racine = make_ca(not_before=_DEBUT, not_after=_FIN)
    return Pki(racine, make_leaf(racine, "npm", not_before=_DEBUT, not_after=_FIN))


def _port_annonce(serveur: subprocess.Popen[bytes]) -> int:
    """Port lu dans la ligne ``ACCEPT`` du serveur, 10 s par ligne."""
    assert serveur.stdout is not None
    ligne = b"-"
    while ligne and not ligne.startswith(b"ACCEPT"):
        pret, _, _ = select.select([serveur.stdout], [], [], 10)
        ligne = serveur.stdout.readline() if pret else b""
    assert ligne, "openssl s_server n'écoute pas"
    return int(ligne.rsplit(b":", 1)[1])


@contextlib.contextmanager
def _s_server(dossier: Path, presente: Issued, *options: str) -> Iterator[int]:
    """``openssl s_server`` sur un port libre de 127.0.0.1, arrêté en sortie."""
    (dossier / "cert.pem").write_bytes(presente.pem)
    (dossier / "cle.pem").write_bytes(presente.key_pem)
    commande = [
        OPENSSL,
        "s_server",
        "-accept",
        "127.0.0.1:0",
        "-cert",
        str(dossier / "cert.pem"),
        "-key",
        str(dossier / "cle.pem"),
        *options,
    ]
    # stdin gardé ouvert : ``s_server`` s'arrête à la fin de son entrée.
    with subprocess.Popen(  # noqa: S603 - commande construite par le test
        commande,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,  # ``select`` doit voir tout ce qui reste à lire
    ) as serveur:
        try:
            yield _port_annonce(serveur)
        finally:
            serveur.kill()


def _lire(port: int) -> bytes:
    return fetch_presented(
        "127.0.0.1", port, server_name="npm", executor=LinuxCommandExecutor()
    )


_AVEC_OPENSSL = pytest.mark.skipif(
    not Path(OPENSSL).exists() and not os.environ.get("CI"),
    reason="openssl absent",
)


@_AVEC_OPENSSL
@pytest.mark.parametrize("mtls", [False, True], ids=["tls", "mtls"])
@pytest.mark.parametrize("version", ["-tls1_2", "-tls1_3"])
def test_fetch_presented_serveur_reel_legitime(
    tmp_path: Path, pki: Pki, version: str, mtls: bool
) -> None:
    # Arrange : en mTLS, le serveur exige un certificat client que l'on n'a pas
    options = [version]
    if mtls:
        (tmp_path / "racine.pem").write_bytes(pki.racine.pem)
        options += ["-CAfile", str(tmp_path / "racine.pem"), "-Verify", "1"]

    # Act
    with _s_server(tmp_path, pki.feuille, *options) as port:
        pem = _lire(port)

    # Assert
    assert check(pem, pki.attendu).refusals == ()


@_AVEC_OPENSSL
@pytest.mark.parametrize("champ", ["sujet", "émetteur"])
def test_fetch_presented_ignore_un_certificat_cache_dans_un_nom(
    tmp_path: Path, pki: Pki, champ: str
) -> None:
    # Arrange : le serveur a sa propre clé ; son certificat porte, sur une seule
    # ligne, le certificat public d'un autre service
    victime = pki.feuille.pem.decode().replace("\n", "")
    piege = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, victime)])
    autre = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "attaquant")])
    cle = ec.generate_private_key(ec.SECP256R1())
    certificat = (
        x509.CertificateBuilder()
        .subject_name(piege if champ == "sujet" else autre)
        .issuer_name(piege if champ == "émetteur" else autre)
        .public_key(cle.public_key())
        .serial_number(5)
        .not_valid_before(_DEBUT)
        .not_valid_after(_FIN)
        .sign(cle, hashes.SHA256())
    )

    # Act
    with _s_server(tmp_path, Issued(certificat, cle)) as port:
        pem = _lire(port)

    # Assert : seul le certificat réellement présenté est jugé
    assert x509.load_pem_x509_certificates(pem) == [certificat]
    assert not check(pem, pki.attendu).accepted
