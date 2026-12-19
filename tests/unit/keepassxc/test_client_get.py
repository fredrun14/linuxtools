"""Lecture d'un secret : recherche fermée (T7)."""

from pathlib import Path

import pytest

from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.exceptions import (
    AmbiguousEntryError,
    EntryNotFoundError,
    KeePassXCError,
)
from linuxtools.keepassxc.models import EntryQuery

from .conftest import SECRET_FORGEJO, SECRET_GITHUB, creer_base


@pytest.fixture
def client(tmp_path: Path) -> KeePassXC:
    return KeePassXC(creer_base(tmp_path))


def test_get_secret_retourne_le_secret(client: KeePassXC) -> None:
    assert client.get_secret(EntryQuery(word="forgejo")) == SECRET_FORGEJO


def test_get_secret_par_mot(client: KeePassXC) -> None:
    assert client.get_secret(EntryQuery(word="github")) == SECRET_GITHUB


def test_get_secret_par_attribut(client: KeePassXC) -> None:
    assert client.get_secret(EntryQuery(attributes={"tag": "gh"})) == SECRET_GITHUB


def test_get_secret_combine(client: KeePassXC) -> None:
    query = EntryQuery(word="token", attributes={"tag": "forge", "service": "ci"})

    assert client.get_secret(query) == SECRET_FORGEJO


def test_get_secret_aucune_correspondance(client: KeePassXC) -> None:
    with pytest.raises(EntryNotFoundError):
        client.get_secret(EntryQuery(word="inconnu"))


def test_get_secret_ambigu_cite_les_chemins(client: KeePassXC) -> None:
    with pytest.raises(AmbiguousEntryError) as info:
        client.get_secret(EntryQuery(word="token"))

    assert info.value.paths == (
        "Scripts/forgejo token",
        "Scripts/CI/github token",
    )
    assert "Scripts/CI/github token" in str(info.value)


def test_get_secret_secret_vide_echoue(client: KeePassXC) -> None:
    with pytest.raises(KeePassXCError, match="vide"):
        client.get_secret(EntryQuery(word="sans"))


def test_get_secret_ignore_la_corbeille(client: KeePassXC) -> None:
    with pytest.raises(EntryNotFoundError):
        client.get_secret(EntryQuery(word="vieux"))


@pytest.mark.parametrize("mot", ["FORGEJO", "Forgejo"])
def test_get_secret_mot_entier_insensible_a_la_casse(
    client: KeePassXC, mot: str
) -> None:
    assert client.get_secret(EntryQuery(word=mot)) == SECRET_FORGEJO


def test_get_secret_mot_partiel_refuse(client: KeePassXC) -> None:
    with pytest.raises(EntryNotFoundError):
        client.get_secret(EntryQuery(word="forge"))


def test_get_secret_ne_journalise_pas_le_secret(tmp_path: Path) -> None:
    from .conftest import JournalEspion

    journal = JournalEspion()
    KeePassXC(creer_base(tmp_path), journal).get_secret(EntryQuery(word="forgejo"))

    assert not any(SECRET_FORGEJO in m for m in journal.messages)
