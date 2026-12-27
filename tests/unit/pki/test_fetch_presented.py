"""Lecture du certificat présenté par un service : `fetch_presented`."""

import pytest

from linuxtools.pki import FetchError, fetch_presented
from tests.unit.scripted_executor import Call, ScriptedExecutor


@pytest.mark.parametrize(
    ("hote", "port", "nom"),
    [
        ("-help", 443, "npm"),
        ("a;b", 443, "npm"),
        ("", 443, "npm"),
        ("fe80::1%x]:25", 443, "npm"),
        ("npm", 0, "npm"),
        ("npm", -1, "npm"),
        ("npm", 65536, "npm"),
        ("npm", 443, "-help"),
        ("npm", 443, "*.x.fr"),
    ],
)
def test_fetch_presented_refuse_un_hote_ou_un_port_invalide(
    hote: str, port: int, nom: str
) -> None:
    # Arrange : toute commande lancée ferait échouer le double
    executor = ScriptedExecutor()

    # Act / Assert
    with pytest.raises(ValueError, match="invalide"):
        fetch_presented(hote, port, server_name=nom, executor=executor)
    assert executor.calls == []


_SORTIE = (
    "CONNECTED(00000003)\n---\nCertificate chain\n 0 s:CN=npm\n"
    "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"
)


def test_fetch_presented_rend_la_chaine_malgre_le_code_1() -> None:
    # Arrange : un service mTLS montre son certificat puis rompt la connexion
    executor = ScriptedExecutor().on("/usr/bin/openssl", stdout=_SORTIE, rc=1)

    # Act
    pem = fetch_presented("127.0.0.1", 8443, server_name="NPM", executor=executor)

    # Assert
    assert pem == _SORTIE.encode()
    (appel,) = executor.calls
    assert appel.argv == (
        "/usr/bin/openssl",
        "s_client",
        "-connect",
        "127.0.0.1:8443",
        "-servername",
        "npm",
        "-showcerts",
    )
    assert appel.stdin == ""
    assert appel.timeout == 10


@pytest.mark.parametrize(
    ("hote", "cible"),
    [("::1", "[::1]:443"), ("FE80::0:1", "[fe80::1]:443"), ("npm", "npm:443")],
)
def test_fetch_presented_ipv6_entre_crochets(hote: str, cible: str) -> None:
    # Arrange
    executor = ScriptedExecutor().on("/usr/bin/openssl", stdout=_SORTIE)

    # Act
    fetch_presented(hote, 443, server_name="npm", executor=executor)

    # Assert
    assert executor.calls[0].argv[2:4] == ("-connect", cible)


@pytest.mark.parametrize("sortie", ["", "CONNECTED(00000003)\nsecret-du-service\n"])
def test_fetch_presented_sans_certificat_leve_fetch_error(sortie: str) -> None:
    # Arrange
    executor = ScriptedExecutor().on(
        "/usr/bin/openssl", stdout=sortie, stderr="secret-d-openssl", rc=1
    )

    # Act
    with pytest.raises(FetchError) as info:
        fetch_presented("npm", 443, server_name="npm", executor=executor)

    # Assert : rien de la sortie d'openssl dans le message
    assert str(info.value) == "aucun certificat reçu de npm:443"


def test_fetch_presented_sortie_non_utf8_leve_fetch_error() -> None:
    # Arrange
    def illisible(_call: Call) -> None:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "octet invalide")

    executor = ScriptedExecutor().on("/usr/bin/openssl", handler=illisible)

    # Act
    with pytest.raises(FetchError) as info:
        fetch_presented("npm", 443, server_name="npm", executor=executor)

    # Assert
    assert str(info.value) == "aucun certificat reçu de npm:443"
    assert isinstance(info.value.__cause__, UnicodeDecodeError)
