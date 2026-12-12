"""Tests de la CLI ``python -m linuxtools.chain`` (seam : ``main(argv) -> int``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from linuxtools.chain import __main__ as cli
from linuxtools.chain.spec import Chain
from linuxtools.commands.base import CommandExecutor
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.deploy.models import DeployTarget, PhaseOutcome
from linuxtools.deploy.ssh_executor import SshCommandExecutor

TOML = """\
name = "sauvegarde"
scope = "system"
on_calendar = "*-*-* 03:00:00"
policy = "continue"

[notify]
channel = "gotify"
url = "http://192.168.50.10:8080"
token_env = "GOTIFY_TOKEN"
environment_file = "/etc/linuxtools/gotify.env"

[[step]]
unit = "verifier.service"
"""


class FakeInstaller:
    """Installeur espion : enregistre sa construction et ses appels."""

    outcome = PhaseOutcome(success=True, messages=("ok",))
    error: Exception | None = None
    instances: list[FakeInstaller] = []  # noqa: RUF012

    def __init__(
        self,
        chain: Chain,
        target: DeployTarget,
        logger: object,
        *,
        executor: CommandExecutor,
    ) -> None:
        self.chain = chain
        self.target = target
        self.executor = executor
        self.calls: list[tuple[str, bool]] = []
        type(self).instances.append(self)

    def install(self, *, dry_run: bool = False) -> PhaseOutcome:
        return self._call("install", dry_run)

    def uninstall(self, *, dry_run: bool = False) -> PhaseOutcome:
        return self._call("uninstall", dry_run)

    def _call(self, verb: str, dry_run: bool) -> PhaseOutcome:
        self.calls.append((verb, dry_run))
        if self.error is not None:
            raise self.error
        return self.outcome


@pytest.fixture
def installer(monkeypatch: pytest.MonkeyPatch) -> type[FakeInstaller]:
    """Remplace ``ChainInstaller`` par l'espion, remis à zéro."""
    FakeInstaller.instances = []
    FakeInstaller.outcome = PhaseOutcome(success=True, messages=("ok",))
    FakeInstaller.error = None
    monkeypatch.setattr(cli, "ChainInstaller", FakeInstaller)
    return FakeInstaller


@pytest.fixture
def toml_path(tmp_path: Path) -> Path:
    path = tmp_path / "chaine.toml"
    path.write_text(TOML, encoding="utf-8")
    return path


def test_main_install_host_construit_executeur_ssh(
    installer: type[FakeInstaller], toml_path: Path
) -> None:
    code = cli.main(
        [
            "install",
            str(toml_path),
            "--host",
            "pve",
            "--user",
            "root",
            "--ssh-option=-p",
            "--ssh-option=2222",
        ]
    )

    spy = installer.instances[0]
    assert code == 0
    assert isinstance(spy.executor, SshCommandExecutor)
    assert spy.target == DeployTarget("pve", "root", ("-p", "2222"))
    assert spy.chain.name == "sauvegarde"


def test_main_sans_host_utilise_l_executeur_local(
    installer: type[FakeInstaller], toml_path: Path
) -> None:
    code = cli.main(["uninstall", str(toml_path)])

    spy = installer.instances[0]
    assert code == 0
    assert isinstance(spy.executor, LinuxCommandExecutor)
    assert spy.target == DeployTarget()
    assert spy.calls == [("uninstall", False)]


@pytest.mark.parametrize("verb", ["install", "uninstall"])
def test_main_dry_run_transmis_a_l_installeur(
    installer: type[FakeInstaller], toml_path: Path, verb: str
) -> None:
    cli.main([verb, str(toml_path), "--dry-run"])

    assert installer.instances[0].calls == [(verb, True)]


def test_main_toml_invalide_code_1(
    installer: type[FakeInstaller],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text('name = "X"\n', encoding="utf-8")

    code = cli.main(["install", str(bad)])

    assert code == 1
    assert "Traceback" not in capsys.readouterr().err
    assert installer.instances == []


def test_main_toml_introuvable_code_1(
    installer: type[FakeInstaller],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = cli.main(["install", str(tmp_path / "absent.toml")])

    err = capsys.readouterr().err
    assert code == 1
    assert "absent.toml" in err
    assert "Traceback" not in err


def test_main_toml_illisible_code_1(
    installer: type[FakeInstaller],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = cli.main(["install", str(tmp_path)])  # un répertoire : OSError

    assert code == 1
    assert "Traceback" not in capsys.readouterr().err


def test_main_valueerror_de_l_installeur_code_1(
    installer: type[FakeInstaller],
    toml_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    installer.error = ValueError("scope system : droits root requis sur la cible")

    code = cli.main(["install", str(toml_path)])

    err = capsys.readouterr().err
    assert code == 1
    assert "droits root requis" in err
    assert "Traceback" not in err


def test_main_echec_de_phase_code_1_et_messages(
    installer: type[FakeInstaller],
    toml_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    installer.outcome = PhaseOutcome(success=False, messages=("refus motivé",))

    code = cli.main(["install", str(toml_path)])

    assert code == 1
    assert "refus motivé" in capsys.readouterr().err


def test_main_usage_code_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["install"]) == 2  # <toml> manquant
    assert cli.main([]) == 2  # sous-commande manquante
    capsys.readouterr()
