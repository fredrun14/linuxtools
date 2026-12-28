"""Tests de ``linuxtools.devtools.pve.node``."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path

import pytest

from linuxtools.commands.base import CommandResult
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.devtools.pve.node import Installed, NodeError, PveNode
from tests.unit.scripted_executor import Call, ScriptedExecutor

_VENV = Path("/opt/outil/venv")
_PYTHON = "/opt/outil/venv/bin/python"
_COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _direct_url(commit: str = _COMMIT) -> str:
    return json.dumps({"url": "https://x", "vcs_info": {"commit_id": commit}})


def _venv(*distributions: tuple[str, str, str | None]) -> ScriptedExecutor:
    executor = ScriptedExecutor()
    executor.on(_PYTHON, "-I", "-c", stdout=json.dumps(distributions))
    return executor


def test_installed_lit_versions_commit_et_paquets() -> None:
    executor = _venv(
        ("Mon_Outil", "1.4.0", _direct_url()),
        ("linuxtools", "6.6.0", _direct_url("f" * 40)),
        ("platformdirs", "4.0", None),
    )

    installed = PveNode(executor).installed(_VENV, "mon-outil")

    assert installed == Installed(
        version="1.4.0",
        commit=_COMMIT,
        linuxtools_version="6.6.0",
        packages=frozenset({"mon-outil", "linuxtools", "platformdirs"}),
    )
    assert executor.calls[0].probe


@pytest.mark.parametrize(
    "direct_url",
    [None, json.dumps({"url": "file:///src", "dir_info": {}})],
    ids=["sans_direct_url", "dossier"],
)
def test_installed_sans_commit_hors_installation_git(direct_url: str | None) -> None:
    executor = _venv(("outil", "1.0", direct_url))

    installed = PveNode(executor).installed(_VENV, "outil")

    assert installed.commit is None
    assert installed.linuxtools_version is None


def test_installed_refuse_un_paquet_absent() -> None:
    executor = _venv(("linuxtools", "6.6.0", None))

    with pytest.raises(NodeError, match="/opt/outil/venv : outil n'est pas installé"):
        PveNode(executor).installed(_VENV, "outil")


@pytest.mark.parametrize(
    "sortie",
    [
        "secret pas du JSON",
        "{}",
        "[1]",
        '[["outil"]]',
        '[[1, "1.0", null]]',
        '[["outil", 1, null]]',
        '[["outil", "1.0", 3]]',
        '[["outil", "1.0", "secret"]]',
        '[["outil", "1.0", "[]"]]',
        '[["outil", "1.0", "{\\"vcs_info\\": {}}"]]',
        '[["outil", "1.0", "{\\"vcs_info\\": 1}"]]',
        '[["outil", "1.0", "{\\"vcs_info\\": {\\"commit_id\\": 1}}"]]',
    ],
)
def test_installed_refuse_une_sortie_illisible(sortie: str) -> None:
    executor = ScriptedExecutor().on(_PYTHON, stdout=sortie)

    with pytest.raises(
        NodeError, match="/opt/outil/venv : sortie illisible"
    ) as capture:
        PveNode(executor).installed(_VENV, "outil")

    assert "secret" not in str(capture.value)


def test_installed_signale_un_venv_inexecutable() -> None:
    executor = ScriptedExecutor().on(_PYTHON, rc=127, stderr="secret", stdout="[]")

    with pytest.raises(NodeError, match=r"/opt/outil/venv : .*code 127") as capture:
        PveNode(executor).installed(_VENV, "outil")

    assert "secret" not in str(capture.value)


def test_installed_lit_un_venv_reel() -> None:
    """Le script des distributions, exécuté par le python du venv de test."""
    installed = PveNode(LinuxCommandExecutor()).installed(
        Path(sys.prefix), "linuxtools"
    )

    assert installed.version == version("linuxtools")
    assert installed.linuxtools_version == installed.version
    assert "pytest" in installed.packages


def _local_en_remplacant(reel: str, racine: Path) -> ScriptedExecutor:
    """Exécute vraiment la commande, ``reel`` remplacé par un dossier de test."""

    def lancer(call: Call) -> CommandResult:
        argv = [str(racine) if a == reel else a for a in call.argv]
        if argv[0] == "/usr/bin/python3":
            argv[0] = sys.executable
        resultat = LinuxCommandExecutor().run(argv)
        sortie = resultat.stdout.replace(str(racine), reel)
        return replace(resultat, stdout=sortie)

    executor = ScriptedExecutor()
    executor.on("/usr/bin/python3", handler=lancer)
    executor.on("grep", handler=lancer)
    return executor


def _installe(racine: Path, chemin: str, paquet: str = "linuxtools") -> Path:
    venv = racine / chemin
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").touch()
    site = venv / "lib" / "python3.13" / "site-packages"
    (site / f"{paquet}-6.6.0.dist-info").mkdir(parents=True)
    return venv


def test_survey_trouve_les_venvs_hors_dossiers_de_versions(tmp_path: Path) -> None:
    _installe(tmp_path, "plat")
    _installe(tmp_path, "outil/venv")
    _installe(tmp_path, "etranger", paquet="autre")
    # versions de VenvReleaser : <parent>/venvs/<nom>-<horodatage>
    version_plate = _installe(tmp_path, "venvs/migre-20261228-120000-000000")
    (tmp_path / "migre").symlink_to(version_plate)
    _installe(tmp_path, "outil/venvs/venv-20261228-120000-000000")
    _installe(tmp_path, "venvs/venv")
    executor = _local_en_remplacant("/opt", tmp_path)

    trouves = PveNode(executor).survey()

    assert trouves == (Path("/opt/migre"), Path("/opt/outil/venv"), Path("/opt/plat"))
    assert executor.calls[0].probe


@pytest.mark.parametrize(
    ("sortie", "code"),
    [("[]", 1), ("secret", 0), ("{}", 0), ("[1]", 0), ('["/etc/x"]', 0)],
)
def test_survey_refuse_une_reponse_illisible(sortie: str, code: int) -> None:
    executor = ScriptedExecutor().on("/usr/bin/python3", stdout=sortie, rc=code)

    with pytest.raises(NodeError, match="installations") as capture:
        PveNode(executor).survey()

    assert "secret" not in str(capture.value)


def test_units_citing_ne_confond_pas_un_prefixe(tmp_path: Path) -> None:
    venv = "/opt/backup-py-manager"
    unites = {
        "backup-vpe.service": f"ExecStart={venv}/bin/backup-py-manager run\n",
        "borg-verify.service": f"ExecStart={venv}-verify/bin/backup-py-manager\n",
        "backup-vpe.timer": f"# {venv}/\n",
    }
    for nom, texte in unites.items():
        (tmp_path / nom).write_text(texte, encoding="utf-8")
    executor = _local_en_remplacant("/etc/systemd/system", tmp_path)

    citantes = PveNode(executor).units_citing(Path(venv))

    assert citantes == frozenset({"backup-vpe"})
    assert executor.calls[0].probe


def test_units_citing_sans_citation_rend_vide() -> None:
    executor = ScriptedExecutor().on("grep", rc=1)

    assert PveNode(executor).units_citing(_VENV) == frozenset()


def test_units_citing_signale_une_recherche_en_echec() -> None:
    executor = ScriptedExecutor().on("grep", rc=2)

    with pytest.raises(NodeError, match=r"/opt/outil/venv : .*code 2"):
        PveNode(executor).units_citing(_VENV)
