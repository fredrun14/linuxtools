"""Inscription d'une entrée : gardes, secret, écriture atomique (T8)."""

import dataclasses
import string
from pathlib import Path
from typing import Any

import pytest

from linuxtools.keepass import Database
from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import (
    DatabaseChangedError,
    EntryExistsError,
    KeePassXCError,
)
from linuxtools.keepassxc.models import NewEntry

from .conftest import JournalEspion, creer_base, fichiers, modifier_base

_SECRET = "secret-ajoute-sentinelle"
_ENTREE = NewEntry(
    folder=("Scripts", "CI"), label="nouveau jeton", username="robot", secret=_SECRET
)


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


def _relire(config: KeePassXCConfig) -> Database:
    return KeePassXC(config)._open()[0]


def _nouvelle(**changements: Any) -> NewEntry:
    return dataclasses.replace(_ENTREE, **changements)


def test_add_cree_l_entree_complete(config: KeePassXCConfig) -> None:
    KeePassXC(config).add(_nouvelle(attributes={"tag": "ci", "service": "forge"}))

    groupe = _relire(config).root.group_at(["Scripts", "CI"])
    assert groupe is not None
    (entree,) = groupe.find_entries(recursive=False, title="nouveau jeton")
    assert entree.username == "robot"
    assert entree.password == _SECRET
    assert entree.custom_properties == {"tag": "ci", "service": "forge"}


def test_add_secret_fourni_utilise_tel_quel(config: KeePassXCConfig) -> None:
    KeePassXC(config).add(_nouvelle(secret="  espaces & accents é  "))

    (entree,) = _relire(config).root.find_entries(title="nouveau jeton")
    assert entree.password == "  espaces & accents é  "


def test_add_secret_genere_par_secrets(
    config: KeePassXCConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("secrets.choice", lambda _: "Z")

    KeePassXC(config).add(_nouvelle(secret=None, length=20))

    (entree,) = _relire(config).root.find_entries(title="nouveau jeton")
    assert entree.password == "Z" * 20


def test_add_secret_genere_longueur_et_alphabet(config: KeePassXCConfig) -> None:
    KeePassXC(config).add(_nouvelle(secret=None))

    (entree,) = _relire(config).root.find_entries(title="nouveau jeton")
    assert len(entree.password) == 32
    assert set(entree.password) <= set(string.ascii_letters + string.digits)


def test_add_pose_tag_et_attributs(config: KeePassXCConfig) -> None:
    KeePassXC(config).add(_nouvelle(attributes={"tag": "rotation"}))

    (entree,) = _relire(config).root.find_entries(custom={"tag": "rotation"})
    assert entree.title == "nouveau jeton"


def test_add_custom_zero_version(config: KeePassXCConfig) -> None:
    KeePassXC(config).add(_nouvelle(attributes={"tag": "ci"}))

    (entree,) = _relire(config).root.find_entries(title="nouveau jeton")
    assert entree.history == []


def test_add_a_la_racine(config: KeePassXCConfig) -> None:
    KeePassXC(config).add(_nouvelle(folder=()))

    assert _relire(config).root.find_entries(recursive=False, title="nouveau jeton")


def test_add_ne_journalise_pas_le_secret(config: KeePassXCConfig) -> None:
    journal = JournalEspion()

    KeePassXC(config, journal).add(_nouvelle())

    assert journal.messages
    assert not any(_SECRET in m for m in journal.messages)


def _deux_dossiers_homonymes(base: Database) -> None:
    base.root.add_group("Dup")
    base.root.add_group("Dup")


def _sous_groupe_de_corbeille(base: Database) -> None:
    corbeille = base.recycle_bin
    assert corbeille is not None
    corbeille.add_group("Sous")


def test_add_dossier_absent_refuse(config: KeePassXCConfig) -> None:
    with pytest.raises(KeePassXCError, match="absent"):
        KeePassXC(config).add(_nouvelle(folder=("Scripts", "Inconnu")))


def test_add_dossier_homonyme_refuse(config: KeePassXCConfig) -> None:
    modifier_base(config, _deux_dossiers_homonymes)

    with pytest.raises(KeePassXCError, match="même nom"):
        KeePassXC(config).add(_nouvelle(folder=("Dup",)))


@pytest.mark.parametrize("dossier", [("Corbeille",), ("Corbeille", "Sous")])
def test_add_dossier_dans_la_corbeille_refuse(
    config: KeePassXCConfig, dossier: tuple[str, ...]
) -> None:
    modifier_base(config, _sous_groupe_de_corbeille)

    with pytest.raises(KeePassXCError, match="corbeille"):
        KeePassXC(config).add(_nouvelle(folder=dossier))


def test_add_sous_corbeille_dossier_absent_dit_corbeille(
    config: KeePassXCConfig,
) -> None:
    with pytest.raises(KeePassXCError, match="corbeille"):
        KeePassXC(config).add(_nouvelle(folder=("Corbeille", "Neuf")))


def test_add_sous_corbeille_dossier_ambigu_dit_corbeille(
    config: KeePassXCConfig,
) -> None:
    def doubler(base: Database) -> None:
        assert base.recycle_bin is not None
        base.recycle_bin.add_group("Dup")
        base.recycle_bin.add_group("Dup")

    modifier_base(config, doubler)

    with pytest.raises(KeePassXCError, match="corbeille"):
        KeePassXC(config).add(_nouvelle(folder=("Corbeille", "Dup")))


def test_resolve_folder_rend_le_plus_profond_et_le_reste(
    config: KeePassXCConfig,
) -> None:
    groupe, reste = KeePassXC._resolve_folder(
        _relire(config), ("Scripts", "CI", "B", "C")
    )

    assert groupe.path == ["Scripts", "CI"]
    assert reste == ("B", "C")


def test_add_refuse_meme_titre_autre_utilisateur(config: KeePassXCConfig) -> None:
    with pytest.raises(EntryExistsError):
        KeePassXC(config).add(
            _nouvelle(folder=("Scripts",), label="forgejo token", username="autre")
        )


@pytest.mark.parametrize(
    ("entree", "erreur"),
    [
        (_nouvelle(folder=("Scripts",), label="forgejo token"), EntryExistsError),
        (_nouvelle(folder=("Inconnu",)), KeePassXCError),
    ],
)
def test_add_refus_laisse_la_base_intacte(
    config: KeePassXCConfig, entree: NewEntry, erreur: type[Exception], tmp_path: Path
) -> None:
    avant, noms = config.database.read_bytes(), fichiers(tmp_path)

    with pytest.raises(erreur):
        KeePassXC(config).add(entree)

    assert config.database.read_bytes() == avant
    assert fichiers(tmp_path) == noms


def test_add_refuse_si_fichier_modifie(
    config: KeePassXCConfig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serialiser = Database.to_bytes
    noms = fichiers(tmp_path)

    def serialiser_puis_modifier(self: Database) -> bytes:
        data = serialiser(self)
        # KeePassXC réécrit la base pendant la sérialisation (fenêtre d'une KDF)
        config.database.write_bytes(b"modifie par ailleurs")
        return data

    monkeypatch.setattr(Database, "to_bytes", serialiser_puis_modifier)

    with pytest.raises(DatabaseChangedError):
        KeePassXC(config).add(_nouvelle())

    assert config.database.read_bytes() == b"modifie par ailleurs"
    assert fichiers(tmp_path) == noms


def test_add_ne_laisse_aucun_temporaire(
    config: KeePassXCConfig, tmp_path: Path
) -> None:
    noms = fichiers(tmp_path)

    KeePassXC(config).add(_nouvelle())

    assert fichiers(tmp_path) == noms
