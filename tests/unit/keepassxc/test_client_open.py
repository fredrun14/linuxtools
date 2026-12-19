"""Ouverture du client : marqueur, identifiants, lecture des fichiers (T6)."""

import dataclasses
import os
from pathlib import Path

import pytest

from linuxtools.keepass import CredentialsError, UnsupportedFormatError
from linuxtools.keepassxc.client import SCRIPTS_DB_MARKER, KeePassXC
from linuxtools.keepassxc.exceptions import KeePassXCError
from tests.unit.keepass.conftest import forge_kdbx3_header

from .conftest import MOT_DE_PASSE, creer_base


def test_open_refuse_base_sans_marqueur_et_ne_la_modifie_pas(tmp_path: Path) -> None:
    config = creer_base(tmp_path, marqueur=False)
    avant = config.database.read_bytes()
    client = KeePassXC(config)

    with pytest.raises(KeePassXCError, match=SCRIPTS_DB_MARKER):
        client._open()

    assert config.database.read_bytes() == avant


@pytest.mark.parametrize(
    ("mot_de_passe", "cle"), [(True, False), (False, True), (True, True)]
)
def test_open_trois_combinaisons(tmp_path: Path, mot_de_passe: bool, cle: bool) -> None:
    config = creer_base(tmp_path, mot_de_passe=mot_de_passe, cle=cle)

    base, original, chemin = KeePassXC(config)._open()

    assert SCRIPTS_DB_MARKER in base.description.split()
    assert original == config.database.read_bytes()
    assert chemin == config.database


def test_open_mot_de_passe_depuis_password_file(tmp_path: Path) -> None:
    config = creer_base(tmp_path, cle=False)
    assert config.password_file is not None
    config.password_file.write_text(f"{MOT_DE_PASSE}\n", encoding="utf-8")

    base, _, _ = KeePassXC(config)._open()

    assert SCRIPTS_DB_MARKER in base.description.split()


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
    config = creer_base(tmp_path)
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)

    with pytest.raises(KeePassXCError, match="propriétaire"):
        KeePassXC(config)._open()


def test_open_base_kdbx3_refusee(tmp_path: Path) -> None:
    config = creer_base(tmp_path)
    config.database.write_bytes(forge_kdbx3_header())

    with pytest.raises(UnsupportedFormatError):
        KeePassXC(config)._open()
