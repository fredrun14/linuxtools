"""Clé SSH multiligne dans le champ mot de passe (T1, avenant 9 : F-28, F-30, A-21)."""

import sys
from pathlib import Path

import pytest

from linuxtools.keepassxc.cli import main
from linuxtools.keepassxc.client import SSH_KEY_ATTRIBUTE, SSH_KEY_KIND, KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.models import EntryQuery, NewEntry

from .conftest import (
    CLE_OPENSSH,
    CLE_PEM,
    EspionSpawn,
    FauxStdin,
    JournalEspion,
    ajouter_cle_ssh,
    creer_base,
)

_CLE_SSH = EntryQuery(attributes={SSH_KEY_ATTRIBUTE: SSH_KEY_KIND})
_CLES = pytest.mark.parametrize("cle", [CLE_OPENSSH, CLE_PEM], ids=["openssh", "pem"])
_FINS = pytest.mark.parametrize("fin", ["", "\n"], ids=["sans_saut", "avec_saut"])


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


@pytest.fixture
def client(config: KeePassXCConfig) -> KeePassXC:
    return KeePassXC(config, JournalEspion())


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
    config: KeePassXCConfig,
    client: KeePassXC,
    monkeypatch: pytest.MonkeyPatch,
    fin: str,
) -> None:
    ajouter_cle_ssh(config, CLE_OPENSSH)
    _stdin(monkeypatch, CLE_PEM + fin)

    code = main(["update", "deploy"], client)

    assert code == 0
    assert client.get_secret(_CLE_SSH) == CLE_PEM


def test_pipe_cle_sans_saut_final_retabli(config: KeePassXCConfig) -> None:
    # Hors ssh_add, la clé part telle que stockée : aucun saut final (F-30)
    ajouter_cle_ssh(config)
    spawn = EspionSpawn()

    KeePassXC(config, spawn=spawn).pipe_secret(_CLE_SSH, ["age", "-e"])

    assert spawn.appels[0][1]["input"] == CLE_OPENSSH.encode()
