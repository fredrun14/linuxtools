"""Remplacement du secret d'une entrée existante (T8bis, avenant 5)."""

from pathlib import Path

import pytest

from linuxtools.keepass import Database
from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import (
    AmbiguousEntryError,
    DatabaseChangedError,
    EntryNotFoundError,
)
from linuxtools.keepassxc.models import EntryQuery

from .conftest import (
    SECRET_FORGEJO,
    SECRET_GITHUB,
    JournalEspion,
    creer_base,
    fichiers,
)

_NOUVEAU = "nouveau-secret-sentinelle"
_FORGEJO = EntryQuery(word="forgejo")


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


def test_update_secret_remplace_le_mot_de_passe(config: KeePassXCConfig) -> None:
    client = KeePassXC(config)

    client.update_secret(_FORGEJO, _NOUVEAU)

    assert client.get_secret(_FORGEJO) == _NOUVEAU
    assert client.get_secret(EntryQuery(word="github")) == SECRET_GITHUB


def test_update_secret_conserve_titre_utilisateur_attributs_tag(
    config: KeePassXCConfig,
) -> None:
    client = KeePassXC(config)

    client.update_secret(_FORGEJO, _NOUVEAU)

    (entree,) = client._open()[0].root.find_entries(title="forgejo token")
    assert entree.username == "fred"
    assert entree.path == ["Scripts", "forgejo token"]
    assert entree.custom_properties == {"tag": "forge", "service": "ci"}


def test_update_secret_une_version_d_historique(config: KeePassXCConfig) -> None:
    KeePassXC(config).update_secret(_FORGEJO, _NOUVEAU)

    (entree,) = KeePassXC(config)._open()[0].root.find_entries(title="forgejo token")
    (ancienne,) = entree.history
    assert ancienne.password == SECRET_FORGEJO


def test_update_secret_aucune_correspondance(config: KeePassXCConfig) -> None:
    avant = config.database.read_bytes()

    with pytest.raises(EntryNotFoundError):
        KeePassXC(config).update_secret(EntryQuery(word="inconnu"), _NOUVEAU)

    assert config.database.read_bytes() == avant


def test_update_secret_ambigu_cite_les_chemins(config: KeePassXCConfig) -> None:
    avant = config.database.read_bytes()

    with pytest.raises(AmbiguousEntryError) as info:
        KeePassXC(config).update_secret(EntryQuery(word="token"), _NOUVEAU)

    assert "Scripts/CI/github token" in info.value.paths
    assert config.database.read_bytes() == avant


def test_update_secret_secret_vide_refuse(config: KeePassXCConfig) -> None:
    journal = JournalEspion()

    with pytest.raises(ValueError, match="secret"):
        KeePassXC(config, journal).update_secret(_FORGEJO, "")

    assert journal.messages == []  # rien n'a été ouvert


def test_update_refuse_si_fichier_modifie(
    config: KeePassXCConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    serialiser = Database.to_bytes

    def serialiser_puis_modifier(self: Database) -> bytes:
        data = serialiser(self)
        # KeePassXC réécrit la base pendant la sérialisation (fenêtre d'une KDF)
        config.database.write_bytes(b"modifie par ailleurs")
        return data

    monkeypatch.setattr(Database, "to_bytes", serialiser_puis_modifier)

    with pytest.raises(DatabaseChangedError):
        KeePassXC(config).update_secret(_FORGEJO, _NOUVEAU)

    assert config.database.read_bytes() == b"modifie par ailleurs"


def test_update_refus_laisse_la_base_intacte(
    config: KeePassXCConfig, tmp_path: Path
) -> None:
    avant, noms = config.database.read_bytes(), fichiers(tmp_path)

    with pytest.raises(EntryNotFoundError):
        KeePassXC(config).update_secret(EntryQuery(word="inconnu"), _NOUVEAU)

    assert config.database.read_bytes() == avant
    assert fichiers(tmp_path) == noms


def test_update_ne_laisse_aucun_temporaire(
    config: KeePassXCConfig, tmp_path: Path
) -> None:
    noms = fichiers(tmp_path)

    KeePassXC(config).update_secret(_FORGEJO, _NOUVEAU)

    assert fichiers(tmp_path) == noms


def test_update_secret_aucun_secret_dans_journal_ni_exception(
    config: KeePassXCConfig,
) -> None:
    journal = JournalEspion()
    client = KeePassXC(config, journal)

    client.update_secret(_FORGEJO, _NOUVEAU)
    with pytest.raises(EntryNotFoundError) as info:
        client.update_secret(EntryQuery(word="inconnu"), _NOUVEAU)

    textes = [*journal.messages, repr(client), str(info.value), repr(info.value)]
    assert not any(s in t for t in textes for s in (_NOUVEAU, SECRET_FORGEJO))
