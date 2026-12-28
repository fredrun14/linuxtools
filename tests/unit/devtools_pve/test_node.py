"""Tests de ``linuxtools.devtools.pve.node``."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import pytest

from linuxtools.commands.base import CommandResult
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.devtools.pve.inventory import Simulation
from linuxtools.devtools.pve.node import (
    _LAUNCHER,
    _MASKER,
    Installed,
    NodeError,
    PveNode,
    SimulationResult,
    UnitState,
)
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


def _venv_avec_extras(sortie: str, rc: int = 0) -> ScriptedExecutor:
    def repond(call: Call) -> CommandResult:
        if "pip._vendor" in call.argv[3]:
            return CommandResult(call.argv, rc, sortie, "", rc == 0, 0.0)
        rows = json.dumps([["outil", "1.0", None]])
        return CommandResult(call.argv, 0, rows, "", True, 0.0)

    return ScriptedExecutor().on(_PYTHON, "-I", "-c", handler=repond)


def test_installed_rend_les_extras_constates() -> None:
    executor = _venv_avec_extras('{"missing": ["b", "a"], "unknown": ["c"]}')

    lu = PveNode(executor).installed(_VENV, "outil", ("b", "a", "c"))

    assert lu.missing_extras == ("a", "b")
    assert lu.unknown_extras == ("c",)
    assert executor.argvs()[-1][4:] == ("outil", "b", "a", "c")


def test_installed_sans_extra_declare_ne_lit_que_les_distributions() -> None:
    executor = _venv_avec_extras("", rc=1)

    PveNode(executor).installed(_VENV, "outil")

    assert len(executor.argvs()) == 1


@pytest.mark.parametrize(
    ("sortie", "rc"),
    [
        ("", 1),
        ("pas du json", 0),
        ("[]", 0),
        ('{"missing": []}', 0),
        ('{"missing": "a", "unknown": []}', 0),
        ('{"missing": ["intrus"], "unknown": []}', 0),
    ],
    ids=["echec", "texte", "liste", "cle_absente", "chaine", "non_declare"],
)
def test_installed_extras_illisibles_ne_valent_pas_presents(
    sortie: str, rc: int
) -> None:
    with pytest.raises(NodeError, match="extras"):
        PveNode(_venv_avec_extras(sortie, rc)).installed(_VENV, "outil", ("a",))


def test_installed_lit_un_venv_reel() -> None:
    """Le script des distributions, exécuté par le python du venv de test."""
    installed = PveNode(LinuxCommandExecutor()).installed(
        Path(sys.prefix), "linuxtools"
    )

    assert installed.version == version("linuxtools")
    assert installed.linuxtools_version == installed.version
    assert "pytest" in installed.packages


def _local_en_remplacant(
    reel: str, racine: Path, autres: dict[str, Path] | None = None
) -> ScriptedExecutor:
    """Exécute vraiment la commande, ``reel`` remplacé par un dossier de test."""
    remplacements = {reel: racine, **(autres or {})}

    def lancer(call: Call) -> CommandResult:
        argv = [str(remplacements.get(a, a)) for a in call.argv]
        if argv[0] == "/usr/bin/python3":
            argv[0] = sys.executable
        resultat = LinuxCommandExecutor().run(argv)
        sortie = resultat.stdout.replace(str(racine), reel)
        return replace(resultat, stdout=sortie)

    executor = ScriptedExecutor()
    executor.on("/usr/bin/python3", handler=lancer)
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


def test_units_citing_lit_les_surcharges_des_services(tmp_path: Path) -> None:
    venv = "/opt/outil/venv"
    surcharges = {
        "veille.service.d/venv.conf": f"ExecStart={venv}/bin/outil veille\n",
        "veille.timer.d/venv.conf": f"# {venv}/\n",
        "multi-user.target.d/venv.conf": f"# {venv}/\n",
    }
    for nom, texte in surcharges.items():
        (tmp_path / nom).parent.mkdir()
        (tmp_path / nom).write_text(texte, encoding="utf-8")
    executor = _local_en_remplacant("/etc/systemd/system", tmp_path)

    assert PveNode(executor).units_citing(Path(venv)) == frozenset({"veille"})


def test_units_citing_suit_les_unites_posees_en_lien(tmp_path: Path) -> None:
    venv = "/opt/outil/venv"
    unites = tmp_path / "system"
    ailleurs = tmp_path / "depot"
    (unites / "multi-user.target.wants").mkdir(parents=True)
    ailleurs.mkdir()
    (ailleurs / "relie.service").write_text(
        f"ExecStart={venv}/bin/outil\n", encoding="utf-8"
    )
    # systemctl link, puis enable et un alias : une seule unité
    (unites / "relie.service").symlink_to(ailleurs / "relie.service")
    (unites / "multi-user.target.wants" / "relie.service").symlink_to(
        ailleurs / "relie.service"
    )
    (unites / "autre-nom.service").symlink_to(unites / "relie.service")
    # la surcharge posée sous l'alias désigne l'unité réelle
    (unites / "autre-nom.service.d").mkdir()
    (unites / "autre-nom.service.d" / "a.conf").write_text(
        f"ExecStartPre={venv}/bin/outil\n", encoding="utf-8"
    )
    (unites / "masque.service").symlink_to("/dev/null")
    (unites / "mort.service").symlink_to(ailleurs / "absent.service")
    executor = _local_en_remplacant("/etc/systemd/system", unites)

    assert PveNode(executor).units_citing(Path(venv)) == frozenset({"relie"})


def test_units_citing_voit_les_unites_lancees_par_un_lien(tmp_path: Path) -> None:
    unites, binaires = tmp_path / "system", tmp_path / "bin"
    unites.mkdir()
    binaires.mkdir()
    venv = tmp_path / "outil" / "venv"
    # venv devenu lien vers sa version ; les liens passent toujours par <venv>
    version_neuve = tmp_path / "outil" / "venvs" / "venv-20261228"
    (version_neuve / "bin").mkdir(parents=True)
    venv.symlink_to(version_neuve)
    (binaires / "outil").symlink_to(venv / "bin" / "outil")
    (binaires / "outil-verify").symlink_to(f"{venv}-verify/bin/outil")
    (binaires / "raccourci").symlink_to("outil")
    (binaires / "direct").symlink_to(version_neuve / "bin" / "outil")
    (binaires / "autre").symlink_to("/opt/autre/venv/bin/autre")
    textes = {
        "rapport.service": f"ExecStart={binaires}/outil report\n",
        "relais.service.d/a.conf": f"ExecStart={binaires}/raccourci\n",
        "fixe.service": f'ExecStart="{binaires}/direct"\n',
        "verif.service": f"ExecStart={binaires}/outil-verify\n",
        "etranger.service": f"ExecStart={binaires}/autre\n",
    }
    for nom, texte in textes.items():
        (unites / nom).parent.mkdir(exist_ok=True)
        (unites / nom).write_text(texte, encoding="utf-8")
    executor = _local_en_remplacant(
        "/etc/systemd/system", unites, {"/usr/local/bin": binaires}
    )

    citantes = PveNode(executor).units_citing(venv)

    assert citantes == frozenset({"rapport", "relais", "fixe"})


def test_units_citing_sans_citation_rend_vide() -> None:
    executor = ScriptedExecutor().on("/usr/bin/python3", stdout="[]")

    assert PveNode(executor).units_citing(_VENV) == frozenset()


@pytest.mark.parametrize(
    ("sortie", "code"), [("[]", 2), ("secret", 0), ("{}", 0), ("[1]", 0)]
)
def test_units_citing_signale_une_recherche_en_echec(sortie: str, code: int) -> None:
    executor = ScriptedExecutor().on("/usr/bin/python3", stdout=sortie, rc=code)

    with pytest.raises(NodeError, match=r"/opt/outil/venv : .*unités") as capture:
        PveNode(executor).units_citing(_VENV)

    assert "secret" not in str(capture.value)


def _bloc(
    unite: str, active: str = "inactive", enabled: str = "static", load: str = "loaded"
) -> str:
    return (
        f"Id={unite}\nLoadState={load}\nActiveState={active}\nUnitFileState={enabled}\n"
    )


def _timer(nom: str = "a", active: str = "active", enabled: str = "enabled") -> str:
    return _bloc(f"{nom}.timer", active, enabled)


def _sans_timer(nom: str = "a") -> str:
    return _bloc(f"{nom}.timer", enabled="", load="not-found")


def _systemd(*blocs: str, timers: str = "[]") -> ScriptedExecutor:
    executor = ScriptedExecutor()
    executor.on("systemctl", "show", stdout="\n".join(blocs))
    executor.on("systemctl", "list-timers", stdout=timers)
    return executor


def test_unit_states_lit_chaque_champ_du_service_et_du_timer() -> None:
    # 1798484043828782 µs depuis l'époque : 2026-12-28 18:54:03.828782 UTC
    timers = json.dumps(
        [
            {"unit": "b.timer", "next": 0},
            {"unit": "a.timer", "next": 1798484043828782},
        ]
    )
    executor = _systemd(_bloc("a.service"), _timer(), timers=timers)

    etats = PveNode(executor).unit_states(["a"])

    assert etats == {
        "a": UnitState(
            enabled="enabled",
            timer_active=True,
            running=False,
            failed=False,
            next_run=datetime(2026, 12, 28, 18, 54, 3, 828782, tzinfo=UTC),
            has_timer=True,
        )
    }
    assert executor.argvs() == [
        (
            "systemctl",
            "show",
            "a.service",
            "a.timer",
            "-p",
            "Id",
            "-p",
            "LoadState",
            "-p",
            "UnitFileState",
            "-p",
            "ActiveState",
            "-p",
            "Type",
        ),
        ("systemctl", "list-timers", "--all", "--output=json"),
    ]
    assert all(appel.probe for appel in executor.calls)


@pytest.mark.parametrize(
    ("service", "timer", "attendu"),
    [
        ("inactive", "active", (True, False, False)),
        ("active", "active", (True, True, False)),
        ("activating", "active", (True, True, False)),
        ("deactivating", "active", (True, True, False)),
        ("reloading", "active", (True, True, False)),
        ("refreshing", "active", (True, True, False)),
        ("failed", "active", (True, False, True)),
        ("inactive", "failed", (False, False, True)),
        ("inactive", "inactive", (False, False, False)),
    ],
)
def test_unit_states_distingue_les_etats_actifs(
    service: str, timer: str, attendu: tuple[bool, bool, bool]
) -> None:
    executor = _systemd(_bloc("a.service", service), _timer(active=timer))

    etat = PveNode(executor).unit_states(["a"])["a"]

    assert (etat.timer_active, etat.running, etat.failed) == attendu


@pytest.mark.parametrize(
    ("ligne", "attendu"),
    [("Type=oneshot\n", True), ("Type=simple\n", False), ("", False)],
)
def test_unit_states_reconnait_un_service_oneshot(ligne: str, attendu: bool) -> None:
    executor = _systemd(_bloc("a.service") + ligne, _timer())

    assert PveNode(executor).unit_states(["a"])["a"].oneshot is attendu


def test_unit_states_admet_un_timer_absent() -> None:
    executor = _systemd(
        _bloc("a.service", "active", "enabled"),
        _sans_timer("a"),
        _bloc("b.service"),
        _timer("b", enabled="disabled"),
    )

    etats = PveNode(executor).unit_states(["a", "b"])

    assert etats["a"] == UnitState(
        enabled="enabled",
        timer_active=False,
        running=True,
        failed=False,
        next_run=None,
    )
    assert etats["b"].enabled == "disabled"


@pytest.mark.parametrize(
    "entrees", [[], [{"unit": "a.timer"}], [{"unit": "a.timer", "next": None}]]
)
def test_unit_states_sans_prochain_depart(entrees: list[dict[str, object]]) -> None:
    executor = _systemd(_bloc("a.service"), _timer(), timers=json.dumps(entrees))

    assert PveNode(executor).unit_states(["a"])["a"].next_run is None


def test_unit_states_suit_l_identifiant_d_un_alias() -> None:
    timers = json.dumps([{"unit": "reel.timer", "next": 1_000_000}])
    executor = _systemd(_bloc("reel.service"), _timer("reel"), timers=timers)

    etat = PveNode(executor).unit_states(["alias"])["alias"]

    assert etat.next_run == datetime(1970, 1, 1, 0, 0, 1, tzinfo=UTC)


def test_unit_states_sans_unite_n_interroge_pas_pve() -> None:
    executor = ScriptedExecutor()

    assert PveNode(executor).unit_states([]) == {}
    assert executor.calls == []


def test_unit_states_refuse_une_unite_inconnue() -> None:
    executor = _systemd(
        _bloc("a.service", enabled="", load="not-found"), _sans_timer("a")
    )

    with pytest.raises(NodeError, match=r"unité inconnue : a$"):
        PveNode(executor).unit_states(["a"])


@pytest.mark.parametrize(
    ("show", "timers"),
    [
        ("", "[]"),
        (_bloc("a.service"), "[]"),
        ("\n".join([_bloc("a.service"), _timer(), _timer("b")]), "[]"),
        ("secret\n\nsecret\n", "[]"),
        ("\n".join([_bloc("a.service"), _timer()]), "secret"),
        ("\n".join([_bloc("a.service"), _timer()]), "{}"),
        ("\n".join([_bloc("a.service"), _timer()]), "[1]"),
        ("\n".join([_bloc("a.service"), _timer()]), '[{"next": 1}]'),
        (
            "\n".join([_bloc("a.service"), _timer()]),
            '[{"unit": "a.timer", "next": "secret"}]',
        ),
        (
            "\n".join([_bloc("a.service"), _timer()]),
            '[{"unit": "a.timer", "next": 1e30}]',
        ),
    ],
)
def test_unit_states_refuse_une_sortie_illisible(show: str, timers: str) -> None:
    executor = _systemd(show, timers=timers)

    with pytest.raises(NodeError, match="unités : sortie illisible") as capture:
        PveNode(executor).unit_states(["a"])

    assert "secret" not in str(capture.value)


@pytest.mark.parametrize("commande", ["show", "list-timers"])
def test_unit_states_signale_une_commande_en_echec(commande: str) -> None:
    executor = _systemd(_bloc("a.service"), _timer())
    executor.on("systemctl", commande, rc=255, stderr="secret")

    with pytest.raises(NodeError, match=f"systemctl {commande} .*code 255") as capture:
        PveNode(executor).unit_states(["a"])

    assert "secret" not in str(capture.value)


_SIMULATION = Simulation(
    unit="veille",
    args=("run", "--dry-run", "${HOME}"),
    env_files=("/etc/outil/extra",),
)
_SHOW_SIMULATION = (
    "User=borg\n"
    "WorkingDirectory=!/var/lib/outil\n"
    "EnvironmentFiles=/etc/outil/env (ignore_errors=no)\n"
)


# Le lanceur, qui tourne sur pve, puis la commande systemd-run qu'il complète
_LANCEMENT = ("/usr/bin/python3", "-I", "-c", _LAUNCHER)


def _systemd_run(executor: ScriptedExecutor) -> tuple[str, ...]:
    """Commande systemd-run remise au lanceur."""
    argv = executor.argvs()[-1]
    assert argv[:5] == (*_LANCEMENT, "veille.service")
    return argv[5:]


def _pve_simulation(
    show: str = _SHOW_SIMULATION, sortie: str = "masqueur:ok\nvu\n", rc: int = 0
) -> ScriptedExecutor:
    executor = ScriptedExecutor()
    executor.on("systemctl", "show", stdout=show)
    executor.on("test", "-f")
    executor.on(*_LANCEMENT, stdout=sortie, rc=rc)
    return executor


def test_simulate_lance_la_commande_dans_le_contexte_de_l_unite() -> None:
    executor = _pve_simulation(rc=2)

    result = PveNode(executor).simulate(_SIMULATION, _VENV, "outil")

    assert result == SimulationResult(code=2, output="vu\n")
    assert executor.argvs()[0] == (
        "systemctl",
        "show",
        "veille.service",
        "-p",
        "User",
        "-p",
        "WorkingDirectory",
        "-p",
        "EnvironmentFiles",
    )
    lance = _systemd_run(executor)
    assert lance[:19] == (
        "systemd-run",
        "--wait",
        "--pipe",
        "--quiet",
        "--collect",
        "--expand-environment=no",
        "-p",
        "RuntimeMaxSec=300",
        "-p",
        "User=borg",
        "-p",
        "WorkingDirectory=-/var/lib/outil",
        "-p",
        "EnvironmentFile=/etc/outil/env",
        "-p",
        "EnvironmentFile=/etc/outil/extra",
        "--",
        "/usr/bin/python3",
        "-I",
    )
    assert lance[19] == "-c"
    assert lance[21:] == ("/opt/outil/venv/bin/outil", "run", "--dry-run", "${HOME}")


@pytest.mark.parametrize("absent", ["/etc/outil/env", "/etc/outil/extra"])
def test_simulate_nomme_le_fichier_env_absent(absent: str) -> None:
    executor = _pve_simulation()
    executor.on("test", "-f", absent, rc=1)

    result = PveNode(executor).simulate(_SIMULATION, _VENV, "outil")

    assert result == SimulationResult(code=-1, output="", missing_env_file=absent)
    assert not [a for a in executor.argvs() if "systemd-run" in a]


def test_simulate_n_exige_pas_un_fichier_facultatif() -> None:
    show = "User=\nWorkingDirectory=\nEnvironmentFiles=/etc/a (ignore_errors=yes)\n"
    executor = _pve_simulation(show)
    executor.on("test", "-f", rc=1)
    simulation = Simulation(unit="veille", args=(), env_files=("-/etc/b",))

    PveNode(executor).simulate(simulation, _VENV, "outil")

    lance = _systemd_run(executor)
    assert lance[6:13] == (
        "-p",
        "RuntimeMaxSec=300",
        "-p",
        "EnvironmentFile=-/etc/a",
        "-p",
        "EnvironmentFile=-/etc/b",
        "--",
    )
    assert not [a for a in executor.argvs() if a[0] == "test"]


@pytest.mark.parametrize("code", [2, 255])
def test_simulate_ne_prend_pas_un_test_en_echec_pour_un_fichier_absent(
    code: int,
) -> None:
    executor = _pve_simulation()
    executor.on("test", "-f", rc=code, stderr="secret")

    with pytest.raises(NodeError, match=rf"/etc/outil/env : .*code {code}") as capture:
        PveNode(executor).simulate(_SIMULATION, _VENV, "outil")

    assert "secret" not in str(capture.value)


@pytest.mark.parametrize(
    ("sortie", "code"),
    [("", 217), ("", 1), ("secret", 0), ("secret\nmasqueur:ok\n", 0), ("", 255)],
    ids=["compte_inconnu", "echeance", "sans_marque", "marque_apres", "ssh"],
)
def test_simulate_ne_rend_rien_sans_la_marque_du_masqueur(
    sortie: str, code: int
) -> None:
    executor = _pve_simulation(sortie=sortie)
    executor.on(*_LANCEMENT, stdout=sortie, stderr="secret", rc=code)

    with pytest.raises(
        NodeError, match=rf"de veille non aboutie \(code {code}\)"
    ) as capture:
        PveNode(executor).simulate(_SIMULATION, _VENV, "outil")

    assert "secret" not in str(capture.value)


def test_simulate_refuse_une_sortie_interrompue_par_le_delai() -> None:
    executor = _pve_simulation(sortie="masqueur:ok\ndébut", rc=-1)

    with pytest.raises(NodeError, match=r"de veille non aboutie \(code -1\)"):
        PveNode(executor).simulate(_SIMULATION, _VENV, "outil")


def test_simulate_laisse_au_client_plus_que_la_limite_de_l_unite() -> None:
    executor = _pve_simulation()

    PveNode(executor).simulate(_SIMULATION, _VENV, "outil")

    delai = executor.calls[-1].timeout
    assert delai is not None
    assert delai > 300


@pytest.mark.parametrize(
    ("code", "duree"),
    [(1, 300.4), (143, 390.0), (-1, 330.0)],
    ids=["unite_arretee", "arret_lent", "client"],
)
def test_simulate_nomme_la_limite_depassee(code: int, duree: float) -> None:
    executor = _pve_simulation()

    def depasse(call: Call) -> CommandResult:
        return CommandResult(call.argv, code, "", "secret", False, duree)

    executor.on(*_LANCEMENT, handler=depasse)

    with pytest.raises(NodeError) as capture:
        PveNode(executor).simulate(_SIMULATION, _VENV, "outil")

    assert str(capture.value) == (
        f"{_VENV} : simulation de veille non aboutie (code {code}) : "
        "limite de 300 s dépassée"
    )


def test_simulate_ne_parle_pas_de_limite_pour_un_echec_rapide() -> None:
    executor = _pve_simulation(sortie="", rc=217)

    with pytest.raises(NodeError) as capture:
        PveNode(executor).simulate(_SIMULATION, _VENV, "outil")

    assert "limite" not in str(capture.value)


def _masque(env: dict[str, str], *commande: str) -> subprocess.CompletedProcess[str]:
    """Exécute le masqueur en local avec un environnement choisi."""
    return subprocess.run(  # noqa: S603 - interpréteur de test
        [sys.executable, "-I", "-c", _MASKER, *commande],
        env={"PATH": "/usr/bin:/bin", **env},
        capture_output=True,
        text=True,
        check=False,
    )


def _affiche(texte: str, code: int = 0) -> tuple[str, str, str]:
    """Commande qui écrit ``texte`` puis sort avec ``code``."""
    script = f"import sys; sys.stdout.write({texte!r}); sys.exit({code})"
    return (sys.executable, "-c", script)


def test_masker_remplace_la_valeur_sur_les_deux_flux() -> None:
    script = (
        "import os, sys; print('jeton', os.environ['JETON'], flush=True); "
        "print(os.environ['JETON'], file=sys.stderr); sys.exit(3)"
    )

    fait = _masque({"JETON": "sentinelle-123"}, sys.executable, "-c", script)

    assert fait.stdout == "masqueur:ok\njeton ***\n***\n"
    assert fait.stderr == ""
    assert fait.returncode == 3


def test_masker_laisse_les_variables_standard() -> None:
    env = {
        "HOME": "/root-h",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "USER": "x",
        "LOGNAME": "x",
        "SHELL": "/bin/zz",
        "PWD": "/pwd-x",
        "INVOCATION_ID": "abcdef",
        "JOURNAL_STREAM": "8:1234",
        "SYSTEMD_EXEC_PID": "4242",
        "MEMORY_PRESSURE_WATCH": "/sys/x",
    }
    texte = "/root-h C.UTF-8 x /bin/zz /pwd-x abcdef 8:1234 4242 /sys/x /usr/bin:/bin"

    fait = _masque(env, *_affiche(texte))

    assert fait.stdout == f"masqueur:ok\n{texte}"


@pytest.mark.parametrize(
    ("valeur", "forme"),
    [
        ("mot de/passe+é", "mot%20de/passe%2B%C3%A9"),
        ("mot de/passe+é", "mot%20de%2Fpasse%2B%C3%A9"),
        ("mot de/passe+é", "mot+de%2Fpasse%2B%C3%A9"),
        ("mot de/passe+é", "mot%20de%2fpasse%2b%c3%a9"),
        ('mot"de\\passe', 'mot\\"de\\\\passe'),
        ("mot-de-passe-é", "mot-de-passe-\\u00e9"),
        ("mot\tde passe", "mot\\tde passe"),
        ("  mot-de-passe \n", "mot-de-passe"),
    ],
    ids=[
        "url",
        "url_complete",
        "formulaire",
        "url_minuscule",
        "repr",
        "json",
        "echappement",
        "espaces_retires",
    ],
)
def test_masker_remplace_les_formes_encodees(valeur: str, forme: str) -> None:
    fait = _masque({"JETON": valeur}, *_affiche(f"<{forme}>"))

    assert fait.stdout == "masqueur:ok\n<***>"


@pytest.mark.parametrize(
    ("env", "sortie", "attendu"),
    [
        (
            {"A": "secret", "B": "secret-long"},
            "secret-long secret",
            "*** ***",
        ),
        ({"A": "abcdef", "B": "defghi"}, "<abcdefghi>", "<***>"),
        ({"A": "aaaa"}, "<aaaaaaa>", "<***>"),
    ],
    ids=["imbriquees", "chevauchantes", "recouvrement_propre"],
)
def test_masker_ne_laisse_aucun_reste_de_valeurs_melees(
    env: dict[str, str], sortie: str, attendu: str
) -> None:
    fait = _masque(env, *_affiche(sortie))

    assert fait.stdout == f"masqueur:ok\n{attendu}"


@pytest.mark.parametrize("valeur", ["2", "abc", "é€", "  ab  "])
def test_masker_retient_la_sortie_devant_une_valeur_courte(valeur: str) -> None:
    fait = _masque({"COURT": valeur}, *_affiche("rien de sensible", 2))

    assert fait.stdout == "masqueur:ok\nsortie retenue\n"
    assert fait.returncode == 2


@pytest.mark.parametrize(
    "valeur", ["0", "1", "yes", "no", "true", "false", "on", "off"]
)
def test_masker_laisse_visible_un_interrupteur(valeur: str) -> None:
    texte = f"<{valeur}>"

    fait = _masque({"INTERRUPTEUR": valeur}, *_affiche(texte))

    assert fait.stdout == f"masqueur:ok\n{texte}"


@pytest.mark.parametrize("valeur", ["2", "non", "On", "1 ", " no"])
def test_masker_retient_toujours_une_valeur_courte_hors_liste(valeur: str) -> None:
    # à côté d'un interrupteur admis, qui ne couvre pas les autres variables
    env = {"INTERRUPTEUR": "1", "COURT": valeur, "JETON": "sentinelle-123"}

    fait = _masque(env, *_affiche("sentinelle-123"))

    assert fait.stdout == "masqueur:ok\nsortie retenue\n"


def test_masker_masque_une_valeur_longue_a_cote_d_un_interrupteur() -> None:
    env = {"INTERRUPTEUR": "yes", "JETON": "sentinelle-123"}

    fait = _masque(env, *_affiche("yes sentinelle-123"))

    assert fait.stdout == "masqueur:ok\nyes ***"


@pytest.mark.parametrize(
    ("sortie", "attendu"),
    [
        ("sentinelle-un", "***"),
        ("<sentinelle-deux>", "<***>"),
        ("<sentinelle%20trois>", "<***>"),
    ],
    ids=["premiere", "milieu", "encodee"],
)
def test_masker_remplace_chaque_ligne_d_une_valeur_multiligne(
    sortie: str, attendu: str
) -> None:
    valeur = "sentinelle-un\n  sentinelle-deux\r\n\n   \nsentinelle trois"

    fait = _masque({"CLE": valeur}, *_affiche(sortie))

    assert fait.stdout == f"masqueur:ok\n{attendu}"


def test_masker_ignore_les_lignes_tres_courtes_d_une_valeur_multiligne() -> None:
    valeur = "{\nsentinelle-un\n e \n  abc  \nfin4\n}"

    fait = _masque({"CLE": valeur}, *_affiche("{ e abc } sentinelle-un fin4"))

    assert fait.stdout == "masqueur:ok\n{ e abc } *** ***"


def test_masker_remplace_la_valeur_entiere_aux_lignes_tres_courtes() -> None:
    valeur = "{\ne\n}"

    fait = _masque({"CLE": valeur}, *_affiche(f"avant {valeur} après"))

    assert fait.stdout == "masqueur:ok\navant *** après"


def test_masker_ne_remplace_pas_les_blancs_d_une_valeur_multiligne() -> None:
    fait = _masque({"CLE": "sentinelle-un\n   \nfin-de-cle"}, *_affiche("a   b\n\nc"))

    assert fait.stdout == "masqueur:ok\na   b\n\nc"


@pytest.mark.parametrize(
    ("url", "forme"),
    [
        ("postgres://u:sentinelle%40mdp@hote/base", "sentinelle%40mdp"),
        ("postgres://u:sentinelle%40mdp@hote/base", "sentinelle@mdp"),
        ("redis://:sentinelle-mdp@hote:6379", "sentinelle-mdp"),
        ("https://u:sentinelle@mdp@hote", "sentinelle@mdp"),
        ("a://u:premier-mdp@h,b://v:second-mdp@i", "second-mdp"),
        ("sqlite+x://u:%FF%FEsentinelle@h", "%FF%FEsentinelle"),
    ],
    ids=["brut", "decode", "sans_compte", "arobase", "liste", "octets"],
)
def test_masker_remplace_le_mot_de_passe_d_une_url(url: str, forme: str) -> None:
    fait = _masque({"BASE": url}, *_affiche(f"<{forme}>"))

    assert fait.stdout == "masqueur:ok\n<***>"


@pytest.mark.parametrize(
    "url",
    [
        "http://hote:8080/chemin@ailleurs",
        "https://compte@hote/base",
        "http://u:@hote/base",
        "http://[hote-invalide/base",
    ],
    ids=["port", "compte_seul", "vide", "invalide"],
)
def test_masker_ne_prend_pas_le_reste_d_une_url_pour_un_mot_de_passe(
    url: str,
) -> None:
    fait = _masque({"BASE": url}, *_affiche("8080 compte base hote"))

    assert fait.stdout == "masqueur:ok\n8080 compte base hote"


@pytest.mark.parametrize("url", ["ftp://u:abc@hote", "ftp://u:%61b@hote"])
def test_masker_retient_la_sortie_devant_un_mot_de_passe_court(url: str) -> None:
    fait = _masque({"BASE": url}, *_affiche("rien de sensible"))

    assert fait.stdout == "masqueur:ok\nsortie retenue\n"


def test_masker_ignore_une_variable_vide() -> None:
    fait = _masque({"VIDE": "", "BLANC": "    "}, *_affiche("a    b"))

    assert fait.stdout == "masqueur:ok\na***b"


def test_masker_borne_la_sortie_apres_masquage() -> None:
    # la valeur chevauche la coupe à 64 Kio : tronquer avant la laisserait passer
    debut = "x" * (65536 - 5)

    fait = _masque({"JETON": "sentinelle-123"}, *_affiche(debut + "sentinelle-123fin"))

    assert fait.stdout == f"masqueur:ok\n{debut}***fi"


@pytest.mark.parametrize(
    ("ecrit", "attendu"),
    [
        (r'b"a\xffb"', "a\ufffdb"),
        # « é » à cheval sur la coupe : le caractère entamé est retiré
        (r'b"x" * 65535 + "\xe9".encode()', "x" * 65535),
        # chaque octet refusé en vaut trois : 65536 = 3 fois 21845, plus 1
        (r'b"\xff" * 65536', "\ufffd" * 21845),
        (r'b"\xe9 sentinelle-123 \xe9"', "\ufffd *** \ufffd"),
    ],
    ids=["non_utf8", "accent_coupe", "borne_apres_remplacement", "masquage"],
)
def test_masker_rend_toujours_un_utf8_borne(ecrit: str, attendu: str) -> None:
    script = f"import sys; sys.stdout.buffer.write({ecrit})"

    fait = _masque({"JETON": "sentinelle-123"}, sys.executable, "-c", script)

    assert fait.stdout == f"masqueur:ok\n{attendu}"


def test_masker_tait_sa_propre_erreur() -> None:
    # une exception dont le message porte la valeur, levée dans le masqueur
    lanceur = (
        "import subprocess, sys\n"
        "def echec(*a, **k):\n"
        "    raise RuntimeError('sentinelle-123')\n"
        "subprocess.run = echec\n"
        "exec(sys.argv.pop(1))\n"
    )
    argv = [sys.executable, "-I", "-c", lanceur, _MASKER, "/bin/true"]

    fait = subprocess.run(  # noqa: S603 - interpréteur de test
        argv, env={"JETON": "sentinelle-123"}, capture_output=True, check=False
    )

    assert (fait.stdout, fait.stderr, fait.returncode) == (b"", b"", 70)


def test_masker_rend_un_code_positif_apres_un_signal() -> None:
    fait = _masque({}, "/bin/sh", "-c", "kill -TERM $$")

    assert fait.returncode == 128 + 15


def _lance(
    tmp_path: Path, busctl: str, *commande: str
) -> subprocess.CompletedProcess[str]:
    """Exécute le lanceur en local avec un faux ``busctl``."""
    faux = tmp_path / "busctl"
    faux.write_text(f"#!{sys.executable} -I\n{busctl}", encoding="utf-8")
    faux.chmod(0o700)
    return subprocess.run(  # noqa: S603 - interpréteur de test
        [sys.executable, "-I", "-c", _LAUNCHER, "veille.service", *commande],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


def test_launcher_confie_les_directives_sans_les_mettre_en_argument(
    tmp_path: Path,
) -> None:
    valeur = 'mot "de" passe $x'
    busctl = (
        "import json, sys\n"
        "data = ['/u/veille'] if 'LoadUnit' in sys.argv else "
        f"[{f'JETON={valeur}'!r}, 'VIDE=']\n"
        "print(json.dumps({'data': data}))\n"
    )
    suite = "import json, os, sys; print(json.dumps([sys.argv[1:], "
    suite += "os.environ['JETON'], os.environ['VIDE']]))"

    fait = _lance(tmp_path, busctl, sys.executable, "-c", suite, "a", "--", "b")

    assert json.loads(fait.stdout) == [
        ["a", "-E", "JETON", "-E", "VIDE", "--", "b"],
        valeur,
        "",
    ]


def test_launcher_en_echec_ne_cite_rien(tmp_path: Path) -> None:
    busctl = "import sys\nprint('secret')\nprint('secret', file=sys.stderr)\n"

    fait = _lance(tmp_path, busctl, "/usr/bin/true", "--")

    assert (fait.returncode, fait.stdout, fait.stderr) == (70, "", "")


@pytest.mark.parametrize(("rc", "attendu"), [(0, True), (1, False), (255, False)])
def test_starts_interroge_l_aide_en_lecture(rc: int, attendu: bool) -> None:
    executor = ScriptedExecutor()
    executor.on("/opt/outil/venv/bin/outil", "--help", rc=rc)

    assert PveNode(executor).starts(_VENV, "outil") is attendu
    assert executor.calls[0].probe


@pytest.mark.parametrize(
    ("rc", "sortie", "cible"),
    [(0, "/opt/outil/venvs/v1\n", Path("/opt/outil/venvs/v1")), (1, "", None)],
    ids=["lien", "dossier"],
)
def test_link_target_lit_la_cible_du_lien(
    rc: int, sortie: str, cible: Path | None
) -> None:
    executor = ScriptedExecutor()
    executor.on("readlink", "--", "/opt/outil/venv", rc=rc, stdout=sortie)

    assert PveNode(executor).link_target(_VENV) == cible
    assert executor.calls[0].probe


def test_link_target_ne_devine_pas_apres_un_echec() -> None:
    executor = ScriptedExecutor()
    executor.on("readlink", rc=255, stderr="secret")

    with pytest.raises(NodeError, match="code 255") as capture:
        PveNode(executor).link_target(_VENV)

    assert "secret" not in str(capture.value)


@pytest.mark.parametrize(
    ("lecture", "message"),
    [
        (lambda node: node.starts(_VENV, "outil"), "--help : sortie illisible"),
        (lambda node: node.link_target(_VENV), "readlink : sortie illisible"),
    ],
    ids=["starts", "link_target"],
)
def test_lecture_brute_non_utf8_est_une_node_error(
    lecture: Callable[[PveNode], object], message: str
) -> None:
    def illisible(call: Call) -> CommandResult:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    executor = ScriptedExecutor()
    executor.on(handler=illisible)

    with pytest.raises(NodeError, match=message):
        lecture(PveNode(executor))
