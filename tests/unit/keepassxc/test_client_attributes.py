"""Lecture et mise à jour des attributs d'entrées (inventaire identitools)."""

from pathlib import Path

import pytest

from linuxtools.keepass import Database
from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import KeePassXCError
from linuxtools.keepassxc.models import EntryView

from .conftest import SECRET_FORGEJO, JournalEspion, creer_base, modifier_base


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


def test_list_attributes_rend_les_entrees_triees(config: KeePassXCConfig) -> None:

    def ajouter(base: Database) -> None:
        base.root.add_entry("alpha", custom={"service": "ci"})

    modifier_base(config, ajouter)

    vues = KeePassXC(config).list_attributes({"service": "ci"})

    assert vues == (
        EntryView("alpha", {"service": "ci"}),
        EntryView("forgejo token", {"tag": "forge", "service": "ci"}),
    )


def test_list_attributes_vide_si_aucune(config: KeePassXCConfig) -> None:
    assert KeePassXC(config).list_attributes({"service": "inconnu"}) == ()


def test_list_attributes_leve_sans_critere(config: KeePassXCConfig) -> None:
    journal = JournalEspion()
    config.database.unlink()  # toute ouverture échouerait autrement

    with pytest.raises(ValueError, match="attribut"):
        KeePassXC(config, journal).list_attributes({})


def test_list_attributes_exclut_la_corbeille(config: KeePassXCConfig) -> None:
    # « vieux secret » (tag archive) est à la corbeille
    assert KeePassXC(config).list_attributes({"tag": "archive"}) == ()


def test_list_attributes_refuse_base_non_marquee(tmp_path: Path) -> None:
    config = creer_base(tmp_path, marqueur=False)

    with pytest.raises(KeePassXCError, match="non dédiée"):
        KeePassXC(config).list_attributes({"tag": "forge"})


def test_list_attributes_ne_rend_aucun_secret(config: KeePassXCConfig) -> None:
    journal = JournalEspion()

    def ajouter(base: Database) -> None:
        base.root.add_entry(
            "avec piece",
            password="mdp-entree-sentinelle",
            custom={"service": "ci"},
            attachments={"cle": b"piece-sentinelle"},
        )

    modifier_base(config, ajouter)

    vues = KeePassXC(config, journal).list_attributes({"service": "ci"})

    textes = [repr(vues), *journal.messages]
    sentinelles = ("mdp-entree-sentinelle", "piece-sentinelle", SECRET_FORGEJO)
    assert not any(s in t for t in textes for s in sentinelles)
