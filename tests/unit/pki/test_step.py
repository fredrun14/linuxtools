"""Jeton d'enrôlement et échanges avec ``step`` (jetons factices, ni CA ni réseau)."""

import base64
import json
import os
from pathlib import Path

import pytest

from linuxtools.pki.exceptions import TokenError
from linuxtools.pki.step import Token

SHA = "ab" * 32


def _b64(data: bytes) -> str:
    """Base64url sans remplissage, comme dans un JWT."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _jwt(payload: bytes) -> str:
    """Jeton factice : en-tête, charge et signature."""
    return f"{_b64(b'{}')}.{_b64(payload)}.{_b64(b'signature-factice')}"


def _claims(**changes: object) -> dict[str, object]:
    """Charge relevée sur ``step`` 0.31.1 ; une valeur ``None`` retire la clé."""
    claims: dict[str, object] = {
        "aud": "https://ca.lan:9000/1.0/sign",
        "exp": 1_800_000_300,
        "iat": 1_800_000_000,
        "iss": "admin",
        "jti": "0f" * 32,
        "nbf": 1_800_000_000,
        "sans": ["npm"],
        "sha": SHA,
        "sub": "npm",
        "user": {},
    }
    claims.update(changes)
    return {key: value for key, value in claims.items() if value is not None}


def _token(**changes: object) -> str:
    return _jwt(json.dumps(_claims(**changes)).encode())


def test_token_accepte_un_jeton_de_step() -> None:
    """La charge d'un jeton de ``step`` donne le nom et l'empreinte de la racine."""
    # Arrange : saut de ligne final, comme dans un fichier
    text = _token()

    # Act
    token = Token.parse(f"{text}\n", "NPM")

    # Assert
    assert token.name == "npm"
    assert token.root_sha256 == SHA
    assert token.value == text


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="vide"),
        pytest.param("abc.def", id="deux-parties"),
        pytest.param("abc.d+f.ghi", id="non-base64url"),
        pytest.param("abc.a.ghi", id="base64-tronque"),
        pytest.param(_jwt(b"pas du json"), id="non-json"),
        pytest.param(_jwt(b"\xff\xfe\xfd"), id="non-utf8"),
        pytest.param(_jwt(b"[" * 5000), id="json-trop-profond"),
        pytest.param(_jwt(b'["npm"]'), id="pas-un-objet"),
        pytest.param(_token(sub="autre"), id="sub-autre"),
        pytest.param(_token(sub=None), id="sub-absent"),
        pytest.param(_token(sans=["npm", "autre"]), id="sans-deux-noms"),
        pytest.param(_token(sans=["autre"]), id="sans-autre"),
        pytest.param(_token(sans=None), id="sans-absent"),
        pytest.param(_token(sha=None), id="sha-absent"),
        pytest.param(_token(sha="ab" * 31), id="sha-court"),
        pytest.param(_token(sha="zz" * 32), id="sha-non-hexadecimal"),
        pytest.param(_token(sha=12), id="sha-non-texte"),
        pytest.param(_token(jti="0" * 9000), id="trop-gros"),
    ],
)
def test_token_refuse_un_nom_ou_un_contenu_invalide(text: str) -> None:
    """Forme, taille, nom autorisé et empreinte sont exigés."""
    with pytest.raises(TokenError):
        Token.parse(text, "npm")


@pytest.mark.parametrize("name", ["", "*.lan", "-option"])
def test_token_refuse_un_nom_demande_invalide(name: str) -> None:
    """Un nom vide, joker ou pris pour une option est refusé avant tout usage."""
    with pytest.raises(ValueError, match="nom DNS invalide"):
        Token.parse(_token(), name)


def _token_file(directory: Path, content: str, mode: int = 0o600) -> Path:
    path = directory / "npm.token"
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)
    return path


def test_load_lit_un_fichier_0600(tmp_path: Path) -> None:
    """Un fichier privé du compte courant est lu ; il reste en place."""
    # Arrange
    text = _token()
    path = _token_file(tmp_path, f"{text}\n")

    # Act
    token = Token.load(path, "npm")

    # Assert
    assert (token.name, token.value) == ("npm", text)
    assert path.exists()


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("0640", "ouvert au groupe ou aux autres"),
        ("0604", "ouvert au groupe ou aux autres"),
        ("lien", "lecture impossible"),
        ("tube", "pas un fichier ordinaire"),
        ("dossier", "pas un fichier ordinaire"),
        ("absent", "lecture impossible"),
        ("autre-proprietaire", "appartient à un autre compte"),
        ("trop-gros", "trop gros"),
    ],
)
def test_load_refuse_un_fichier_mal_protege(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, reason: str
) -> None:
    """Seul un fichier ordinaire, privé et à soi est lu."""
    # Arrange
    path = tmp_path / "npm.token"
    if kind in ("0640", "0604"):
        _token_file(tmp_path, _token(), int(kind, 8))
    elif kind == "lien":
        _token_file(tmp_path, _token()).rename(tmp_path / "cible")
        path.symlink_to(tmp_path / "cible")
    elif kind == "tube":
        os.mkfifo(path, 0o600)
    elif kind == "dossier":
        path.mkdir(mode=0o700)
    elif kind == "autre-proprietaire":
        _token_file(tmp_path, _token())
        # Ni root ni le compte courant : le fichier paraît à un tiers.
        other = path.stat().st_uid + 1
        monkeypatch.setattr(os, "geteuid", lambda: other)
    elif kind == "trop-gros":
        _token_file(tmp_path, _token() + " " * 9000)

    # Act / Assert
    with pytest.raises(TokenError, match=reason) as info:
        Token.load(path, "npm")
    assert str(path) in str(info.value)


def test_load_refuse_un_contenu_non_ascii_sans_le_garder(tmp_path: Path) -> None:
    """Un fichier binaire est illisible ; son contenu ne suit pas l'exception."""
    # Arrange
    path = tmp_path / "npm.token"
    path.write_bytes(b"secret-factice\xff")
    path.chmod(0o600)

    # Act
    with pytest.raises(TokenError, match="illisible") as info:
        Token.load(path, "npm")

    # Assert
    assert info.value.__cause__ is None
    assert info.value.__context__ is None


def _assert_absent(secret: str, *texts: str) -> None:
    """Aucune des parties d'un jeton ne figure dans les textes."""
    for part in secret.split("."):
        assert all(part not in text for text in texts)


def _chain_of(error: BaseException) -> str:
    """Tout ce que porte une exception : message, attributs, causes et contextes."""
    seen = [str(error), repr(error), repr(vars(error))]
    linked = (error.__cause__, error.__context__)
    seen.extend(_chain_of(item) for item in linked if item is not None)
    return " ".join(seen)


def test_jeton_et_cle_n_apparaissent_nulle_part(tmp_path: Path) -> None:
    """Ni ``repr``, ni message, ni chaîne d'exceptions ne montrent le jeton."""
    # Arrange : charge illisible dont l'erreur de décodage garderait le contenu
    valid = _token()
    broken = _jwt(b'{"secret-factice": ')
    binary = tmp_path / "binaire.token"
    binary.write_bytes(f"{valid}\xff".encode("latin-1"))
    binary.chmod(0o600)

    # Act
    token = Token.parse(valid, "npm")
    with pytest.raises(TokenError) as unreadable:
        Token.parse(broken, "npm")
    with pytest.raises(TokenError) as undecodable:
        Token.load(binary, "npm")
    with pytest.raises(TokenError) as other_name:
        Token.parse(valid, "autre")

    # Assert
    _assert_absent(valid, repr(token), str(token))
    for error in (unreadable.value, undecodable.value, other_name.value):
        _assert_absent(valid, _chain_of(error))
        _assert_absent(broken, _chain_of(error))
        assert "secret-factice" not in _chain_of(error)
