"""Aucune valeur d'environnement ne sort d'une vraie unité transitoire (A-15)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from linuxtools.commands.base import CommandResult
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.devtools.pve import node
from linuxtools.devtools.pve.inventory import Simulation
from tests.unit.scripted_executor import Call, ScriptedExecutor

# Secrets factices : jamais de secret réel dans un test
_SENTINELLE = "sentinelle mot/de+passe"
_ENCODEE = "sentinelle%20mot%2Fde%2Bpasse"


def _manager_utilisable() -> bool:
    """Vrai si ``systemd-run --user`` peut lancer un service transitoire."""
    if shutil.which("systemd-run") is None:
        return False
    completed = subprocess.run(
        ["systemd-run", "--user", "--wait", "--pipe", "--collect", "/usr/bin/true"],  # noqa: S607
        capture_output=True,
        timeout=60,
        check=False,
    )
    return completed.returncode == 0


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _manager_utilisable(), reason="pas de systemd --user"),
]


def _variables_courtes() -> list[str]:
    """Variables de la session de moins de 4 caractères (``DISPLAY=:0``).

    Le gestionnaire système n'en transmet pas ; celui de la session, si, et
    la sortie serait alors retenue.
    """
    listing = subprocess.run(
        ["systemctl", "--user", "show-environment"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    pairs = (line.partition("=") for line in listing.stdout.splitlines())
    return [name for name, _, value in pairs if len(value.strip()) < 4]


def _executeur(env_file: Path) -> ScriptedExecutor:
    """Vrai ``systemd-run --user`` ; l'unité lue est décrite par le test."""

    def lancer(call: Call) -> CommandResult:
        argv = list(call.argv)
        if argv[0] == "systemd-run":
            options = ["--user"]
            for name in _variables_courtes():
                options += ["-p", f"UnsetEnvironment={name}"]
            argv[1:1] = options
        return LinuxCommandExecutor().run(argv, timeout=60)

    executor = ScriptedExecutor()
    executor.on(
        "systemctl",
        "show",
        stdout=f"EnvironmentFiles={env_file} (ignore_errors=no)\n",
    )
    executor.on("test", handler=lancer)
    executor.on("systemd-run", handler=lancer)
    return executor


def _outil(racine: Path, script: str) -> Path:
    venv = racine / "venv"
    (venv / "bin").mkdir(parents=True)
    outil = venv / "bin" / "outil"
    outil.write_text(f"#!/bin/sh\n{script}", encoding="utf-8")
    outil.chmod(0o700)
    return venv


def _env_file(racine: Path) -> Path:
    env_file = racine / "env"
    env_file.write_text(
        f'JETON="{_SENTINELLE}"\nJETON_URL={_ENCODEE}\n', encoding="utf-8"
    )
    return env_file


def test_simulate_ne_laisse_sortir_aucune_valeur(tmp_path: Path) -> None:
    venv = _outil(
        tmp_path,
        'echo "out $JETON"\necho "err $JETON" >&2\n'
        f'echo "url {_ENCODEE}"\necho "arg $1"\nexit 3\n',
    )
    simulation = Simulation(unit="veille", args=("$JETON",))
    executor = _executeur(_env_file(tmp_path))

    result = node.PveNode(executor).simulate(simulation, venv, "outil")

    # « arg $JETON » : systemd n'a pas développé l'argument
    assert result.output == "out ***\nerr ***\nurl ***\narg $JETON\n"
    assert result.code == 3
    assert "sentinelle" not in repr(result)


def test_simulate_interrompue_ne_laisse_rien_sortir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(node, "_RUNTIME_MAX", 1)
    venv = _outil(tmp_path, 'echo "$JETON"\necho "$JETON" >&2\nsleep 20\n')
    executor = _executeur(_env_file(tmp_path))

    with pytest.raises(node.NodeError, match="non aboutie") as capture:
        node.PveNode(executor).simulate(
            Simulation(unit="veille", args=()), venv, "outil"
        )

    assert "sentinelle" not in str(capture.value)


def test_simulate_en_echec_de_lancement_ne_cite_rien(tmp_path: Path) -> None:
    executor = _executeur(_env_file(tmp_path))

    with pytest.raises(node.NodeError, match=r"non aboutie \(code 70\)"):
        node.PveNode(executor).simulate(
            Simulation(unit="veille", args=()), tmp_path / "absent", "outil"
        )
