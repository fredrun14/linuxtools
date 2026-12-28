"""Bascule et retour sur de vrais dossiers et de vrais venvs (A-11, A-14, A-16).

Seuls ``pip install`` (aucun réseau) et la coupure sont simulés.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from linuxtools.commands.base import CommandResult
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.deploy.venv_installer import VenvInstaller
from linuxtools.deploy.venv_release import VenvReleaser
from linuxtools.devtools.pve.forge import Release
from linuxtools.devtools.pve.inventory import Installation
from linuxtools.devtools.pve.node import PveNode
from linuxtools.devtools.pve.report import Issue, Outcome
from linuxtools.devtools.pve.upgrade import Upgrader

pytestmark = pytest.mark.integration

_COMMIT = "c" * 40
_RELEASE = Release(_COMMIT, "2.0", "6.6.0")


def _installe(venv: Path, version: str, commit: str | None, script: str) -> None:
    """Pose dans un venv un outil factice et ses métadonnées."""
    (site,) = venv.glob("lib/python*/site-packages")
    for name, number in (("outil", version), ("linuxtools", "6.6.0")):
        info = site / f"{name}-{number}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {number}\n",
            encoding="utf-8",
        )
        if name == "outil" and commit:
            (info / "direct_url.json").write_text(
                json.dumps({"url": "x", "vcs_info": {"commit_id": commit}}),
                encoding="utf-8",
            )
    outil = venv / "bin" / "outil"
    outil.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    outil.chmod(0o700)


@dataclass
class _Hote(LinuxCommandExecutor):
    """Exécuteur réel ; « pip » pose l'outil, la liaison peut tomber."""

    script: str
    coupe_apres: str | None = None

    def __post_init__(self) -> None:
        super().__init__()

    def run(
        self,
        command: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout: int | None = None,
        *,
        probe: bool = False,
        stdin: str | None = None,
    ) -> CommandResult:
        if command[0].endswith("/bin/pip"):
            _installe(Path(command[0]).parents[1], "2.0", _COMMIT, self.script)
            return CommandResult(tuple(command), 0, "", "", True, 0.0)
        result = super().run(command, env, cwd, timeout, probe=probe, stdin=stdin)
        if self.coupe_apres and any(self.coupe_apres in arg for arg in command):
            raise ConnectionError("liaison perdue")
        return result


def _installation(racine: Path) -> Installation:
    """Venv réel en version 1.0, encore en dossier (avant migration)."""
    venv = racine / "outil" / "venv"
    LinuxCommandExecutor().run(["python3", "-m", "venv", str(venv)], timeout=120)
    _installe(venv, "1.0", None, "exit 0")
    return Installation(
        name="outil",
        venv=venv,
        repo="depot",
        package="outil",
        extras=(),
        bin="outil",
        units=(),
        simulations=(),
    )


def _mise_a_niveau(hote: _Hote, installation: Installation) -> Outcome:
    releaser = VenvReleaser(hote, VenvInstaller(hote))
    return Upgrader(PveNode(hote), releaser).upgrade(
        installation, _RELEASE, dry_run=False
    )


def _version(installation: Installation) -> str:
    node = PveNode(LinuxCommandExecutor())
    return node.installed(installation.venv, "outil").version


def test_upgrade_migre_le_dossier_reel_en_lien(tmp_path: Path) -> None:
    installation = _installation(tmp_path)

    outcome = _mise_a_niveau(_Hote("exit 0"), installation)

    assert outcome.issue is Issue.UPGRADED
    assert installation.venv.is_symlink()
    assert _version(installation) == "2.0"
    (legacy,) = installation.venv.parent.glob("venvs/*-legacy")
    assert legacy.is_dir()


# démarre à côté, mais pas par le chemin définitif
_CASSE_EN_SERVICE = 'case "$0" in */venvs/*) exit 0;; *) exit 1;; esac'


@pytest.mark.parametrize(
    "coupe_apres", [None, "os.rename"], ids=["liaison_ok", "coupure_a_la_bascule"]
)
def test_upgrade_revient_sur_le_dossier_migre(
    tmp_path: Path, coupe_apres: str | None
) -> None:
    installation = _installation(tmp_path)

    outcome = _mise_a_niveau(_Hote(_CASSE_EN_SERVICE, coupe_apres), installation)

    assert outcome.issue is Issue.ROLLED_BACK
    assert installation.venv.readlink().name.endswith("-legacy")
    assert _version(installation) == "1.0"
    assert (installation.venv / "bin" / "outil").is_file()
