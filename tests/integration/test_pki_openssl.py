"""Module ``pki`` face au vrai ``openssl`` et aux autorités de la machine."""

import os
import select
import socket
import subprocess
import warnings
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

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


def _attendre_ecoute(serveur: subprocess.Popen[bytes], port: int) -> None:
    """Attend que le serveur annonce son écoute (``ACCEPT``), 10 s par ligne."""
    assert serveur.stdout is not None
    ligne = b"-"
    while ligne and not ligne.startswith(b"ACCEPT"):
        pret, _, _ = select.select([serveur.stdout], [], [], 10)
        ligne = serveur.stdout.readline() if pret else b""
    assert ligne, f"openssl s_server n'écoute pas sur le port {port}"


@pytest.fixture
def serveur_mtls(tmp_path: Path) -> Iterator[tuple[int, Issued]]:
    """``openssl s_server`` sur 127.0.0.1 exigeant un certificat client."""
    maintenant = datetime.now(UTC)
    debut, fin = maintenant - timedelta(days=1), maintenant + timedelta(days=1)
    racine = make_ca(not_before=debut, not_after=fin)
    feuille = make_leaf(racine, "npm", not_before=debut, not_after=fin)
    for nom, contenu in (
        ("racine.pem", racine.pem),
        ("cert.pem", feuille.pem),
        ("cle.pem", feuille.key_pem),
    ):
        (tmp_path / nom).write_bytes(contenu)
    with socket.socket() as libre:
        libre.bind(("127.0.0.1", 0))
        port = libre.getsockname()[1]
    commande = [
        OPENSSL,
        "s_server",
        "-accept",
        f"127.0.0.1:{port}",
        "-cert",
        str(tmp_path / "cert.pem"),
        "-key",
        str(tmp_path / "cle.pem"),
        "-CAfile",
        str(tmp_path / "racine.pem"),
        "-Verify",
        "1",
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
            _attendre_ecoute(serveur, port)
            yield port, racine
        finally:
            serveur.kill()


@pytest.mark.skipif(
    not Path(OPENSSL).exists() and not os.environ.get("CI"),
    reason="openssl absent",
)
def test_fetch_presented_serveur_reel_mtls(
    serveur_mtls: tuple[int, Issued],
) -> None:
    # Arrange
    port, racine = serveur_mtls
    attendu = Expected("npm", Usage.SERVER, Authority("test", (racine.cert,)))

    # Act
    pem = fetch_presented(
        "127.0.0.1", port, server_name="npm", executor=LinuxCommandExecutor()
    )

    # Assert
    assert check(pem, attendu).refusals == ()
