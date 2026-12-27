"""CLI ``linuxtools-pki`` : contrôler, enrôler et renouveler un certificat.

``check`` juge un certificat ; ``enroll`` et ``renew`` lisent le TOML d'un composant.

Codes de retour :

- ``check`` : 0 accepté ; 1 refusé ou contrôle impossible ; 2 mauvais usage.
- toute sous-commande : 2 si un argument contient un jeton, qui n'est pas recopié.
- ``enroll`` et ``renew`` : 0 déposé, rien à faire ou simulation réussie ; 1 échec,
  rechargement échoué, configuration ou jeton refusé ; 2 mauvais usage ; 3 paire en
  place absente ou refusée, réenrôlement nécessaire.
"""

import argparse
import re
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

from linuxtools.cli.dry_run import add_dry_run_argument
from linuxtools.commands.base import CommandExecutor
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.logging.base import Logger
from linuxtools.logging.stderr_logger import StderrLogger
from linuxtools.pki.certificate import (
    MAX_PEM_BYTES,
    Authority,
    Expected,
    Usage,
    Verdict,
    check,
    fetch_presented,
)
from linuxtools.pki.client import Outcome, Status, enroll, load_config, renew
from linuxtools.pki.exceptions import PkiError, TokenError
from linuxtools.pki.step import _MAX_TOKEN_BYTES, Token

# En-tête et charge d'un JWT sont des objets JSON, donc « eyJ » en base64url ; la
# signature les suit. Exiger les trois laisse passer un chemin ou un nom légitime.
_JWT_ARGUMENT = re.compile(r"eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


def _endpoint(value: str) -> tuple[str, int]:
    """Découpe ``HÔTE:PORT`` au dernier ``:`` ; retire les crochets IPv6."""
    host, separator, port = value.rpartition(":")
    if not separator or not (port.isascii() and port.isdigit()):
        msg = f"HÔTE:PORT attendu : {value!r}"
        raise argparse.ArgumentTypeError(msg)
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    return host, int(port)


def _check(
    args: argparse.Namespace, executor: CommandExecutor | None, logger: Logger
) -> int:
    """Sous-commande ``check``."""
    # ``check`` reste hors de ces captures : un contenu illisible est un refus, et
    # aucun message de la bibliothèque ne doit atteindre la sortie.
    try:
        expected, pem = _inputs(args, executor)
    except (PkiError, OSError) as error:
        logger.log_error(str(error))
        return 1
    except ValueError as error:
        logger.log_error(str(error))
        return 2
    verdict = check(pem, expected)
    _report(expected.name, verdict)
    return 0 if verdict.accepted else 1


def _code(outcome: Outcome) -> int:
    """Code de retour d'un déroulé ; la ligne du journal est déjà écrite."""
    if outcome:
        return 0
    return 3 if outcome.status is Status.UNUSABLE else 1


def _read_token(source: str, name: str) -> Token:
    """Lit le jeton dans un fichier, ou sur l'entrée standard pour « - ».

    Raises:
        TokenError: Source illisible ou jeton refusé.
    """
    if source != "-":
        return Token.load(Path(source), name)
    # ``sys.stdin`` vaut None quand le descripteur est fermé.
    if sys.stdin is None:
        msg = "entrée standard illisible : elle est fermée"
        raise TokenError(msg)
    try:
        content = sys.stdin.buffer.read(_MAX_TOKEN_BYTES + 1)
    except OSError as exc:
        msg = f"entrée standard illisible ({exc.strerror})"
        raise TokenError(msg) from exc
    # « replace » : sans ``UnicodeDecodeError``, qui garderait le contenu lu.
    return Token.parse(content.decode("ascii", errors="replace"), name)


def _enroll(
    args: argparse.Namespace, executor: CommandExecutor | None, logger: Logger
) -> int:
    """Sous-commande ``enroll``."""
    try:
        config = load_config(args.config)
        token = _read_token(args.token_file, config.name)
    except PkiError as error:
        logger.log_error(str(error))
        return 1
    executor = executor or LinuxCommandExecutor(dry_run=args.dry_run)
    outcome = enroll(
        config,
        token,
        executor,
        logger,
        replace=args.replace,
        dry_run=args.dry_run,
    )
    return _code(outcome)


def _renew(
    args: argparse.Namespace, executor: CommandExecutor | None, logger: Logger
) -> int:
    """Sous-commande ``renew``."""
    try:
        config = load_config(args.config)
    except PkiError as error:
        logger.log_error(str(error))
        return 1
    executor = executor or LinuxCommandExecutor(dry_run=args.dry_run)
    return _code(renew(config, executor, logger, dry_run=args.dry_run))


def _parser() -> argparse.ArgumentParser:
    """Construit l'analyseur."""
    parser = argparse.ArgumentParser(
        prog="linuxtools-pki", description="Contrôle et obtention de certificats X.509."
    )
    verbs = parser.add_subparsers(dest="verb", required=True)
    verb = verbs.add_parser(
        "check",
        help="juger un certificat : nom, autorité, usage, dates",
        description="La révocation n'est pas contrôlée.",
    )
    source = verb.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="certificat PEM, puis intermédiaires")
    source.add_argument(
        "--connect",
        type=_endpoint,
        metavar="HÔTE:PORT",
        help="certificat présenté par ce service",
    )
    verb.add_argument("--name", required=True, help="nom attendu")
    verb.add_argument("--usage", required=True, choices=[item.value for item in Usage])
    authority = verb.add_mutually_exclusive_group(required=True)
    authority.add_argument(
        "--public", action="store_true", help="autorités publiques de la machine"
    )
    authority.add_argument("--root", type=Path, help="racine de la CA privée")
    verb.set_defaults(run=_check)
    enrolment = verbs.add_parser(
        "enroll", help="obtenir et déposer le premier certificat d'un composant"
    )
    renewal = verbs.add_parser(
        "renew", help="renouveler le certificat d'un composant entré dans sa marge"
    )
    for sub, run in ((enrolment, _enroll), (renewal, _renew)):
        sub.add_argument(
            "config", type=Path, metavar="CONFIG", help="TOML du composant"
        )
        add_dry_run_argument(sub)
        sub.set_defaults(run=run)
    enrolment.add_argument(
        "--token-file",
        required=True,
        metavar="F|-",
        help="fichier du jeton, ou « - » pour l'entrée standard",
    )
    enrolment.add_argument(
        "--replace", action="store_true", help="remplacer la paire en place"
    )
    return parser


def _expires(moment: datetime | None) -> str:
    return f"expire le {moment:%Y-%m-%d %H:%M} UTC"


def _report(name: str, verdict: Verdict) -> None:
    """Écrit le verdict sur la sortie standard."""
    if verdict.accepted:
        sys.stdout.write(
            f"accepté : {name}, série {verdict.serial}, {_expires(verdict.expires)}\n"
        )
        return
    for refusal in verdict.refusals:
        sys.stdout.write(
            f"refusé : {refusal.cause} (attendu : {refusal.expected} ; "
            f"trouvé : {refusal.found})\n"
        )
    if verdict.serial is not None:
        sys.stdout.write(f"série {verdict.serial}, {_expires(verdict.expires)}\n")


def _inputs(
    args: argparse.Namespace, executor: CommandExecutor | None
) -> tuple[Expected, bytes]:
    """Construit l'attendu, puis lit le certificat dans le fichier ou au service.

    Raises:
        ValueError: Nom, hôte ou port invalide.
        PkiError: Autorité inutilisable ou service sans certificat.
        OSError: Fichier illisible.
    """
    authority = Authority.public() if args.public else Authority.private(args.root)
    expected = Expected(args.name, Usage(args.usage), authority)
    if args.connect:
        host, port = args.connect
        pem = fetch_presented(
            host,
            port,
            server_name=expected.name,
            executor=executor or LinuxCommandExecutor(),
        )
    else:
        with args.file.open("rb") as stream:
            pem = stream.read(MAX_PEM_BYTES + 1)
    return expected, pem


def main(
    argv: Sequence[str] | None = None, executor: CommandExecutor | None = None
) -> int:
    """Point d'entrée de ``linuxtools-pki``.

    Args:
        argv: Arguments ; ``sys.argv[1:]`` par défaut.
        executor: Lance ``openssl``, ``step`` et la commande de rechargement ; par
            défaut sans journal, un service mTLS y écrirait une fausse erreur, et en
            simulation si ``--dry-run``.

    Returns:
        Le code de retour de la sous-commande (voir la docstring du module).
    """
    arguments = sys.argv[1:] if argv is None else list(argv)
    # Avant ``argparse`` et toute lecture : leurs messages citent l'argument fautif.
    if any(_JWT_ARGUMENT.search(argument) for argument in arguments):
        StderrLogger().log_error(
            "jeton interdit en argument : le donner par --token-file, dans un fichier "
            "ou sur l'entrée standard (« - »)"
        )
        return 2
    try:
        args = _parser().parse_args(arguments)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    command: Callable[..., int] = args.run
    return command(args, executor, StderrLogger())
