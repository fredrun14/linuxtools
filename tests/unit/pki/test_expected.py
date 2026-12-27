"""Description de l'attendu : `Expected` et `Authority`."""

import re
from pathlib import Path

import pytest

from linuxtools.pki import Authority, AuthorityError, Expected, Usage

from .conftest import Issued, make_bare, make_ca, make_leaf


@pytest.mark.parametrize(
    "nom",
    [
        "",
        "*.ricfasohel.fr",
        "-x",
        "x-",
        "a b",
        "a..b",
        ".a",
        "a.",
        "a_b",
        "a\n",
        "é.fr",
        "\u212a.fr",  # signe Kelvin : « k » une fois mis en minuscules
        "a" * 64,
        ".".join(["a" * 63] * 4),  # 255 caractères
    ],
)
def test_expected_refuse_un_nom_invalide(root: Issued, nom: str) -> None:
    # Arrange
    autorite = Authority("test", (root.cert,))

    # Act / Assert
    with pytest.raises(ValueError, match="nom"):
        Expected(nom, Usage.SERVER, autorite)


@pytest.mark.parametrize(
    ("nom", "attendu"),
    [("npm", "npm"), ("LLM.RicFasohel.FR", "llm.ricfasohel.fr")],
)
def test_expected_met_le_nom_en_minuscules(
    root: Issued, nom: str, attendu: str
) -> None:
    # Act
    expected = Expected(nom, Usage.CLIENT, Authority("test", (root.cert,)))

    # Assert
    assert expected.name == attendu


def _fichier(tmp_path: Path, contenu: bytes | None) -> Path:
    chemin = tmp_path / "racine.pem"
    if contenu is not None:
        chemin.write_bytes(contenu)
    return chemin


@pytest.mark.parametrize(
    "cas", ["absente", "vide", "deux", "certificat simple", "sans contraintes"]
)
def test_private_refuse_une_racine_invalide(
    tmp_path: Path, root: Issued, cas: str
) -> None:
    # Arrange
    contenus = {
        "absente": None,
        "vide": b"",
        "deux": root.pem + make_ca("autre").pem,
        "certificat simple": make_leaf(root).pem,
        "sans contraintes": make_bare().pem,
    }
    chemin = _fichier(tmp_path, contenus[cas])

    # Act / Assert
    with pytest.raises(AuthorityError, match=re.escape(str(chemin))):
        Authority.private(chemin)


def test_private_libelle_nomme_la_ca_sans_caractere_de_controle(
    tmp_path: Path,
) -> None:
    # Arrange
    chemin = _fichier(tmp_path, make_ca("CA \x1b[2J maison").pem)

    # Act
    autorite = Authority.private(chemin)

    # Assert
    assert autorite.label == "CA privée « CN=CA ?[2J maison »"
    assert len(autorite.roots) == 1


def test_public_lit_le_premier_fichier_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange
    premier, second = tmp_path / "premier.crt", tmp_path / "second.crt"
    attendu = make_ca("premier présent")
    premier.write_bytes(attendu.pem)
    second.write_bytes(make_ca("second").pem)
    monkeypatch.setattr(
        "linuxtools.pki.certificate.PUBLIC_BUNDLES",
        (tmp_path / "absent.crt", premier, second),
    )

    # Act
    autorite = Authority.public()

    # Assert
    assert autorite.label == "autorités publiques"
    assert autorite.roots == (attendu.cert,)


@pytest.mark.parametrize("contenu", [None, b"", b"pas un certificat"])
def test_public_sans_fichier_leve_authority_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contenu: bytes | None
) -> None:
    # Arrange : aucun fichier, ou un fichier inexploitable
    chemin = _fichier(tmp_path, contenu)
    monkeypatch.setattr("linuxtools.pki.certificate.PUBLIC_BUNDLES", (chemin,))

    # Act / Assert
    with pytest.raises(AuthorityError):
        Authority.public()
