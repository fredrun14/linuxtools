"""Mise à niveau d'une installation de pve : construire, contrôler, basculer."""

# stdlib
import difflib
import re
import subprocess  # nosec B404 - pour ses exceptions seulement
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

# local
from linuxtools.deploy.exceptions import DeployError
from linuxtools.deploy.models import CheckResult
from linuxtools.deploy.venv_release import VenvReleaser, legacy_version
from linuxtools.devtools.pve.forge import FORGE_URL, Release
from linuxtools.devtools.pve.inventory import Installation, Simulation
from linuxtools.devtools.pve.node import (
    Installed,
    NodeError,
    PveNode,
    SimulationResult,
    UnitState,
)
from linuxtools.devtools.pve.report import Issue, Outcome, versions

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
# Ce que peut lever l'exécuteur (il décode en mode strict) ou la lecture de pve.
_UNREADABLE = (NodeError, OSError, subprocess.SubprocessError, UnicodeError)


class _CheckError(Exception):
    """Contrôle en échec ; le message va au compte rendu."""


def _tail(text: str) -> str:
    """Dernières lignes d'un texte, pour le compte rendu."""
    return "\n".join(text.rstrip("\n").split("\n")[-_LAST_LINES:])


def _label(simulation: Simulation) -> str:
    """Désigne une simulation par son unité et ses arguments."""
    return " ".join((simulation.unit, *simulation.args))


def _identity(found: Installed | Release) -> tuple[str | None, str, str | None]:
    """Commit et versions, ce qui désigne une version installée ou publiée."""
    return found.commit, found.version, found.linuxtools_version


def _matches(installed: Installed, release: Release) -> bool:
    """Vrai si le commit et les deux versions sont ceux publiés."""
    return _identity(installed) == _identity(release)


def _manual_extras(missing: Sequence[str]) -> str:
    """Dit quoi faire quand la référence échoue faute d'un extra."""
    names = ", ".join(missing)
    if len(missing) > 1:
        subject, order = f"les extras {names} manquent", "les installer"
    else:
        subject, order = f"l'extra {names} manque", "l'installer"
    return (
        f"{subject} à la version en service : "
        f"{order} à la main dans le venv, puis relancer"
    )


def _extra_notes(
    installation: Installation, release: Release, outcome: Outcome
) -> Outcome:
    """Dit ce que les versions affichées ne montrent pas des extras.

    Args:
        installation: Installation déclarée dans l'inventaire.
        release: Version publiée de son dépôt.
        outcome: Issue à compléter.

    Returns:
        L'issue, précédée de l'extra absent qui a motivé l'installation et de
        l'extra que la version publiée ne connaît pas.
    """
    notes = []
    before = outcome.before
    if before and before.missing_extras and _matches(before, release):
        names = ", ".join(before.missing_extras)
        notes.append(f"extra déclaré, absent de l'installation : {names}")
    # inconnu d'une autre version que la publiée : rien à en dire
    read = outcome.after or before
    if read and read.unknown_extras and _matches(read, release):
        names = ", ".join(read.unknown_extras)
        notes.append(
            f"extra déclaré à l'inventaire, inconnu de {installation.package} "
            f"{read.version} : {names} ; rien ne sera installé pour lui"
        )
    return replace(outcome, messages=(*notes, *outcome.messages))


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


def _unit_problems(
    before: dict[str, UnitState], after: dict[str, UnitState]
) -> list[str]:
    """Dégradations des unités depuis la lecture d'avant bascule."""
    problems = []
    for unit, state in after.items():
        previous = before[unit]
        if state.enabled != previous.enabled:
            problems.append(f"{unit} : enabled est devenu {state.enabled}")
        if previous.timer_active and not state.timer_active:
            problems.append(f"{unit} : timer inactif")
        if state.failed and not previous.failed:
            problems.append(f"{unit} : tombée en échec")
    return problems


def _timer_notes(initial: dict[str, UnitState], outcome: Outcome) -> Outcome:
    """Rappelle les timers inactifs avant la mise à niveau, sans rien bloquer.

    Args:
        initial: États des unités lus au début du déroulé.
        outcome: Issue à compléter ; seules « à niveau », « déjà conforme » et
            « à mettre à niveau » le sont, les autres appelant déjà une
            intervention.

    Returns:
        L'issue, suivie d'une ligne par timer inactif.
    """
    if outcome.issue not in (
        Issue.UPGRADED,
        Issue.ALREADY_CURRENT,
        Issue.PLANNED,
    ):
        return outcome
    notes = [
        f"{unit} : timer inactif avant la mise à niveau"
        for unit, state in initial.items()
        if state.has_timer and not state.timer_active
    ]
    return replace(outcome, messages=(*outcome.messages, *notes))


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
            before = self._installed(installation)
            initial = self._node.unit_states(installation.units)
        except _UNREADABLE as exc:
            message = (
                str(exc)
                if isinstance(exc, NodeError)
                else f"lecture de pve impossible : {exc}"
            )
            return Outcome(name, Issue.NOT_PROCESSED, messages=(message,))
        outcome = self._process(installation, release, before, initial, dry_run=dry_run)
        return _extra_notes(installation, release, _timer_notes(initial, outcome))

    def _installed(self, installation: Installation) -> Installed:
        """Lit ce qui est installé, extras déclarés compris."""
        return self._node.installed(
            installation.venv, installation.package, installation.extras
        )

    def _process(
        self,
        installation: Installation,
        release: Release,
        before: Installed,
        initial: dict[str, UnitState],
        *,
        dry_run: bool,
    ) -> Outcome:
        """Juge, annonce ou met à niveau une installation lue.

        Conforme : commit et versions publiés, et aucun extra absent.
        """
        name = installation.name
        if _matches(before, release) and not before.missing_extras:
            return self._current(installation, before, initial)
        if dry_run:
            spec = _requirement(installation, release)
            steps = self._releaser.planned_steps(
                installation.venv, spec, _KEEP_VERSIONS
            )
            if spared := self._spare(installation):
                steps = (*(s for s in steps if not s.startswith("purge ")), spared)
            failed = tuple(f"{u} : en échec" for u, s in initial.items() if s.failed)
            return Outcome(
                name, Issue.PLANNED, before=before, messages=(*failed, *steps)
            )
        try:
            reference = self._simulate(installation, installation.venv)
        except (_CheckError, *_UNREADABLE) as exc:
            messages = [str(exc)]
            if before.missing_extras:
                messages.append(_manual_extras(before.missing_extras))
            return Outcome(name, Issue.NOT_PROCESSED, before, messages=tuple(messages))
        outcome = self._switch(
            installation, release, before, initial=initial, reference=reference
        )
        return replace(outcome, simulated=bool(installation.simulations))

    def _spare(self, installation: Installation) -> str | None:
        """Dit s'il faut garder les anciennes versions d'une installation.

        Sans simulation, rien ne prouve que la version en service marche : si
        elle ne démarre pas, la purge pourrait emporter la dernière qui
        marchait.

        Returns:
            Annonce pour le compte rendu, ou None si la purge a lieu.
        """
        if installation.simulations:
            return None
        try:
            self._check_starts(installation.venv, installation.bin)
        except (_CheckError, *_UNREADABLE) as exc:
            return (
                f"avant la mise à niveau, {exc} : "
                "anciennes versions conservées, aucune purge"
            )
        return None

    def _current(
        self,
        installation: Installation,
        before: Installed,
        states: dict[str, UnitState],
    ) -> Outcome:
        """Juge une installation déjà à la version publiée.

        « Déjà conforme » seulement si l'outil démarre ; sinon rien n'est
        reconstruit : la purge des versions pourrait emporter la dernière qui
        marchait.

        Args:
            installation: Installation au commit et aux versions publiés.
            before: Ce qui y est installé.
            states: États de ses unités, dont les échecs sont listés.

        Returns:
            « déjà conforme », ou « non traitée » si l'outil ne démarre pas.
        """
        name = installation.name
        failed = [f"{unit} : en échec" for unit, s in states.items() if s.failed]
        try:
            self._check_starts(installation.venv, installation.bin)
        except (_CheckError, *_UNREADABLE) as exc:
            messages = (
                f"version publiée installée, mais {exc}",
                "rien modifié : à réparer avant de relancer",
                *failed,
            )
            return Outcome(name, Issue.NOT_PROCESSED, before, messages=messages)
        return Outcome(name, Issue.ALREADY_CURRENT, before, messages=tuple(failed))

    def _switch(
        self,
        installation: Installation,
        release: Release,
        before: Installed,
        *,
        initial: dict[str, UnitState],
        reference: Sequence[SimulationResult],
    ) -> Outcome:
        """Construit la version neuve, la contrôle à côté puis bascule."""
        venv = installation.venv
        try:
            # lu avant : le releaser ne le rend pas si la liaison est coupée
            target = self._node.link_target(venv)
        except _UNREADABLE as exc:
            return Outcome(
                installation.name, Issue.NOT_PROCESSED, before, messages=(str(exc),)
            )
        failures: list[str] = []
        diffs: list[str] = []
        notes: list[str] = []
        built: list[Path] = []
        states: dict[str, UnitState] = {}

        def verify(version_dir: Path) -> tuple[CheckResult, ...]:
            # l'échec d'un contrôle est retenu ici, pour le compte rendu
            try:
                self._check_versions(version_dir, installation, release)
                if installation.simulations:
                    results = self._simulate(installation, version_dir)
                    found = _differences(installation, reference, results)
                    diffs.extend(found[0])
                    notes.extend(found[1])
                else:
                    self._check_starts(version_dir, installation.bin)
                # en dernier : états et créneau au plus près de la bascule
                states.update(self._wait_slot(installation.units, initial))
            except (_CheckError, NodeError) as exc:
                failures.append(str(exc))
                return (CheckResult("mise à niveau", ok=False),)
            built.append(version_dir)
            return (CheckResult("mise à niveau", ok=True),)

        spec = _requirement(installation, release)
        # essayé avant de construire, sur la version encore en service
        spared = self._spare(installation)
        # aucune purge : un nombre à conserver qu'on n'atteint jamais
        keep = sys.maxsize if spared else _KEEP_VERSIONS
        done = self._releaser.release(venv, spec, verify, keep)
        if done.success:
            fallback = done.fallback_version
            notes.extend(done.messages)
        else:
            if not failures:
                failures = [_tail(m) for m in done.messages]
            moved = self._moved(installation, release, before, failures, built)
            if moved is not None:
                return replace(moved, diffs=tuple(diffs), new_version=True)
            # bascule faite malgré l'échec annoncé : on la contrôle
            fallback = target or legacy_version(venv, built[0])
            notes.extend(failures)
        if spared:
            notes.append(spared)
        outcome = self._confirm(installation, release, before, states, fallback)
        # seules les issues rendues après « release » renvoient vers un chantier
        return replace(
            outcome,
            messages=(*notes, *outcome.messages),
            diffs=tuple(diffs),
            new_version=True,
        )

    def _moved(
        self,
        installation: Installation,
        release: Release,
        before: Installed,
        failures: list[str],
        built: list[Path],
    ) -> Outcome | None:
        """Relit l'installation après un échec du releaser.

        Returns:
            Issue à rendre, ou None si la version construite est en service.
        """
        name, venv = installation.name, installation.venv
        try:
            after = self._installed(installation)
        except _UNREADABLE as exc:
            messages = (*failures, f"{venv} : état inconnu : {exc}")
            return Outcome(name, Issue.ROLLBACK_FAILED, before, messages=messages)
        if after == before:
            messages = (*failures, "jamais basculée")
            return Outcome(name, Issue.NOT_PROCESSED, before, after, messages=messages)
        if built and _matches(after, release):
            return None
        messages = (*failures, f"{venv} a changé malgré l'échec : lu {versions(after)}")
        return Outcome(name, Issue.ROLLBACK_FAILED, before, after, messages=messages)

    def _confirm(
        self,
        installation: Installation,
        release: Release,
        before: Installed,
        states: dict[str, UnitState],
        fallback: Path | None,
    ) -> Outcome:
        """Contrôle la version basculée et revient en arrière si besoin."""
        venv = installation.venv
        problems: list[str] = []
        older = [
            f"{unit} : déjà en échec avant la mise à niveau"
            for unit, state in states.items()
            if state.failed
        ]
        after = None
        try:
            after = self._installed(installation)
            if not _matches(after, release):
                problems.append(f"{venv} : lu {versions(after)}")
            if after.missing_extras:
                names = ", ".join(after.missing_extras)
                problems.append(f"{venv} : extras absents : {names}")
            self._check_starts(venv, installation.bin)
            units = self._node.unit_states(installation.units)
            problems += _unit_problems(states, units)
        except (_CheckError, *_UNREADABLE) as exc:
            problems.append(str(exc))
        if not problems:
            return Outcome(
                installation.name,
                Issue.UPGRADED,
                before,
                after,
                messages=tuple(older),
            )
        outcome = self._roll_back(installation, before, states, fallback)
        return replace(outcome, messages=(*problems, *older, *outcome.messages))

    def _roll_back(
        self,
        installation: Installation,
        before: Installed,
        states: dict[str, UnitState],
        fallback: Path | None,
    ) -> Outcome:
        """Remet la version de repli ; « restaurée » seulement après relecture.

        Relus : les versions, les extras, le démarrage et les unités, comparés
        à leur état d'avant la bascule.
        """
        name, venv = installation.name, installation.venv
        messages: list[str] = []
        try:
            if fallback is None:
                messages.append("aucune version de repli connue")
            else:
                self._releaser.activate(venv, fallback)
        except (DeployError, OSError, subprocess.SubprocessError, UnicodeError) as exc:
            messages.append(str(exc))
        try:
            restored = self._installed(installation)
        except _UNREADABLE:
            messages.append(f"{venv} : état inconnu")
            return Outcome(
                name, Issue.ROLLBACK_FAILED, before, messages=tuple(messages)
            )
        # comparé à « avant » : un extra qui manquait déjà n'est pas un échec,
        # et lui seul peut distinguer deux versions de mêmes numéros
        if (_identity(restored), restored.missing_extras) == (
            _identity(before),
            before.missing_extras,
        ):
            left, stuck = self._left_over(installation, states)
            if left:
                messages.append(f"versions remises, mais : {' ; '.join(left)}")
                issue = Issue.ROLLBACK_FAILED
            else:
                messages.append("rebasculée")
                messages += [f"{u} : toujours en échec après le retour" for u in stuck]
                issue = Issue.ROLLED_BACK
            return Outcome(name, issue, before, restored, messages=tuple(messages))
        messages.append(f"{self._link(venv)} : lu {versions(restored)}")
        return Outcome(
            name, Issue.ROLLBACK_FAILED, before, restored, messages=tuple(messages)
        )

    def _left_over(
        self, installation: Installation, states: dict[str, UnitState]
    ) -> tuple[list[str], list[str]]:
        """Relit démarrage et unités après le retour.

        Args:
            installation: Installation revenue à sa version d'avant.
            states: États des unités avant la bascule.

        Returns:
            Problèmes restants (ou lecture impossible), et services
            ``oneshot`` tombés en échec, qui le restent jusqu'à leur
            prochain passage.
        """
        try:
            self._check_starts(installation.venv, installation.bin)
            units = self._node.unit_states(installation.units)
        except (_CheckError, *_UNREADABLE) as exc:
            return [str(exc)], []
        stuck = [
            unit
            for unit, state in units.items()
            if state.oneshot and state.failed and not states[unit].failed
        ]
        # leur seul échec est toléré ; timer et activation restent comparés
        units.update({unit: replace(units[unit], failed=False) for unit in stuck})
        return _unit_problems(states, units), stuck

    def _link(self, venv: Path) -> str:
        """Lien du venv et sa cible, pour le compte rendu."""
        try:
            target = self._node.link_target(venv)
        except _UNREADABLE:
            return f"{venv} -> cible inconnue"
        return f"{venv} -> {target}" if target else f"{venv} (dossier réel)"

    def _check_versions(
        self, venv: Path, installation: Installation, release: Release
    ) -> None:
        """Exige le commit, les versions publiés et les extras dans un venv.

        Raises:
            _CheckError: Autre chose est installé.
            NodeError: Venv illisible.
        """
        found = self._node.installed(venv, installation.package, installation.extras)
        if not _matches(found, release):
            raise _CheckError(
                f"installé : {versions(found)} ; attendu : {versions(release)}"
            )
        if found.missing_extras:
            names = ", ".join(found.missing_extras)
            raise _CheckError(f"extras absents après installation : {names}")

    def _check_starts(self, venv: Path, binary: str) -> None:
        """Exige que la commande d'un venv démarre.

        Raises:
            _CheckError: ``--help`` en échec.
        """
        if not self._node.starts(venv, binary):
            raise _CheckError(f"{venv}/bin/{binary} ne démarre pas (--help en échec)")

    def _wait_slot(
        self, units: Sequence[str], initial: dict[str, UnitState]
    ) -> dict[str, UnitState]:
        """Attend qu'aucun service ne tourne ni ne soit près de partir.

        Returns:
            États lus au moment où le créneau est libre.

        Raises:
            _CheckError: Toujours occupée au bout du délai, ou unité dégradée
                depuis les états ``initial``.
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
                break
            if self._clock() >= deadline:
                raise _CheckError(f"installation occupée : {', '.join(busy)}")
            self._sleep(_RETRY.total_seconds())
        if fallen := _unit_problems(initial, states):
            raise _CheckError(
                f"unités dégradées pendant le déroulé : {' ; '.join(fallen)}"
            )
        return states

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
