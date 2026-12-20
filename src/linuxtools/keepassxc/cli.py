"""CLI ``linuxtools-keepassxc`` : add, mkdir, update, clip, pipe, ssh-add, init.

Équivalent : ``python -m linuxtools.keepassxc``.

``init`` crée la base dédiée ; ``--generate-key-file`` et ``--generate-password``
génèrent les fichiers ``key_file`` et ``password_file`` configurés (jamais écrasés ;
rappel de sauvegarde sur stderr, stdout = chemin de la base seul).

Aucune sous-commande n'écrit un secret sur stdout ; le journal va sur stderr.
``askpass`` (entry point ``linuxtools-keepassxc-askpass``) est l'aide de
``ssh-add`` : elle seule écrit une phrase secrète sur stdout, lu par ``ssh-add``.

Codes de retour : 0 succès ; 1 erreur (``ApplicationError``, ``OSError``) ;
2 usage (argparse, ``ValueError``) ; code de la commande lancée pour ``pipe`` et
``ssh-add`` ; 128 + numéro du signal reçu pendant ``clip`` : 130 SIGINT, 129 SIGHUP, 143
SIGTERM (presse-papiers effacé ; le premier signal reçu fixe le code).
"""

import argparse
import contextlib
import getpass
import os
import signal
import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from types import FrameType

from linuxtools.errors.exceptions import ApplicationError
from linuxtools.keepassxc.client import (
    ASKPASS_MAX_BYTES,
    SSH_KEY_ATTRIBUTE,
    SSH_KEY_KIND,
    KeePassXC,
    ssh_key_attachments,
)
from linuxtools.keepassxc.config import KeePassXCConfig, load_config
from linuxtools.keepassxc.models import EntryQuery, NewEntry
from linuxtools.logging.base import Logger
from linuxtools.logging.stderr_logger import StderrLogger

_EXIT_USAGE = 2


class _Terminated(Exception):  # noqa: N818 - signal, pas une erreur
    """Levée (lecture du secret, attente, après l'effacement) sur signal reçu.

    ``args[0]`` : numéro du premier signal reçu (code de retour 128 + numéro).
    """


class _Interruption:
    """Note SIGINT, SIGHUP et SIGTERM ; ne lève ``_Terminated`` que dans ``waiting``.

    Le masque de signaux n'est jamais modifié : il serait hérité par
    ``wl-copy`` et ses enfants.
    """

    def __init__(self) -> None:
        self.received = 0  # numéro du premier signal reçu (0 : aucun)
        self._waiting = False

    def handler(self, signum: int, _frame: FrameType | None) -> None:
        """Gestionnaire : note le premier signal, n'interrompt que ``waiting``."""
        self.received = self.received or signum
        if self._waiting:
            self._waiting = False  # un seul _Terminated par attente
            raise _Terminated(self.received)

    @contextlib.contextmanager
    def waiting(self) -> Iterator[None]:
        """Rend les signaux notés interrupteurs (lecture du secret, attente)."""
        self._waiting = True
        try:
            # Signal déjà reçu : rien à lire, ou attente écourtée (effacement)
            if self.received:
                raise _Terminated(self.received)
            yield
        finally:
            self._waiting = False


def _query(tokens: Sequence[str]) -> EntryQuery:
    """Construit la requête : ``NOM=VALEUR`` = attribut, le reste = mot unique.

    Raises:
        ValueError: plus d'un mot, ou requête invalide.
    """
    words = [token for token in tokens if "=" not in token]
    if len(words) > 1:
        msg = "requête : un seul mot attendu (et des NOM=VALEUR)"
        raise ValueError(msg)
    attributes = dict(_attribute(token) for token in tokens if "=" in token)
    return EntryQuery(word=words[0] if words else None, attributes=attributes)


def _attribute(text: str) -> tuple[str, str]:
    """Analyse ``NOM=VALEUR`` (option ``--attr``)."""
    name, separator, value = text.partition("=")
    if not separator:
        msg = f"attribut « {name} » : NOM=VALEUR attendu"
        raise argparse.ArgumentTypeError(msg)
    return name, value


def _read_secret() -> str:
    """Lit le secret sur stdin, ou par ``getpass`` si c'est un terminal.

    Raises:
        ValueError: secret non UTF-8 (le contenu n'est jamais cité).
    """
    if sys.stdin.isatty():
        return getpass.getpass("Secret : ")
    try:
        return sys.stdin.buffer.read().decode("utf-8").rstrip("\r\n")
    except UnicodeDecodeError:
        msg = "secret illisible (UTF-8 attendu)"
        raise ValueError(msg) from None


def _base_password(config: KeePassXCConfig, *, confirm: bool = False) -> str | None:
    """Demande le mot de passe de la base si rien ne le fournit.

    Rien n'est demandé si ``password_file`` est configuré ou si stdin n'est pas
    un terminal ; une saisie vide équivaut à « aucun mot de passe » (base à
    fichier-clé seul).

    Raises:
        ValueError: confirmation différente de la saisie.
    """
    if config.password_file is not None or not sys.stdin.isatty():
        return None
    password = getpass.getpass("Mot de passe de la base : ")
    if confirm and getpass.getpass("Confirmation : ") != password:
        msg = "confirmation différente de la saisie"
        raise ValueError(msg)
    return password or None


def _add(args: argparse.Namespace, client: KeePassXC) -> int:
    *folder, label = args.entry.split("/")
    attributes = dict(args.attr)
    attachments: dict[str, bytes] = {}
    if args.attach_key is not None:
        # Clé lue et contrôlée avant toute saisie ; le secret est sa phrase
        attachments = ssh_key_attachments(args.attach_key)
        attributes[SSH_KEY_ATTRIBUTE] = SSH_KEY_KIND
    secret = None if args.generate else _read_secret()
    # Défaut de longueur porté par NewEntry : transmise seulement si donnée
    options = {} if args.length is None else {"length": args.length}
    client.add(
        NewEntry(
            folder=tuple(folder),
            label=label,
            username=args.user,
            attributes=attributes,
            secret=secret,
            attachments=attachments,
            **options,
        )
    )
    return 0


def _mkdir(args: argparse.Namespace, client: KeePassXC) -> int:
    client.mkdir(tuple(args.folder.split("/")))
    return 0


def _update(args: argparse.Namespace, client: KeePassXC) -> int:
    query = _query(args.query)
    client.update_secret(query, _read_secret())
    return 0


def _clip(args: argparse.Namespace, client: KeePassXC) -> int:
    # SIGINT, SIGHUP (terminal fermé) et SIGTERM n'interrompent que la lecture
    # du secret (rien n'est copié) et l'attente : copie et effacement ne le sont
    # jamais. Un signal reçu ailleurs rend 128 + numéro une fois l'effacement fait.
    signals = _Interruption()
    with contextlib.ExitStack() as restore:
        # SIGINT d'abord : un Ctrl-C pendant la pose des suivants est alors noté,
        # sans KeyboardInterrupt qui les laisserait non restaurés
        for signum in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            # Restauré à la sortie, même si la pose du suivant échoue
            restore.callback(
                signal.signal, signum, signal.signal(signum, signals.handler)
            )
        client.copy_to_clipboard(
            _query(args.query), args.delay, waiting=signals.waiting
        )
        if signals.received:
            raise _Terminated(signals.received)
    return 0


def _pipe(args: argparse.Namespace, client: KeePassXC) -> int:
    return client.pipe_secret(_query(args.query), args.command)


def _ssh_add(args: argparse.Namespace, client: KeePassXC) -> int:
    return client.ssh_add(_query(args.query), lifetime=args.lifetime)


_VERBS: dict[str, Callable[[argparse.Namespace, KeePassXC], int]] = {
    "add": _add,
    "mkdir": _mkdir,
    "update": _update,
    "clip": _clip,
    "pipe": _pipe,
    "ssh-add": _ssh_add,
}


def _parser() -> argparse.ArgumentParser:
    """Construit l'analyseur (sans lire la configuration)."""
    parser = argparse.ArgumentParser(
        prog="linuxtools-keepassxc",
        description="Base KeePassXC dédiée aux scripts. Le secret ne sort jamais "
        "sur stdout ; il est lu sur stdin (ou par getpass), jamais en option.",
    )
    verbs = parser.add_subparsers(dest="verb", required=True)
    add = verbs.add_parser("add", help="inscrire une entrée (secret sur stdin)")
    add.add_argument("entry", metavar="[DOSSIER/…/]LIBELLÉ")
    add.add_argument("--user", required=True)
    add.add_argument("--attr", type=_attribute, action="append", default=[])
    add.add_argument("--generate", action="store_true", help="générer le secret")
    add.add_argument("--length", type=int, help="longueur générée (avec --generate)")
    add.add_argument(
        "--attach-key",
        type=Path,
        metavar="CHEMIN",
        help="joindre cette clé SSH privée (secret = sa phrase, ou --generate)",
    )
    verbs.add_parser("mkdir", help="créer un dossier (et ses niveaux)").add_argument(
        "folder", metavar="DOSSIER[/…]"
    )
    verbs.add_parser("update", help="remplacer le secret (stdin)").add_argument(
        "query", nargs="+", metavar="REQUÊTE"
    )
    clip = verbs.add_parser("clip", help="copier le secret, puis l'effacer")
    clip.add_argument("--delay", type=int, help="secondes avant effacement")
    clip.add_argument("query", nargs="+", metavar="REQUÊTE")
    verbs.add_parser(
        "pipe", help="écrire le secret sur le stdin de COMMANDE : pipe REQUÊTE -- CMD"
    ).add_argument("query", nargs="+", metavar="REQUÊTE")
    ssh_add = verbs.add_parser("ssh-add", help="restituer la clé SSH à l'agent")
    ssh_add.add_argument("--lifetime", type=int, help="durée dans l'agent (s)")
    ssh_add.add_argument("query", nargs="+", metavar="REQUÊTE")
    init = verbs.add_parser("init", help="créer la base dédiée (refuse d'écraser)")
    init.add_argument(
        "--generate-key-file",
        action="store_true",
        help="générer le fichier-clé configuré (key_file)",
    )
    init.add_argument(
        "--generate-password",
        action="store_true",
        help="générer le mot de passe configuré (password_file)",
    )
    return parser


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    """Analyse ``argv`` ; pour ``pipe``, coupe la commande au premier ``--``.

    Returns:
        Les arguments ; ``command`` porte la commande de ``pipe`` (sinon vide).
    """
    arguments = list(argv)
    command: list[str] = []
    if arguments[:1] == ["pipe"] and "--" in arguments:
        cut = arguments.index("--")
        arguments, command = arguments[:cut], arguments[cut + 1 :]
    parser = _parser()
    args = parser.parse_args(arguments)
    args.command = command
    if args.verb == "pipe" and not command:
        parser.error("pipe : « -- COMMANDE… » requis")
    if args.verb == "add" and args.length is not None and not args.generate:
        parser.error("--length n'a de sens qu'avec --generate")
    return args


def _init(logger: Logger, args: argparse.Namespace) -> int:
    generated = {
        "key_file": args.generate_key_file,
        "password_file": args.generate_password,
    }
    config = load_config(
        database_must_exist=False,
        absent_ok=frozenset(name for name, wanted in generated.items() if wanted),
    )
    # Mot de passe généré : aucune saisie au terminal
    password = None if args.generate_password else _base_password(config, confirm=True)
    KeePassXC.create(
        config,
        logger,
        password=password,
        generate_key_file=args.generate_key_file,
        generate_password=args.generate_password,
    )
    if args.generate_key_file:
        logger.log_warning(
            f"{config.key_file} : fichier-clé irremplaçable — sans lui la base "
            "est perdue, sauvegardez-le hors du nœud"
        )
    if args.generate_password:
        logger.log_warning(
            f"{config.password_file} : mot de passe généré — "
            "sauvegardez-le hors du nœud"
        )
    sys.stdout.write(f"{config.database}\n")
    return 0


def askpass() -> int:
    """Aide ``linuxtools-keepassxc-askpass`` : rend à ``ssh-add`` sa phrase secrète.

    Lancée par ``ssh-add`` (``SSH_ASKPASS``), elle copie au plus 1023 octets du
    tube hérité ``$LINUXTOOLS_ASKPASS_FD`` sur stdout, lu par ``ssh-add``.

    Returns:
        0 ; 1 si la variable est absente, invalide, ou le tube illisible.
    """
    try:
        phrase = os.read(int(os.environ["LINUXTOOLS_ASKPASS_FD"]), ASKPASS_MAX_BYTES)
    except (KeyError, ValueError, OSError):
        sys.stderr.write("askpass : LINUXTOOLS_ASKPASS_FD absent ou invalide\n")
        return 1
    sys.stdout.buffer.write(phrase)
    return 0


def main(argv: Sequence[str] | None = None, client: KeePassXC | None = None) -> int:
    """Point d'entrée : analyse, délègue au client, traduit les erreurs en code.

    Args:
        argv: arguments ; ``sys.argv[1:]`` par défaut.
        client: client à utiliser ; à défaut, construit après l'analyse depuis
            la configuration (``--help`` n'en demande pas).

    Returns:
        Le code de retour (voir le module).
    """
    logger = StderrLogger()
    try:
        args = _parse(sys.argv[1:] if argv is None else argv)
    except SystemExit as exc:  # argparse : usage (2) ou --help (0)
        return int(exc.code or 0)
    try:
        if args.verb == "init":
            return _init(logger, args)
        if client is None:
            config = load_config()
            client = KeePassXC(config, logger, password=_base_password(config))
        return _VERBS[args.verb](args, client)
    except _Terminated as exc:
        return 128 + int(exc.args[0])
    except ValueError as exc:
        logger.log_error(str(exc))
        return _EXIT_USAGE
    except (ApplicationError, OSError) as exc:
        logger.log_error(str(exc))
        return 1
