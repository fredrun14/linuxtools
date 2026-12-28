"""Mise à niveau d'une installation de pve : construire, contrôler, basculer."""

# stdlib
import difflib
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

# local
from linuxtools.deploy.models import CheckResult
from linuxtools.deploy.venv_release import ReleaseOutcome, VenvReleaser
from linuxtools.devtools.pve.forge import FORGE_URL, Release
from linuxtools.devtools.pve.inventory import Installation, Simulation
from linuxtools.devtools.pve.node import (
    Installed,
    NodeError,
    PveNode,
    SimulationResult,
)
from linuxtools.devtools.pve.report import Issue, Outcome

_KEEP_VERSIONS = 2
_LAST_LINES = 20
# Créneau libre : aucun départ dans la marge ; nouvel essai jusqu'au délai.
_MARGIN = timedelta(seconds=30)
_WAIT = timedelta(seconds=360)
_RETRY = timedelta(seconds=10)
# Ligne écrite par le masqueur à la place d'une sortie qu'il retient.
_WITHHELD = "sortie retenue\n"
# Ce qui change d'un lancement à l'autre sans que l'outil ait changé.
_MOMENTS = re.compile(
    r"\d{4}-\d{2}-\d{2}"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"|\d{2}/\d{2}/\d{4}"
    r"|\d{2}:\d{2}:\d{2}(?:[.,]\d+)?"
)


class _CheckError(Exception):
    """Contrôle en échec ; le message va au compte rendu."""


def _tail(text: str) -> str:
    """Dernières lignes d'un texte, pour le compte rendu."""
    return "\n".join(text.rstrip("\n").split("\n")[-_LAST_LINES:])


def _label(simulation: Simulation) -> str:
    """Désigne une simulation par son unité et ses arguments."""
    return " ".join((simulation.unit, *simulation.args))


def _matches(installed: Installed, release: Release) -> bool:
    """Vrai si le commit et les deux versions sont ceux publiés."""
    return (installed.commit, installed.version, installed.linuxtools_version) == (
        release.commit,
        release.version,
        release.linuxtools_version,
    )


def _comparable(result: SimulationResult, venv: Path) -> list[str]:
    """Code et sortie d'une simulation, dates et chemin de version neutralisés."""
    version_dir = (
        rf"{re.escape(str(venv.parent))}/venvs/{re.escape(venv.name)}"
        r"-\d{8}-\d{6}-\d{6}(?:-legacy)?"
    )
    text = re.sub(version_dir, lambda _: str(venv), result.output)
    return [f"code {result.code}", *_MOMENTS.sub("<date>", text).splitlines()]


def _differences(
    installation: Installation,
    reference: Sequence[SimulationResult],
    results: Sequence[SimulationResult],
) -> tuple[list[str], list[str]]:
    """Écarts entre les simulations, et celles qu'on ne peut pas comparer."""
    diffs, notes = [], []
    for simulation, before, after in zip(
        installation.simulations, reference, results, strict=True
    ):
        label = _label(simulation)
        if _WITHHELD in (before.output, after.output):
            notes.append(f"{label} : sortie retenue sur pve, écarts non comparés")
        lines = difflib.unified_diff(
            _comparable(before, installation.venv),
            _comparable(after, installation.venv),
            fromfile=f"{label} (en service)",
            tofile=f"{label} (version neuve)",
            lineterm="",
        )
        if diff := "\n".join(lines):
            diffs.append(diff)
    return diffs, notes


def _requirement(installation: Installation, release: Release) -> str:
    """Exigence pip figée au commit publié."""
    extras = ",".join(installation.extras)
    package = f"{installation.package}[{extras}]" if extras else installation.package
    return f"{package} @ git+{FORGE_URL}/{installation.repo}.git@{release.commit}"


class Upgrader:
    """Ordonne la mise à niveau d'une installation."""

    def __init__(
        self,
        node: PveNode,
        releaser: VenvReleaser,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Reçoit ses collaborateurs.

        Args:
            node: Lecture et simulation sur pve.
            releaser: Construction et bascule du venv sur pve.
            clock: Heure courante, avec fuseau.
            sleep: Attente entre deux recherches de créneau.
        """
        self._node = node
        self._releaser = releaser
        self._clock = clock
        self._sleep = sleep

    def upgrade(
        self, installation: Installation, release: Release, *, dry_run: bool
    ) -> Outcome:
        """Met une installation à la version publiée.

        Args:
            installation: Installation déclarée dans l'inventaire.
            release: Version publiée de son dépôt.
            dry_run: Si True, lit seulement et annonce les étapes.

        Returns:
            Issue de l'installation ; aucune erreur métier n'est levée.
        """
        name = installation.name
        try:
            before = self._node.installed(installation.venv, installation.package)
            self._node.unit_states(installation.units)
        except NodeError as exc:
            return Outcome(name, Issue.NOT_PROCESSED, messages=(str(exc),))
        if _matches(before, release):
            return Outcome(name, Issue.ALREADY_CURRENT, before=before)
        spec = _requirement(installation, release)
        if dry_run:
            steps = self._releaser.planned_steps(
                installation.venv, spec, _KEEP_VERSIONS
            )
            return Outcome(name, Issue.PLANNED, before=before, messages=steps)
        try:
            reference = self._simulate(installation, installation.venv)
        except (_CheckError, NodeError) as exc:
            return Outcome(name, Issue.NOT_PROCESSED, before, messages=(str(exc),))
        outcome = self._switch(installation, release, spec, before, reference)
        return replace(outcome, simulated=bool(installation.simulations))

    def _switch(
        self,
        installation: Installation,
        release: Release,
        spec: str,
        before: Installed,
        reference: Sequence[SimulationResult],
    ) -> Outcome:
        """Construit la version neuve, la contrôle à côté puis bascule."""
        failures: list[str] = []
        diffs: list[str] = []
        notes: list[str] = []

        def verify(version_dir: Path) -> tuple[CheckResult, ...]:
            # ne lève pas : release() ne supprimerait pas la version ratée
            try:
                self._check_versions(version_dir, installation.package, release)
                if installation.simulations:
                    results = self._simulate(installation, version_dir)
                    found = _differences(installation, reference, results)
                    diffs.extend(found[0])
                    notes.extend(found[1])
                else:
                    self._check_starts(version_dir, installation.bin)
                # en dernier : au plus près de la bascule
                self._wait_slot(installation.units)
            except (_CheckError, NodeError) as exc:
                failures.append(str(exc))
                return (CheckResult("mise à niveau", ok=False),)
            return (CheckResult("mise à niveau", ok=True),)

        done = self._releaser.release(installation.venv, spec, verify, _KEEP_VERSIONS)
        if not done.success:
            outcome = self._after_failure(installation, before, done, failures)
            return replace(outcome, diffs=tuple(diffs))
        after = self._node.installed(installation.venv, installation.package)
        return Outcome(
            installation.name,
            Issue.UPGRADED,
            before,
            after,
            messages=tuple(notes),
            diffs=tuple(diffs),
        )

    def _after_failure(
        self,
        installation: Installation,
        before: Installed,
        done: ReleaseOutcome,
        failures: list[str],
    ) -> Outcome:
        """Relit l'installation en service après un échec du releaser."""
        messages = tuple(failures) or tuple(_tail(m) for m in done.messages)
        try:
            after = self._node.installed(installation.venv, installation.package)
        except NodeError as exc:
            return Outcome(
                installation.name,
                Issue.ROLLBACK_FAILED,
                before,
                messages=(*messages, f"{installation.venv} : état inconnu : {exc}"),
            )
        if after != before:
            return Outcome(
                installation.name,
                Issue.ROLLBACK_FAILED,
                before,
                after,
                messages=(*messages, f"{installation.venv} a changé malgré l'échec"),
            )
        return Outcome(
            installation.name,
            Issue.NOT_PROCESSED,
            before,
            after,
            messages=(*messages, "jamais basculée"),
        )

    def _check_versions(self, venv: Path, package: str, release: Release) -> None:
        """Exige le commit et les versions publiés dans un venv.

        Raises:
            _CheckError: Autre chose est installé.
            NodeError: Venv illisible.
        """
        found = self._node.installed(venv, package)
        if not _matches(found, release):
            raise _CheckError(
                f"installé : {found.version}, linuxtools {found.linuxtools_version}, "
                f"commit {found.commit} ; attendu : {release.version}, "
                f"linuxtools {release.linuxtools_version}, commit {release.commit}"
            )

    def _check_starts(self, venv: Path, binary: str) -> None:
        """Exige que la commande d'un venv démarre.

        Raises:
            _CheckError: ``--help`` en échec.
        """
        if not self._node.starts(venv, binary):
            raise _CheckError(f"{venv}/bin/{binary} ne démarre pas (--help en échec)")

    def _wait_slot(self, units: Sequence[str]) -> None:
        """Attend qu'aucun service ne tourne ni ne soit près de partir.

        Raises:
            _CheckError: Toujours occupée au bout du délai.
            NodeError: État des unités illisible.
        """
        deadline = self._clock() + _WAIT
        while True:
            states = self._node.unit_states(units)
            soon = self._clock() + _MARGIN
            busy = sorted(
                unit
                for unit, state in states.items()
                if state.running or (state.next_run and state.next_run <= soon)
            )
            if not busy:
                return
            if self._clock() >= deadline:
                raise _CheckError(f"installation occupée : {', '.join(busy)}")
            self._sleep(_RETRY.total_seconds())

    def _simulate(
        self, installation: Installation, venv: Path
    ) -> list[SimulationResult]:
        """Lance les simulations de l'inventaire avec les outils d'un venv.

        Raises:
            _CheckError: Fichier d'environnement absent ou code non admis.
            NodeError: Simulation non aboutie.
        """
        results = []
        for simulation in installation.simulations:
            result = self._node.simulate(simulation, venv, installation.bin)
            if result.missing_env_file:
                raise _CheckError(
                    f"{_label(simulation)} : fichier d'environnement absent : "
                    f"{result.missing_env_file}"
                )
            if result.code not in simulation.codes:
                raise _CheckError(
                    f"{_label(simulation)} : simulation en échec "
                    f"(code {result.code})\n{_tail(result.output)}"
                )
            results.append(result)
        return results
