"""Clé SSH restituée à un vrai `ssh-agent` jetable (T4, T9, avenant 9 : A-25, F-34).

Tout vit dans `tmp_path` : clé `ssh-keygen` (sans phrase, ou chiffrée et jointe),
agent (socket), base dédiée. L'aide askpass est celle du venv (`uv sync`).
`HOME` et `SSH_AUTH_SOCK` sont patchés vers `tmp_path` : ni `~/.ssh` ni l'agent de
l'utilisateur ne sont touchés. L'agent tourne au premier plan (`-D`) et s'arrête par
son PID en fin de test.
"""

import functools
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from linuxtools.keepassxc.client import (
    SSH_KEY_ATTRIBUTE,
    SSH_KEY_KIND,
    KeePassXC,
    ssh_key_attachments,
)
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.models import EntryQuery, NewEntry
from linuxtools.logging import StderrLogger

_OUTILS_ABSENTS = [
    o for o in ("ssh-keygen", "ssh-agent", "ssh-add") if not shutil.which(o)
]

pytestmark = [
    pytest.mark.integration,
    # Hors CI les outils peuvent manquer (saut) ; en CI leur absence doit échouer.
    pytest.mark.skipif(
        bool(_OUTILS_ABSENTS) and not os.environ.get("CI"),
        reason=f"absents : {_OUTILS_ABSENTS}",
    ),
]


def _lancer(*argv: str) -> str:
    """Lance un outil OpenSSH (argv fixe) et rend sa sortie."""
    return subprocess.run(  # noqa: S603 - argv fixe, fichiers dans tmp_path
        argv, capture_output=True, text=True, timeout=30, check=True
    ).stdout


@pytest.fixture
def agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """`ssh-agent` jetable sur `tmp_path/agent.sock`, arrêté par son PID."""
    socket = tmp_path / "agent.sock"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SSH_AUTH_SOCK", str(socket))
    process = subprocess.Popen(  # noqa: S603 - argv fixe
        ["ssh-agent", "-D", "-a", str(socket)],  # noqa: S607 - résolu par PATH
        stdout=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):  # au plus 5 s pour que la socket apparaisse
            if socket.exists():
                break
            time.sleep(0.1)
        assert socket.exists(), "ssh-agent jetable non démarré"
        yield
    finally:
        process.terminate()
        process.wait(timeout=10)


def _cle_et_client(
    dossier: Path, phrase: str, *, timeout: float | None = None
) -> tuple[Path, str, KeePassXC]:
    """Clé `ssh-keygen` jetable (phrase `phrase`), son empreinte, base dédiée."""
    cle = dossier / "id_jetable"
    _lancer(
        "ssh-keygen",
        "-q",
        "-t",
        "ed25519",
        "-N",
        phrase,
        "-C",
        "jetable",
        "-f",
        str(cle),
    )
    empreinte = _lancer("ssh-keygen", "-lf", f"{cle}.pub").split()[1]
    mot_de_passe = dossier / "scripts.pass"
    mot_de_passe.touch(mode=0o600)
    mot_de_passe.write_text("mdp-maitre-jetable", encoding="utf-8")
    config = KeePassXCConfig(dossier / "scripts.kdbx", password_file=mot_de_passe)
    KeePassXC.create(config, StderrLogger())
    spawn = functools.partial(subprocess.run, timeout=timeout)
    return cle, empreinte, KeePassXC(config, StderrLogger(), spawn=spawn)


@pytest.mark.usefixtures("agent")
def test_ssh_add_cle_acceptee_par_l_agent(tmp_path: Path) -> None:
    cle, empreinte, client = _cle_et_client(tmp_path, "")
    client.add(
        NewEntry(
            folder=(),
            label="deploy",
            username="fred",
            attributes={SSH_KEY_ATTRIBUTE: SSH_KEY_KIND},
            secret=cle.read_text(encoding="utf-8"),
        )
    )

    assert client.ssh_add(EntryQuery(word="deploy"), lifetime=60) == 0

    assert empreinte in _lancer("ssh-add", "-l")
    # Aucun fichier hors de ceux du test (ni ~/.ssh sous le HOME patché)
    assert {p.name for p in tmp_path.iterdir()} == {
        "id_jetable",
        "id_jetable.pub",
        "agent.sock",
        "scripts.kdbx",
        "scripts.pass",
    }


@pytest.mark.usefixtures("agent")
def test_ssh_add_cle_chiffree_jointe_acceptee_par_l_agent(tmp_path: Path) -> None:
    # Phrase jetable : en argv de ssh-keygen pour le test seul, jamais par le client
    cle, empreinte, client = _cle_et_client(tmp_path, "phrase-jetable")
    client.add(
        NewEntry(
            folder=(),
            label="deploy",
            username="fred",
            attributes={SSH_KEY_ATTRIBUTE: SSH_KEY_KIND},
            secret="phrase-jetable",
            attachments=ssh_key_attachments(cle),
        )
    )

    assert client.ssh_add(EntryQuery(word="deploy"), lifetime=60) == 0

    assert empreinte in _lancer("ssh-add", "-l")
    assert {p.name for p in tmp_path.iterdir()} == {
        "id_jetable",
        "id_jetable.pub",
        "agent.sock",
        "scripts.kdbx",
        "scripts.pass",
    }


@pytest.mark.usefixtures("agent")
def test_ssh_add_phrase_fausse_refusee_par_ssh_add(tmp_path: Path) -> None:
    # Délai : une aide qui bouclerait ferait échouer le test au lieu de le bloquer
    cle, empreinte, client = _cle_et_client(tmp_path, "phrase-jetable", timeout=30)
    client.add(
        NewEntry(
            folder=(),
            label="deploy",
            username="fred",
            attributes={SSH_KEY_ATTRIBUTE: SSH_KEY_KIND},
            secret="phrase-fausse",
            attachments=ssh_key_attachments(cle),
        )
    )

    assert client.ssh_add(EntryQuery(word="deploy")) == 1

    # Agent vide : `ssh-add -l` rend 1, sans l'empreinte
    liste = subprocess.run(
        ["ssh-add", "-l"],  # noqa: S607 - résolu par PATH
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert empreinte not in liste.stdout
