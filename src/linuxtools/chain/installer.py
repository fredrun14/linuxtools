"""Installation et désinstallation d'une chaîne de services sur la cible.

Local ou SSH, par un ``CommandExecutor`` injecté : toute écriture passe par
``install -m 0644 -T /dev/stdin`` (contenu sur stdin, jamais en argument) ;
les sondes sont en lecture seule et jouées aussi en simulation (``probe``).
Aucune unité d'étape n'est jamais modifiée.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources
from pathlib import PurePosixPath

from platformdirs import user_config_path, user_data_path

from linuxtools.chain.runtime import SAFE_PATH_RE
from linuxtools.chain.spec import MARKER, Chain, ChainStep
from linuxtools.cli.dry_run import DryRunContext
from linuxtools.commands.base import CommandExecutor
from linuxtools.commands.remote_write import (
    build_remote_exists_command,
    build_remote_write_command,
)
from linuxtools.deploy.models import DeployTarget, PhaseOutcome
from linuxtools.deploy.timer_deployer import probe_linger
from linuxtools.logging.base import Logger

_SHOW_STEP = (
    "LoadState",
    "Type",
    "RemainAfterExit",
    "TriggeredBy",
)
_SHOW_UNIT = ("FragmentPath", "Description")
_SYSTEM_UNIT_DIR = "/etc/systemd/system"
_SYSTEM_RUNTIME_DIR = "/usr/local/libexec/linuxtools-chain"
_TIMER_RE = re.compile(r"[A-Za-z0-9._-]+\.timer")
_UID_RE = re.compile(r"\d{1,10}")
_FILE_MODE = 0o644
# « Fichier de la chaîne » : définition unique, ancrée. Une unité porte le
# marqueur en tête de sa Description (lue par ``show`` à l'installation, par
# grep à la désinstallation) ; le runtime, en tête d'une ligne (le rendu le met
# en première ligne, mais le grep ne l'exige pas).
_UNIT_MARKER_PATTERN = f"^Description={re.escape(MARKER)}"
_RUNTIME_MARKER_PATTERN = f"^# {re.escape(MARKER)}"


class _Refusal(Exception):  # noqa: N818 (signal interne, converti en PhaseOutcome)
    """Refus motivé d'une sonde ou d'une action : jamais exposé à l'appelant."""


@dataclass(frozen=True)
class _Action:
    """Action sur la cible, appliquée ou affichée selon ``dry_run``.

    Attributes:
        kind: ``write`` (écriture par stdin), ``delete`` ou ``run``.
        argv: Commande à lancer sur la cible.
        path: Chemin concerné (``write`` et ``delete``).
        stdin: Contenu à écrire (``write``).
        preview: Texte affiché en simulation à la place du contenu.
        tolerant: Si True, un échec de la commande est consigné sans bloquer
            (rejeu après un échec partiel : unité déjà supprimée).
    """

    kind: str
    argv: tuple[str, ...]
    path: str = ""
    stdin: str | None = None
    preview: str | None = None
    tolerant: bool = False


def _parse_show(stdout: str, keys: tuple[str, ...], where: str) -> dict[str, str]:
    """Analyse une sortie ``show -p`` (``Clé=Valeur``) ; échec fermé si incomplète."""
    found = {
        key: value
        for key, sep, value in (line.partition("=") for line in stdout.splitlines())
        if sep
    }
    if any(key not in found for key in keys):
        msg = f"sortie inattendue de systemctl show pour {where}"
        raise _Refusal(msg)
    return found


def _under(directory: str, path: str) -> bool:
    """Vrai si ``path`` est un chemin absolu normalisé situé sous ``directory``."""
    candidate = PurePosixPath(path)
    return (
        candidate.is_absolute()
        and ".." not in candidate.parts
        and PurePosixPath(directory) in candidate.parents
    )


def _runtime_source() -> str:
    """Rend le runtime à copier, précédé du marqueur de la chaîne."""
    source = (
        resources.files("linuxtools.chain").joinpath("runtime.py").read_text("utf-8")
    )
    return f"# {MARKER} : runtime généré, ne pas modifier\n{source}"


class ChainInstaller:
    """Amène la cible à l'état voulu pour une chaîne (installe, désinstalle).

    Attributes:
        _chain: Chaîne à installer.
        _target: Cible (locale ou SSH).
        _logger: Logger injecté.
        _executor: Exécuteur ciblant l'hôte.
    """

    def __init__(
        self,
        chain: Chain,
        target: DeployTarget,
        logger: Logger,
        *,
        executor: CommandExecutor,
    ) -> None:
        """Initialise l'installeur.

        Args:
            chain: Chaîne validée.
            target: Cible du déploiement.
            logger: Logger injecté.
            executor: Exécuteur de commandes ciblant ``target``.
        """
        self._chain = chain
        self._target = target
        self._logger = logger
        self._executor = executor

    # -- sondes (lecture seule, jouées aussi en dry-run) -----------------------

    def _systemctl(self, *args: str) -> list[str]:
        """Construit un argv ``systemctl [--user] …``."""
        user = ["--user"] if self._chain.scope == "user" else []
        return ["systemctl", *user, *args]

    def _show(self, keys: tuple[str, ...], unit: str) -> dict[str, str]:
        """Lit des propriétés d'une unité par ``show -p`` (sonde)."""
        result = self._executor.probe(
            self._systemctl("show", "-p", ",".join(keys), "--", unit)
        )
        return _parse_show(result.stdout, keys, unit)

    def _check_guards(self) -> None:
        """Refuse SSH avec scope user, utilisateur en root et système hors root.

        Raises:
            ValueError: Si la combinaison cible/scope/utilisateur est interdite.
            _Refusal: Si l'identité de l'utilisateur de la cible est illisible.
        """
        user_scope = self._chain.scope == "user"
        if user_scope and self._target.is_remote:
            msg = (
                "scope user via SSH non pris en charge (v1) : utiliser le scope system"
            )
            raise ValueError(msg)
        uid = self._executor.probe(["id", "-u"])
        value = uid.stdout.strip()
        if not uid.success or not _UID_RE.fullmatch(value):
            msg = "identité de l'utilisateur de la cible illisible (id -u)"
            raise _Refusal(msg)
        if user_scope and value == "0":
            msg = "scope user lancé en root : relancer sous l'utilisateur concerné"
            raise ValueError(msg)
        if not user_scope and value != "0":
            msg = "scope system : droits root requis sur la cible"
            raise ValueError(msg)

    def _paths(self) -> tuple[str, str]:
        """Rend (dossier des unités, chemin du runtime), validés."""
        name = self._chain.name
        if self._chain.scope == "user":
            unit_dir = str(user_config_path("systemd") / "user")
            runtime = str(user_data_path("linuxtools-chain") / f"{name}.py")
        else:
            unit_dir = _SYSTEM_UNIT_DIR
            runtime = f"{_SYSTEM_RUNTIME_DIR}/{name}.py"
        for path in (unit_dir, runtime):
            if not SAFE_PATH_RE.fullmatch(path):
                msg = f"chemin hors du motif [A-Za-z0-9/._-] : {path!r}"
                raise _Refusal(msg)
        return unit_dir, runtime

    def _exists(self, path: str) -> bool:
        """Sonde l'existence de ``path`` ; échec fermé si indéterminée.

        Raises:
            _Refusal: Si la sonde n'est ni « présent » ni « absent ».
        """
        exists = self._executor.probe(build_remote_exists_command(path))
        if exists.return_code not in (0, 1):
            msg = f"existence de {path} indéterminée"
            raise _Refusal(msg)
        return exists.return_code == 0

    def _file_state(self, path: str, pattern: str) -> str:
        """Rend ``absent``, ``ours`` (``pattern`` en tête de ligne) ou ``foreign``."""
        if not self._exists(path):
            return "absent"
        marked = self._executor.probe(["grep", "-q", "--", pattern, path])
        if marked.return_code not in (0, 1):
            msg = f"lecture de {path} impossible"
            raise _Refusal(msg)
        return "ours" if marked.return_code == 0 else "foreign"

    @staticmethod
    def _check_step(step: ChainStep, props: dict[str, str]) -> None:
        """Refuse une étape non chaînable (chargement, type, RemainAfterExit).

        Raises:
            _Refusal: Si l'unité d'étape ne convient pas à la chaîne.
        """
        if props["LoadState"] != "loaded":
            msg = f"{step.unit} : unité non chargée sur la cible"
            raise _Refusal(msg)
        if props["Type"] != "oneshot":
            msg = f"{step.unit} : Type={props['Type']} (oneshot requis)"
            raise _Refusal(msg)
        if props["RemainAfterExit"] != "no":
            msg = f"{step.unit} : RemainAfterExit=yes non chaînable"
            raise _Refusal(msg)

    def _check_condition(self, step: ChainStep) -> None:
        """Refuse une étape ``nothing_to_do`` sans ``ExecCondition=`` utilisable.

        La propriété est lue hors de ``_parse_show`` : ``systemctl show -p
        ExecCondition`` omet la ligne quand elle est vide. Une ligne portant
        ``ignore_errors=yes`` (préfixe ``-``) ignore les codes de sortie : aucun
        saut n'y est possible. Lecture seule, jamais d'écriture sur l'étape.

        Args:
            step: Étape marquée ``nothing_to_do``.

        Raises:
            _Refusal: Si la sonde échoue, ou si la condition manque ou ignore
                ses erreurs.
        """
        result = self._executor.probe(
            self._systemctl("show", "-p", "ExecCondition", "--", step.unit)
        )
        if not result.success:
            msg = f"{step.unit} : sortie de sonde inattendue (systemctl show en échec)"
            raise _Refusal(msg)
        lines = [
            line
            for line in result.stdout.splitlines()
            if line.startswith("ExecCondition={")
        ]
        if not lines:
            msg = (
                f"{step.unit} : ExecCondition absent : "
                "à porter par l'unité de vérification"
            )
            raise _Refusal(msg)
        if any("ignore_errors=yes" in line for line in lines):
            msg = (
                f"{step.unit} : ExecCondition avec préfixe '-' "
                "(ignore_errors=yes) : aucun saut possible"
            )
            raise _Refusal(msg)

    def _probe_steps(self, messages: list[str]) -> dict[str, None]:
        """Contrôle les étapes ; rend leurs timers individuels (ordre, sans doublon).

        Args:
            messages: Reçoit un message par déclencheur d'étape qui n'est pas
                un timer (``.path``, ``.socket``) : il reste en place.
        """
        own_timer = f"{self._chain.name}-chain.timer"
        timers: dict[str, None] = {}
        for step in self._chain.steps:
            props = self._show(_SHOW_STEP, step.unit)
            self._check_step(step, props)
            if step.nothing_to_do:
                self._check_condition(step)
            for token in props["TriggeredBy"].split():
                if token.endswith(".timer") and not _TIMER_RE.fullmatch(token):
                    msg = f"{step.unit} : nom de timer inattendu {token!r}"
                    raise _Refusal(msg)
                if token != own_timer and _TIMER_RE.fullmatch(token):
                    timers[token] = None
                elif not token.endswith(".timer"):
                    messages.append(
                        f"{step.unit} : déclencheur {token} non pris en charge, "
                        "conservé tel quel (pas un timer)"
                    )
        return timers

    def _probe_collisions(self, runtime: str) -> None:
        """Refuse d'écraser une unité ou un runtime étranger (sans marqueur)."""
        name = self._chain.name
        for unit in (
            f"{name}-chain.timer",
            f"{name}-chain.service",
            f"{name}-chain-run.service",
        ):
            props = self._show(_SHOW_UNIT, unit)
            if props["FragmentPath"] and not props["Description"].startswith(MARKER):
                msg = f"{unit} existe déjà sans le marqueur {MARKER} : refus d'écraser"
                raise _Refusal(msg)
        if self._file_state(runtime, _RUNTIME_MARKER_PATTERN) == "foreign":
            msg = f"{runtime} existe déjà sans le marqueur {MARKER} : refus d'écraser"
            raise _Refusal(msg)

    def _probe_environment(self) -> list[str]:
        """Contrôle calendrier, fichier d'environnement et linger (messages rendus)."""
        chain = self._chain
        if chain.on_calendar.startswith("-"):
            msg = "on_calendar : une expression ne peut pas commencer par '-'"
            raise _Refusal(msg)
        analyze = self._executor.probe(
            ["systemd-analyze", "calendar", chain.on_calendar]
        )
        if not analyze.success:
            msg = f"on_calendar : refusée par systemd-analyze ({chain.on_calendar})"
            raise _Refusal(msg)
        env_file = getattr(chain.channel, "environment_file", "")
        if env_file and not self._executor.probe(["test", "-f", env_file]).success:
            msg = f"fichier d'environnement Gotify absent sur la cible : {env_file}"
            raise _Refusal(msg)
        return [probe_linger(self._executor)] if chain.scope == "user" else []

    def _timer_fragment(self, timer: str) -> str:
        """Lit le ``FragmentPath`` d'un timer individuel (sonde)."""
        result = self._executor.probe(
            self._systemctl("show", "-p", "FragmentPath", "--", timer)
        )
        return _parse_show(result.stdout, ("FragmentPath",), timer)["FragmentPath"]

    # -- plan et application ---------------------------------------------------

    def _plan_install(self) -> tuple[list[_Action], list[str]]:
        """Sonde la cible et rend (actions, messages) ; lève ``_Refusal``."""
        unit_dir, runtime = self._paths()
        messages: list[str] = []
        timers = self._probe_steps(messages)
        self._probe_collisions(runtime)
        messages += self._probe_environment()
        fragments = {timer: self._timer_fragment(timer) for timer in timers}

        source = _runtime_source()
        actions = [
            _Action("run", ("mkdir", "-p", "--", unit_dir)),
            _Action("run", ("mkdir", "-p", "--", str(PurePosixPath(runtime).parent))),
            self._write(
                runtime,
                source,
                f"runtime de chaîne ({len(source.splitlines())} lignes)",
            ),
        ]
        actions += [
            self._write(f"{unit_dir}/{name}", content)
            for name, content in self._chain.units(runtime).items()
        ]
        # Ordre de la conception : écriture -> reload -> timers individuels ->
        # reload (si des rm) -> enable ; un échec partiel se rejoue sans blocage.
        actions.append(_Action("run", tuple(self._systemctl("daemon-reload"))))
        removed = False
        for timer, fragment in fragments.items():
            removable = _under(unit_dir, fragment)
            # Rejeu toléré seulement si le fichier est déjà parti (F16) : un
            # échec de ``disable`` sur un timer présent reste bloquant.
            already_gone = removable and not self._exists(fragment)
            actions.append(
                _Action(
                    "run",
                    tuple(self._systemctl("disable", "--now", "--", timer)),
                    tolerant=already_gone,
                )
            )
            if removable:
                removed = True
                actions.append(
                    _Action("delete", ("rm", "-f", "--", fragment), fragment)
                )
            else:
                messages.append(
                    f"{timer} désactivé mais conservé (unité de paquet ou chemin "
                    f"hors {unit_dir}) : {fragment or 'chemin inconnu'}"
                )
        if removed:
            actions.append(_Action("run", tuple(self._systemctl("daemon-reload"))))
        actions.append(
            _Action(
                "run",
                tuple(
                    self._systemctl(
                        "enable", "--now", "--", f"{self._chain.name}-chain.timer"
                    )
                ),
            )
        )
        return actions, messages

    @staticmethod
    def _write(path: str, content: str, preview: str | None = None) -> _Action:
        """Action d'écriture ``install -m 0644 -T /dev/stdin`` (contenu en stdin)."""
        argv = tuple(build_remote_write_command(_FILE_MODE, path))
        return _Action("write", argv, path, content, preview)

    def _apply(self, actions: list[_Action], *, dry_run: bool) -> None:
        """Applique les actions, ou les affiche en simulation.

        Raises:
            _Refusal: Si une commande échoue (message sans contenu).
        """
        ctx = DryRunContext(dry_run=dry_run)
        for action in actions:
            if dry_run:
                if action.kind == "write":
                    ctx.would_write(action.path, action.preview or action.stdin or "")
                elif action.kind == "delete":
                    ctx.would_delete(action.path)
                else:
                    ctx.would_run_command(" ".join(action.argv))
                continue
            result = self._executor.run(list(action.argv), stdin=action.stdin)
            if not result.success and action.tolerant:
                command = " ".join(action.argv)
                self._logger.log_warning(
                    f"ignoré (rejeu) : {command}, code {result.return_code}"
                )
                continue
            if not result.success:
                what = action.path or " ".join(action.argv)
                msg = f"échec de {action.argv[0]} ({what}), code {result.return_code}"
                raise _Refusal(msg)
            self._logger.log_info(f"OK : {action.path or ' '.join(action.argv)}")

    def install(self, *, dry_run: bool = False) -> PhaseOutcome:
        """Sonde, planifie puis applique (ou affiche) l'installation de la chaîne.

        Les sondes (lecture seule) sont jouées aussi en ``dry_run`` ; rien
        n'est écrit ni exécuté de modifiant dans ce cas.

        Args:
            dry_run: Si True, affiche le plan sans modifier la cible.

        Returns:
            ``PhaseOutcome`` : succès et messages, ou refus motivé.

        Raises:
            ValueError: Si SSH et scope user, scope user en root ou scope
                système hors root.
        """
        try:
            self._check_guards()
            actions, messages = self._plan_install()
            self._apply(actions, dry_run=dry_run)
        except _Refusal as refusal:
            return PhaseOutcome(success=False, messages=(str(refusal),))
        return PhaseOutcome(success=True, messages=tuple(messages))

    def _plan_uninstall(self) -> tuple[list[_Action], list[str]]:
        """Sonde les fichiers de la chaîne et rend (actions, messages).

        Raises:
            _Refusal: Si un fichier existe sans le marqueur de chaîne.
        """
        unit_dir, runtime = self._paths()
        name = self._chain.name
        timer = f"{unit_dir}/{name}-chain.timer"
        files = [
            timer,
            f"{unit_dir}/{name}-chain.service",
            f"{unit_dir}/{name}-chain-run.service",
            runtime,
        ]
        states = {
            path: self._file_state(
                path,
                _RUNTIME_MARKER_PATTERN if path == runtime else _UNIT_MARKER_PATTERN,
            )
            for path in files
        }
        for path, state in states.items():
            if state == "foreign":
                msg = f"{path} existe sans le marqueur {MARKER} : refus de supprimer"
                raise _Refusal(msg)
        present = [path for path, state in states.items() if state == "ours"]
        if not present:
            return [], ["rien à désinstaller"]
        actions = []
        if timer in present:
            actions.append(
                _Action(
                    "run",
                    tuple(
                        self._systemctl("disable", "--now", "--", f"{name}-chain.timer")
                    ),
                )
            )
        actions += [
            _Action("delete", ("rm", "-f", "--", path), path) for path in present
        ]
        actions.append(_Action("run", tuple(self._systemctl("daemon-reload"))))
        return actions, [
            "une exécution en cours n'est pas arrêtée",
            "les timers individuels ne sont pas restaurés",
        ]

    def uninstall(self, *, dry_run: bool = False) -> PhaseOutcome:
        """Désactive le timer puis retire les 3 unités et le runtime de la chaîne.

        Un fichier sans le marqueur de chaîne n'est jamais supprimé : la phase
        est refusée en bloc. Les sondes sont jouées aussi en ``dry_run``.

        Args:
            dry_run: Si True, affiche le plan sans modifier la cible.

        Returns:
            ``PhaseOutcome`` : succès et messages, ou refus motivé.

        Raises:
            ValueError: Si SSH et scope user, scope user en root ou scope
                système hors root.
        """
        try:
            self._check_guards()
            actions, messages = self._plan_uninstall()
            self._apply(actions, dry_run=dry_run)
        except _Refusal as refusal:
            return PhaseOutcome(success=False, messages=(str(refusal),))
        return PhaseOutcome(success=True, messages=tuple(messages))
