"""Aucune valeur d'environnement ne sort d'une vraie unité transitoire (A-15)."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from collections.abc import Iterator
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
_URL = "postgres://compte:sentinelle%40base@hote/base"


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
        if "systemd-run" in argv:
            options = ["--user"]
            for name in _variables_courtes():
                options += ["-p", f"UnsetEnvironment={name}"]
            debut = argv.index("systemd-run") + 1
            argv[debut:debut] = options
        return LinuxCommandExecutor().run(argv, timeout=60)

    executor = ScriptedExecutor()
    executor.on(
        "systemctl",
        "show",
        stdout=f"EnvironmentFiles={env_file} (ignore_errors=no)\n",
    )
    executor.on("test", handler=lancer)
    executor.on("/usr/bin/python3", handler=lancer)
    return executor


@pytest.fixture
def unite() -> Iterator[str]:
    """Unité réelle de la session portant des directives ``Environment=``."""
    nom = f"linuxtools-test-{uuid.uuid4().hex[:8]}"
    directives = [
        f"DIRECT={_SENTINELLE} directe",
        'CITE=sentinelle "entre" $guillemets %h\\n',
        "PRIORITE=sentinelle-de-l-unite",
    ]
    options = [arg for d in directives for arg in ("-E", d)]
    subprocess.run(  # noqa: S603 - arguments du test
        ["systemd-run", "--user", "--quiet", f"--unit={nom}", *options, "sleep", "60"],  # noqa: S607
        timeout=60,
        check=True,
    )
    yield nom
    subprocess.run(  # noqa: S603 - arrête la seule unité lancée ci-dessus
        ["systemctl", "--user", "stop", f"{nom}.service"],  # noqa: S607
        timeout=60,
        check=True,
    )


def test_simulate_reprend_environment_sans_le_laisser_sortir(
    tmp_path: Path, unite: str
) -> None:
    env_file = tmp_path / "env"
    env_file.write_text("PRIORITE=sentinelle-du-fichier\n", encoding="utf-8")
    # chaque égalité est jugée sur pve : la valeur elle-même sort masquée
    venv = _outil(
        tmp_path,
        f'[ "$DIRECT" = "{_SENTINELLE} directe" ] && echo direct-ok\n'
        '[ "$CITE" = \'sentinelle "entre" $guillemets %h\\n\' ] && echo cite-ok\n'
        '[ "$PRIORITE" = sentinelle-du-fichier ] && echo fichier-prioritaire\n'
        'echo "$DIRECT"\necho "$CITE" >&2\necho "$PRIORITE"\n',
    )
    executor = _executeur(env_file)

    result = node.PveNode(executor).simulate(
        Simulation(unit=unite, args=()), venv, "outil"
    )

    assert result.output == ("direct-ok\ncite-ok\nfichier-prioritaire\n***\n***\n***\n")
    # rien de l'environnement de l'unité n'est passé par le poste
    assert "sentinelle" not in repr(executor.calls) + repr(result)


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
        f'JETON="{_SENTINELLE}"\nJETON_URL={_ENCODEE}\n'
        # guillemets : systemd garde le retour à la ligne dans la valeur
        'CLE="sentinelle ligne une\nsentinelle ligne deux"\n'
        f"BASE={_URL}\n",
        encoding="utf-8",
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


def test_simulate_masque_les_lignes_et_le_mot_de_passe_d_url(
    tmp_path: Path,
) -> None:
    venv = _outil(
        tmp_path,
        'echo "$CLE" | tail -n 1\n'
        'echo "brut sentinelle%40base"\necho "decode sentinelle@base"\n',
    )
    executor = _executeur(_env_file(tmp_path))

    result = node.PveNode(executor).simulate(
        Simulation(unit="veille", args=()), venv, "outil"
    )

    assert result.output == "***\nbrut ***\ndecode ***\n"
    assert "sentinelle" not in repr(result)


def test_simulate_interrompue_ne_laisse_rien_sortir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(node, "_RUNTIME_MAX", 1)
    venv = _outil(tmp_path, 'echo "$JETON"\necho "$JETON" >&2\nsleep 20\n')
    executor = _executeur(_env_file(tmp_path))

    attendu = r"non aboutie .*limite de 1 s dépassée"
    with pytest.raises(node.NodeError, match=attendu) as capture:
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
