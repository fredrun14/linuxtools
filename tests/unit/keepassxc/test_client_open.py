"""Ouverture du client : marqueur, identifiants, lecture des fichiers (T6)."""

import dataclasses
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from linuxtools.keepass import CredentialsError, UnsupportedFormatError
from linuxtools.keepassxc.client import SCRIPTS_DB_MARKER, KeePassXC
from linuxtools.keepassxc.exceptions import KeePassXCError
from linuxtools.keepassxc.models import EntryQuery, NewEntry
from tests.unit.keepass.conftest import forge_kdbx3_header

from .conftest import MOT_DE_PASSE, creer_base, fichiers

_VERBES: dict[str, Callable[[KeePassXC], object]] = {
    "get_secret": lambda c: c.get_secret(EntryQuery(word="forgejo")),
    "add": lambda c: c.add(NewEntry(folder=("Scripts",), label="n", username="u")),
    "update_secret": lambda c: c.update_secret(EntryQuery(word="forgejo"), "nouveau"),
}


@pytest.mark.parametrize("verbe", _VERBES)
def test_verbe_refuse_base_sans_marqueur_et_ne_la_modifie_pas(
    tmp_path: Path, verbe: str
) -> None:
    config = creer_base(tmp_path, marqueur=False)
    avant, noms = config.database.read_bytes(), fichiers(tmp_path)

    with pytest.raises(KeePassXCError, match=SCRIPTS_DB_MARKER):
        _VERBES[verbe](KeePassXC(config))

    assert config.database.read_bytes() == avant
    assert fichiers(tmp_path) == noms


@pytest.mark.parametrize(
    ("mot_de_passe", "cle"), [(True, False), (False, True), (True, True)]
)
def test_open_trois_combinaisons(tmp_path: Path, mot_de_passe: bool, cle: bool) -> None:
    config = creer_base(tmp_path, mot_de_passe=mot_de_passe, cle=cle)

    base, original, chemin = KeePassXC(config)._open()

    assert SCRIPTS_DB_MARKER in base.description.split()
    assert original == config.database.read_bytes()
    assert chemin == config.database


def test_open_mot_de_passe_fourni_prime_sur_password_file(tmp_path: Path) -> None:
    config = creer_base(tmp_path, cle=False)
    assert config.password_file is not None
    config.password_file.write_text("autre\n", encoding="utf-8")

    base, _, _ = KeePassXC(config, password=MOT_DE_PASSE)._open()

    assert SCRIPTS_DB_MARKER in base.description.split()


def test_open_mauvais_mot_de_passe_propage_l_erreur_de_keepass(tmp_path: Path) -> None:
    config = creer_base(tmp_path, cle=False)

    with pytest.raises(CredentialsError):
        KeePassXC(config, password="faux")._open()


def test_open_cle_lien_symbolique_refuse(tmp_path: Path) -> None:
    config = creer_base(tmp_path)
    assert config.key_file is not None
    lien = tmp_path / "lien.key"
    lien.symlink_to(config.key_file)

    with pytest.raises(KeePassXCError, match=r"lien\.key"):
        KeePassXC(dataclasses.replace(config, key_file=lien))._open()


def test_open_cle_non_reguliere_refuse(tmp_path: Path) -> None:
    config = creer_base(tmp_path)
    fifo = tmp_path / "fifo.key"
    os.mkfifo(fifo, 0o600)

    with pytest.raises(KeePassXCError, match=r"fifo\.key"):
        KeePassXC(dataclasses.replace(config, key_file=fifo))._open()


def test_open_cle_mode_trop_ouvert_refuse(tmp_path: Path) -> None:
    config = creer_base(tmp_path)
    assert config.key_file is not None
    config.key_file.chmod(0o640)

    with pytest.raises(KeePassXCError, match=r"cle\.key"):
        KeePassXC(config)._open()


def test_open_cle_autre_proprietaire_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = creer_base(tmp_path, mot_de_passe=False)
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)

    with pytest.raises(KeePassXCError, match=r"cle\.key"):
        KeePassXC(config)._open()


def test_open_base_kdbx3_refusee(tmp_path: Path) -> None:
    config = creer_base(tmp_path)
    config.database.write_bytes(forge_kdbx3_header())

    with pytest.raises(UnsupportedFormatError):
        KeePassXC(config)._open()


def test_open_mot_de_passe_lien_symbolique_refuse(tmp_path: Path) -> None:
    config = creer_base(tmp_path, cle=False)
    assert config.password_file is not None
    lien = tmp_path / "lien.txt"
    lien.symlink_to(config.password_file)

    with pytest.raises(KeePassXCError, match=r"lien\.txt : lien symbolique"):
        KeePassXC(dataclasses.replace(config, password_file=lien))._open()


def test_open_mot_de_passe_mode_trop_ouvert_refuse(tmp_path: Path) -> None:
    config = creer_base(tmp_path, cle=False)
    assert config.password_file is not None
    config.password_file.chmod(0o640)

    with pytest.raises(KeePassXCError, match=r"mdp\.txt"):
        KeePassXC(config)._open()


def test_open_base_lien_symbolique_refusee(tmp_path: Path) -> None:
    config = creer_base(tmp_path)
    lien = tmp_path / "lien.kdbx"
    lien.symlink_to(config.database)

    with pytest.raises(KeePassXCError, match=r"lien\.kdbx : lien symbolique"):
        KeePassXC(dataclasses.replace(config, database=lien))._open()


def test_open_base_non_reguliere_refusee(tmp_path: Path) -> None:
    config = creer_base(tmp_path)
    fifo = tmp_path / "base.fifo"
    os.mkfifo(fifo, 0o600)

    with pytest.raises(KeePassXCError, match=r"base\.fifo : fichier régulier"):
        KeePassXC(dataclasses.replace(config, database=fifo))._open()


def test_open_mot_de_passe_non_utf8_ne_fuit_pas(tmp_path: Path) -> None:
    config = creer_base(tmp_path, cle=False)
    assert config.password_file is not None
    config.password_file.write_bytes(b"mdp-\xffSENTINELLE-PW\n")

    with pytest.raises(KeePassXCError, match="UTF-8") as info:
        KeePassXC(config)._open()

    erreur = info.value
    assert erreur.__cause__ is None
    assert erreur.__context__ is None
    assert "SENTINELLE-PW" not in str(erreur) + repr(erreur)


@pytest.mark.parametrize("contenu", [b"", b"\n", b"\r\n"])
def test_open_mot_de_passe_vide_dans_le_fichier_refuse(
    tmp_path: Path, contenu: bytes
) -> None:
    config = creer_base(tmp_path, cle=False)
    assert config.password_file is not None
    config.password_file.write_bytes(contenu)

    with pytest.raises(KeePassXCError, match=r"mdp\.txt : mot de passe vide"):
        KeePassXC(config)._open()


def test_open_mot_de_passe_fourni_vide_refuse(tmp_path: Path) -> None:
    config = creer_base(tmp_path, cle=False)

    with pytest.raises(KeePassXCError, match="mot de passe vide"):
        KeePassXC(config, password="")._open()
