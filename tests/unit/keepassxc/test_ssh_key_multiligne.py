"""Clé SSH multiligne dans le champ mot de passe (T1, avenant 9 : F-28, F-30, A-21)."""

import sys
from pathlib import Path

import pytest

from linuxtools.keepassxc.cli import main
from linuxtools.keepassxc.client import SSH_KEY_ATTRIBUTE, SSH_KEY_KIND, KeePassXC
from linuxtools.keepassxc.models import EntryQuery, NewEntry

from .conftest import (
    CLE_OPENSSH,
    CLE_PEM,
    SECRET_FORGEJO,
    FauxStdin,
    JournalEspion,
    creer_base,
)

_CLE_SSH = EntryQuery(attributes={SSH_KEY_ATTRIBUTE: SSH_KEY_KIND})
_CLES = pytest.mark.parametrize("cle", [CLE_OPENSSH, CLE_PEM], ids=["openssh", "pem"])
_FINS = pytest.mark.parametrize("fin", ["", "\n"], ids=["sans_saut", "avec_saut"])


@pytest.fixture
def client(tmp_path: Path) -> KeePassXC:
    return KeePassXC(creer_base(tmp_path), JournalEspion())


def _stdin(monkeypatch: pytest.MonkeyPatch, texte: str) -> None:
    monkeypatch.setattr(sys, "stdin", FauxStdin(texte.encode()))


@_CLES
@_FINS
def test_ssh_key_roundtrip_cli_add(
    client: KeePassXC, monkeypatch: pytest.MonkeyPatch, cle: str, fin: str
) -> None:
    _stdin(monkeypatch, cle + fin)
    marqueur = f"{SSH_KEY_ATTRIBUTE}={SSH_KEY_KIND}"

    code = main(["add", "Scripts/deploy", "--user", "fred", "--attr", marqueur], client)

    # Lignes internes conservées ; fin de ligne finale retirée comme tout secret
    assert code == 0
    assert client.get_secret(_CLE_SSH) == cle


@_CLES
def test_ssh_key_roundtrip_bibliotheque(client: KeePassXC, cle: str) -> None:
    client.add(
        NewEntry(
            folder=("Scripts",),
            label="deploy",
            username="fred",
            attributes={SSH_KEY_ATTRIBUTE: SSH_KEY_KIND},
            secret=cle,
        )
    )

    assert client.get_secret(_CLE_SSH) == cle


@_FINS
def test_update_rotation_cle_multiligne(
    client: KeePassXC, monkeypatch: pytest.MonkeyPatch, fin: str
) -> None:
    _stdin(monkeypatch, CLE_PEM + fin)

    code = main(["update", "forgejo"], client)

    assert code == 0
    assert client.get_secret(EntryQuery(word="forgejo")) == CLE_PEM


def test_secret_ordinaire_inchange(client: KeePassXC) -> None:
    # Aucun saut de ligne ajouté ni retiré pour un secret ordinaire (F-30)
    assert client.get_secret(EntryQuery(word="forgejo")) == SECRET_FORGEJO
