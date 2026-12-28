"""Tests de ``linuxtools.devtools.pve.command``."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from linuxtools.commands.base import CommandExecutor, CommandResult
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.deploy.ssh_executor import SshCommandExecutor
from linuxtools.devtools.cli import main
from linuxtools.devtools.pve.command import UpgradePveCommand, _NeutralizedLogger
from linuxtools.logging.console_logger import ConsoleLogger
from tests.unit.scripted_executor import Call, ScriptedExecutor

_COMMIT = "b" * 40
_OLD_COMMIT = "a" * 40
_NAMES = ("un", "deux", "trois")
_CHANTIER = (
    "arrêt : si la nouvelle version demande un changement d'unité, de "
    "configuration ou de secret, ouvrir un chantier avant de relancer\n"
)


def _inventaire(dossier: Path, names: tuple[str, ...] = _NAMES) -> Path:
    blocks = [
        f'[[installation]]\nname = "{name}"\nvenv = "/opt/{name}"\n'
        f'repo = "{name}"\npackage = "outil"\nextras = []\nbin = "outil"\n'
        f'units = ["{name}-unit"]\n'
        for name in names
    ]
    path = dossier / "outils.toml"
    path.write_text('host = "noeud"\n' + "".join(blocks), encoding="utf-8")
    return path


@dataclass
class _Monde:
    """Forge et pve factices : un commit installé par installation."""

    commits: dict[str, str] = field(
        default_factory=lambda: dict.fromkeys(_NAMES, _COMMIT)
    )
    found: list[str] = field(default_factory=lambda: [f"/opt/{n}" for n in _NAMES])
    citing: dict[str, list[str]] = field(default_factory=dict)
    local: ScriptedExecutor = field(default_factory=ScriptedExecutor)
    pve: ScriptedExecutor = field(default_factory=ScriptedExecutor)
    built: list[tuple[str | None, bool]] = field(default_factory=list)
    pip: list[tuple[str, ...]] = field(default_factory=list)
    pip_stderr: str = "pip a échoué"

    def __post_init__(self) -> None:
        self.local.on("git")
        self.local.on("git", "rev-parse", stdout=f"{_COMMIT}\n")
        self.local.on(
            "git",
            "show",
            stdout='[project]\nversion = "2.0"\n'
            'dependencies = ["linuxtools @ git+https://git.ricfasohel.fr/fred/'
            'linuxtools.git@v6.6.0"]\n',
        )
        self.pve.on(handler=self._pve)

    def factory(self, host: str | None, *, dry_run: bool) -> CommandExecutor:
        self.built.append((host, dry_run))
        return self.local if host is None else self.pve

    def _pve(self, call: Call) -> CommandResult:
        argv = call.argv
        rc, out = 0, ""
        if argv[0].endswith("/bin/pip"):
            self.pip.append(argv)
            return CommandResult(argv, 1, "", self.pip_stderr, False, 0.0)
        if argv[0] == "/usr/bin/python3" and argv[-1] == "/opt":
            out = json.dumps(self.found)
        elif argv[0] == "/usr/bin/python3" and argv[-1] == "/usr/local/bin":
            out = json.dumps(self.citing.get(argv[-2].rstrip("/"), []))
        elif argv[0].endswith("/bin/python"):
            name = Path(argv[0]).parents[1].name
            url = json.dumps({"vcs_info": {"commit_id": self.commits[name]}})
            out = json.dumps([["outil", "2.0", url], ["linuxtools", "6.6.0", None]])
        elif argv[1:] == ("--help",):
            pass
        elif argv[:2] == ("systemctl", "list-timers"):
            out = "[]"
        elif argv[:2] == ("systemctl", "show"):
            out = "\n".join(
                f"Id={unit}\nLoadState=loaded\nUnitFileState=static\n"
                f"ActiveState=inactive\n"
                for unit in argv[2 : argv.index("-p")]
            )
        else:
            raise AssertionError(f"commande inattendue : {argv}")
        return CommandResult(argv, rc, out, "", rc == 0, 0.0)


def _lance(monde: _Monde, dossier: Path, *options: str) -> int:
    command = UpgradePveCommand(monde.factory, log_dir=dossier / "logs")
    parser = argparse.ArgumentParser()
    command.register(parser.add_subparsers())
    inventory = str(dossier / "outils.toml")
    if not (dossier / "outils.toml").exists():
        _inventaire(dossier)
    args = parser.parse_args(["upgrade-pve", "--inventory", inventory, *options])
    with pytest.raises(SystemExit) as caught:
        command.execute(args)
    assert isinstance(caught.value.code, int)
    return caught.value.code


def _pip_en_echec(monde: _Monde, name: str) -> None:
    """Installation à mettre à niveau, dont ``pip`` échoue pendant ``release``."""
    monde.commits[name] = _OLD_COMMIT
    monde.pve.on("readlink", rc=1)
    monde.pve.on("test", "-d")
    monde.pve.on("test", "-L", rc=1)
    for command in ("mkdir", "rm", "python3"):
        monde.pve.on(command)


def test_execute_enchaine_toutes_les_installations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()

    code = _lance(monde, tmp_path)

    out = capsys.readouterr().out
    assert code == 0
    assert [line for line in out.splitlines() if not line.startswith(" ")] == [
        "un : déjà conforme",
        "deux : déjà conforme",
        "trois : déjà conforme",
    ]
    assert monde.built == [(None, False), ("noeud", False)]


def test_execute_only_ne_traite_que_le_nom(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()

    code = _lance(monde, tmp_path, "--only", "deux")

    out = capsys.readouterr().out
    assert code == 0
    assert "deux : déjà conforme" in out
    assert "un :" not in out
    assert "trois :" not in out
    assert [a for a in monde.local.argvs() if a[1] == "fetch"] == [
        (
            "git",
            "fetch",
            "-q",
            "--depth",
            "1",
            "https://git.ricfasohel.fr/fred/deux.git",
            "HEAD",
        )
    ]


@pytest.mark.parametrize("second", ["deux", "un"], ids=["autre", "identique"])
def test_register_refuse_only_donne_deux_fois(
    second: str, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = argparse.ArgumentParser()
    UpgradePveCommand().register(parser.add_subparsers())

    with pytest.raises(SystemExit) as caught:
        parser.parse_args(["upgrade-pve", "--only", "un", "--only", second])

    assert caught.value.code == 2
    assert "--only ne se donne qu'une fois" in capsys.readouterr().err


def test_execute_only_inconnu_refuse_sans_commande_distante(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()

    code = _lance(monde, tmp_path, "--only", "quatre")

    captured = capsys.readouterr()
    assert code == 2
    assert captured.err == "upgrade-pve : installation inconnue : quatre\n"
    assert captured.out == ""
    assert monde.local.calls == []
    assert monde.pve.calls == []


def test_execute_inventaire_invalide_refuse(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()
    (tmp_path / "outils.toml").write_text("host = 1\n", encoding="utf-8")

    code = _lance(monde, tmp_path)

    assert code == 2
    assert "clé absente : installation" in capsys.readouterr().err
    assert monde.local.calls == []
    assert monde.pve.calls == []


def test_execute_forge_en_echec_refuse_sans_commande_distante(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()
    monde.local.on("git", "fetch", rc=128, stderr="refusé")

    code = _lance(monde, tmp_path)

    assert code == 2
    assert "un : git fetch en échec" in capsys.readouterr().err
    assert monde.pve.calls == []


def test_execute_installation_introuvable_refuse(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde(found=["/opt/un", "/opt/trois"])

    code = _lance(monde, tmp_path, "--only", "un")

    captured = capsys.readouterr()
    assert code == 2
    assert "deux : installation introuvable : /opt/deux" in captured.err
    assert captured.out == ""
    assert not [a for a in monde.pve.argvs() if a[0].endswith("/bin/python")]


def test_execute_unite_non_declaree_refuse(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # l'unité d'une autre installation ne vaut pas déclaration
    monde = _Monde(citing={"/opt/deux": ["deux-unit", "un-unit", "intrus"]})

    code = _lance(monde, tmp_path)

    captured = capsys.readouterr()
    assert code == 2
    assert captured.err == (
        "upgrade-pve : deux : unité non déclarée qui cite /opt/deux : intrus, un-unit\n"
    )
    assert captured.out == ""


def test_execute_unite_inconnue_refuse(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()
    absent = "Id=x\nLoadState=not-found\nUnitFileState=\nActiveState=inactive\n"
    monde.pve.on(
        "systemctl", "show", "trois-unit.service", stdout=f"{absent}\n{absent}"
    )

    code = _lance(monde, tmp_path, "--only", "un")

    captured = capsys.readouterr()
    assert code == 2
    assert captured.err == "upgrade-pve : unité inconnue : trois-unit\n"
    assert captured.out == ""


def test_execute_executeur_qui_leve_pendant_les_controles_refuse(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()

    def coupe(call: Call) -> CommandResult:
        raise OSError("liaison coupée")

    monde.pve.on("/usr/bin/python3", handler=coupe)

    code = _lance(monde, tmp_path)

    assert code == 2
    assert capsys.readouterr().err == "upgrade-pve : liaison coupée\n"


def test_execute_signale_une_installation_non_declaree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()
    monde.found.append("/opt/autre\x1b[2J")

    code = _lance(monde, tmp_path)

    assert code == 0
    assert capsys.readouterr().out.endswith(
        "installation non déclarée : /opt/autre?[2J\n"
    )


def test_execute_neutralise_les_caracteres_de_controle_d_un_refus(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde(citing={"/opt/un": ["intrus\x1b[2J"]})

    code = _lance(monde, tmp_path)

    assert code == 2
    assert "intrus?[2J" in capsys.readouterr().err


def test_execute_s_arrete_au_premier_echec(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()
    _pip_en_echec(monde, "deux")

    code = _lance(monde, tmp_path)

    out = capsys.readouterr().out
    assert code == 1
    assert [line for line in out.splitlines() if not line.startswith(" ")] == [
        "un : déjà conforme",
        "deux : non traitée",
        "trois : non traitée",
        _CHANTIER.rstrip("\n"),
    ]
    assert out.endswith(
        "trois : non traitée\n  non atteinte : arrêt sur deux\n" + _CHANTIER
    )
    assert not [a for a in monde.pve.argvs() if a[0] == "/opt/trois/bin/python"]


def test_execute_renvoie_vers_un_chantier_en_derniere_ligne(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()
    monde.found.append("/opt/autre")
    _pip_en_echec(monde, "deux")

    _lance(monde, tmp_path)

    out = capsys.readouterr().out
    assert out.endswith("installation non déclarée : /opt/autre\n" + _CHANTIER)
    assert out.count(_CHANTIER) == 1
    (journal,) = (tmp_path / "logs" / "deploy").glob("deploy_pve_*.log")
    assert _CHANTIER in journal.read_text(encoding="utf-8")


def test_execute_version_en_service_qui_ne_demarre_pas_sans_chantier(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()
    monde.pve.on("/opt/deux/bin/outil", "--help", rc=1)

    code = _lance(monde, tmp_path)

    out = capsys.readouterr().out
    assert code == 1
    assert out.endswith("trois : non traitée\n  non atteinte : arrêt sur deux\n")
    assert "ouvrir un chantier" not in out


def test_execute_premiere_lecture_en_echec_sans_chantier(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()
    monde.pve.on("/opt/deux/bin/python", rc=1)

    code = _lance(monde, tmp_path)

    out = capsys.readouterr().out
    assert code == 1
    assert out.endswith("trois : non traitée\n  non atteinte : arrêt sur deux\n")
    assert "ouvrir un chantier" not in out


def test_execute_rend_le_compte_rendu_sur_interruption(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()

    def interrompt(call: Call) -> CommandResult:
        raise KeyboardInterrupt

    monde.pve.on("/opt/deux/bin/python", handler=interrompt)

    code = _lance(monde, tmp_path)

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.endswith(
        "deux : non traitée\n"
        "  interrompue en cours de traitement : la bascule a pu avoir lieu, "
        "état à relire sur pve\n"
        "trois : non traitée\n"
        "  non atteinte : arrêt sur deux\n"
    )
    assert "ouvrir un chantier" not in captured.out
    assert captured.out.startswith("un : déjà conforme\n")
    assert captured.err == "upgrade-pve : interrompu\n"


def test_execute_apercu_interrompu_ne_parle_pas_de_bascule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()

    def interrompt(call: Call) -> CommandResult:
        raise KeyboardInterrupt

    monde.pve.on("/opt/deux/bin/python", handler=interrompt)

    code = _lance(monde, tmp_path, "--dry-run")

    out = capsys.readouterr().out
    assert code == 1
    assert "deux : non traitée\n  interrompue, rien modifié (aperçu)\n" in out
    assert "bascule" not in out


def test_execute_rend_le_compte_rendu_sur_une_erreur_imprevue(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()

    def casse(call: Call) -> CommandResult:
        raise RuntimeError("imprévu")

    monde.pve.on("/opt/deux/bin/python", handler=casse)

    with pytest.raises(RuntimeError, match="imprévu"):
        _lance(monde, tmp_path)

    out = capsys.readouterr().out
    assert "un : déjà conforme\n" in out
    assert "état à relire sur pve\ntrois : non traitée\n" in out


def test_execute_ecrit_le_compte_rendu_dans_le_journal(tmp_path: Path) -> None:
    _lance(_Monde(), tmp_path)

    (journal,) = (tmp_path / "logs" / "deploy").glob("deploy_pve_*.log")
    assert "trois : déjà conforme\n" in journal.read_text(encoding="utf-8")


def test_execute_apercu_annonce_sans_rien_ecrire(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde(commits=dict.fromkeys(_NAMES, _OLD_COMMIT))

    code = _lance(monde, tmp_path, "--dry-run")

    out = capsys.readouterr().out
    assert code == 0
    assert out.count(" : à mettre à niveau\n") == 3
    assert "bascule atomique /opt/trois -> version" in out
    assert monde.built == [(None, True), ("noeud", True)]
    assert not (tmp_path / "logs").exists()
    assert not {a[0] for a in monde.pve.argvs()} & {"mkdir", "ln", "mv", "rm"}


def test_execute_journal_inaccessible_refuse(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "logs").symlink_to(tmp_path)

    code = _lance(_Monde(), tmp_path)

    captured = capsys.readouterr()
    assert code == 2
    assert "lien symbolique" in captured.err
    assert captured.out == ""


def test_execute_construit_la_version_neuve_sur_pve(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde(commits=dict.fromkeys(_NAMES, _OLD_COMMIT))
    monde.pve.on("readlink", rc=1)
    monde.pve.on("test", "-d")
    monde.pve.on("test", "-L", rc=1)
    for command in ("mkdir", "rm", "python3"):
        monde.pve.on(command)

    code = _lance(monde, tmp_path)

    assert code == 1
    assert "Installation échouée : pip a échoué" in capsys.readouterr().out
    assert monde.pip[0][-1] == (
        "outil @ git+https://git.ricfasohel.fr/fred/un.git@" + _COMMIT
    )


def test_execute_neutralise_la_sortie_de_pip_au_terminal_et_au_journal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde(
        commits=dict.fromkeys(_NAMES, _OLD_COMMIT),
        pip_stderr="pip\x1b[2J échoué\r\nseconde ligne",
    )
    monde.pve.on("readlink", rc=1)
    monde.pve.on("test", "-d")
    monde.pve.on("test", "-L", rc=1)
    for command in ("mkdir", "rm", "python3"):
        monde.pve.on(command)

    _lance(monde, tmp_path)

    captured = capsys.readouterr()
    (journal,) = (tmp_path / "logs" / "deploy").glob("deploy_pve_*.log")
    logged = journal.read_text(encoding="utf-8")
    attendu = "pip?[2J échoué?\nseconde ligne"
    # erreur de l'installateur : console (stderr) et fichier
    assert f": {attendu}" in captured.err
    assert f": {attendu}" in logged
    for texte in (captured.out, captured.err, logged):
        assert "\x1b[2J" not in texte
        assert "\r" not in texte


def test_logger_neutralise_un_avertissement(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _NeutralizedLogger(ConsoleLogger()).log_warning("un\x07\ndeux")

    assert "WARNING: un?\ndeux" in capsys.readouterr().err


def test_make_executor_vise_le_poste_ou_l_hote() -> None:
    local = UpgradePveCommand.make_executor(None, dry_run=True)
    remote = UpgradePveCommand.make_executor("noeud", dry_run=True)

    assert isinstance(local, LinuxCommandExecutor)
    assert isinstance(remote, SshCommandExecutor)
    # aperçu : une écriture est annoncée, jamais lancée
    assert remote.run(["false"]).success


def test_main_enregistre_upgrade_pve(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["linuxtools-dev", "upgrade-pve", "--help"])

    with pytest.raises(SystemExit) as caught:
        main()

    assert caught.value.code == 0
    out = capsys.readouterr().out
    assert "--only NOM" in out
    assert "--inventory FICHIER" in out


@pytest.mark.parametrize("cote", ["forge", "pve"])
def test_execute_sortie_non_utf8_pendant_les_controles_refuse(
    cote: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monde = _Monde()

    def illisible(call: Call) -> CommandResult:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    if cote == "forge":
        monde.local.on("git", "show", handler=illisible)
    else:
        monde.pve.on("/usr/bin/python3", handler=illisible)

    code = _lance(monde, tmp_path)

    assert code == 2
    assert "invalid start byte" in capsys.readouterr().err
    assert monde.pip == []
