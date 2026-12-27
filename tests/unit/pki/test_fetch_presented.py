"""Lecture du certificat présenté par un service : `fetch_presented`."""

from pathlib import Path

import pytest

from linuxtools.commands.runner import LinuxCommandExecutor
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


_BLOC = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"
# Ligne d'état de ``s_client -state`` : la clé du service est prouvée.
_PREUVE = "SSL_connect:SSLv3/TLS write finished"
_ETATS = f"depth=0 CN=npm\nSSL_connect:SSLv3/TLS read server hello\n{_PREUVE}\n"
_SORTIE = f"CONNECTED(00000003)\n---\nCertificate chain\n 0 s:CN=npm\n{_BLOC}---\n"


def test_fetch_presented_rend_la_chaine_malgre_le_code_1() -> None:
    # Arrange : un service mTLS montre son certificat puis rompt la connexion
    executor = ScriptedExecutor().on(
        "/usr/bin/openssl", stdout=_SORTIE, stderr=_ETATS, rc=1
    )

    # Act
    pem = fetch_presented("127.0.0.1", 8443, server_name="NPM", executor=executor)

    # Assert
    assert pem == _BLOC.encode()
    (appel,) = executor.calls
    assert appel.argv == (
        "/usr/bin/openssl",
        "s_client",
        "-connect",
        "127.0.0.1:8443",
        "-servername",
        "npm",
        "-showcerts",
        "-state",
        "-cipher",
        "DEFAULT:!kRSA",
    )
    assert appel.stdin == ""
    assert appel.timeout == 10


@pytest.mark.parametrize(
    ("hote", "cible"),
    [("::1", "[::1]:443"), ("FE80::0:1", "[fe80::1]:443"), ("npm", "npm:443")],
)
def test_fetch_presented_ipv6_entre_crochets(hote: str, cible: str) -> None:
    # Arrange
    executor = ScriptedExecutor().on("/usr/bin/openssl", stdout=_SORTIE, stderr=_ETATS)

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


# Nom de certificat hostile : un faux bloc dont les « lignes » sont séparées par
# des caractères que ``str.splitlines`` prendrait pour des fins de ligne.
_CACHE = "-----BEGIN CERTIFICATE-----{0}AAAA{0}-----END CERTIFICATE-----{0}"


@pytest.mark.parametrize(
    "separateur", ["", " ", "\u2028", "\x85"], ids=["rien", "espace", "u2028", "x85"]
)
def test_fetch_presented_ne_rend_que_les_blocs_en_lignes_entieres(
    separateur: str,
) -> None:
    # Arrange
    piege = f" 0 s:O=x{separateur}{_CACHE.format(separateur)}"
    sortie = f"{piege}\n{_BLOC}   i:O={_CACHE.format(separateur)}\n"
    executor = ScriptedExecutor().on("/usr/bin/openssl", stdout=sortie, stderr=_ETATS)

    # Act
    pem = fetch_presented("npm", 443, server_name="npm", executor=executor)

    # Assert
    assert pem == _BLOC.encode()


def test_fetch_presented_sans_bloc_entier_leve_fetch_error() -> None:
    # Arrange : les marqueurs ne sont présents que dans un nom
    sortie = f" 0 s:O={_CACHE.format(' ')}\n"
    executor = ScriptedExecutor().on("/usr/bin/openssl", stdout=sortie)

    # Act / Assert
    with pytest.raises(FetchError, match="aucun certificat reçu"):
        fetch_presented("npm", 443, server_name="npm", executor=executor)


@pytest.mark.parametrize(
    "etats",
    [
        "",
        "SSL_connect:SSLv3/TLS read server certificate\nSSL_connect:error in error\n",
        f"depth=0 O={_PREUVE}\n",
        f"depth=0 O={_PREUVE}",
        f"{_PREUVE} (nom)\n",
        f"depth=0 O=x\u2028{_PREUVE}\n",
        f"depth=0 O=x\x85{_PREUVE}\x85\n",
    ],
    ids=["vide", "erreur", "dans-un-nom", "sans-fin", "suivie", "u2028", "x85"],
)
def test_fetch_presented_sans_preuve_de_la_cle_leve_fetch_error(etats: str) -> None:
    # Arrange : le certificat est montré, la poignée de main ne prouve rien
    executor = ScriptedExecutor().on("/usr/bin/openssl", stdout=_SORTIE, stderr=etats)

    # Act
    with pytest.raises(FetchError) as info:
        fetch_presented("npm", 443, server_name="npm", executor=executor)

    # Assert : rien de la sortie d'openssl dans le message
    assert str(info.value) == (
        "le service n'a pas prouvé posséder la clé de son certificat : npm:443"
    )


def test_fetch_presented_sans_openssl_le_dit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Arrange : aucun programme à cet emplacement
    absent = str(tmp_path / "openssl")
    monkeypatch.setattr("linuxtools.pki.certificate.OPENSSL", absent)

    # Act
    with pytest.raises(FetchError) as info:
        fetch_presented("npm", 443, server_name="npm", executor=LinuxCommandExecutor())

    # Assert
    assert str(info.value) == f"openssl introuvable : {absent}"


def test_fetch_presented_lit_aussi_en_simulation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Arrange : faux openssl et exécuteur en simulation ; la lecture n'écrit rien
    faux = tmp_path / "openssl"
    faux.write_text(f"#!/bin/sh\nprintf '%s' '{_BLOC}'\necho '{_PREUVE}' >&2\n")
    faux.chmod(0o755)
    monkeypatch.setattr("linuxtools.pki.certificate.OPENSSL", str(faux))

    # Act
    pem = fetch_presented(
        "npm", 443, server_name="npm", executor=LinuxCommandExecutor(dry_run=True)
    )

    # Assert
    assert pem == _BLOC.encode()
