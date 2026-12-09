"""CLI ``linuxtools-dev`` : sous-commandes ``bump-consumers``, ``check-conformity``.

Racine de composition : construit l'exécuteur et le logger, vérifie
l'environnement, boucle sur les consommateurs et rend le rapport.
Lancée par ``python -m linuxtools.devtools`` (aucun point d'entrée).
"""

# stdlib
import argparse
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

# Any est inévitable : argparse._SubParsersAction est une API privée
from typing import Any, Protocol

# local
from linuxtools.cli.base import CliApplication, CliCommand
from linuxtools.cli.dry_run import add_dry_run_argument
from linuxtools.commands.base import CommandExecutor
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.devtools.bumper import (
    ASSISTED_BY_RE,
    TAG_RE,
    ConsumerBumper,
)
from linuxtools.devtools.conformity import (
    ProjectReport,
    check_projects,
    exit_code_for,
    format_markdown,
)
from linuxtools.devtools.discovery import discover_consumers
from linuxtools.devtools.manifest import LINUXTOOLS_URL
from linuxtools.devtools.policy import PolicyError, load_policy
from linuxtools.devtools.report import BumpOutcome, exit_code, format_report
from linuxtools.devtools.snapshot import MissingExtraError
from linuxtools.logging.base import Logger
from linuxtools.logging.console_logger import ConsoleLogger
from linuxtools.logging.file_logger import FileLogger
from linuxtools.logging.paths import default_log_dir

APP_NAME = "linuxtools-dev"
DEFAULT_ASSISTED_BY = "Claude <noreply@anthropic.com>"
FORBIDDEN_ENV = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "UV_FROZEN",
    "UV_LOCKED",
    "UV_NO_SOURCES",
    "UV_NO_SYNC",
    "UV_PROJECT",
    "UV_PROJECT_ENVIRONMENT",
)
# HYPOTHÈSE À VALIDER : nom du dépôt qui porte la politique de la base commune
_DEFAULT_POLICY = "python-base/base-commune.toml"  # relatif à --root
_MIN_GIT = (2, 32)
_GIT_VERSION_RE = re.compile(r"git version (\d+)\.(\d+)")


class ExecutorFactory(Protocol):
    """Fabrique d'exécuteur : ``(logger, *, dry_run) -> executor``."""

    def __call__(self, logger: Logger, *, dry_run: bool) -> CommandExecutor:
        """Construit l'exécuteur de commandes."""


class _UsageError(Exception):
    """Usage ou environnement invalide (code de sortie 2)."""


def _add_selection_arguments(parser: argparse.ArgumentParser) -> None:
    """Ajoute ``--root`` et le groupe exclusif ``--only``/``--exclude``."""
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("~/PycharmProjects").expanduser(),
        help="Dossier contenant les dépôts (défaut : %(default)s).",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="NOM",
        help="Ne traiter que ce projet (répétable).",
    )
    group.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="NOM",
        help="Ignorer ce projet (répétable).",
    )


class BumpConsumersCommand(CliCommand):
    """Sous-commande ``bump-consumers`` : monte le pin sur les projets."""

    def __init__(self, executor_factory: ExecutorFactory | None = None) -> None:
        """Initialise la commande.

        Args:
            executor_factory: Fabrique ``(logger, *, dry_run) -> executor``
                (défaut : ``LinuxCommandExecutor``).
        """
        self._executor_factory = executor_factory or self.make_executor

    @property
    def name(self) -> str:
        """Retourne le nom de la sous-commande."""
        return "bump-consumers"

    @staticmethod
    def make_executor(logger: Logger, *, dry_run: bool) -> CommandExecutor:
        """Construit l'exécuteur réel (double barrière en dry-run)."""
        return LinuxCommandExecutor(logger=logger, dry_run=dry_run)

    # Any : voir CliCommand.register (type privé de la stdlib).
    def register(self, subparsers: Any) -> None:  # noqa: ANN401
        """Enregistre la sous-commande et ses arguments."""
        parser = subparsers.add_parser(
            self.name,
            help="Monter le pin linuxtools des projets consommateurs.",
        )
        parser.add_argument("tag", help="Tag cible, au format vX.Y.Z.")
        _add_selection_arguments(parser)
        add_dry_run_argument(parser)
        parser.add_argument(
            "--no-push",
            action="store_true",
            dest="no_push",
            help="Committer sans pousser (statut COMMITÉ).",
        )
        parser.add_argument(
            "--open-prs",
            action="store_true",
            dest="open_prs",
            help="Ouvrir aussi la PR (vaut merge si la CI est verte).",
        )
        parser.add_argument(
            "--assisted-by",
            dest="assisted_by",
            default=DEFAULT_ASSISTED_BY,
            help="Trailer Assisted-by (défaut : %(default)s).",
        )

    def execute(self, args: argparse.Namespace) -> None:
        """Vérifie l'environnement, monte chaque projet, rend le rapport.

        Sortie : 0 (succès), 1 (au moins un échec), 2 (usage ou
        environnement invalide).
        """
        try:
            outcomes = self._run(args)
        except _UsageError as exc:
            print(f"{APP_NAME} : {exc}", file=sys.stderr)
            sys.exit(2)
        if not outcomes:
            print("aucun consommateur à traiter")
        else:
            print(format_report(outcomes))
        sys.exit(exit_code(outcomes))

    # -- internes ------------------------------------------------------

    def _run(self, args: argparse.Namespace) -> list[BumpOutcome]:
        """Contrôles d'entrée puis boucle sur les consommateurs."""
        self._check_arguments(args)
        logger: Logger = ConsoleLogger() if args.dry_run else self._file_logger()
        executor = self._executor_factory(logger, dry_run=args.dry_run)
        self._check_tools(executor)
        self._check_tag_exists(executor, args.tag)
        try:
            consumers = discover_consumers(args.root, args.only, args.exclude)
        except ValueError as exc:
            raise _UsageError(str(exc)) from exc
        bumper = ConsumerBumper(
            executor,
            logger,
            tag=args.tag,
            root=args.root,
            dry_run=args.dry_run,
            push=not args.no_push,
            open_pr=args.open_prs,
            assisted_by=args.assisted_by,
        )
        return [bumper.bump(consumer) for consumer in consumers]

    @staticmethod
    def _check_arguments(args: argparse.Namespace) -> None:
        """Refus d'usage avant tout accès au système (exit 2)."""
        if os.geteuid() == 0:
            raise _UsageError("exécution en root refusée")
        defined = [n for n in FORBIDDEN_ENV if n in os.environ]
        if defined:
            raise _UsageError(
                "variable(s) d'environnement à retirer : " + ", ".join(defined)
            )
        if args.open_prs and args.no_push:
            raise _UsageError("--open-prs est incompatible avec --no-push")
        if not TAG_RE.match(args.tag):
            raise _UsageError(f"tag invalide : {args.tag!r} (vX.Y.Z)")
        if not ASSISTED_BY_RE.match(args.assisted_by):
            raise _UsageError(f"assisted-by invalide : {args.assisted_by!r}")
        if not args.root.is_dir():
            raise _UsageError(f"dossier --root introuvable : {args.root}")

    @staticmethod
    def _file_logger() -> FileLogger:
        """Journal fichier horodaté sous le dossier de logs par défaut."""
        stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
        path = default_log_dir(APP_NAME) / f"bump-consumers-{stamp}.log"
        return FileLogger(path)

    @staticmethod
    def _check_tools(executor: CommandExecutor) -> None:
        """Exige ``git`` >= 2.32 et ``uv``."""
        git = executor.probe(["git", "--version"])
        match = _GIT_VERSION_RE.search(git.stdout)
        if not git.success or match is None:
            raise _UsageError("git introuvable ou version illisible")
        if (int(match[1]), int(match[2])) < _MIN_GIT:
            raise _UsageError(
                f"git >= {_MIN_GIT[0]}.{_MIN_GIT[1]} requis ({git.stdout.strip()})"
            )
        if not executor.probe(["uv", "--version"]).success:
            raise _UsageError("uv introuvable")

    def _check_tag_exists(self, executor: CommandExecutor, tag: str) -> None:
        """Le tag doit exister sur le dépôt de l'URL du pin (Forgejo).

        Aucun dépôt local n'est requis : ``ls-remote`` interroge l'URL
        épinglée. La sonde tourne dans un dossier neutre et vide, pour
        qu'aucune config git locale du répertoire courant (``insteadOf``)
        ne puisse rediriger l'URL.
        """
        neutral = tempfile.mkdtemp(prefix="linuxtools-tag-")
        try:
            result = executor.probe(
                [
                    "git",
                    "ls-remote",
                    "--tags",
                    LINUXTOOLS_URL,
                    f"refs/tags/{tag}",
                ],
                cwd=neutral,
            )
        finally:
            shutil.rmtree(neutral, ignore_errors=True)
        if not result.success:
            raise _UsageError(
                f"impossible de vérifier le tag {tag} : {result.stderr.strip()}"
            )
        if not result.stdout.strip():
            raise _UsageError(f"le tag {tag} n'existe pas dans linuxtools")


class _StderrLogger(Logger):
    """Journal du contrôle : stderr, sans couleur (stdout reste le tableau seul)."""

    def log_info(self, message: str) -> None:
        """Écrit ``message`` sur stderr."""
        print(message, file=sys.stderr)

    def log_warning(self, message: str) -> None:
        """Écrit un avertissement sur stderr."""
        self.log_info(f"WARNING: {message}")

    def log_error(self, message: str) -> None:
        """Écrit une erreur sur stderr."""
        self.log_info(f"ERROR: {message}")


class CheckConformityCommand(CliCommand):
    """Sous-commande ``check-conformity`` : écarts des projets à la base commune."""

    @property
    def name(self) -> str:
        """Retourne le nom de la sous-commande."""
        return "check-conformity"

    # Any : voir CliCommand.register (type privé de la stdlib).
    def register(self, subparsers: Any) -> None:  # noqa: ANN401
        """Enregistre ``--root``, ``--policy``, ``--only``/``--exclude``."""
        parser = subparsers.add_parser(
            self.name,
            help="Contrôler la conformité des projets à la base commune.",
        )
        _add_selection_arguments(parser)
        parser.add_argument(
            "--policy",
            type=Path,
            default=None,
            help=f"Politique (défaut : <root>/{_DEFAULT_POLICY}).",
        )

    def execute(self, args: argparse.Namespace) -> None:
        """Contrôle les projets et rend le tableau.

        Sortie : 0 (aucun écart et toutes les règles évaluées), 1 (au moins un
        écart ou une règle non évaluée), 2 (usage, politique invalide, extra
        ``conformity`` absent ou aucun projet à contrôler). Échec fermé : sur
        erreur, aucun rapport n'est écrit sur stdout.
        """
        try:
            reports = self._run(args)
        except (_UsageError, PolicyError, MissingExtraError, ValueError) as exc:
            print(f"{APP_NAME} : {exc}", file=sys.stderr)
            sys.exit(2)
        print(format_markdown(reports), end="")
        sys.exit(exit_code_for(reports))

    @staticmethod
    def _run(args: argparse.Namespace) -> list[ProjectReport]:
        """Charge la politique puis contrôle les projets (erreurs : sortie 2)."""
        if not args.root.is_dir():
            raise _UsageError(f"dossier --root introuvable : {args.root}")
        return check_projects(
            args.root,
            load_policy(args.policy or args.root / _DEFAULT_POLICY),
            only=args.only,
            exclude=args.exclude,
            logger=_StderrLogger(),
        )


def main() -> None:
    """Point d'entrée de ``python -m linuxtools.devtools``."""
    CliApplication(
        prog=APP_NAME,
        description="Outillage de mainteneur de linuxtools.",
        commands=[BumpConsumersCommand(), CheckConformityCommand()],
    ).run()
