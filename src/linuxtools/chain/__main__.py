"""CLI ``linuxtools-chain install|uninstall <toml>``.

Équivalent : ``python -m linuxtools.chain``.

Mince : lit la chaîne, choisit l'exécuteur (local ou SSH selon ``--host``) et
délègue à ``ChainInstaller``. Codes de sortie : 0 succès, 1 échec de phase ou
configuration invalide, 2 erreur d'usage.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from linuxtools.chain.installer import ChainInstaller
from linuxtools.chain.spec import load_chain
from linuxtools.cli.base import CliCommand
from linuxtools.cli.dry_run import add_dry_run_argument
from linuxtools.commands.base import CommandExecutor
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.deploy.models import DeployTarget
from linuxtools.deploy.ssh_executor import SshCommandExecutor
from linuxtools.logging.base import Logger
from linuxtools.logging.stderr_logger import StderrLogger

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


def _build_executor(target: DeployTarget, logger: Logger) -> CommandExecutor:
    """Choisit l'exécuteur : SSH si la cible est distante, local sinon."""
    local = LinuxCommandExecutor(logger=logger)
    if target.is_remote:
        return SshCommandExecutor(target, local, logger)
    return local


class _ChainCommand(CliCommand):
    """Sous-commande commune : charge la chaîne puis applique un verbe."""

    def __init__(self, verb: str, logger: Logger) -> None:
        """Initialise la commande.

        Args:
            verb: ``install`` ou ``uninstall`` (nom de la méthode de l'installeur).
            logger: Logger injecté (stderr).
        """
        self._verb = verb
        self._logger = logger
        self.exit_code = EXIT_OK

    @property
    def name(self) -> str:
        """Retourne le nom de la sous-commande."""
        return self._verb

    def register(self, subparsers: Any) -> None:  # noqa: ANN401 (cf. CliCommand)
        """Enregistre la sous-commande et ses arguments.

        Args:
            subparsers: Objet retourné par ``ArgumentParser.add_subparsers()``.
        """
        parser = subparsers.add_parser(
            self._verb, help=f"{self._verb.capitalize()} une chaîne de services."
        )
        parser.add_argument("toml", type=Path, help="Fichier TOML de la chaîne.")
        parser.add_argument("--host", default=None, help="Hôte SSH (omis = local).")
        parser.add_argument("--user", default=None, help="Utilisateur SSH.")
        parser.add_argument(
            "--ssh-option",
            action="append",
            default=[],
            dest="ssh_option",
            help="Option ssh supplémentaire (répétable).",
        )
        add_dry_run_argument(parser)

    def execute(self, args: argparse.Namespace) -> None:
        """Charge la chaîne, applique le verbe et mémorise le code de sortie.

        Args:
            args: Arguments parsés.
        """
        try:
            chain = load_chain(args.toml)
            target = DeployTarget(args.host, args.user, tuple(args.ssh_option))
            installer = ChainInstaller(
                chain,
                target,
                self._logger,
                executor=_build_executor(target, self._logger),
            )
            outcome = getattr(installer, self._verb)(dry_run=args.dry_run)
        except OSError as exc:
            # Fichier absent, illisible ou répertoire : message clair, sans trace.
            self._logger.log_error(f"{args.toml} : {exc.strerror or exc}")
            self.exit_code = EXIT_FAILURE
            return
        except ValueError as exc:
            self._logger.log_error(str(exc))
            self.exit_code = EXIT_FAILURE
            return
        for message in outcome.messages:
            if outcome.success:
                self._logger.log_info(message)
            else:
                self._logger.log_error(message)
        self.exit_code = EXIT_OK if outcome.success else EXIT_FAILURE


def main(argv: Sequence[str] | None = None) -> int:
    """`linuxtools-chain install|uninstall <toml> [--host …] [--dry-run]`.

    Args:
        argv: Arguments (``sys.argv[1:]`` si None).

    Returns:
        0 succès, 1 échec de phase ou configuration invalide, 2 usage.
    """
    logger = StderrLogger()
    commands = [_ChainCommand("install", logger), _ChainCommand("uninstall", logger)]
    parser = argparse.ArgumentParser(
        prog="linuxtools-chain",
        description="Installe ou désinstalle une chaîne de services systemd.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in commands:
        command.register(subparsers)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE
    command = next(c for c in commands if c.name == args.command)
    command.execute(args)
    return command.exit_code


if __name__ == "__main__":
    sys.exit(main())
