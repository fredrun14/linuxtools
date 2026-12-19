"""Copie d'un secret dans le presse-papiers, effacée après un délai (T9)."""

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import KeePassXCError
from linuxtools.keepassxc.models import EntryQuery

from .conftest import SECRET_FORGEJO, JournalEspion, creer_base

_FORGEJO = EntryQuery(word="forgejo")


class FauxPressePapiers:
    """Faux `spawn` : simule `wl-copy` et `wl-paste` autour d'un contenu."""

    def __init__(self, *, copy_echoue: Exception | None = None) -> None:
        self.contenu = ""
        self.appels: list[list[str]] = []
        self.options: list[dict[str, Any]] = []
        self.copy_echoue = copy_echoue

    def __call__(
        self, argv: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[Any]:
        self.appels.append(argv)
        self.options.append(kwargs)
        if argv[0] == "wl-paste":
            return subprocess.CompletedProcess(argv, 0, stdout=self.contenu)
        if "--clear" in argv:
            self.contenu = ""
        else:
            if self.copy_echoue is not None:
                raise self.copy_echoue
            self.contenu = kwargs["input"]
        return subprocess.CompletedProcess(argv, 0)


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


def _client(
    config: KeePassXCConfig,
    spawn: FauxPressePapiers,
    sleep: Callable[[float], None] = lambda _: None,
) -> KeePassXC:
    return KeePassXC(config, JournalEspion(), spawn=spawn, sleep=sleep)


def test_copy_efface_apres_delai(config: KeePassXCConfig) -> None:
    presse = FauxPressePapiers()
    attentes: list[float] = []
    contenu_pendant: list[str] = []

    def dormir(secondes: float) -> None:
        attentes.append(secondes)
        contenu_pendant.append(presse.contenu)

    _client(config, presse, dormir).copy_to_clipboard(_FORGEJO, delay=7)

    assert attentes == [7]
    assert contenu_pendant == [SECRET_FORGEJO]
    assert presse.contenu == ""
    assert presse.appels[0] == ["wl-copy", "--sensitive", "--type", "text/plain"]


def test_copy_delai_par_defaut_de_la_configuration(config: KeePassXCConfig) -> None:
    attentes: list[float] = []

    _client(config, FauxPressePapiers(), attentes.append).copy_to_clipboard(_FORGEJO)

    assert attentes == [10]


def test_copy_n_efface_pas_si_le_presse_papiers_a_change(
    config: KeePassXCConfig,
) -> None:
    presse = FauxPressePapiers()

    def autre_copie(_: float) -> None:
        presse.contenu = "autre chose"

    _client(config, presse, autre_copie).copy_to_clipboard(_FORGEJO)

    assert presse.contenu == "autre chose"
    assert ["wl-copy", "--clear"] not in presse.appels


def test_copy_efface_meme_si_sleep_interrompu(config: KeePassXCConfig) -> None:
    presse = FauxPressePapiers()

    def interrompu(_: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _client(config, presse, interrompu).copy_to_clipboard(_FORGEJO)

    assert presse.contenu == ""


@pytest.mark.parametrize("delai", [0, -1, 301, True, 2.0])
def test_copy_delai_hors_borne_refuse(config: KeePassXCConfig, delai: int) -> None:
    presse = FauxPressePapiers()

    with pytest.raises(ValueError, match="délai"):
        _client(config, presse).copy_to_clipboard(_FORGEJO, delay=delai)

    assert presse.appels == []


@pytest.mark.parametrize(
    "echec",
    [FileNotFoundError("wl-copy"), subprocess.CalledProcessError(1, ["wl-copy"])],
)
def test_copy_wl_copy_absent_traduit_en_keepassxcerror(
    config: KeePassXCConfig, echec: Exception
) -> None:
    presse = FauxPressePapiers(copy_echoue=echec)

    with pytest.raises(KeePassXCError, match="wl-copy") as info:
        _client(config, presse).copy_to_clipboard(_FORGEJO)

    assert SECRET_FORGEJO not in str(info.value)
    assert len(presse.appels) == 1


def test_copy_secret_jamais_en_argv(config: KeePassXCConfig) -> None:
    presse = FauxPressePapiers()

    _client(config, presse).copy_to_clipboard(_FORGEJO)

    assert all(SECRET_FORGEJO not in mot for argv in presse.appels for mot in argv)
    assert presse.options[0]["input"] == SECRET_FORGEJO
