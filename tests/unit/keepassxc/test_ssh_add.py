"""Restitution d'une clé SSH à l'agent par `ssh-add -` (T2, avenant 9 : A-22, A-23)."""

import tempfile
from pathlib import Path
from typing import Any

import pytest

from linuxtools.keepass import Database
from linuxtools.keepassxc.client import SSH_KEY_ATTRIBUTE, SSH_KEY_KIND, KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import KeePassXCError
from linuxtools.keepassxc.models import EntryQuery

from .conftest import CLE_OPENSSH, EspionSpawn, JournalEspion, creer_base, modifier_base

_DEPLOY = EntryQuery(word="deploy")
_MARQUEUR = {SSH_KEY_ATTRIBUTE: SSH_KEY_KIND}


def _base(
    dossier: Path, secret: str = CLE_OPENSSH, attributs: dict[str, str] = _MARQUEUR
) -> KeePassXCConfig:
    """Base jetable avec une entrée « deploy » portant `secret` et `attributs`."""
    config = creer_base(dossier)

    def ajouter(base: Database) -> None:
        base.root.add_entry("deploy", password=secret, custom=attributs)

    modifier_base(config, ajouter)
    return config


@pytest.mark.parametrize("fin", ["", "\n", "\n\n", "\r\n"])
def test_ssh_add_envoie_cle_sur_stdin_avec_un_seul_saut_final(
    tmp_path: Path, fin: str
) -> None:
    spawn = EspionSpawn()
    client = KeePassXC(_base(tmp_path, CLE_OPENSSH + fin), spawn=spawn)

    assert client.ssh_add(_DEPLOY) == 0

    ((argv, options),) = spawn.appels
    assert argv == ["ssh-add", "-"]  # sans -t par défaut
    assert options == {"input": CLE_OPENSSH.encode() + b"\n", "check": False}


def test_ssh_add_avec_t_si_lifetime(tmp_path: Path) -> None:
    spawn = EspionSpawn()

    KeePassXC(_base(tmp_path), spawn=spawn).ssh_add(_DEPLOY, lifetime=60)

    assert spawn.appels[0][0] == ["ssh-add", "-t", "60", "-"]


def test_ssh_add_rend_le_code_de_ssh_add(tmp_path: Path) -> None:
    client = KeePassXC(_base(tmp_path), spawn=EspionSpawn(code=2))

    assert client.ssh_add(_DEPLOY) == 2


def test_ssh_add_127_si_ssh_add_introuvable(tmp_path: Path) -> None:
    spawn = EspionSpawn(echecs={"ssh-add": FileNotFoundError(2, "ssh-add")})

    assert KeePassXC(_base(tmp_path), spawn=spawn).ssh_add(_DEPLOY) == 127


@pytest.mark.parametrize(
    ("secret", "attributs"),
    [
        (CLE_OPENSSH, {}),
        ("mot-de-passe-sentinelle", _MARQUEUR),
        ("ssh-ed25519 AAAAC3Nza-sentinelle fred@poste", _MARQUEUR),
        ("-----BEGIN CERTIFICATE-----\nMIIB-sentinelle\n", _MARQUEUR),
        ("PuTTY-User-Key-File-3: ssh-ed25519\nsentinelle\n", _MARQUEUR),
        ("", _MARQUEUR),
    ],
    ids=["sans_marqueur", "mot_de_passe", "cle_publique", "certificat", "ppk", "vide"],
)
def test_ssh_add_refuse_sans_rien_lancer(
    tmp_path: Path, secret: str, attributs: dict[str, str]
) -> None:
    spawn = EspionSpawn()
    client = KeePassXC(_base(tmp_path, secret, attributs), spawn=spawn)

    with pytest.raises(KeePassXCError, match="ssh-add refusé") as info:
        client.ssh_add(_DEPLOY)

    assert spawn.appels == []
    assert "sentinelle" not in str(info.value)


@pytest.mark.parametrize("lifetime", [True, 0, -1, "60"])
def test_ssh_add_lifetime_invalide(tmp_path: Path, lifetime: Any) -> None:
    # Base absente : un ValueError prouve le refus avant toute ouverture
    config = KeePassXCConfig(database=tmp_path / "absente.kdbx", key_file=tmp_path)
    spawn = EspionSpawn()

    with pytest.raises(ValueError, match="lifetime"):
        KeePassXC(config, spawn=spawn).ssh_add(_DEPLOY, lifetime=lifetime)

    assert spawn.appels == []


def test_ssh_add_argv_et_env_sans_sentinelle(tmp_path: Path) -> None:
    spawn = EspionSpawn()
    journal = JournalEspion()

    KeePassXC(_base(tmp_path), journal, spawn=spawn).ssh_add(_DEPLOY, lifetime=60)

    ((argv, options),) = spawn.appels
    assert "env" not in options
    autres = [*argv, *journal.messages]
    autres += [repr(valeur) for cle, valeur in options.items() if cle != "input"]
    assert all("sentinelle" not in texte for texte in autres)


def test_ssh_add_aucun_fichier_temporaire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interdit(*_: object, **__: object) -> None:
        raise AssertionError("fichier temporaire interdit")

    config = _base(tmp_path)
    monkeypatch.setattr(tempfile, "mkstemp", interdit)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", interdit)

    assert KeePassXC(config, spawn=EspionSpawn()).ssh_add(_DEPLOY) == 0
