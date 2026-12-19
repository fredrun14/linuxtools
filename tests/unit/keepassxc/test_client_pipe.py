"""Transmission du secret par stdin à une commande (T10, avenant 6)."""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import AmbiguousEntryError, EntryNotFoundError
from linuxtools.keepassxc.models import EntryQuery

from .conftest import MOT_DE_PASSE, SECRET_FORGEJO, JournalEspion, creer_base

_FORGEJO = EntryQuery(word="forgejo")
_COMMANDE = ["systemd-creds", "encrypt", "--name=forgejo", "-", "-"]


class FauxSpawn:
    """Faux `spawn` : enregistre l'appel et rend un code de retour fixé."""

    def __init__(self, code: int = 0, echec: Exception | None = None) -> None:
        self.code = code
        self.echec = echec
        self.appels: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(
        self, argv: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[Any]:
        self.appels.append((argv, kwargs))
        # Comme subprocess : une `str` n'est acceptée qu'avec `text=True`
        if not kwargs.get("text"):
            assert isinstance(kwargs["input"], bytes)
        if self.echec is not None:
            raise self.echec
        return subprocess.CompletedProcess(argv, self.code)


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


def test_pipe_envoie_le_secret_sur_stdin(config: KeePassXCConfig) -> None:
    spawn = FauxSpawn()

    KeePassXC(config, JournalEspion(), spawn=spawn).pipe_secret(_FORGEJO, _COMMANDE)

    ((argv, options),) = spawn.appels
    assert argv == _COMMANDE
    assert options["input"] == SECRET_FORGEJO.encode()
    assert options["check"] is False
    assert "text" not in options
    assert "shell" not in options
    # Sortie non capturée : la commande hérite de stdout et stderr
    assert "stdout" not in options
    assert "stderr" not in options
    assert "capture_output" not in options


def test_pipe_secret_non_ascii_transmis_en_utf8(config: KeePassXCConfig) -> None:
    spawn = FauxSpawn()
    KeePassXC(config, JournalEspion()).update_secret(_FORGEJO, "päss é€")

    KeePassXC(config, JournalEspion(), spawn=spawn).pipe_secret(_FORGEJO, _COMMANDE)

    assert spawn.appels[0][1]["input"] == b"p\xc3\xa4ss \xc3\xa9\xe2\x82\xac"


def test_pipe_retourne_le_code_de_la_commande(config: KeePassXCConfig) -> None:
    client = KeePassXC(config, spawn=FauxSpawn(code=3))

    assert client.pipe_secret(_FORGEJO, _COMMANDE) == 3


def test_pipe_commande_introuvable_rend_127(config: KeePassXCConfig) -> None:
    spawn = FauxSpawn(echec=FileNotFoundError("age"))

    assert KeePassXC(config, spawn=spawn).pipe_secret(_FORGEJO, ["age"]) == 127


def test_pipe_commande_vide_refusee(config: KeePassXCConfig) -> None:
    spawn = FauxSpawn()

    with pytest.raises(ValueError, match="commande"):
        KeePassXC(config, spawn=spawn).pipe_secret(_FORGEJO, [])

    assert spawn.appels == []


def test_pipe_commande_str_refusee_sans_rien_lancer(
    config: KeePassXCConfig,
) -> None:
    spawn = FauxSpawn()
    journal = JournalEspion()
    commande: Any = "age -e"  # contourne le typage : on teste la garde d'exécution

    with pytest.raises(TypeError, match="liste") as info:
        KeePassXC(config, journal, spawn=spawn).pipe_secret(_FORGEJO, commande)

    assert spawn.appels == []
    assert SECRET_FORGEJO not in str(info.value)
    assert journal.messages == []


@pytest.mark.parametrize(
    ("requete", "erreur"),
    [
        (EntryQuery(word="inconnu"), EntryNotFoundError),
        (EntryQuery(word="token"), AmbiguousEntryError),
    ],
)
def test_pipe_sans_correspondance_unique_ne_lance_rien(
    config: KeePassXCConfig, requete: EntryQuery, erreur: type[Exception]
) -> None:
    spawn = FauxSpawn()

    with pytest.raises(erreur):
        KeePassXC(config, spawn=spawn).pipe_secret(requete, _COMMANDE)

    assert spawn.appels == []


def test_pipe_secret_jamais_en_argv_ni_environnement(
    config: KeePassXCConfig,
) -> None:
    spawn = FauxSpawn()
    journal = JournalEspion()

    KeePassXC(config, journal, spawn=spawn).pipe_secret(_FORGEJO, _COMMANDE)

    ((argv, options),) = spawn.appels
    assert all(SECRET_FORGEJO not in mot for mot in argv)
    assert "env" not in options
    assert all(
        SECRET_FORGEJO not in str(valeur)
        for cle, valeur in options.items()
        if cle != "input"
    )
    assert all(
        SECRET_FORGEJO not in m and MOT_DE_PASSE not in m for m in journal.messages
    )
