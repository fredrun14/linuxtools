"""CLI `python -m linuxtools.keepassxc` : sous-commandes, codes, flux (T11)."""

import dataclasses
import getpass
import io
import os
import runpy
import signal
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import FrameType
from typing import Any

import pytest

from linuxtools.keepassxc.cli import main
from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.models import EntryQuery
from linuxtools.logging.stderr_logger import StderrLogger

from .conftest import (
    MOT_DE_PASSE,
    SECRET_GITHUB,
    creer_base,
    fichiers,
)


class FauxSpawn:
    """Faux `spawn` : enregistre les appels ; `wl-paste` rend le secret copié."""

    def __init__(self, code: int = 0) -> None:
        self.code = code
        self.appels: list[tuple[list[str], dict[str, Any]]] = []
        self.copie = b""

    def __call__(
        self, argv: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[Any]:
        self.appels.append((argv, kwargs))
        if argv[0] == "wl-copy" and "--clear" not in argv:
            self.copie = kwargs["input"]
        if argv[0] == "wl-paste":
            return subprocess.CompletedProcess(argv, 0, stdout=self.copie)
        return subprocess.CompletedProcess(argv, self.code)


class FauxStdin:
    """Entrée standard de remplacement (octets UTF-8, terminal ou non)."""

    def __init__(self, contenu: bytes = b"", *, terminal: bool = False) -> None:
        self.buffer = io.BytesIO(contenu)
        self._terminal = terminal

    def isatty(self) -> bool:
        return self._terminal


def _stdin(
    monkeypatch: pytest.MonkeyPatch, contenu: bytes = b"", *, terminal: bool = False
) -> None:
    monkeypatch.setattr(sys, "stdin", FauxStdin(contenu, terminal=terminal))


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


@pytest.fixture
def spawn() -> FauxSpawn:
    return FauxSpawn()


@pytest.fixture
def client(config: KeePassXCConfig, spawn: FauxSpawn) -> KeePassXC:
    return KeePassXC(config, StderrLogger(), spawn=spawn, sleep=lambda _: None)


def _ecrire_toml(
    racine: Path, monkeypatch: pytest.MonkeyPatch, config: KeePassXCConfig
) -> None:
    """Pose le TOML de `config` sous un XDG_CONFIG_HOME jetable."""
    lignes = [f'database = "{config.database}"']
    if config.key_file is not None:
        lignes.append(f'key_file = "{config.key_file}"')
    if config.password_file is not None:
        lignes.append(f'password_file = "{config.password_file}"')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(racine / "cfg"))
    fichier = racine / "cfg" / "keepassxc-tools" / "keepassxc.toml"
    fichier.parent.mkdir(parents=True)
    fichier.write_text("\n".join(lignes) + "\n", encoding="utf-8")


@pytest.fixture
def temoin_sigterm() -> Iterator[Callable[[int, FrameType | None], None]]:
    """Pose un gestionnaire SIGTERM témoin, restauré à la fin du test."""

    def temoin(_signum: int, _frame: FrameType | None) -> None:
        pass

    avant = signal.signal(signal.SIGTERM, temoin)
    yield temoin
    signal.signal(signal.SIGTERM, avant)


def test_cli_add_update_clip_pipe(
    temoin_sigterm: Callable[[int, FrameType | None], None],
    client: KeePassXC,
    spawn: FauxSpawn,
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


def test_cli_un_seul_mode(client: KeePassXC) -> None:
    assert main([], client) == 2
    assert main(["add", "clip"], client) == 2


def test_cli_codes_de_sortie(
    client: KeePassXC,
    config: KeePassXCConfig,
    spawn: FauxSpawn,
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
    client: KeePassXC, spawn: FauxSpawn
) -> None:
    code = main(["pipe", "forgejo", "--", "cmd", "--", "reste"], client)

    assert code == 0
    assert spawn.appels[-1][0] == ["cmd", "--", "reste"]


def test_cli_pipe_sans_commande_est_un_usage_invalide(
    client: KeePassXC, spawn: FauxSpawn
) -> None:
    assert main(["pipe", "forgejo"], client) == 2
    assert main(["pipe", "forgejo", "--"], client) == 2
    assert spawn.appels == []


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
    spawn: FauxSpawn,
) -> None:
    def interrompre(_: float) -> None:
        os.kill(os.getpid(), signal.SIGTERM)

    client = KeePassXC(config, spawn=spawn, sleep=interrompre)

    code = main(["clip", "forgejo"], client)

    assert code == 143
    assert spawn.appels[-1][0] == ["wl-copy", "--clear"]
    assert signal.getsignal(signal.SIGTERM) is temoin_sigterm


def test_cli_mot_de_passe_getpass_si_terminal(
    config: KeePassXCConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Sans `password_file` en configuration, le mot de passe est demandé
    _ecrire_toml(tmp_path, monkeypatch, dataclasses.replace(config, password_file=None))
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
    _ecrire_toml(tmp_path, monkeypatch, config)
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
    _ecrire_toml(tmp_path, monkeypatch, config)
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
    _ecrire_toml(tmp_path, monkeypatch, neuve)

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
    _ecrire_toml(tmp_path, monkeypatch, KeePassXCConfig(database=lien, key_file=cle))

    assert main(["init"]) == 1

    assert not cible.exists()
    assert lien.is_symlink()


def test_cli_init_mot_de_passe_saisi_deux_fois(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cle = tmp_path / "cle.key"
    cle.write_bytes(b"cle")
    cle.chmod(0o600)
    toml = KeePassXCConfig(database=tmp_path / "neuve.kdbx", key_file=cle)
    _ecrire_toml(tmp_path, monkeypatch, toml)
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
    _ecrire_toml(tmp_path, monkeypatch, toml)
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
