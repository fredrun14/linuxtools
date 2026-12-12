"""Tests unitaires de SystemdCredentialProvider."""

import os
from pathlib import Path

import pytest

from linuxtools.credentials.base import CredentialProvider
from linuxtools.credentials.providers.systemd_creds import (
    SystemdCredentialProvider,
)
from linuxtools.logging.base import Logger


@pytest.fixture
def creds_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Dossier de secrets factice, pointé par CREDENTIALS_DIRECTORY."""
    directory = tmp_path / "creds"
    directory.mkdir()
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(directory))
    return directory


class _FakeLogger(Logger):
    """Logger factice qui mémorise les avertissements."""

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def log_info(self, message: str) -> None:
        pass

    def log_warning(self, message: str) -> None:
        self.warnings.append(message)

    def log_error(self, message: str) -> None:
        pass

    def log_success(self, message: str) -> None:
        pass


@pytest.mark.parametrize(
    "name",
    ["../sentinelle", "a/b", "", ".", "..", "/etc/passwd", "a\0b"],
)
def test_get_refuse_les_noms_hors_dossier(
    creds_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    """Un nom refusé l'est avant toute résolution ou lecture de fichier."""
    (tmp_path / "sentinelle").write_text("SECRET", encoding="utf-8")
    (creds_dir / "a").mkdir()
    (creds_dir / "a" / "b").write_text("SECRET", encoding="utf-8")
    logger = _FakeLogger()
    provider = SystemdCredentialProvider(logger=logger)

    def _interdit(self: Path, *args: object, **kwargs: object) -> str:
        raise AssertionError("2e barrière ou lecture atteinte")

    monkeypatch.setattr(Path, "resolve", _interdit)
    monkeypatch.setattr(Path, "read_text", _interdit)
    monkeypatch.setattr(Path, "read_bytes", _interdit)

    result = provider.get("x", name)

    assert result is None
    assert len(logger.warnings) == 1


def test_get_refuse_un_lien_symbolique_sortant(
    creds_dir: Path,
    tmp_path: Path,
) -> None:
    """Un lien symbolique sortant du dossier est refusé."""
    (tmp_path / "sentinelle").write_text("SECRET", encoding="utf-8")
    (creds_dir / "lien").symlink_to(tmp_path / "sentinelle")

    assert SystemdCredentialProvider().get("x", "LIEN") is None


def test_get_journalise_le_refus_sans_valeur(
    creds_dir: Path,
    tmp_path: Path,
) -> None:
    """Le refus est journalisé avec le nom, jamais avec le contenu."""
    (tmp_path / "sentinelle").write_text("SECRET", encoding="utf-8")
    logger = _FakeLogger()

    SystemdCredentialProvider(logger=logger).get("x", "../sentinelle")

    assert len(logger.warnings) == 1
    assert "../sentinelle" in logger.warnings[0]
    assert "SECRET" not in logger.warnings[0]


def test_get_lit_le_fichier_en_minuscules(creds_dir: Path) -> None:
    """La clé est passée en minuscules pour trouver le fichier."""
    (creds_dir / "borg_passphrase").write_text("abc", encoding="utf-8")

    assert SystemdCredentialProvider().get("x", "BORG_PASSPHRASE") == "abc"


def test_get_ignore_service(creds_dir: Path) -> None:
    """Le service n'influe pas sur la valeur lue."""
    (creds_dir / "cle").write_text("valeur", encoding="utf-8")
    provider = SystemdCredentialProvider()

    assert provider.get("a", "cle") == provider.get("b", "cle") == "valeur"


def test_get_retourne_none_si_absent(creds_dir: Path) -> None:
    """Un secret absent donne None."""
    assert SystemdCredentialProvider().get("x", "inconnu") is None


def test_get_retourne_none_si_fichier_vide(creds_dir: Path) -> None:
    """Un fichier vide vaut absent, comme pour env."""
    (creds_dir / "vide").write_text("", encoding="utf-8")

    assert SystemdCredentialProvider().get("x", "vide") is None


def test_get_laisse_remonter_une_erreur_de_lecture(creds_dir: Path) -> None:
    """Un secret illisible n'est pas masqué."""
    (creds_dir / "secret").mkdir()

    with pytest.raises(IsADirectoryError):
        SystemdCredentialProvider().get("x", "secret")


def test_get_retourne_none_si_provider_indisponible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sans variable, get renvoie None."""
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)

    assert SystemdCredentialProvider().get("x", "cle") is None


def test_is_available_faux_sans_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Variable absente : indisponible."""
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)

    assert SystemdCredentialProvider().is_available() is False


def test_is_available_faux_variable_vide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Variable vide : indisponible."""
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", "")

    assert SystemdCredentialProvider().is_available() is False


def test_is_available_faux_chemin_relatif(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chemin relatif : indisponible."""
    (tmp_path / "creds").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", "creds")

    assert SystemdCredentialProvider().is_available() is False


def test_is_available_faux_dossier_inexistant(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dossier inexistant : indisponible."""
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path / "absent"))

    assert SystemdCredentialProvider().is_available() is False


def test_is_available_faux_dossier_illisible(
    creds_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dossier sans droits : indisponible.

    ``os.access`` est simulé : root ignore les droits réels (CI), le test
    doit donc rester vrai quel que soit l'utilisateur.
    """
    vus: list[Path] = []

    def refuse(path: Path, mode: int) -> bool:
        vus.append(path)
        return mode == 0

    monkeypatch.setattr(os, "access", refuse)

    assert SystemdCredentialProvider().is_available() is False
    assert vus == [creds_dir]


def test_is_available_vrai_avec_dossier_lisible(creds_dir: Path) -> None:
    """Dossier absolu et lisible : disponible."""
    assert SystemdCredentialProvider().is_available() is True


def test_source_name() -> None:
    """Le nom de source est stable."""
    assert SystemdCredentialProvider().source_name == "systemd-creds"


def test_implements_abc() -> None:
    """Le provider respecte l'interface CredentialProvider."""
    assert isinstance(SystemdCredentialProvider(), CredentialProvider)


def test_get_preserve_les_fins_de_ligne(creds_dir: Path) -> None:
    """Les fins de ligne \\r\\n et \\r sont rendues intactes."""
    (creds_dir / "cle").write_bytes(b"a\r\nb\rc")

    assert SystemdCredentialProvider().get("x", "cle") == "a\r\nb\rc"
