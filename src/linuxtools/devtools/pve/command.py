"""Sous-commande ``upgrade-pve`` : met à niveau les outils installés sur pve.

Racine de composition : lit l'inventaire et les versions publiées, confronte
l'inventaire à pve, puis met les installations à niveau dans l'ordre.
"""

# stdlib
import argparse
import subprocess  # nosec B404 - pour ses exceptions seulement
import sys
from collections.abc import Sequence
from pathlib import Path

# Any est inévitable : argparse._SubParsersAction est une API privée
from typing import Any, NoReturn, Protocol

# local
from linuxtools.cli.base import CliCommand
from linuxtools.cli.dry_run import add_dry_run_argument
from linuxtools.commands.base import CommandExecutor
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.deploy.journal import open_deploy_journal
from linuxtools.deploy.models import DeployTarget
from linuxtools.deploy.ssh_executor import SshCommandExecutor
from linuxtools.deploy.venv_installer import VenvInstaller
from linuxtools.deploy.venv_release import VenvReleaser
from linuxtools.devtools.pve import inventory
from linuxtools.devtools.pve.forge import ForgeError, Release, published
from linuxtools.devtools.pve.node import NodeError, PveNode
from linuxtools.devtools.pve.report import (
    Issue,
    Outcome,
    closing_lines,
    exit_code,
    format_report,
    neutralize,
)
from linuxtools.devtools.pve.upgrade import Upgrader
from linuxtools.logging.base import Logger
from linuxtools.logging.file_logger import FileLogger

_APP_NAME = "upgrade-pve"
# Ce qui arrête la commande : les installations suivantes ne sont pas touchées.
_STOPS = (Issue.NOT_PROCESSED, Issue.ROLLED_BACK, Issue.ROLLBACK_FAILED)
# Lecture impossible ; l'exécuteur décode en mode strict.
_UNREADABLE = (NodeError, OSError, subprocess.SubprocessError, UnicodeError)
_DEFAULT_INVENTORY = "~/homelab/config-nas/outils-pve.toml"


class ExecutorFactory(Protocol):
    """Fabrique d'exécuteur : ``(host, *, dry_run) -> executor``."""

    def __call__(self, host: str | None, *, dry_run: bool) -> CommandExecutor:
        """Construit l'exécuteur du poste (``host`` None) ou d'un hôte."""


def _printable(text: str) -> str:
    """Neutralise un texte ligne par ligne, sauts de ligne conservés."""
    return "\n".join(map(neutralize, text.split("\n")))


class _NeutralizedLogger(Logger):
    """Neutralise les messages venus de pve (sortie de pip) avant le journal."""

    def __init__(self, logger: Logger) -> None:
        """Reçoit le logger enveloppé."""
        self._logger = logger

    def log_info(self, message: str) -> None:
        """Log un message d'information neutralisé."""
        self._logger.log_info(_printable(message))

    def log_warning(self, message: str) -> None:
        """Log un avertissement neutralisé."""
        self._logger.log_warning(_printable(message))

    def log_error(self, message: str) -> None:
        """Log une erreur neutralisée."""
        self._logger.log_error(_printable(message))


def _refuse(reason: object) -> NoReturn:
    """Affiche un refus et sort en code 2."""
    print(_printable(f"{_APP_NAME} : {reason}"), file=sys.stderr)
    sys.exit(2)


def _completed(
    outcomes: list[Outcome],
    releases: list[tuple[inventory.Installation, Release]],
    *,
    dry_run: bool,
) -> list[Outcome]:
    """Ajoute aux issues les installations restantes.

    Sans échec pour expliquer l'arrêt, la première restante était en cours :
    elle a pu basculer, sauf en aperçu.
    """
    completed = list(outcomes)
    remaining = [item.name for item, _ in releases[len(outcomes) :]]
    if remaining and not (completed and completed[-1].issue in _STOPS):
        message = (
            "interrompue, rien modifié (aperçu)"
            if dry_run
            else "interrompue en cours de traitement : la bascule a pu avoir lieu, "
            "état à relire sur pve"
        )
        completed.append(
            Outcome(remaining.pop(0), Issue.NOT_PROCESSED, messages=(message,))
        )
    if remaining:
        message = f"non atteinte : arrêt sur {completed[-1].name}"
        # non atteinte : seule l'installation de l'arrêt dit s'il y a un chantier
        completed += [
            Outcome(name, Issue.NOT_PROCESSED, messages=(message,), new_version=False)
            for name in remaining
        ]
    return completed


class _Once(argparse.Action):
    """Option à une valeur, refusée si elle est répétée."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        """Retient la valeur ; sort en code 2 à la deuxième."""
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} ne se donne qu'une fois")
        setattr(namespace, self.dest, values)


class UpgradePveCommand(CliCommand):
    """Sous-commande ``upgrade-pve``."""

    def __init__(
        self,
        executor_factory: ExecutorFactory | None = None,
        *,
        log_dir: Path | None = None,
    ) -> None:
        """Initialise la commande.

        Args:
            executor_factory: Fabrique ``(host, *, dry_run) -> executor``
                (défaut : local, ou SSH vers ``host``).
            log_dir: Dossier du journal (défaut : celui de ``upgrade-pve``).
        """
        self._executor_factory = executor_factory or self.make_executor
        self._log_dir = log_dir

    @property
    def name(self) -> str:
        """Retourne le nom de la sous-commande."""
        return "upgrade-pve"

    @staticmethod
    def make_executor(host: str | None, *, dry_run: bool) -> CommandExecutor:
        """Construit l'exécuteur réel (double barrière en dry-run).

        Sans logger : il recopierait les scripts envoyés à pve ; le journal
        reçoit les étapes du releaser et le compte rendu.
        """
        local = LinuxCommandExecutor(dry_run=dry_run)
        if host is None:
            return local
        return SshCommandExecutor(DeployTarget(host=host), local_executor=local)

    # Any : voir CliCommand.register (type privé de la stdlib).
    def register(self, subparsers: Any) -> None:  # noqa: ANN401
        """Enregistre la sous-commande et ses arguments."""
        parser = subparsers.add_parser(
            self.name,
            help="Mettre à niveau les outils Python installés sur pve.",
        )
        parser.add_argument(
            "--only",
            action=_Once,
            metavar="NOM",
            help="Ne traiter que cette installation.",
        )
        add_dry_run_argument(parser)
        parser.add_argument(
            "--inventory",
            type=Path,
            default=Path(_DEFAULT_INVENTORY),
            metavar="FICHIER",
            help="Inventaire des installations (défaut : %(default)s).",
        )

    @staticmethod
    def _confront(node: PveNode, found: inventory.Inventory) -> list[Path]:
        """Confronte l'inventaire à pve ; refuse le moindre écart.

        Returns:
            Installations trouvées sur pve et non déclarées.
        """
        present = set(node.survey())
        problems = [
            f"{item.name} : installation introuvable : {item.venv}"
            for item in found.installations
            if item.venv not in present
        ]
        for item in found.installations:
            node.unit_states(item.units)
            if item.venv not in present:
                continue
            # déclarée pour cette installation : son créneau y sera vérifié
            if others := node.units_citing(item.venv) - set(item.units):
                problems.append(
                    f"{item.name} : unité non déclarée qui cite {item.venv} : "
                    f"{', '.join(sorted(others))}"
                )
        if problems:
            _refuse("\n".join(problems))
        return sorted(present - {item.venv for item in found.installations})

    def execute(self, args: argparse.Namespace) -> None:
        """Met les installations à niveau et rend le compte rendu.

        Sortie : 0 (à niveau, déjà conforme ou prévu), 1 (arrêt sur une
        installation), 2 (refus avant toute action).
        """
        try:
            found = inventory.load(args.inventory.expanduser())
        except inventory.InventoryError as exc:
            _refuse(exc)
        names = [item.name for item in found.installations]
        if args.only is not None and args.only not in names:
            _refuse(f"installation inconnue : {args.only}")
        local = self._executor_factory(None, dry_run=args.dry_run)
        try:
            releases = [
                (item, published(item.repo, item.package, local))
                for item in found.installations
                if args.only in (None, item.name)
            ]
        except (ForgeError, UnicodeError) as exc:
            _refuse(exc)
        remote = self._executor_factory(found.host, dry_run=args.dry_run)
        node = PveNode(remote)
        try:
            undeclared = self._confront(node, found)
        except _UNREADABLE as exc:
            _refuse(exc)
        try:
            journal = open_deploy_journal(
                _APP_NAME, "pve", dry_run=args.dry_run, log_dir=self._log_dir
            )
        except OSError as exc:
            _refuse(exc)
        logger = _NeutralizedLogger(journal.logger)
        releaser = VenvReleaser(remote, VenvInstaller(remote, logger), logger)
        upgrader = Upgrader(node, releaser)
        outcomes: list[Outcome] = []
        try:
            self._upgrade_all(upgrader, releases, outcomes, dry_run=args.dry_run)
        except KeyboardInterrupt:
            print(f"{_APP_NAME} : interrompu", file=sys.stderr)
            sys.exit(1)
        finally:
            # rendu quoi qu'il arrive : des installations ont pu basculer
            completed = _completed(outcomes, releases, dry_run=args.dry_run)
            lines = [format_report(completed)]
            lines += [
                neutralize(f"installation non déclarée : {path}") for path in undeclared
            ]
            report = "\n".join(lines + closing_lines(completed))
            print(report)
            # fichier seul : le logger répéterait le compte rendu à la console
            if isinstance(journal.logger, FileLogger):
                journal.logger.log_to_file(report)
        sys.exit(exit_code(outcomes))

    @staticmethod
    def _upgrade_all(
        upgrader: Upgrader,
        releases: list[tuple[inventory.Installation, Release]],
        outcomes: list[Outcome],
        *,
        dry_run: bool,
    ) -> None:
        """Traite les installations dans l'ordre, jusqu'au premier échec.

        Args:
            upgrader: Déroulé d'une installation.
            releases: Installations retenues et leur version publiée.
            outcomes: Reçoit chaque issue dès qu'elle est connue.
            dry_run: Si True, annonce seulement.
        """
        for item, release in releases:
            outcomes.append(upgrader.upgrade(item, release, dry_run=dry_run))
            if outcomes[-1].issue in _STOPS:
                return
