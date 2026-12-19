"""Copie d'un secret dans le presse-papiers, effacée après un délai (T9)."""

import signal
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
    """Faux `spawn` : simule `wl-copy` et `wl-paste` en respectant les options.

    Le presse-papiers est un contenu en octets ; `wl-paste` rend `None` sans
    `stdout=PIPE`, des octets sans `text`, une `str` avec `text=True`.
    """

    def __init__(
        self,
        *,
        copy_echoue: Exception | None = None,
        paste_echoue: Exception | None = None,
        paste_code: int = 0,
        clear_code: int = 0,
    ) -> None:
        self.contenu = b""
        self.mime = "text/plain"
        self.appels: list[list[str]] = []
        self.options: list[dict[str, Any]] = []
        self.copy_echoue = copy_echoue
        self.paste_echoue = paste_echoue
        self.paste_code = paste_code
        self.clear_code = clear_code

    def __call__(
        self, argv: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[Any]:
        self.appels.append(argv)
        self.options.append(kwargs)
        if argv[0] == "wl-paste":
            if self.paste_echoue is not None:
                raise self.paste_echoue
            sortie: Any = None
            code = self.paste_code
            # Comme le vrai wl-paste : un `--type` absent du contenu échoue
            if "--type" in argv and argv[argv.index("--type") + 1] != self.mime:
                code = 1
            if kwargs.get("stdout") == subprocess.PIPE:
                brut = self.contenu if code == 0 else b""
                sortie = brut.decode() if kwargs.get("text") else brut
            return subprocess.CompletedProcess(argv, code, stdout=sortie)
        if "--clear" in argv:
            if self.clear_code:
                return subprocess.CompletedProcess(argv, self.clear_code)
            self.contenu = b""
        else:
            if self.copy_echoue is not None:
                raise self.copy_echoue
            # Comme subprocess : une `str` n'est acceptée qu'avec `text=True`
            assert isinstance(kwargs["input"], bytes)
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
    contenu_pendant: list[bytes] = []

    def dormir(secondes: float) -> None:
        attentes.append(secondes)
        contenu_pendant.append(presse.contenu)

    _client(config, presse, dormir).copy_to_clipboard(_FORGEJO, delay=7)

    assert attentes == [7]
    assert contenu_pendant == [SECRET_FORGEJO.encode()]
    assert presse.contenu == b""
    assert presse.appels[0] == ["wl-copy", "--sensitive", "--type", "text/plain"]


def test_copy_secret_non_ascii_transmis_en_utf8(config: KeePassXCConfig) -> None:
    presse = FauxPressePapiers()
    KeePassXC(config, JournalEspion()).update_secret(_FORGEJO, "päss é€")
    pendant: list[bytes] = []

    _client(config, presse, lambda _: pendant.append(presse.contenu)).copy_to_clipboard(
        _FORGEJO
    )

    assert pendant == [b"p\xc3\xa4ss \xc3\xa9\xe2\x82\xac"]
    assert presse.contenu == b""


def test_copy_delai_par_defaut_de_la_configuration(config: KeePassXCConfig) -> None:
    attentes: list[float] = []

    _client(config, FauxPressePapiers(), attentes.append).copy_to_clipboard(_FORGEJO)

    assert attentes == [10]


def test_copy_n_efface_pas_si_le_presse_papiers_a_change(
    config: KeePassXCConfig,
) -> None:
    presse = FauxPressePapiers()

    def autre_copie(_: float) -> None:
        presse.contenu = b"autre chose"

    _client(config, presse, autre_copie).copy_to_clipboard(_FORGEJO)

    assert presse.contenu == b"autre chose"
    assert ["wl-copy", "--clear"] not in presse.appels


def test_copy_efface_meme_si_sleep_interrompu(config: KeePassXCConfig) -> None:
    presse = FauxPressePapiers()

    def interrompu(_: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _client(config, presse, interrompu).copy_to_clipboard(_FORGEJO)

    assert presse.contenu == b""


def test_copy_contexte_waiting_entoure_la_lecture_et_le_sleep(
    config: KeePassXCConfig,
) -> None:
    evenements: list[str] = []

    class Contexte:
        """Contexte espion : consigne l'entrée et la sortie."""

        def __enter__(self) -> None:
            evenements.append("entree")

        def __exit__(self, *_: object) -> None:
            evenements.append("sortie")

    class PresseEspion(FauxPressePapiers):
        def __call__(self, argv: list[str], **kwargs: Any) -> Any:
            evenements.append(argv[0])
            return super().__call__(argv, **kwargs)

    presse = PresseEspion()
    client = _client(config, presse, lambda _: evenements.append("sleep"))

    client.copy_to_clipboard(_FORGEJO, waiting=Contexte)

    assert evenements == [
        *("entree", "sortie"),  # lecture du secret
        "wl-copy",
        *("entree", "sleep", "sortie"),
        *("wl-paste", "wl-copy"),
    ]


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
    assert presse.options[0]["input"] == SECRET_FORGEJO.encode()


def test_copy_options_de_chaque_appel(config: KeePassXCConfig) -> None:
    presse = FauxPressePapiers()

    _client(config, presse).copy_to_clipboard(_FORGEJO)

    copie, lecture, effacement = presse.options
    assert copie["stdout"] == subprocess.DEVNULL
    assert copie["stderr"] == subprocess.DEVNULL
    assert copie["check"] is True
    assert "text" not in copie
    assert presse.appels[1] == ["wl-paste", "--no-newline"]
    assert lecture["stdout"] == subprocess.PIPE
    assert lecture["stderr"] == subprocess.DEVNULL
    assert "text" not in lecture
    assert effacement["check"] is False
    # Ni stdin ni stderr du terminal : avec `stty tostop`, une écriture d'un
    # groupe d'arrière-plan le stopperait (SIGTTOU) et l'attente serait sans fin
    assert lecture.get("stdin") == subprocess.DEVNULL
    assert effacement.get("stdin") == subprocess.DEVNULL
    assert effacement.get("stderr") == subprocess.DEVNULL
    assert effacement.get("stdout") == subprocess.DEVNULL
    assert all("shell" not in options for options in presse.options)
    # Groupe de processus propre : un Ctrl-C du terminal ne les tue pas
    assert [options["process_group"] for options in presse.options] == [0, 0, 0]


def test_copy_contenu_non_texte_laisse_intact_sans_erreur(
    config: KeePassXCConfig,
) -> None:
    presse = FauxPressePapiers()

    def copie_image(_: float) -> None:
        presse.contenu = b"\xff\xd8\xff"
        presse.mime = "image/jpeg"

    _client(config, presse, copie_image).copy_to_clipboard(_FORGEJO)

    assert presse.contenu == b"\xff\xd8\xff"
    assert ["wl-copy", "--clear"] not in presse.appels


@pytest.mark.parametrize(
    "paste",
    [{"paste_code": 1}, {"paste_echoue": FileNotFoundError("wl-paste")}],
)
def test_copy_efface_si_wl_paste_echoue(
    config: KeePassXCConfig, paste: dict[str, Any]
) -> None:
    presse = FauxPressePapiers(**paste)

    _client(config, presse).copy_to_clipboard(_FORGEJO)

    assert ["wl-copy", "--clear"] in presse.appels
    assert presse.contenu == b""


def test_copy_interruption_non_masquee_par_wl_paste_en_echec(
    config: KeePassXCConfig,
) -> None:
    presse = FauxPressePapiers(paste_echoue=FileNotFoundError("wl-paste"))

    def interrompu(_: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _client(config, presse, interrompu).copy_to_clipboard(_FORGEJO)

    assert presse.contenu == b""


@pytest.mark.parametrize("code", [1, -signal.SIGINT])  # échec, ou tué
def test_copy_effacement_en_echec_leve_sans_citer_le_secret(
    config: KeePassXCConfig, code: int
) -> None:
    presse = FauxPressePapiers(clear_code=code)

    with pytest.raises(KeePassXCError, match="--clear") as info:
        _client(config, presse).copy_to_clipboard(_FORGEJO)

    assert SECRET_FORGEJO not in str(info.value)
