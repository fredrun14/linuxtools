"""Module ``pki`` face au vrai ``openssl`` et aux autorités de la machine."""

import contextlib
import os
import select
import socket
import ssl
import subprocess
import threading
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.pki import (
    Authority,
    Expected,
    FetchError,
    Usage,
    check,
    fetch_presented,
)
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


def _enregistrement(type_: int, corps: bytes) -> bytes:
    """Enregistrement TLS 1.2."""
    return bytes([type_]) + b"\x03\x03" + len(corps).to_bytes(2, "big") + corps


def _message(type_: int, corps: bytes) -> bytes:
    """Message de poignée de main."""
    return bytes([type_]) + len(corps).to_bytes(3, "big") + corps


def _rejeu(certificat: Issued, *, signature_fausse: bool) -> bytes:
    """Réponses TLS 1.2 d'un serveur qui montre un certificat sans sa clé."""
    der = certificat.cert.public_bytes(serialization.Encoding.DER)
    liste = len(der).to_bytes(3, "big") + der
    salut = (
        b"\x03\x03"
        + b"R" * 32
        + b"\0"  # version, aléa, session vide
        + b"\xc0\x2b\0"  # ECDHE-ECDSA-AES128-GCM, sans compression
        + b"\0\x05\xff\x01\0\x01\0"  # extension de renégociation
    )
    reponse = _enregistrement(22, _message(2, salut)) + _enregistrement(
        22, _message(11, len(liste).to_bytes(3, "big") + liste)
    )
    if signature_fausse:
        point = certificat.cert.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        echange = (
            b"\x03\0\x17"
            + bytes([len(point)])
            + point  # courbe P-256
            + b"\x04\x03\0\x08\x30\x06\x02\x01\x01\x02\x01\x01"
        )
        reponse += _enregistrement(22, _message(12, echange))
        reponse += _enregistrement(22, _message(14, b""))
    return reponse


def _rejeu_rsa(racine: Issued) -> bytes:
    """Échange de clé RSA : le service n'a rien à signer, il montre et attend."""
    cle = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nom = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "npm")])
    der = (
        x509.CertificateBuilder()
        .subject_name(nom)
        .issuer_name(racine.cert.subject)
        .public_key(cle.public_key())
        .serial_number(9)
        .not_valid_before(_DEBUT)
        .not_valid_after(_FIN)
        .sign(racine.key, hashes.SHA256())
        .public_bytes(serialization.Encoding.DER)
    )
    liste = len(der).to_bytes(3, "big") + der
    # TLS_RSA_WITH_AES_128_GCM_SHA256, extension de renégociation
    salut = b"\x03\x03" + b"R" * 32 + b"\0\0\x9c\0\0\x05\xff\x01\0\x01\0"
    return (
        _enregistrement(22, _message(2, salut))
        + _enregistrement(22, _message(11, len(liste).to_bytes(3, "big") + liste))
        + _enregistrement(22, _message(14, b""))
    )


@contextlib.contextmanager
def _imposteur(reponse: bytes) -> Iterator[int]:
    """Serveur brut sur 127.0.0.1 : envoie ``reponse``, attend la suite, ferme."""
    with socket.socket() as ecoute:
        ecoute.bind(("127.0.0.1", 0))
        ecoute.listen()
        ecoute.settimeout(10)

        def repondre() -> None:
            client, _ = ecoute.accept()
            with client:
                client.settimeout(2)
                client.recv(9000)
                client.sendall(reponse)
                with contextlib.suppress(OSError):
                    client.shutdown(socket.SHUT_WR)
                    client.recv(9000)

        fil = threading.Thread(target=repondre, daemon=True)
        fil.start()
        try:
            yield ecoute.getsockname()[1]
        finally:
            fil.join(10)


@_AVEC_OPENSSL
@pytest.mark.parametrize(
    ("attaque", "refus"),
    [
        ("coupé", "prouvé"),
        ("signature", "prouvé"),
        # L'échange de clé RSA n'est pas proposé : refusé avant le certificat.
        ("échange RSA", "aucun certificat reçu"),
    ],
)
def test_fetch_presented_refuse_un_certificat_rejoue_sans_sa_cle(
    pki: Pki, attaque: str, refus: str
) -> None:
    # Arrange : un certificat public, montré par un service sans sa clé
    if attaque == "échange RSA":
        reponse = _rejeu_rsa(pki.racine)
    else:
        reponse = _rejeu(pki.feuille, signature_fausse=attaque == "signature")

    # Act / Assert
    with _imposteur(reponse) as port, pytest.raises(FetchError, match=refus):
        _lire(port)


@contextlib.contextmanager
def _bavard(dossier: Path, presente: Issued, donnees: bytes) -> Iterator[int]:
    """Serveur TLS 1.2 qui prouve sa clé, puis envoie ``donnees`` avec ``Finished``."""
    (dossier / "cert.pem").write_bytes(presente.pem)
    (dossier / "cle.pem").write_bytes(presente.key_pem)
    contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexte.maximum_version = ssl.TLSVersion.TLSv1_2
    contexte.load_cert_chain(dossier / "cert.pem", dossier / "cle.pem")
    with socket.socket() as ecoute:
        ecoute.bind(("127.0.0.1", 0))
        ecoute.listen()
        ecoute.settimeout(10)

        def repondre() -> None:
            client, _ = ecoute.accept()
            with client:
                client.settimeout(10)
                entree, sortie = ssl.MemoryBIO(), ssl.MemoryBIO()
                tls = contexte.wrap_bio(entree, sortie, server_side=True)
                while True:
                    try:
                        tls.do_handshake()
                        break
                    except ssl.SSLWantReadError:
                        client.sendall(sortie.read())
                        entree.write(client.recv(9000))
                # Le dernier message de la poignée attend encore dans ``sortie`` :
                # il part avec les données, que ``s_client`` lit donc sûrement.
                tls.write(donnees)
                client.sendall(sortie.read())
                with contextlib.suppress(OSError):
                    client.recv(9000)

        fil = threading.Thread(target=repondre, daemon=True)
        fil.start()
        try:
            yield ecoute.getsockname()[1]
        finally:
            fil.join(10)


@_AVEC_OPENSSL
def test_fetch_presented_juge_le_service_et_non_ses_donnees(
    tmp_path: Path, pki: Pki
) -> None:
    # Arrange : le service a sa propre clé, puis envoie le certificat d'un autre
    propre = make_leaf(
        make_ca("Attaquant", not_before=_DEBUT, not_after=_FIN),
        "attaquant",
        not_before=_DEBUT,
        not_after=_FIN,
    )

    # Act
    with _bavard(tmp_path, propre, pki.feuille.pem) as port:
        pem = _lire(port)

    # Assert : le certificat envoyé est bien arrivé, mais après le sien
    assert x509.load_pem_x509_certificates(pem) == [propre.cert, pki.feuille.cert]
    assert not check(pem, pki.attendu).accepted
