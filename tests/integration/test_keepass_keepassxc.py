"""Interopérabilité du module `keepass` avec KeePassXC (A-08), via `keepassxc-cli`."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from linuxtools.keepass import Cipher, Database, KdfAlgorithm, KdfSettings

_CLI = shutil.which("keepassxc-cli")
# Mot de passe jetable factice, transmis par l'entrée standard uniquement.
_MASTER = "mdp-maitre-jetable"
_SECRET = "secret-jetable"

pytestmark = [
    pytest.mark.integration,
    # Hors CI l'outil peut manquer (saut) ; en CI son absence doit échouer.
    pytest.mark.skipif(
        _CLI is None and not os.environ.get("CI"),
        reason="keepassxc-cli absent",
    ),
]

_AES_KDF = KdfSettings(algorithm=KdfAlgorithm.AES_KDF, iterations=1000)
_ARGON2ID = KdfSettings(memory_kib=8192, iterations=2)
_ARGON2D = KdfSettings(algorithm=KdfAlgorithm.ARGON2D, memory_kib=8192, iterations=2)
_COMBINAISONS = [
    pytest.param(Cipher.AES256, _AES_KDF, id="aes256-aeskdf"),
    pytest.param(Cipher.AES256, _ARGON2ID, id="aes256-argon2id"),
    pytest.param(Cipher.CHACHA20, _ARGON2D, id="chacha20-argon2d"),
    pytest.param(Cipher.CHACHA20, _AES_KDF, id="chacha20-aeskdf"),
]


def _cli(*args: str | Path, stdin: str = _MASTER) -> str:
    """Lance `keepassxc-cli` (mots de passe sur stdin) et retourne sa sortie."""
    assert _CLI is not None  # garanti : échec franc en CI sans l'outil
    completed = subprocess.run(  # noqa: S603 - argv fixe, base dans tmp_path
        [_CLI, *map(str, args)],
        input=f"{stdin}\n",
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=True,
    )
    return completed.stdout


@pytest.mark.parametrize(("cipher", "kdf"), _COMBINAISONS)
def test_base_creee_lue_par_keepassxc_cli(
    tmp_path: Path, cipher: Cipher, kdf: KdfSettings
) -> None:
    """Une base écrite par le module est relue par KeePassXC, champ protégé compris."""
    path = tmp_path / "base.kdbx"
    database = Database.create(password=_MASTER, cipher=cipher, kdf=kdf)
    entry = database.root.add_entry("Serveur", username="alice", password=_SECRET)
    entry.set_custom_property("Jeton", _SECRET, protect=True)
    database.save(path)

    assert "Serveur" in _cli("ls", "-q", path).splitlines()
    assert _cli("show", "-q", "-s", "-a", "Password", path, "Serveur") == f"{_SECRET}\n"
    assert _cli("show", "-q", "-s", "-a", "Jeton", path, "Serveur") == f"{_SECRET}\n"
    assert _cli("show", "-q", "-a", "UserName", path, "Serveur") == "alice\n"


def test_base_modifiee_par_keepassxc_relue_par_le_module(tmp_path: Path) -> None:
    """Une entrée ajoutée puis éditée par KeePassXC est relue par le module."""
    path = tmp_path / "base.kdbx"
    Database.create(password=_MASTER, kdf=_ARGON2ID).save(path)

    _cli(
        "add", "-q", "-u", "bob", "-p", path, "Nouvelle", stdin=f"{_MASTER}\n{_SECRET}"
    )
    _cli("edit", "-q", "--url", "https://exemple.test", path, "Nouvelle")

    entry = Database.open(path, password=_MASTER).root.find_entries(title="Nouvelle")[0]
    assert (entry.username, entry.password, entry.url) == (
        "bob",
        _SECRET,
        "https://exemple.test",
    )
