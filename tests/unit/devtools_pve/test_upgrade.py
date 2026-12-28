"""Tests de ``linuxtools.devtools.pve.upgrade``."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from linuxtools.commands.base import CommandResult
from linuxtools.deploy.venv_installer import VenvInstaller
from linuxtools.deploy.venv_release import VenvReleaser
from linuxtools.devtools.pve.forge import Release
from linuxtools.devtools.pve.inventory import Installation, Simulation
from linuxtools.devtools.pve.node import PveNode
from linuxtools.devtools.pve.report import Issue, Outcome, exit_code
from linuxtools.devtools.pve.upgrade import Upgrader
from tests.unit.scripted_executor import Call, ScriptedExecutor

_VENV = Path("/opt/outil/venv")
_VERSIONS = Path("/opt/outil/venvs")
_OLD = _VERSIONS / "venv-20260101-000000-000000"
_NEW = _VERSIONS / "venv-20261228-120000-000000"
_LEGACY = _VERSIONS / "venv-20261228-115959-999999-legacy"
_NOON = datetime(2026, 12, 28, 12, tzinfo=UTC)
_COMMIT = "b" * 40
_RELEASE = Release(_COMMIT, "2.0", "6.6.0")
_SIMULATION = Simulation(unit="veille", args=("run", "--dry-run"))
_OUTIL = Installation(
    name="outil",
    venv=_VENV,
    repo="depot",
    package="outil",
    extras=("pki",),
    bin="outil",
    units=("veille",),
    simulations=(_SIMULATION,),
)
# commandes qui écrivent sur pve
_WRITES = {"mkdir", "rm", "ln", "mv", "python3", "systemd-run"}


@dataclass
class _Content:
    version: str
    commit: str | None
    linuxtools: str | None
    missing: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()


@dataclass
class _Unit:
    enabled: str = "enabled"
    timer: str = "active"
    service: str = "inactive"
    kind: str = "oneshot"
    next_run: datetime | None = None


def _ancien() -> _Content:
    return _Content("1.0", None, "6.5.0")


@dataclass
class _Pve:
    """pve factice : un venv, ses versions et une unité."""

    link: Path | None = _OLD
    contents: dict[Path, _Content] = field(default_factory=lambda: {_OLD: _ancien()})
    built: _Content = field(default_factory=lambda: _Content("2.0", _COMMIT, "6.6.0"))
    unit: _Unit = field(default_factory=_Unit)
    # sortie et code par dossier de venv simulé
    simulations: dict[Path, tuple[int, str]] = field(default_factory=dict)
    starts: bool = True
    env_missing: bool = False
    now: datetime = _NOON
    slept: list[float] = field(default_factory=list)
    executor: ScriptedExecutor = field(default_factory=ScriptedExecutor)
    pending: Path | None = None

    def __post_init__(self) -> None:
        self.executor.on(handler=self._run)

    def upgrade(
        self, installation: Installation = _OUTIL, *, dry_run: bool = False
    ) -> Outcome:
        releaser = VenvReleaser(
            self.executor, VenvInstaller(self.executor), clock=lambda: _NOON
        )
        upgrader = Upgrader(
            PveNode(self.executor), releaser, clock=lambda: self.now, sleep=self._sleep
        )
        return upgrader.upgrade(installation, _RELEASE, dry_run=dry_run)

    def writes(self) -> list[tuple[str, ...]]:
        return [a for a in self.executor.argvs() if _verb(a) in _WRITES]

    def _sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)

    def _resolve(self, path: Path) -> Path:
        if path != _VENV:
            return path
        return self.link or _VENV

    def _run(self, call: Call) -> CommandResult:
        argv = call.argv
        rc, out = self._answer(argv)
        return CommandResult(argv, rc, out, "", rc == 0, 0.0)

    def _answer(self, argv: tuple[str, ...]) -> tuple[int, str]:
        handlers = {
            "readlink": self._readlink,
            "test": self._test,
            "pip": self._pip,
            "ln": self._ln,
            "mv": self._mv,
            "systemd-run": self._simulate,
            "systemctl": self._systemctl,
        }
        verb = _verb(argv)
        if verb in handlers:
            return handlers[verb](argv)
        if verb in {"mkdir", "rm", "find", "python3"}:
            return 0, ""
        if argv[1:3] == ("-I", "-c") and argv[0].endswith("/bin/python"):
            return self._python(argv)
        if argv[1:] == ("--help",):
            return (0 if self.starts else 1), ""
        raise AssertionError(f"commande inattendue : {argv}")

    def _readlink(self, argv: tuple[str, ...]) -> tuple[int, str]:
        return (0, f"{self.link}\n") if self.link else (1, "")

    def _pip(self, argv: tuple[str, ...]) -> tuple[int, str]:
        self.contents[Path(argv[0]).parents[1]] = self.built
        return 0, ""

    def _ln(self, argv: tuple[str, ...]) -> tuple[int, str]:
        self.pending = Path(argv[3])
        return 0, ""

    def _mv(self, argv: tuple[str, ...]) -> tuple[int, str]:
        self.link = self.pending
        return 0, ""

    def _test(self, argv: tuple[str, ...]) -> tuple[int, str]:
        flag, path = argv[1], Path(argv[2])
        if flag == "-L":
            return 1, ""
        if flag == "-f":
            return int(self.env_missing), ""
        return int(self._resolve(path) not in {*self.contents, _VENV}), ""

    def _simulate(self, argv: tuple[str, ...]) -> tuple[int, str]:
        venv = self._resolve(
            Path(argv[argv.index("-c", argv.index("--")) + 2]).parents[1]
        )
        code, out = self.simulations.get(venv, (0, "rien à faire\n"))
        return code, f"masqueur:ok\n{out}"

    def _systemctl(self, argv: tuple[str, ...]) -> tuple[int, str]:
        unit = self.unit
        if argv[1] == "list-timers":
            entries = []
            if unit.next_run:
                micro = int(unit.next_run.timestamp() * 1_000_000)
                entries = [{"unit": "veille.timer", "next": micro}]
            return 0, json.dumps(entries)
        if "veille.timer" not in argv:
            return 0, ""
        blocks = [
            f"Id=veille.{kind}\nLoadState=loaded\nUnitFileState={enabled}\n"
            f"ActiveState={state}\n{extra}"
            for kind, enabled, state, extra in (
                ("service", "static", unit.service, f"Type={unit.kind}\n"),
                ("timer", unit.enabled, unit.timer, ""),
            )
        ]
        return 0, "\n".join(blocks)

    def _python(self, argv: tuple[str, ...]) -> tuple[int, str]:
        if "os.rename" in argv[3]:
            venv, legacy = Path(argv[4]), Path(argv[5])
            self.contents[legacy] = self.contents.pop(venv)
            self.link = self.pending
            return 0, ""
        content = self.contents[self._resolve(Path(argv[0]).parents[1])]
        if "pip._vendor" in argv[3]:
            found = {"missing": content.missing, "unknown": content.unknown}
            return 0, json.dumps(found)
        url = None
        if content.commit:
            url = json.dumps({"vcs_info": {"commit_id": content.commit}})
        rows = [["outil", content.version, url]]
        if content.linuxtools:
            rows.append(["linuxtools", content.linuxtools, None])
        return 0, json.dumps(rows)


def _verb(argv: tuple[str, ...]) -> str:
    """Nom de la commande ; les lanceurs Python valent ce qu'ils lancent."""
    if "systemd-run" in argv:
        return "systemd-run"
    if argv[0].endswith("/bin/pip"):
        return "pip"
    return argv[0]


def _a_jour() -> _Pve:
    return _Pve(contents={_OLD: _Content("2.0", _COMMIT, "6.6.0")})


def test_upgrade_deja_conforme_ne_modifie_rien() -> None:
    pve = _a_jour()

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ALREADY_CURRENT
    assert outcome.before is not None
    assert outcome.before.version == "2.0"
    assert outcome.messages == ()
    assert (str(_VENV / "bin" / "outil"), "--help") in pve.executor.argvs()
    assert pve.writes() == []


@pytest.mark.parametrize("dry_run", [False, True], ids=["reel", "apercu"])
def test_upgrade_version_publiee_qui_ne_demarre_pas_n_est_pas_conforme(
    dry_run: bool,
) -> None:
    pve = _a_jour()
    pve.starts = False
    pve.unit.service = "failed"

    outcome = pve.upgrade(dry_run=dry_run)

    assert outcome.issue is Issue.NOT_PROCESSED
    assert outcome.messages == (
        (
            f"version publiée installée, mais {_VENV}/bin/outil ne démarre pas "
            "(--help en échec)"
        ),
        "rien modifié : à réparer avant de relancer",
        "veille : en échec",
    )
    assert pve.writes() == []
    assert pve.link == _OLD


def test_upgrade_version_publiee_a_l_aide_illisible_n_est_pas_conforme() -> None:
    pve = _a_jour()

    def illisible(call: Call) -> CommandResult:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "octet refusé")

    pve.executor.on(str(_VENV / "bin" / "outil"), "--help", handler=illisible)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert "sortie illisible" in outcome.messages[0]
    assert pve.writes() == []


def test_upgrade_deja_conforme_liste_les_unites_en_echec() -> None:
    pve = _a_jour()
    pve.unit.service = "failed"

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ALREADY_CURRENT
    assert outcome.messages == ("veille : en échec",)


def test_upgrade_dry_run_ne_lance_aucune_ecriture() -> None:
    pve = _Pve()

    outcome = pve.upgrade(dry_run=True)

    assert outcome.issue is Issue.PLANNED
    assert outcome.before is not None
    assert any(
        f"outil[pki] @ git+https://git.ricfasohel.fr/fred/depot.git@{_COMMIT}" in m
        for m in outcome.messages
    )
    assert pve.writes() == []
    assert pve.link == _OLD


def test_upgrade_pve_illisible_est_non_traitee() -> None:
    pve = _Pve()
    pve.executor.on("systemctl", rc=255)

    outcome = pve.upgrade()

    assert outcome.new_version is False
    assert outcome.issue is Issue.NOT_PROCESSED
    assert "systemctl show" in outcome.messages[0]
    assert pve.writes() == []


def test_upgrade_executeur_qui_leve_a_la_premiere_lecture_ne_touche_rien() -> None:
    pve = _Pve()

    def coupe(call: Call) -> CommandResult:
        raise OSError("liaison coupée")

    pve.executor.on(handler=coupe)

    outcome = pve.upgrade()

    assert outcome.new_version is False
    assert outcome.issue is Issue.NOT_PROCESSED
    assert outcome.messages == ("lecture de pve impossible : liaison coupée",)
    assert pve.writes() == []


def test_upgrade_simulation_avant_en_echec_ne_construit_rien() -> None:
    pve = _Pve(simulations={_OLD: (1, "boum\n")})

    outcome = pve.upgrade()

    assert outcome.new_version is False
    assert outcome.issue is Issue.NOT_PROCESSED
    assert "veille run --dry-run" in outcome.messages[0]
    assert "code 1" in outcome.messages[0]
    assert "boum" in outcome.messages[0]
    assert [_verb(a) for a in pve.writes()] == ["systemd-run"]


def test_upgrade_admet_les_codes_declares() -> None:
    simulation = replace(_SIMULATION, codes=frozenset({0, 2}))
    pve = _Pve(simulations={_OLD: (2, "dérive\n"), _NEW: (2, "dérive\n")})

    outcome = pve.upgrade(replace(_OUTIL, simulations=(simulation,)))

    assert outcome.issue is Issue.UPGRADED


def test_upgrade_nomme_le_fichier_env_absent() -> None:
    simulation = replace(_SIMULATION, env_files=("/etc/outil/env",))
    pve = _Pve(env_missing=True)

    outcome = pve.upgrade(replace(_OUTIL, simulations=(simulation,)))

    assert outcome.issue is Issue.NOT_PROCESSED
    assert "/etc/outil/env" in outcome.messages[0]
    assert pve.writes() == []


def test_upgrade_simulation_non_aboutie_est_non_traitee() -> None:
    pve = _Pve()
    pve.executor.on("/usr/bin/python3", rc=217)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert "non aboutie (code 217)" in outcome.messages[0]
    assert pve.link == _OLD


def test_upgrade_executeur_qui_leve_pendant_la_reference_ne_construit_rien() -> None:
    pve = _Pve()

    def coupe(call: Call) -> CommandResult:
        raise OSError("liaison coupée")

    pve.executor.on("/usr/bin/python3", handler=coupe)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert "liaison coupée" in outcome.messages[0]
    assert pve.link == _OLD


def test_upgrade_construit_simule_et_bascule() -> None:
    pve = _Pve()

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    assert pve.link == _NEW
    assert outcome.before is not None
    assert outcome.after is not None
    assert (outcome.before.version, outcome.after.version) == ("1.0", "2.0")
    assert outcome.simulated
    assert outcome.diffs == ()
    lances = [
        a[a.index("-c", a.index("--")) + 2]
        for a in pve.writes()
        if "--" in a and "systemd-run" in a
    ]
    assert lances == [f"{_VENV}/bin/outil", f"{_NEW}/bin/outil"]
    assert (
        str(_NEW / "bin" / "pip"),
        "install",
        "--force-reinstall",
        f"outil[pki] @ git+https://git.ricfasohel.fr/fred/depot.git@{_COMMIT}",
    ) in pve.executor.argvs()


def test_upgrade_sans_extra_ecrit_le_paquet_seul() -> None:
    outcome = _Pve().upgrade(replace(_OUTIL, extras=()), dry_run=True)

    assert any(" outil @ git+" in m for m in outcome.messages)


def test_upgrade_simulation_neuve_en_echec_ne_bascule_pas() -> None:
    pve = _Pve(simulations={_NEW: (1, "cassé\n")})

    outcome = pve.upgrade()

    assert outcome.new_version is True
    assert outcome.issue is Issue.NOT_PROCESSED
    assert pve.link == _OLD
    assert "cassé" in outcome.messages[0]
    assert "jamais basculée" in outcome.messages
    assert ("rm", "-rf", "--", str(_NEW)) in pve.executor.argvs()


def test_upgrade_installation_en_echec_est_non_traitee() -> None:
    pve = _Pve()
    pve.executor.on(
        str(_NEW / "bin" / "pip"), rc=1, stderr="\n".join(map(str, range(50)))
    )

    outcome = pve.upgrade()

    assert outcome.new_version is True
    assert outcome.issue is Issue.NOT_PROCESSED
    assert pve.link == _OLD
    assert outcome.messages[0].splitlines()[-1] == "49"
    assert len(outcome.messages[0].splitlines()) == 20


def test_upgrade_linuxtools_inattendu_abandonne() -> None:
    pve = _Pve(built=_Content("2.0", _COMMIT, "6.5.0"))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert pve.link == _OLD
    assert "installé : 2.0, linuxtools 6.5.0" in outcome.messages[0]
    # aucune simulation avec une version inattendue
    assert len([a for a in pve.writes() if _verb(a) == "systemd-run"]) == 1


def test_upgrade_version_construite_sans_linuxtools_ni_commit_le_dit() -> None:
    pve = _Pve(built=_Content("2.0", None, None))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert outcome.messages[0] == (
        "installé : 2.0, linuxtools absent, commit inconnu ; "
        "attendu : 2.0, linuxtools 6.6.0, commit bbbbbbb"
    )


def test_upgrade_ecart_de_sortie_signale_sans_bloquer() -> None:
    pve = _Pve(simulations={_OLD: (0, "3 fichiers\n"), _NEW: (0, "4 fichiers\n")})

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    (ecart,) = outcome.diffs
    assert ecart.splitlines()[:2] == [
        "--- veille run --dry-run (en service)",
        "+++ veille run --dry-run (version neuve)",
    ]
    assert "-3 fichiers" in ecart.splitlines()
    assert "+4 fichiers" in ecart.splitlines()


def test_upgrade_neutralise_dates_heures_et_chemin_de_version() -> None:
    avant = f"2026-12-28 11:59:01,123 28/12/2026 {_OLD}/bin/python\n"
    apres = f"2026-12-28T12:00:07+01:00 29/12/2026 {_NEW}/bin/python\n"
    pve = _Pve(simulations={_OLD: (0, avant), _NEW: (0, apres)})

    assert pve.upgrade().diffs == ()


def test_upgrade_changement_de_code_admis_est_un_ecart() -> None:
    simulation = replace(_SIMULATION, codes=frozenset({0, 2}))
    pve = _Pve(simulations={_NEW: (2, "rien à faire\n")})

    outcome = pve.upgrade(replace(_OUTIL, simulations=(simulation,)))

    assert "+code 2" in outcome.diffs[0].splitlines()


def test_upgrade_signale_une_sortie_retenue() -> None:
    retenue = (0, "sortie retenue\n")
    pve = _Pve(simulations={_OLD: retenue, _NEW: retenue})

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    assert outcome.messages == (
        "veille run --dry-run : sortie retenue sur pve, écarts non comparés",
    )


def test_upgrade_sans_simulation_controle_le_demarrage() -> None:
    pve = _Pve()

    outcome = pve.upgrade(replace(_OUTIL, simulations=()))

    assert outcome.issue is Issue.UPGRADED
    assert not outcome.simulated
    assert (str(_NEW / "bin" / "outil"), "--help") in pve.executor.argvs()


def test_upgrade_sans_simulation_refuse_une_version_qui_ne_demarre_pas() -> None:
    pve = _Pve(starts=False)

    outcome = pve.upgrade(replace(_OUTIL, simulations=()))

    assert outcome.issue is Issue.NOT_PROCESSED
    assert not outcome.simulated
    assert pve.link == _OLD
    assert "ne démarre pas" in outcome.messages[0]


@pytest.mark.parametrize(
    "unite",
    [
        _Unit(service="activating"),
        _Unit(next_run=_NOON + timedelta(seconds=10)),
        _Unit(next_run=_NOON - timedelta(seconds=5)),
    ],
    ids=["en_cours", "depart_proche", "depart_en_retard"],
)
def test_upgrade_occupee_apres_attente_abandonne(unite: _Unit) -> None:
    pve = _Pve(unit=unite)
    if unite.next_run:
        # le départ reste proche quel que soit le temps écoulé
        attente = unite.next_run - _NOON
        pve.executor.on(
            "systemctl",
            "list-timers",
            handler=lambda call: CommandResult(
                call.argv,
                0,
                json.dumps(
                    [
                        {
                            "unit": "veille.timer",
                            "next": int((pve.now + attente).timestamp() * 1_000_000),
                        }
                    ]
                ),
                "",
                True,
                0.0,
            ),
        )

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert "occupée" in outcome.messages[0]
    assert pve.link == _OLD
    assert pve.slept == [10] * 36


def test_upgrade_attend_un_creneau_libre() -> None:
    pve = _Pve(unit=_Unit(next_run=_NOON + timedelta(seconds=45)))

    def passe(seconds: float) -> None:
        pve.slept.append(seconds)
        pve.now += timedelta(seconds=seconds)
        pve.unit.next_run = _NOON + timedelta(minutes=10)

    pve._sleep = passe  # type: ignore[method-assign]
    pve.now = _NOON + timedelta(seconds=20)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    assert pve.slept == [10]


def _coupure_a_la_bascule(pve: _Pve, *, bascule: bool) -> None:
    """``mv`` rend 255 (coupure SSH), que le lien ait changé ou non."""

    def mv(call: Call) -> CommandResult:
        if bascule:
            pve.link = pve.pending
        return CommandResult(call.argv, 255, "", "coupure", False, 0.0)

    pve.executor.on("mv", handler=mv)


def test_upgrade_bascule_en_echec_relit_l_installation_inchangee() -> None:
    pve = _Pve()
    _coupure_a_la_bascule(pve, bascule=False)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert outcome.after == outcome.before
    assert "coupure" in outcome.messages[0]


def test_upgrade_relecture_impossible_apres_un_echec_est_un_etat_inconnu() -> None:
    pve = _Pve()

    def mv(call: Call) -> CommandResult:
        pve.executor.on(str(_VENV / "bin" / "python"), rc=255)
        return CommandResult(call.argv, 255, "", "coupure", False, 0.0)

    pve.executor.on("mv", handler=mv)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert outcome.after is None
    assert any("état inconnu" in m for m in outcome.messages)


def _a_la_bascule(pve: _Pve, effet: Callable[[], None], *, rc: int = 0) -> None:
    """Bascule, puis applique ``effet`` ; ne touche pas au retour."""
    fait: list[bool] = []

    def mv(call: Call) -> CommandResult:
        pve.link = pve.pending
        code = 0
        if not fait:
            fait.append(True)
            effet()
            code = rc
        return CommandResult(call.argv, code, "", "", code == 0, 0.0)

    pve.executor.on("mv", handler=mv)


def test_upgrade_coupure_apres_la_bascule_poursuit_les_controles() -> None:
    pve = _Pve()
    _a_la_bascule(pve, lambda: None, rc=255)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    assert pve.link == _NEW


def _perd_linuxtools(pve: _Pve) -> None:
    pve.contents[_NEW] = _Content("2.0", _COMMIT, "6.5.0")


def _desactive(pve: _Pve) -> None:
    pve.unit.enabled = "disabled"


def _arrete_le_timer(pve: _Pve) -> None:
    pve.unit.timer = "inactive"


def _fait_tomber(pve: _Pve) -> None:
    pve.unit.service = "failed"


def _casse_le_demarrage(pve: _Pve) -> None:
    """La version neuve ne démarre pas ; l'ancienne, remise, démarre."""

    def aide(call: Call) -> CommandResult:
        code = int(pve.link == _NEW)
        return CommandResult(call.argv, code, "", "", code == 0, 0.0)

    pve.executor.on(str(_VENV / "bin" / "outil"), "--help", handler=aide)


def _casse_le_demarrage_pour_de_bon(pve: _Pve) -> None:
    pve.executor.on(str(_VENV / "bin" / "outil"), "--help", rc=1)


def _fait_tomber_un_demon(pve: _Pve) -> None:
    pve.unit.kind = "simple"
    _fait_tomber(pve)


def _rend_les_unites_illisibles(pve: _Pve) -> None:
    pve.executor.on("systemctl", "list-timers", rc=255)


@pytest.mark.parametrize(
    ("panne", "motif"),
    [
        (_perd_linuxtools, "linuxtools 6.5.0"),
        (_casse_le_demarrage, "ne démarre pas"),
        (_fait_tomber, "veille : tombée en échec"),
    ],
    ids=["version", "demarrage", "echec"],
)
def test_upgrade_controle_en_echec_apres_bascule_rebascule(
    panne: Callable[[_Pve], None], motif: str
) -> None:
    pve = _Pve()

    def effet() -> None:
        panne(pve)

    _a_la_bascule(pve, effet)

    outcome = pve.upgrade()

    assert outcome.new_version is True
    assert outcome.issue is Issue.ROLLED_BACK
    assert pve.link == _OLD
    assert outcome.after == outcome.before
    assert any(motif in m for m in outcome.messages)
    assert "rebasculée" in outcome.messages


@pytest.mark.parametrize(
    ("panne", "reste"),
    [
        (_desactive, "veille : enabled est devenu disabled"),
        (_arrete_le_timer, "veille : timer inactif"),
        (_fait_tomber_un_demon, "veille : tombée en échec"),
        (_casse_le_demarrage_pour_de_bon, f"{_VENV}/bin/outil ne démarre pas"),
        (_rend_les_unites_illisibles, "list-timers en échec"),
    ],
    ids=["enabled", "timer", "demon", "demarrage", "illisible"],
)
def test_upgrade_probleme_restant_apres_le_retour_n_est_pas_dit_restaure(
    panne: Callable[[_Pve], None], reste: str
) -> None:
    pve = _Pve()
    _a_la_bascule(pve, lambda: panne(pve))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert pve.link == _OLD
    assert outcome.after == outcome.before
    assert outcome.messages[-1].startswith("versions remises, mais : ")
    assert reste in outcome.messages[-1]
    assert "rebasculée" not in outcome.messages


def test_upgrade_oneshot_restee_en_echec_est_restauree_avec_mention() -> None:
    pve = _Pve()
    _a_la_bascule(pve, lambda: _fait_tomber(pve))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLED_BACK
    assert outcome.messages[-2:] == (
        "rebasculée",
        "veille : toujours en échec après le retour",
    )


def test_upgrade_aide_illisible_apres_bascule_rebascule() -> None:
    pve = _Pve()

    def illisible(call: Call) -> CommandResult:
        if pve.link == _NEW:
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        return pve._run(call)

    pve.executor.on(str(_VENV / "bin" / "outil"), "--help", handler=illisible)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLED_BACK
    assert pve.link == _OLD
    assert f"{_VENV}/bin/outil --help : sortie illisible" in outcome.messages


def test_upgrade_echec_anterieur_est_signale_sans_bloquer() -> None:
    pve = _Pve(unit=_Unit(service="failed"))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    assert "veille : déjà en échec avant la mise à niveau" in outcome.messages


def _pendant_la_construction(pve: _Pve, effet: Callable[[], None]) -> None:
    """Applique ``effet`` pendant « pip install », après la première lecture."""

    def pip(call: Call) -> CommandResult:
        effet()
        return pve._run(call)

    pve.executor.on(str(_NEW / "bin" / "pip"), handler=pip)


@pytest.mark.parametrize(
    ("panne", "motif"),
    [
        (_fait_tomber, "veille : tombée en échec"),
        (_desactive, "veille : enabled est devenu disabled"),
        (_arrete_le_timer, "veille : timer inactif"),
    ],
    ids=["echec", "enabled", "timer"],
)
def test_upgrade_unite_degradee_pendant_le_deroule_ne_bascule_pas(
    panne: Callable[[_Pve], None], motif: str
) -> None:
    pve = _Pve()
    _pendant_la_construction(pve, lambda: panne(pve))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert pve.link == _OLD
    assert motif in outcome.messages[0]
    assert "jamais basculée" in outcome.messages
    assert not any("déjà en échec" in m for m in outcome.messages)


def test_upgrade_unite_en_cours_au_debut_n_est_pas_ecartee() -> None:
    pve = _Pve(unit=_Unit(service="activating"))

    def termine() -> None:
        pve.unit.service = "inactive"

    _pendant_la_construction(pve, termine)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    assert pve.link == _NEW


def test_upgrade_retour_en_echec_annonce_restauration_echouee() -> None:
    pve = _Pve()

    def effet() -> None:
        _fait_tomber(pve)
        # la version de repli a disparu : activate() la refuse
        del pve.contents[_OLD]

    _a_la_bascule(pve, effet)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert outcome.after is not None
    assert outcome.after.version == "2.0"
    assert "rebasculée" not in outcome.messages
    assert any("n'existe pas" in m for m in outcome.messages)
    assert outcome.messages[-1] == (
        f"{_VENV} -> {_NEW} : lu 2.0, linuxtools 6.6.0, commit {_COMMIT[:7]}"
    )


def test_upgrade_retour_sans_relecture_est_un_etat_inconnu() -> None:
    pve = _Pve()

    def effet() -> None:
        pve.executor.on(str(_VENV / "bin" / "python"), rc=255)

    _a_la_bascule(pve, effet)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert outcome.after is None
    assert outcome.messages[-1] == f"{_VENV} : état inconnu"
    # le retour a été tenté : il n'est pas pour autant annoncé
    assert pve.link == _OLD


def test_upgrade_executeur_qui_leve_apres_la_bascule_relit_l_etat() -> None:
    pve = _Pve()

    def effet() -> None:
        raise ConnectionError("liaison perdue")

    _a_la_bascule(pve, effet)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED


def test_upgrade_executeur_qui_leve_avant_la_bascule_n_a_rien_change() -> None:
    pve = _Pve()

    def pip(call: Call) -> CommandResult:
        raise ConnectionError("liaison perdue")

    pve.executor.on(str(_NEW / "bin" / "pip"), handler=pip)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert outcome.messages == ("liaison perdue", "jamais basculée")


def test_upgrade_etat_tiers_apres_un_echec_n_est_pas_dit_intact() -> None:
    pve = _Pve()

    def effet() -> None:
        pve.contents[_NEW] = _Content("9.9", None, "6.6.0")

    _a_la_bascule(pve, effet, rc=255)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert outcome.after is not None
    assert outcome.after.version == "9.9"
    assert "jamais basculée" not in outcome.messages


def test_upgrade_dossier_reel_revient_sur_le_legacy_apres_coupure() -> None:
    pve = _Pve(link=None, contents={_VENV: _ancien()})

    def python(call: Call) -> CommandResult:
        if "os.rename" not in call.argv[3]:
            return pve._run(call)
        pve._python(call.argv)
        _fait_tomber(pve)
        return CommandResult(call.argv, 255, "", "coupure", False, 0.0)

    pve.executor.on(str(_NEW / "bin" / "python"), handler=python)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLED_BACK
    assert pve.link == _LEGACY


def test_upgrade_lien_illisible_avant_de_construire_abandonne() -> None:
    pve = _Pve()
    pve.executor.on("readlink", rc=255)

    outcome = pve.upgrade()

    assert outcome.new_version is False
    assert outcome.issue is Issue.NOT_PROCESSED
    assert not [a for a in pve.writes() if _verb(a) != "systemd-run"]


def test_upgrade_version_publiee_apparue_sans_construction_n_est_pas_controlee() -> (
    None
):
    pve = _Pve()

    def pip(call: Call) -> CommandResult:
        # un autre déploiement bascule pendant l'installation
        pve.contents[_OLD] = _Content("2.0", _COMMIT, "6.6.0")
        raise ConnectionError("liaison perdue")

    pve.executor.on(str(_NEW / "bin" / "pip"), handler=pip)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert "a changé malgré l'échec" in outcome.messages[-1]


def test_upgrade_signale_une_purge_ignoree() -> None:
    pve = _Pve()
    lectures: list[Path | None] = []

    def readlink(call: Call) -> CommandResult:
        # la dernière lecture est celle de la purge : le lien a changé
        lectures.append(pve.link)
        cible = _LEGACY if pve.link == _NEW else pve.link
        return CommandResult(call.argv, 0, f"{cible}\n", "", True, 0.0)

    pve.executor.on("readlink", handler=readlink)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    assert any("Purge ignorée" in m for m in outcome.messages)


def test_upgrade_echecs_anterieurs_rappeles_meme_sans_demarrage() -> None:
    pve = _Pve(unit=_Unit(service="failed"))
    _a_la_bascule(pve, lambda: _casse_le_demarrage(pve))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLED_BACK
    assert "veille : déjà en échec avant la mise à niveau" in outcome.messages


@pytest.mark.parametrize(
    ("lecture", "fin"),
    [
        (CommandResult((), 255, "", "", False, 0.0), "cible inconnue"),
        (CommandResult((), 1, "", "", False, 0.0), "(dossier réel)"),
    ],
)
def test_upgrade_retour_en_echec_decrit_le_lien(
    lecture: CommandResult, fin: str
) -> None:
    pve = _Pve()

    def effet() -> None:
        _fait_tomber(pve)
        # repli disparu : activate() refuse avant de toucher au venv
        del pve.contents[_OLD]
        pve.executor.on("readlink", handler=lambda call: lecture)

    _a_la_bascule(pve, effet)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert fin in outcome.messages[-1]


def test_upgrade_sans_version_de_repli_n_annonce_pas_de_retour() -> None:
    pve = _Pve(link=None, contents={_VENV: _ancien()})
    # le venv disparaît entre la lecture et la bascule : rien à remettre
    pve.executor.on("test", "-d", str(_VENV), rc=1)
    pve.executor.on("test", "-e", str(_VENV), rc=1)
    _a_la_bascule(pve, lambda: _fait_tomber(pve))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert "aucune version de repli connue" in outcome.messages
    assert "rebasculée" not in outcome.messages


def _illisible(call: Call) -> CommandResult:
    """L'exécuteur décode en mode strict : une sortie non UTF-8 lève."""
    raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")


@pytest.mark.parametrize(
    "commande",
    [str(_VENV / "bin" / "python"), "/usr/bin/python3"],
    ids=["premiere_lecture", "simulation_de_reference"],
)
def test_upgrade_sortie_non_utf8_avant_de_construire_abandonne(commande: str) -> None:
    pve = _Pve()
    pve.executor.on(commande, handler=_illisible)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert "invalid start byte" in outcome.messages[0]
    assert pve.link == _OLD


def test_upgrade_sortie_non_utf8_apres_un_echec_est_un_etat_inconnu() -> None:
    pve = _Pve()

    def effet() -> None:
        pve.executor.on(str(_VENV / "bin" / "python"), handler=_illisible)

    _a_la_bascule(pve, effet, rc=255)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert "état inconnu" in outcome.messages[-1]


def test_upgrade_sortie_non_utf8_des_unites_apres_bascule_restaure() -> None:
    pve = _Pve()

    def effet() -> None:
        pve.executor.on("systemctl", "list-timers", handler=_illisible)

    _a_la_bascule(pve, effet)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert pve.link == _OLD
    assert outcome.messages[-1].startswith("versions remises, mais : ")


def test_upgrade_retour_qui_leve_sur_une_sortie_non_utf8_relit_l_etat() -> None:
    pve = _Pve()

    def effet() -> None:
        _fait_tomber(pve)
        # la bascule de retour lève
        pve.executor.on("mv", handler=_illisible)

    _a_la_bascule(pve, effet)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert pve.link == _NEW
    assert any("invalid start byte" in m for m in outcome.messages)


def _sans_extra() -> _Content:
    """Version publiée installée, sans l'extra déclaré."""
    return _Content("2.0", _COMMIT, "6.6.0", missing=("pki",))


_ABSENT = "extra déclaré, absent de l'installation : pki"


def test_upgrade_extra_absent_declenche_l_installation() -> None:
    pve = _Pve(contents={_OLD: _sans_extra()})

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    assert outcome.messages == (_ABSENT,)
    assert pve.link == _NEW


def test_upgrade_extra_absent_est_annonce_a_l_apercu() -> None:
    pve = _Pve(contents={_OLD: _sans_extra()})

    outcome = pve.upgrade(dry_run=True)

    assert outcome.issue is Issue.PLANNED
    assert outcome.messages[0] == _ABSENT
    assert pve.writes() == []


def test_upgrade_extra_inconnu_est_signale_sans_reinstaller() -> None:
    pve = _Pve(contents={_OLD: _Content("2.0", _COMMIT, "6.6.0", unknown=("pki",))})

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ALREADY_CURRENT
    assert outcome.messages == (
        (
            "extra déclaré à l'inventaire, inconnu de outil 2.0 : pki ; "
            "rien ne sera installé pour lui"
        ),
    )
    assert pve.writes() == []


def test_upgrade_extra_inconnu_de_la_seule_ancienne_version_n_est_pas_dit() -> None:
    pve = _Pve(contents={_OLD: _Content("1.0", None, "6.5.0", unknown=("pki",))})

    outcome = pve.upgrade()

    assert outcome.issue is Issue.UPGRADED
    assert outcome.messages == ()


def test_upgrade_extras_illisibles_ne_sont_pas_dits_conformes() -> None:
    pve = _a_jour()

    def coupe(call: Call) -> CommandResult | None:
        if "pip._vendor" in call.argv[3]:
            return CommandResult(call.argv, 1, "", "", False, 0.0)
        return pve._run(call)

    pve.executor.on(str(_VENV / "bin" / "python"), handler=coupe)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert "lecture des extras en échec" in outcome.messages[0]
    assert pve.writes() == []


def test_upgrade_extra_toujours_absent_apres_construction_ne_bascule_pas() -> None:
    pve = _Pve(contents={_OLD: _sans_extra()}, built=_sans_extra())

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert "extras absents après installation : pki" in outcome.messages
    assert pve.link == _OLD


def test_upgrade_extra_perdu_apres_bascule_revient_en_arriere() -> None:
    pve = _Pve()
    _a_la_bascule(pve, lambda: setattr(pve.built, "missing", ("pki",)))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLED_BACK
    assert f"{_VENV} : extras absents : pki" in outcome.messages
    assert pve.link == _OLD


def test_upgrade_retour_vers_une_version_sans_l_extra_est_restauree() -> None:
    pve = _Pve(contents={_OLD: _sans_extra()})
    _a_la_bascule(pve, lambda: _casse_le_demarrage(pve))

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLED_BACK
    assert pve.link == _OLD


def test_upgrade_retour_manque_aux_memes_versions_n_est_pas_dit_restaure() -> None:
    # seul l'extra distingue l'ancienne version de la neuve
    pve = _Pve(contents={_OLD: _sans_extra()})

    def effet() -> None:
        # unité « oneshot » : son échec seul n'empêcherait pas « restaurée »
        _fait_tomber(pve)
        del pve.contents[_OLD]

    _a_la_bascule(pve, effet)

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ROLLBACK_FAILED
    assert pve.link == _NEW
    assert "rebasculée" not in outcome.messages


def test_upgrade_reference_en_echec_sans_l_extra_dit_de_l_installer() -> None:
    pve = _Pve(contents={_OLD: _sans_extra()}, simulations={_OLD: (1, "boum\n")})

    outcome = pve.upgrade()

    assert outcome.issue is Issue.NOT_PROCESSED
    assert outcome.messages == (
        _ABSENT,
        "veille run --dry-run : simulation en échec (code 1)\nboum",
        (
            "l'extra pki manque à la version en service : "
            "l'installer à la main dans le venv, puis relancer"
        ),
    )
    assert pve.link == _OLD


def test_upgrade_reference_en_echec_extra_present_ne_parle_pas_d_extra() -> None:
    pve = _Pve(simulations={_OLD: (1, "boum\n")})

    outcome = pve.upgrade()

    assert outcome.messages == (
        "veille run --dry-run : simulation en échec (code 1)\nboum",
    )


def test_upgrade_reference_en_echec_nomme_tous_les_extras_absents() -> None:
    absents = _Content("2.0", _COMMIT, "6.6.0", missing=("acl", "pki"))
    pve = _Pve(contents={_OLD: absents}, simulations={_OLD: (1, "boum\n")})

    outcome = pve.upgrade(replace(_OUTIL, extras=("acl", "pki")))

    assert outcome.messages[-1] == (
        "les extras acl, pki manquent à la version en service : "
        "les installer à la main dans le venv, puis relancer"
    )


_SANS_SIMULATION = replace(_OUTIL, simulations=())
# version qui marchait, plus ancienne que celle en service
_ANCIENNE = _VERSIONS / "venv-20251201-000000-000000"
_CONSERVEES = "anciennes versions conservées, aucune purge"


def _avec_une_ancienne(pve: _Pve) -> None:
    """``find`` liste les versions, dont une antérieure à celle en service."""
    ids = "".join(f"{p.name}\n" for p in (_ANCIENNE, _OLD, _NEW))
    pve.executor.on("find", stdout=ids)


def _service_casse(pve: _Pve, *, illisible: bool = False) -> None:
    """``--help`` échoue tant que la version d'avant est en service."""

    def aide(call: Call) -> CommandResult:
        if pve.link != _OLD:
            return pve._run(call)
        if illisible:
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "octet refusé")
        return CommandResult(call.argv, 1, "", "", False, 0.0)

    pve.executor.on(str(_VENV / "bin" / "outil"), "--help", handler=aide)


def _purgees(pve: _Pve) -> list[str]:
    """Versions supprimées ; « rm » de la neuve, avant sa construction, à part."""
    removed = (a[-1] for a in pve.executor.argvs() if a[:2] == ("rm", "-rf"))
    return [path for path in removed if path != str(_NEW)]


def test_upgrade_sans_simulation_outil_qui_demarre_purge_les_anciennes() -> None:
    pve = _Pve()
    _avec_une_ancienne(pve)

    outcome = pve.upgrade(_SANS_SIMULATION)

    assert outcome.issue is Issue.UPGRADED
    assert _purgees(pve) == [str(_ANCIENNE)]
    assert outcome.messages == ()


@pytest.mark.parametrize(
    ("illisible", "motif"),
    [(False, "ne démarre pas"), (True, "sortie illisible")],
    ids=["en_echec", "illisible"],
)
def test_upgrade_sans_simulation_outil_casse_installe_sans_purge(
    illisible: bool, motif: str
) -> None:
    pve = _Pve()
    _avec_une_ancienne(pve)
    _service_casse(pve, illisible=illisible)

    outcome = pve.upgrade(_SANS_SIMULATION)

    assert outcome.issue is Issue.UPGRADED
    assert pve.link == _NEW
    assert _purgees(pve) == []
    assert len(outcome.messages) == 1
    assert outcome.messages[0].startswith("avant la mise à niveau, ")
    assert motif in outcome.messages[0]
    assert outcome.messages[0].endswith(_CONSERVEES)


def test_upgrade_sans_simulation_outil_casse_est_annonce_a_l_apercu() -> None:
    pve = _Pve()
    _service_casse(pve)

    outcome = pve.upgrade(_SANS_SIMULATION, dry_run=True)

    assert outcome.issue is Issue.PLANNED
    assert outcome.messages[-1].endswith(_CONSERVEES)
    assert not any(m.startswith("purge") for m in outcome.messages)
    assert pve.writes() == []


def test_upgrade_sans_simulation_apercu_d_un_outil_sain_annonce_la_purge() -> None:
    outcome = _Pve().upgrade(_SANS_SIMULATION, dry_run=True)

    assert outcome.messages[-1] == "purge (conserve 2 versions)"


_RAPPEL = "veille : timer inactif avant la mise à niveau"


@pytest.mark.parametrize(
    ("fabrique", "issue"),
    [(_Pve, Issue.UPGRADED), (_a_jour, Issue.ALREADY_CURRENT)],
    ids=["a_niveau", "deja_conforme"],
)
def test_upgrade_timer_deja_inactif_est_rappele_sans_bloquer(
    fabrique: Callable[[], _Pve], issue: Issue
) -> None:
    pve = fabrique()
    pve.unit.timer = "inactive"

    outcome = pve.upgrade()

    assert outcome.issue is issue
    assert outcome.messages == (_RAPPEL,)
    assert exit_code([outcome]) == 0


def test_upgrade_service_sans_timer_n_est_pas_rappele() -> None:
    pve = _a_jour()
    service = "Id=veille.service\nLoadState=loaded\nUnitFileState=enabled\n"
    timer = "Id=veille.timer\nLoadState=not-found\nUnitFileState=\n"
    pve.executor.on(
        "systemctl",
        "show",
        stdout=f"{service}ActiveState=inactive\n\n{timer}ActiveState=inactive\n",
    )

    outcome = pve.upgrade()

    assert outcome.issue is Issue.ALREADY_CURRENT
    assert outcome.messages == ()


def test_upgrade_apercu_rappelle_timers_inactifs_et_unites_en_echec() -> None:
    pve = _Pve(unit=_Unit(service="failed"))
    pve.unit.timer = "inactive"

    outcome = pve.upgrade(dry_run=True)

    assert outcome.issue is Issue.PLANNED
    assert "veille : en échec" in outcome.messages
    assert _RAPPEL in outcome.messages
    assert pve.writes() == []
