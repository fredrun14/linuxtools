"""CLI `python -m linuxtools.keepassxc` : sous-commandes, codes, flux (T11)."""

import contextlib
import dataclasses
import getpass
import os
import runpy
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import FrameType
from typing import Any

import pytest

from linuxtools.errors.exceptions import ApplicationError
from linuxtools.keepassxc.cli import _Interruption, _Terminated, askpass, main
from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.models import EntryQuery
from linuxtools.logging.stderr_logger import StderrLogger

from .conftest import (
    CLE_OPENSSH,
    MOT_DE_PASSE,
    SECRET_GITHUB,
    EspionSpawn,
    FauxStdin,
    ajouter_cle_ssh,
    creer_base,
    ecrire_toml,
    fichiers,
    ouvrir_par_api_publique,
)


def _stdin(
    monkeypatch: pytest.MonkeyPatch, contenu: bytes = b"", *, terminal: bool = False
) -> None:
    monkeypatch.setattr(sys, "stdin", FauxStdin(contenu, terminal=terminal))


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


@pytest.fixture
def spawn() -> EspionSpawn:
    return EspionSpawn()


@pytest.fixture
def client(config: KeePassXCConfig, spawn: EspionSpawn) -> KeePassXC:
    return KeePassXC(config, StderrLogger(), spawn=spawn, sleep=lambda _: None)


def _temoin(signum: int) -> Iterator[Callable[[int, FrameType | None], None]]:
    """Pose un gestionnaire témoin pour ``signum``, restauré à la fin du test."""

    def temoin(_signum: int, _frame: FrameType | None) -> None:
        pass

    avant = signal.signal(signum, temoin)
    yield temoin
    signal.signal(signum, avant)


@pytest.fixture
def temoin_sigterm() -> Iterator[Callable[[int, FrameType | None], None]]:
    yield from _temoin(signal.SIGTERM)


@pytest.fixture
def temoin_sigint() -> Iterator[Callable[[int, FrameType | None], None]]:
    # Remplace KeyboardInterrupt : un SIGINT non intercepté ne stoppe pas pytest
    yield from _temoin(signal.SIGINT)


@pytest.fixture
def temoin_sighup() -> Iterator[Callable[[int, FrameType | None], None]]:
    # Remplace l'action par défaut de SIGHUP : terminer pytest
    yield from _temoin(signal.SIGHUP)


class _SpawnSignal(EspionSpawn):
    """Envoie un signal au processus au lancement d'une commande donnée.

    ``signaux`` associe un mot d'argv (``wl-paste``, ``--clear``) au signal.
    """

    def __init__(self, signaux: dict[str, int]) -> None:
        super().__init__()
        self.signaux = signaux

    def __call__(
        self, argv: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[Any]:
        for mot, signum in self.signaux.items():
            if mot in argv:
                os.kill(os.getpid(), signum)
        return super().__call__(argv, **kwargs)


def test_cli_add_update_clip_pipe(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    client: KeePassXC,
    spawn: EspionSpawn,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _stdin(monkeypatch, b"premier-secret\n")
    assert (
        main(["add", "Scripts/nouveau", "--user", "fred", "--attr", "tag=n"], client)
        == 0
    )
    _stdin(monkeypatch, b"second-secret\n")
    assert main(["update", "nouveau"], client) == 0
    assert client.get_secret(EntryQuery(word="nouveau")) == "second-secret"

    assert main(["clip", "--delay", "5", "tag=n"], client) == 0
    assert signal.getsignal(signal.SIGTERM) is temoin_sigterm
    assert spawn.appels[0][1]["input"] == b"second-secret"

    assert main(["pipe", "tag=n", "--", "age", "-e"], client) == 0
    assert spawn.appels[-1][0] == ["age", "-e"]
    assert spawn.appels[-1][1]["input"] == b"second-secret"
    # Aucun secret sur stdout (F-11)
    assert capsys.readouterr().out == ""


def test_cli_requete_attribut_dont_la_valeur_contient_un_egal(
    client: KeePassXC, spawn: EspionSpawn, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stdin(monkeypatch, b"secret-egal\n")
    assert main(["add", "egal", "--user", "fred", "--attr", "tag=a=b"], client) == 0
    # Lecture directe de la base : l'attribut enregistré, hors de l'analyseur CLI
    base, _, _ = client._open()
    [entree] = base.root.find_entries(title="egal")
    assert entree.custom_properties == {"tag": "a=b"}

    assert main(["clip", "--delay", "5", "tag=a=b"], client) == 0

    assert spawn.appels[0][1]["input"] == b"secret-egal"


def test_cli_add_generate_ignore_stdin_et_respecte_la_longueur(
    client: KeePassXC, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stdin(monkeypatch, b"ignore")

    code = main(["add", "g", "--user", "fred", "--generate", "--length", "20"], client)

    assert code == 0
    assert len(client.get_secret(EntryQuery(word="g"))) == 20


def test_cli_add_length_sans_generate_est_un_usage_invalide(
    client: KeePassXC, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stdin(monkeypatch, b"x")

    assert main(["add", "g", "--user", "fred", "--length", "20"], client) == 2


def test_cli_add_generate_longueur_nulle_est_un_usage_invalide(
    client: KeePassXC, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stdin(monkeypatch)

    assert (
        main(["add", "g", "--user", "fred", "--generate", "--length", "0"], client) == 2
    )


@pytest.mark.parametrize("dossier", ["", "A//B", "A/", "/A", 'a"b'])
def test_cli_mkdir_code_2_pour_noms_invalides(
    client: KeePassXC, capsys: pytest.CaptureFixture[str], dossier: str
) -> None:
    assert main(["mkdir", dossier], client) == 2

    # Message de `_check_names`, pas celui d'argparse (verbe inconnu)
    erreur = capsys.readouterr().err
    assert "dossier invalide" in erreur
    assert "invalid choice" not in erreur


def test_cli_mkdir_code_0_cree_ou_present_stdout_vide(
    client: KeePassXC, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["mkdir", "A/B"], client) == 0
    assert main(["mkdir", "A/B"], client) == 0

    assert client._open()[0].root.group_at(["A", "B"]) is not None
    assert capsys.readouterr().out == ""


def test_cli_mkdir_erreur_client_code_1_message_constant(
    client: KeePassXC, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["mkdir", "Corbeille/Neuf"], client) == 1

    erreur = capsys.readouterr().err
    assert "corbeille" in erreur
    assert "Traceback" not in erreur


def test_cli_aide_liste_mkdir(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert "mkdir" in capsys.readouterr().out


def test_cli_un_seul_mode(client: KeePassXC) -> None:
    assert main([], client) == 2
    assert main(["add", "clip"], client) == 2


def test_cli_codes_de_sortie(
    client: KeePassXC,
    config: KeePassXCConfig,
    spawn: EspionSpawn,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    spawn.code = 3
    assert main(["pipe", "forgejo", "--", "cmd"], client) == 3
    assert main(["clip", "inconnu"], client) == 1
    assert main(["clip", "token"], client) == 1  # ambigu : deux jetons
    # Fichier de base disparu : OSError traduite en code 1
    config.database.unlink()
    assert main(["clip", "forgejo"], client) == 1
    # Requête à deux mots, secret vide, délai hors borne : usage ou ValueError
    assert main(["clip", "a", "b"], client) == 2
    _stdin(monkeypatch, b"\n")
    assert main(["update", "forgejo"], client) == 2
    assert main(["clip", "--delay", "0", "forgejo"], client) == 2
    assert "erreur" not in capsys.readouterr().out


def test_cli_pipe_coupe_au_premier_double_tiret(
    client: KeePassXC, spawn: EspionSpawn
) -> None:
    code = main(["pipe", "forgejo", "--", "cmd", "--", "reste"], client)

    assert code == 0
    assert spawn.appels[-1][0] == ["cmd", "--", "reste"]


def test_cli_pipe_sans_commande_est_un_usage_invalide(
    client: KeePassXC, spawn: EspionSpawn
) -> None:
    assert main(["pipe", "forgejo"], client) == 2
    assert main(["pipe", "forgejo", "--"], client) == 2
    assert spawn.appels == []


def test_cli_pipe_sans_commande_refuse_avant_toute_saisie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Sans client injecté ni configuration : seul le parseur peut rendre 2
    # (la configuration absente rendrait 1), avant tout getpass
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "vide"))
    _stdin(monkeypatch, terminal=True)

    def interdit(_: str = "") -> str:
        pytest.fail("aucune saisie attendue avant le refus du parseur")

    monkeypatch.setattr(getpass, "getpass", interdit)

    assert main(["pipe", "forgejo"]) == 2


def test_cli_help_sans_configuration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "vide"))

    assert main(["--help"]) == 0
    assert main(["pipe", "--help"]) == 0
    assert "init" in capsys.readouterr().out


def test_cli_sigterm_pendant_clip_efface_et_rend_143(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
    spawn: EspionSpawn,
) -> None:
    def interrompre(_: float) -> None:
        os.kill(os.getpid(), signal.SIGTERM)

    client = KeePassXC(config, spawn=spawn, sleep=interrompre)

    code = main(["clip", "forgejo"], client)

    assert code == 143
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]
    assert signal.getsignal(signal.SIGTERM) is temoin_sigterm


def test_cli_second_sigterm_pendant_l_effacement_n_interrompt_pas_l_effacement(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
) -> None:
    class SpawnInterrompu(EspionSpawn):
        """Reçoit un second SIGTERM au moment de lire le presse-papiers."""

        def __call__(
            self, argv: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[Any]:
            if argv[0] == "wl-paste":
                os.kill(os.getpid(), signal.SIGTERM)
            return super().__call__(argv, **kwargs)

    spawn = SpawnInterrompu()
    client = KeePassXC(
        config,
        spawn=spawn,
        sleep=lambda _: os.kill(os.getpid(), signal.SIGTERM),
    )

    code = main(["clip", "forgejo"], client)

    assert code == 143
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]
    assert signal.getsignal(signal.SIGTERM) is temoin_sigterm
    # SIGTERM n'est plus bloqué une fois le gestionnaire restauré
    assert signal.SIGTERM not in signal.pthread_sigmask(signal.SIG_BLOCK, [])


def test_cli_premier_sigterm_hors_attente_n_empeche_pas_l_effacement(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
) -> None:
    class SpawnInterrompu(EspionSpawn):
        """Reçoit le premier SIGTERM au moment de lire le presse-papiers."""

        def __call__(
            self, argv: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[Any]:
            if argv[0] == "wl-paste":
                os.kill(os.getpid(), signal.SIGTERM)
            return super().__call__(argv, **kwargs)

    spawn = SpawnInterrompu()
    client = KeePassXC(config, spawn=spawn, sleep=lambda _: None)

    code = main(["clip", "forgejo"], client)

    assert code == 143
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]
    assert signal.getsignal(signal.SIGTERM) is temoin_sigterm


def test_interruption_handler_ne_leve_qu_une_fois_par_attente() -> None:
    signals = _Interruption()
    signals._waiting = True

    with pytest.raises(_Terminated):
        signals.handler(signal.SIGTERM, None)

    assert signals._waiting is False
    signals.handler(signal.SIGINT, None)
    assert signals.received == signal.SIGTERM  # le premier signal fixe le code


def test_cli_sigterm_au_retour_de_enter_puis_pendant_wl_paste_efface_quand_meme(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = _Interruption.waiting
    entrees: list[int] = []
    declenchements: list[int] = []

    @contextlib.contextmanager
    def waiting_puis_sigterm(self: _Interruption) -> Iterator[None]:
        """SIGTERM reçu au retour de ``__enter__``, hors du ``try`` de l'appelant."""
        entrees.append(1)
        if len(entrees) == 1:  # lecture du secret : contexte inchangé
            with original(self):
                yield
            return
        cm = original(self)  # gardé : sa finalisation baisserait le drapeau
        cm.__enter__()
        declenchements.append(1)
        os.kill(os.getpid(), signal.SIGTERM)
        yield

    monkeypatch.setattr(_Interruption, "waiting", waiting_puis_sigterm)

    class SpawnInterrompu(EspionSpawn):
        """Reçoit un second SIGTERM au moment de lire le presse-papiers."""

        def __call__(
            self, argv: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[Any]:
            if argv[0] == "wl-paste":
                os.kill(os.getpid(), signal.SIGTERM)
            return super().__call__(argv, **kwargs)

    spawn = SpawnInterrompu()
    client = KeePassXC(config, spawn=spawn, sleep=lambda _: None)

    assert main(["clip", "forgejo"], client) == 143
    assert declenchements == [1]
    effacements = [argv for argv, _ in spawn.appels if "--clear" in argv]
    assert effacements == [["wl-copy", "--clear"]]
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]


def test_cli_sigterm_pendant_l_attente_interrompt_le_sleep(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
    spawn: EspionSpawn,
) -> None:
    notes: list[str] = []

    def interrompre(_: float) -> None:
        os.kill(os.getpid(), signal.SIGTERM)
        notes.append("non interrompu")

    client = KeePassXC(config, spawn=spawn, sleep=interrompre)

    assert main(["clip", "forgejo"], client) == 143
    assert notes == []


def test_cli_sigterm_pendant_wl_copy_efface_en_dernier_et_rend_143(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
) -> None:
    class SpawnInterrompu(EspionSpawn):
        """Reçoit SIGTERM au premier ``wl-copy`` (copie, hors attente)."""

        def __call__(
            self, argv: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[Any]:
            if not self.appels:
                os.kill(os.getpid(), signal.SIGTERM)
            return super().__call__(argv, **kwargs)

    spawn = SpawnInterrompu()
    attentes: list[float] = []
    client = KeePassXC(config, spawn=spawn, sleep=attentes.append)

    assert main(["clip", "forgejo"], client) == 143
    # Signal déjà reçu : l'attente est écourtée, l'effacement suit seul
    assert attentes == []
    assert spawn.appels[0][0][0] == "wl-copy"
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]
    assert [a for a, _ in spawn.appels].count(["wl-copy", "--clear"]) == 1


def test_cli_sigterm_pendant_wl_copy_puis_pendant_wl_paste_efface_quand_meme(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
) -> None:
    class SpawnInterrompu(EspionSpawn):
        """Reçoit SIGTERM au premier ``wl-copy``, puis au ``wl-paste``."""

        def __call__(
            self, argv: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[Any]:
            if not self.appels or argv[0] == "wl-paste":
                os.kill(os.getpid(), signal.SIGTERM)
            return super().__call__(argv, **kwargs)

    spawn = SpawnInterrompu()
    client = KeePassXC(config, spawn=spawn, sleep=lambda _: None)

    assert main(["clip", "forgejo"], client) == 143
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]
    assert [a for a, _ in spawn.appels].count(["wl-copy", "--clear"]) == 1


@pytest.mark.parametrize(
    ("signum", "code"),
    [(signal.SIGINT, 130), (signal.SIGHUP, 129), (signal.SIGTERM, 143)],
)
def test_cli_signal_pendant_get_secret_ne_copie_rien(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    temoin_sigint: Callable[[int, FrameType | None], None],
    temoin_sighup: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
    spawn: EspionSpawn,
    monkeypatch: pytest.MonkeyPatch,
    signum: int,
    code: int,
) -> None:
    attentes: list[float] = []
    client = KeePassXC(config, spawn=spawn, sleep=attentes.append)
    lire = client.get_secret

    def lire_interrompu(query: EntryQuery) -> str:
        os.kill(os.getpid(), signum)
        return lire(query)

    monkeypatch.setattr(client, "get_secret", lire_interrompu)

    assert main(["clip", "forgejo"], client) == code
    # Ni copie, ni attente, ni effacement
    assert spawn.appels == []
    assert attentes == []


def test_cli_clip_ne_bloque_pas_sigterm_dans_les_processus_lances(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
) -> None:
    masques: list[bool] = []

    class SpawnEspion(EspionSpawn):
        """Relève, à chaque lancement, si SIGTERM est bloqué (masque hérité)."""

        def __call__(
            self, argv: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[Any]:
            bloque = signal.SIGTERM in signal.pthread_sigmask(signal.SIG_BLOCK, [])
            masques.append(bloque)
            return super().__call__(argv, **kwargs)

    spawn = SpawnEspion()
    client = KeePassXC(config, spawn=spawn, sleep=lambda _: None)

    assert main(["clip", "forgejo"], client) == 0

    assert len(masques) == 3  # wl-copy, wl-paste, wl-copy --clear
    assert masques == [False] * 3


def test_cli_clip_hors_thread_principal_ne_laisse_pas_sigterm_bloque(
    config: KeePassXCConfig,
) -> None:
    spawn = EspionSpawn()
    client = KeePassXC(config, spawn=spawn, sleep=lambda _: None)
    resultat: list[object] = []

    signaux = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
    avant = [signal.getsignal(s) for s in signaux]

    def lancer() -> None:
        resultat.append(main(["clip", "forgejo"], client))
        resultat.append(signal.SIGTERM in signal.pthread_sigmask(signal.SIG_BLOCK, []))

    fil = threading.Thread(target=lancer)
    fil.start()
    fil.join()

    assert resultat == [2, False]  # ValueError du signal : usage, masque intact
    assert spawn.appels == []  # rien copié
    assert [signal.getsignal(s) for s in signaux] == avant


@pytest.mark.parametrize("refuse", [signal.SIGHUP, signal.SIGTERM])
def test_cli_clip_echec_d_un_gestionnaire_restaure_les_precedents(
    temoin_sigint: Callable[[int, FrameType | None], None],
    temoin_sighup: Callable[[int, FrameType | None], None],
    client: KeePassXC,
    spawn: EspionSpawn,
    monkeypatch: pytest.MonkeyPatch,
    refuse: int,
) -> None:
    poser = signal.signal

    def poser_sauf(signum: int, handler: Any) -> Any:
        if signum == refuse:
            raise ValueError("refusé")
        return poser(signum, handler)

    monkeypatch.setattr(signal, "signal", poser_sauf)

    assert main(["clip", "forgejo"], client) == 2
    assert spawn.appels == []
    assert signal.getsignal(signal.SIGINT) is temoin_sigint
    assert signal.getsignal(signal.SIGHUP) is temoin_sighup


@pytest.mark.parametrize("apres", [signal.SIGHUP, signal.SIGTERM])
def test_cli_clip_ctrl_c_pendant_la_pose_des_gestionnaires_les_restaure(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    temoin_sighup: Callable[[int, FrameType | None], None],
    client: KeePassXC,
    monkeypatch: pytest.MonkeyPatch,
    apres: int,
) -> None:
    class CtrlC(Exception):  # noqa: N818 - remplace KeyboardInterrupt
        """Levée par le gestionnaire SIGINT d'origine."""

    def lever(_signum: int, _frame: FrameType | None) -> None:
        raise CtrlC

    poser = signal.signal

    def poser_puis_ctrl_c(signum: int, handler: Any) -> Any:
        """Ctrl-C juste après la pose du gestionnaire ``apres`` de ``clip``."""
        avant = poser(signum, handler)
        if signum == apres and hasattr(handler, "__self__"):
            os.kill(os.getpid(), signal.SIGINT)
        return avant

    avant_sigint = poser(signal.SIGINT, lever)
    try:
        monkeypatch.setattr(signal, "signal", poser_puis_ctrl_c)
        with contextlib.suppress(CtrlC):
            main(["clip", "forgejo"], client)
        monkeypatch.undo()
        assert signal.getsignal(signal.SIGTERM) is temoin_sigterm
        assert signal.getsignal(signal.SIGHUP) is temoin_sighup
        assert signal.getsignal(signal.SIGINT) is lever
    finally:
        poser(signal.SIGINT, avant_sigint)


@pytest.mark.parametrize(
    ("signum", "code"), [(signal.SIGINT, 130), (signal.SIGHUP, 129)]
)
def test_cli_sigint_ou_sighup_pendant_l_attente_l_ecourte_et_efface(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    temoin_sigint: Callable[[int, FrameType | None], None],
    temoin_sighup: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
    spawn: EspionSpawn,
    signum: int,
    code: int,
) -> None:
    notes: list[str] = []

    def interrompre(_: float) -> None:
        os.kill(os.getpid(), signum)
        notes.append("non interrompu")

    client = KeePassXC(config, spawn=spawn, sleep=interrompre)

    assert main(["clip", "forgejo"], client) == code
    assert notes == []
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]
    assert [a for a, _ in spawn.appels].count(["wl-copy", "--clear"]) == 1
    # Les gestionnaires d'origine sont restaurés
    assert signal.getsignal(signal.SIGTERM) is temoin_sigterm
    assert signal.getsignal(signal.SIGINT) is temoin_sigint
    assert signal.getsignal(signal.SIGHUP) is temoin_sighup


@pytest.mark.parametrize(
    ("pendant_l_attente", "signaux", "code"),
    [
        # Double Ctrl-C : attente, puis wl-paste
        (signal.SIGINT, {"wl-paste": signal.SIGINT}, 130),
        # Hors attente, le premier signal fixe le code
        (None, {"wl-paste": signal.SIGTERM, "--clear": signal.SIGINT}, 143),
        (None, {"wl-paste": signal.SIGINT, "--clear": signal.SIGTERM}, 130),
        (signal.SIGHUP, {"wl-paste": signal.SIGINT}, 129),
        (None, {"wl-paste": signal.SIGHUP, "--clear": signal.SIGTERM}, 129),
        (None, {"wl-paste": signal.SIGTERM, "--clear": signal.SIGHUP}, 143),
    ],
)
def test_cli_second_signal_hors_attente_n_empeche_pas_l_effacement(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    temoin_sigint: Callable[[int, FrameType | None], None],
    temoin_sighup: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
    pendant_l_attente: int | None,
    signaux: dict[str, int],
    code: int,
) -> None:
    def attendre(_: float) -> None:
        if pendant_l_attente is not None:
            os.kill(os.getpid(), pendant_l_attente)

    spawn = _SpawnSignal(signaux)
    client = KeePassXC(config, spawn=spawn, sleep=attendre)

    assert main(["clip", "forgejo"], client) == code
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]


def test_cli_sigint_pendant_wl_copy_ecourte_l_attente_et_rend_130(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    temoin_sigint: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
) -> None:
    spawn = _SpawnSignal({"--sensitive": signal.SIGINT})  # premier wl-copy
    attentes: list[float] = []
    client = KeePassXC(config, spawn=spawn, sleep=attentes.append)

    assert main(["clip", "forgejo"], client) == 130
    assert attentes == []
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]
    assert [a for a, _ in spawn.appels].count(["wl-copy", "--clear"]) == 1


def test_cli_sigint_au_retour_de_enter_puis_sigterm_pendant_wl_paste_rend_130(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    temoin_sigint: Callable[[int, FrameType | None], None],
    config: KeePassXCConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = _Interruption.waiting
    entrees: list[int] = []

    @contextlib.contextmanager
    def waiting_puis_sigint(self: _Interruption) -> Iterator[None]:
        """SIGINT reçu au retour de ``__enter__``, hors du ``try`` de l'appelant."""
        entrees.append(1)
        if len(entrees) == 1:  # lecture du secret : contexte inchangé
            with original(self):
                yield
            return
        cm = original(self)  # gardé : sa finalisation baisserait le drapeau
        cm.__enter__()
        os.kill(os.getpid(), signal.SIGINT)
        yield

    monkeypatch.setattr(_Interruption, "waiting", waiting_puis_sigint)
    spawn = _SpawnSignal({"wl-paste": signal.SIGTERM})
    client = KeePassXC(config, spawn=spawn, sleep=lambda _: None)

    assert main(["clip", "forgejo"], client) == 130
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]
    assert [a for a, _ in spawn.appels].count(["wl-copy", "--clear"]) == 1


def test_cli_clip_conserve_le_masque_de_signaux_de_l_appelant(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    client: KeePassXC,
) -> None:
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    try:
        assert main(["clip", "forgejo"], client) == 0
        assert signal.SIGTERM in signal.pthread_sigmask(signal.SIG_BLOCK, [])
    finally:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})


def test_cli_mot_de_passe_getpass_si_terminal(
    config: KeePassXCConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Sans `password_file` en configuration, le mot de passe est demandé
    ecrire_toml(tmp_path, monkeypatch, dataclasses.replace(config, password_file=None))
    saisies = iter([MOT_DE_PASSE, "secret-saisi"])
    monkeypatch.setattr(getpass, "getpass", lambda _="": next(saisies))
    _stdin(monkeypatch, terminal=True)

    code = main(["update", "forgejo"])

    assert code == 0
    client = KeePassXC(config)
    assert client.get_secret(EntryQuery(word="forgejo")) == "secret-saisi"


def test_cli_mot_de_passe_configure_aucun_prompt_meme_au_terminal(
    config: KeePassXCConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ecrire_toml(tmp_path, monkeypatch, config)
    _stdin(monkeypatch, terminal=True)

    def interdit(_: str = "") -> str:
        pytest.fail("aucune saisie attendue : password_file est configuré")

    monkeypatch.setattr(getpass, "getpass", interdit)

    assert main(["add", "Scripts/g", "--user", "fred", "--generate"]) == 0


def test_cli_journal_sur_stderr(
    tmp_path: Path,
    config: KeePassXCConfig,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ecrire_toml(tmp_path, monkeypatch, config)
    _stdin(monkeypatch, b"s3cr3t-ok\n")

    assert main(["add", "Scripts/cli", "--user", "fred"]) == 0
    assert main(["clip", "inconnu"]) == 1

    sortie = capsys.readouterr()
    assert sortie.out == ""
    assert "Scripts/cli" in sortie.err
    assert "ERROR: aucune entrée" in sortie.err
    assert "s3cr3t-ok" not in sortie.err


def test_cli_secret_non_utf8_refuse_sans_fuite(
    client: KeePassXC,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _stdin(monkeypatch, b"mdp-\xffSENTINELLE\n")

    assert main(["update", "forgejo"], client) == 2

    sortie = capsys.readouterr()
    assert "SENTINELLE" not in sortie.out + sortie.err
    assert "UTF-8" in sortie.err


def test_cli_secret_par_getpass_si_terminal(
    client: KeePassXC, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(getpass, "getpass", lambda _="": "saisi-au-clavier")
    _stdin(monkeypatch, terminal=True)

    assert main(["update", "forgejo"], client) == 0
    assert client.get_secret(EntryQuery(word="forgejo")) == "saisi-au-clavier"
    assert client.get_secret(EntryQuery(word="github")) == SECRET_GITHUB


def test_cli_init_cree_la_base_et_affiche_le_chemin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    modele = creer_base(tmp_path)
    neuve = dataclasses.replace(modele, database=tmp_path / "neuve.kdbx")
    ecrire_toml(tmp_path, monkeypatch, neuve)

    assert main(["init"]) == 0

    assert capsys.readouterr().out == f"{neuve.database}\n"
    assert "neuve.kdbx" in fichiers(tmp_path)
    KeePassXC(neuve)._open()
    # Deuxième appel : base existante, aucun écrasement
    avant = neuve.database.read_bytes()
    assert main(["init"]) == 1
    assert neuve.database.read_bytes() == avant


def test_cli_init_refuse_un_lien_casse_sans_creer_la_cible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cle = tmp_path / "cle.key"
    cle.write_bytes(b"cle")
    cle.chmod(0o600)
    cible = tmp_path / "cible-absente.kdbx"
    lien = tmp_path / "base.kdbx"
    lien.symlink_to(cible)
    ecrire_toml(tmp_path, monkeypatch, KeePassXCConfig(database=lien, key_file=cle))

    assert main(["init"]) == 1

    assert not cible.exists()
    assert lien.is_symlink()
    assert fichiers(tmp_path) == {"cle.key", "base.kdbx", "cfg"}


def test_cli_init_mot_de_passe_saisi_deux_fois(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cle = tmp_path / "cle.key"
    cle.write_bytes(b"cle")
    cle.chmod(0o600)
    toml = KeePassXCConfig(database=tmp_path / "neuve.kdbx", key_file=cle)
    ecrire_toml(tmp_path, monkeypatch, toml)
    _stdin(monkeypatch, terminal=True)

    saisies = iter(["un", "deux"])
    monkeypatch.setattr(getpass, "getpass", lambda _="": next(saisies))
    assert main(["init"]) == 2
    assert not toml.database.exists()

    saisies = iter(["un", "un"])
    assert main(["init"]) == 0
    KeePassXC(toml, password="un")._open()


def test_cli_init_saisie_vide_equivaut_a_aucun_mot_de_passe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cle = tmp_path / "cle.key"
    cle.write_bytes(b"cle")
    cle.chmod(0o600)
    toml = KeePassXCConfig(database=tmp_path / "neuve.kdbx", key_file=cle)
    ecrire_toml(tmp_path, monkeypatch, toml)
    _stdin(monkeypatch, terminal=True)
    monkeypatch.setattr(getpass, "getpass", lambda _="": "")

    assert main(["init"]) == 0

    # Ouvrable par fichier-clé seul : aucun mot de passe vide n'a été posé
    KeePassXC(toml)._open()


def test_cli_module_executable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["keepassxc", "--help"])

    with pytest.raises(SystemExit) as exc:
        runpy.run_module("linuxtools.keepassxc", run_name="__main__")

    assert exc.value.code == 0


def test_cli_attribut_sans_egal_est_un_usage_invalide(client: KeePassXC) -> None:
    assert main(["add", "g", "--user", "fred", "--attr", "sans-egal"], client) == 2


def test_cli_ssh_add_transmet_requete_et_lifetime(
    client: KeePassXC, config: KeePassXCConfig, spawn: EspionSpawn
) -> None:
    ajouter_cle_ssh(config)

    assert main(["ssh-add", "--lifetime", "60", "deploy"], client) == 0

    ((argv, options),) = spawn.appels
    assert argv == ["ssh-add", "-t", "60", "-"]
    assert options["input"] == CLE_OPENSSH.encode() + b"\n"


def test_cli_ssh_add_code_de_sortie_de_ssh_add(
    client: KeePassXC, config: KeePassXCConfig, spawn: EspionSpawn
) -> None:
    ajouter_cle_ssh(config)
    spawn.code = 3  # distinct de l'usage (2) et des erreurs (1)

    assert main(["ssh-add", "deploy"], client) == 3
    assert main(["ssh-add", "--lifetime", "0", "deploy"], client) == 2  # usage


def test_cli_ssh_add_refus_message_constant(
    client: KeePassXC,
    config: KeePassXCConfig,
    spawn: EspionSpawn,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ajouter_cle_ssh(config, attributs={})

    assert main(["ssh-add", "deploy"], client) == 1

    sortie = capsys.readouterr()
    assert spawn.appels == []
    assert "ssh-add refusé" in sortie.err
    assert "sentinelle" not in sortie.out + sortie.err


def _askpass(
    contenu: bytes,
    monkeypatch: pytest.MonkeyPatch,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> bytes:
    """Lance `askpass` sur un tube hérité contenant `contenu` ; rend son stdout."""
    lecture, ecriture = os.pipe()
    with os.fdopen(ecriture, "wb") as tube:
        tube.write(contenu)
    monkeypatch.setenv("LINUXTOOLS_ASKPASS_FD", str(lecture))
    try:
        assert askpass() == 0
    finally:
        os.close(lecture)
    return capsysbinary.readouterr().out


def test_askpass_copie_le_fd_sur_stdout(
    monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    assert _askpass(b"phrase \xc3\xa9", monkeypatch, capsysbinary) == b"phrase \xc3\xa9"


def test_askpass_tronque_a_1023(
    monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    assert _askpass(b"a" * 2000, monkeypatch, capsysbinary) == b"a" * 1023


def _fd_ferme() -> str:
    lecture, ecriture = os.pipe()
    os.close(lecture)
    os.close(ecriture)
    return str(lecture)


@pytest.mark.parametrize("valeur", [None, "abc", "fermé"])
def test_askpass_fd_absent_ou_invalide_code_1(
    monkeypatch: pytest.MonkeyPatch,
    capsysbinary: pytest.CaptureFixture[bytes],
    valeur: str | None,
) -> None:
    monkeypatch.delenv("LINUXTOOLS_ASKPASS_FD", raising=False)
    if valeur is not None:
        # Descripteur fermé juste avant l'appel : numéro non réattribué entre-temps
        fd = _fd_ferme() if valeur == "fermé" else valeur
        monkeypatch.setenv("LINUXTOOLS_ASKPASS_FD", fd)

    assert askpass() == 1

    sortie = capsysbinary.readouterr()
    assert sortie.out == b""
    assert b"LINUXTOOLS_ASKPASS_FD" in sortie.err


def _toml_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    cle: bool = True,
    mot_de_passe: bool = False,
) -> KeePassXCConfig:
    """Pose un TOML dont les fichiers d'identifiants (voulus) sont absents."""
    config = KeePassXCConfig(
        database=tmp_path / "neuve.kdbx",
        key_file=tmp_path / "cle.key" if cle else None,
        password_file=tmp_path / "mdp.txt" if mot_de_passe else None,
    )
    ecrire_toml(tmp_path, monkeypatch, config)
    return config


def test_cli_init_generate_key_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _toml_generation(tmp_path, monkeypatch)

    assert main(["init", "--generate-key-file"]) == 0

    assert capsys.readouterr().out == f"{config.database}\n"
    assert config.key_file is not None
    assert len(config.key_file.read_bytes()) == 32
    assert config.key_file.stat().st_mode & 0o777 == 0o600
    KeePassXC(config)._open()


def test_cli_init_generate_password_sans_saisie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _toml_generation(tmp_path, monkeypatch, cle=False, mot_de_passe=True)
    _stdin(monkeypatch, terminal=True)

    def interdit(_: str = "") -> str:
        raise AssertionError

    monkeypatch.setattr(getpass, "getpass", interdit)

    assert main(["init", "--generate-password"]) == 0

    assert config.password_file is not None
    assert config.password_file.stat().st_mode & 0o777 == 0o600
    KeePassXC(config)._open()


def test_cli_init_les_deux_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _toml_generation(tmp_path, monkeypatch, mot_de_passe=True)

    assert main(["init", "--generate-key-file", "--generate-password"]) == 0

    assert ouvrir_par_api_publique(config) == "secret-de-sonde"
    # Ni la clé seule, ni le mot de passe seul, ni une autre clé n'ouvrent la base
    assert config.key_file is not None
    autre = config.key_file.with_name("autre.key")
    autre.write_bytes(b"x" * 32)
    autre.chmod(0o600)
    for faux in (
        dataclasses.replace(config, password_file=None),
        dataclasses.replace(config, key_file=None),
        dataclasses.replace(config, key_file=autre),
    ):
        with pytest.raises(ApplicationError):
            KeePassXC(faux).get_secret(EntryQuery(word="sonde"))


def test_cli_init_generate_key_file_sans_key_file_configure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Seul un mot de passe existant est configuré : pas de key_file à générer
    mdp = tmp_path / "mdp.txt"
    mdp.write_text("existant\n", encoding="utf-8")
    mdp.chmod(0o600)
    ecrire_toml(
        tmp_path,
        monkeypatch,
        KeePassXCConfig(database=tmp_path / "neuve.kdbx", password_file=mdp),
    )

    assert main(["init", "--generate-key-file"]) == 1

    assert fichiers(tmp_path) == {"cfg", "mdp.txt"}


def test_cli_init_generate_key_file_refuse_cle_existante(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _toml_generation(tmp_path, monkeypatch)
    assert config.key_file is not None
    config.key_file.write_bytes(b"intact")

    assert main(["init", "--generate-key-file"]) == 1

    assert config.key_file.read_bytes() == b"intact"
    assert not config.database.exists()


def test_cli_init_sans_option_cle_absente_refusee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _toml_generation(tmp_path, monkeypatch)

    assert main(["init"]) == 1

    assert not config.database.exists()
    assert config.key_file is not None
    assert not config.key_file.exists()


def test_cli_init_rappel_de_sauvegarde_sur_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _toml_generation(tmp_path, monkeypatch, mot_de_passe=True)

    assert main(["init", "--generate-key-file", "--generate-password"]) == 0

    erreur = capsys.readouterr().err
    assert f"{config.key_file} : fichier-clé irremplaçable" in erreur
    assert f"{config.password_file} : mot de passe généré" in erreur


def test_cli_init_sans_generation_aucun_rappel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    modele = creer_base(tmp_path)
    ecrire_toml(
        tmp_path, monkeypatch, dataclasses.replace(modele, database=tmp_path / "n.kdbx")
    )

    assert main(["init"]) == 0

    assert "sauvegardez" not in capsys.readouterr().err


def test_cli_init_generation_ne_fuit_pas(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    secrets_generes: list[str],
) -> None:
    config = _toml_generation(tmp_path, monkeypatch, mot_de_passe=True)
    config.database.write_bytes(b"intact")  # init génère puis échoue

    assert main(["init", "--generate-key-file", "--generate-password"]) == 1

    sortie = capsys.readouterr()
    assert len(secrets_generes) >= 4  # clé (3 formes) et mot de passe tirés
    for flux in (sortie.out, sortie.err):
        for secret in secrets_generes:
            assert secret not in flux


def test_cli_init_aide_decrit_les_options(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["init", "--help"]) == 0

    aide = capsys.readouterr().out
    assert "--generate-key-file" in aide
    assert "--generate-password" in aide
