"""Runtime d'une chaîne de services systemd (stdlib seule, hors venv).

Ce fichier est copié tel quel sur la cible, puis lancé par
``/usr/bin/python3 -I`` : AUCUN import de ``linuxtools`` ni de tiers. Il lance
chaque étape par ``systemctl start``, classe son issue et notifie les échecs.
Syntaxe compatible Python 3.11.
"""

# stdlib uniquement : voir la docstring du module.
from __future__ import annotations

import argparse
import enum
import json
import os
import re
import socket
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

SYSTEMCTL = "/usr/bin/systemctl"
BUSCTL = "/usr/bin/busctl"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
UNIT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.service")  # sans % $ \ @ espace

URL_RE = re.compile(r"https?://[A-Za-z0-9.:/_-]+")
TOKEN_ENV_RE = re.compile(r"[A-Z][A-Z0-9_]*")
SAFE_PATH_RE = re.compile(r"/[A-Za-z0-9/._-]+")  # chemin absolu sûr
MAX_EXIT_CODE = 255

_WORD_RE = re.compile(r"[a-z-]+")
_NUMBER_RE = re.compile(r"[0-9]+")
_GOTIFY_PRIORITY = 8  # identique à GotifyNotifier (Urgency.CRITICAL)
_GOTIFY_TIMEOUT_S = 10
_BUSY_STATES = frozenset({"active", "activating", "deactivating", "reloading"})
_HOST_FILTER_RE = re.compile(r"[^A-Za-z0-9.-]")
# Gabarits de notification : uniquement des noms validés, des entiers et des
# valeurs filtrées ; jamais d'extrait de journal (Q-10).
TEMPLATES = {
    "failure": (
        "chaîne {name} : échec de {steps} ; suite {suite} ; hôte {host} ; "
        "journal : {journal}"
    ),
    "internal": (
        "chaîne {name} : erreur interne (systemctl inutilisable) ; hôte {host} ; "
        "journal : {journal}"
    ),
}
_NOT_CHAINABLE = "étape non chaînable"
_UNEXPECTED = "sortie systemctl inattendue"


class StepOutcome(enum.Enum):
    """Issue d'une étape."""

    SUCCESS = "success"
    NOTHING = "nothing"
    FAILURE = "failure"


@dataclass(frozen=True)
class Ctx:
    """Dépendances du runtime (injectées pour les tests)."""

    run: Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
    environ: Mapping[str, str]
    hostname: str
    urlopen: Callable[..., object]


def _systemctl(*args: str, user: bool) -> list[str]:
    """Construit un argv ``systemctl`` (chemin absolu, option ``--user`` éventuelle)."""
    return [SYSTEMCTL, *(["--user"] if user else []), *args]


def _show(
    ctx: Ctx, unit: str, prop: str, pattern: re.Pattern[str], *, user: bool
) -> str | None:
    """Lit une propriété d'unité ; None si la sortie n'a pas la forme attendue."""
    result = ctx.run(_systemctl("show", "-p", prop, "--value", "--", unit, user=user))
    value = result.stdout.strip()
    if result.returncode != 0 or not pattern.fullmatch(value):
        return None
    return value


def classify_step(
    ctx: Ctx, unit: str, nothing_exit: int | None, *, user: bool
) -> tuple[StepOutcome, str]:
    """Démarre l'étape et rend son issue et un message court (Result, code).

    Toute sortie inattendue de ``systemctl`` donne un échec (échec fermé).

    Args:
        ctx: Dépendances du runtime.
        unit: Nom de l'unité de l'étape (motif ``UNIT_RE``).
        nothing_exit: Code de sortie signifiant « rien à faire », ou None.
        user: Interroge le gestionnaire utilisateur (``--user``).

    Returns:
        L'issue de l'étape et un message court sans secret.
    """
    kind = _show(ctx, unit, "Type", _WORD_RE, user=user)
    remain = _show(ctx, unit, "RemainAfterExit", _WORD_RE, user=user)
    before = _show(ctx, unit, "ExecMainExitTimestampMonotonic", _NUMBER_RE, user=user)
    if kind is None or remain is None or before is None:
        return StepOutcome.FAILURE, _UNEXPECTED
    if kind != "oneshot" or remain == "yes":
        return StepOutcome.FAILURE, _NOT_CHAINABLE
    started = ctx.run(_systemctl("start", "--", unit, user=user))
    result = _show(ctx, unit, "Result", _WORD_RE, user=user) or "unknown"
    if started.returncode != 0:
        return StepOutcome.FAILURE, result
    status = _show(ctx, unit, "ExecMainStatus", _NUMBER_RE, user=user)
    after = _show(ctx, unit, "ExecMainExitTimestampMonotonic", _NUMBER_RE, user=user)
    if status is None or after is None:
        return StepOutcome.FAILURE, _UNEXPECTED
    if after != before and nothing_exit is not None and int(status) == nothing_exit:
        return StepOutcome.NOTHING, f"rien à faire (code {status})"
    return StepOutcome.SUCCESS, result


def default_run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Lance un argv sans shell et rend le résultat (sorties capturées).

    Args:
        argv: Commande et arguments (chemin absolu en tête).

    Returns:
        Le processus terminé.

    Raises:
        OSError: Si le programme est introuvable ou non exécutable.
    """
    # S603 : argv en liste, sans shell, binaire en chemin absolu (jamais de $PATH).
    return subprocess.run(  # noqa: S603
        list(argv),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        check=False,
    )


def _log(line: str) -> None:
    """Écrit une ligne sur stderr (capturée par le journal systemd)."""
    print(line, file=sys.stderr)  # noqa: T201 (sortie voulue : journal systemd)


def _text(
    ctx: Ctx, key: str, name: str, extra: Mapping[str, str], *, user: bool
) -> str:
    """Rend un gabarit de notification (hôte filtré, commande journalctl)."""
    journal = f"journalctl {'--user ' if user else ''}-u {name}-chain-run.service"
    host = _HOST_FILTER_RE.sub("", ctx.hostname)
    return TEMPLATES[key].format(name=name, host=host, journal=journal, **extra)


def run_chain(  # noqa: PLR0913 (signature décidée par le plan)
    ctx: Ctx,
    name: str,
    policy: str,
    steps: Sequence[tuple[str, int | None]],
    notify: Callable[[str], None],
    *,
    user: bool,
) -> int:
    """Exécute les étapes dans l'ordre ; rend 0, 1 (échec) ou 2 (erreur interne).

    Args:
        ctx: Dépendances du runtime.
        name: Nom de la chaîne.
        policy: ``"stop"`` (arrêt au premier échec) ou ``"continue"``.
        steps: Couples (unité, code « rien à faire » ou None), dans l'ordre.
        notify: Envoie le texte de la notification d'échec (une fois au plus).
        user: Pilote le gestionnaire utilisateur (``--user``).

    Returns:
        0 si tout va bien ou si « rien à faire », 1 si une étape a échoué,
        2 en cas d'erreur interne (``systemctl`` introuvable).
    """
    failed: list[str] = []
    suite = "exécutée"
    for index, (unit, nothing_exit) in enumerate(steps):
        try:
            outcome, message = classify_step(ctx, unit, nothing_exit, user=user)
        except OSError:
            _log(f"chain={name} erreur interne : systemctl inutilisable")
            notify(_text(ctx, "internal", name, {}, user=user))
            return 2
        _log(f"chain={name} step={unit} issue={outcome.value} {message}")
        if outcome is StepOutcome.NOTHING:
            break
        if outcome is StepOutcome.FAILURE:
            failed.append(unit)
            if policy == "stop":
                if index < len(steps) - 1:
                    suite = "sautée"
                break
    if failed:
        notify(
            _text(
                ctx,
                "failure",
                name,
                {"steps": ", ".join(failed), "suite": suite},
                user=user,
            )
        )
        return 1
    return 0


def trigger(ctx: Ctx, name: str, notify: Callable[[str], None], *, user: bool) -> int:
    """Démarre le run, ou saute et notifie s'il est déjà en cours (F-14).

    Un état illisible est traité comme un échec : on ne démarre rien, pour ne
    jamais risquer une double exécution.

    Args:
        ctx: Dépendances du runtime.
        name: Nom de la chaîne (motif ``NAME_RE``).
        notify: Envoie le texte d'une notification.
        user: Pilote le gestionnaire utilisateur (``--user``).

    Returns:
        0 si le run est démarré ou sauté, 1 si son état est illisible,
        2 en cas d'erreur interne (``systemctl`` introuvable).
    """
    run_unit = f"{name}-chain-run.service"
    try:
        state = _show(ctx, run_unit, "ActiveState", _WORD_RE, user=user)
        if state is None:
            _log(f"chain={name} déclenchement refusé : {_UNEXPECTED}")
            notify(f"chaîne {name} : déclenchement refusé ({_UNEXPECTED})")
            return 1
        if state in _BUSY_STATES:
            _log(f"chain={name} déclenchement sauté : run en cours ({state})")
            notify("déclenchement sauté : chaîne encore en cours")
            return 0
        started = ctx.run(_systemctl("start", "--no-block", "--", run_unit, user=user))
        if started.returncode != 0:
            _log(f"chain={name} démarrage du run refusé par systemctl")
            notify(f"chaîne {name} : démarrage du run refusé")
            return 1
    except OSError:
        _log(f"chain={name} erreur interne : systemctl inutilisable")
        notify(f"chaîne {name} : erreur interne (systemctl inutilisable)")
        return 2
    return 0


def notify_gotify(ctx: Ctx, url: str, token_env: str, title: str, message: str) -> None:
    """Envoie la notification Gotify (priorité 8, timeout 10 s).

    Le jeton est lu dans ``ctx.environ[token_env]`` et ne sort que dans
    l'en-tête HTTP : jamais en argv, jamais dans une ligne de journal. Toute
    erreur donne une ligne stderr à texte fixe (jamais le détail de l'exception).

    Args:
        ctx: Dépendances du runtime.
        url: URL de base du serveur Gotify (http ou https).
        token_env: Nom de la variable d'environnement portant le jeton.
        title: Titre de la notification.
        message: Corps de la notification.
    """
    token = ctx.environ.get(token_env)
    if not token:
        _log(f"notification Gotify impossible : variable {token_env} absente")
        return
    if not url.startswith(("http://", "https://")):
        _log("notification Gotify impossible : URL Gotify invalide")
        return
    payload = json.dumps(
        {"title": title, "message": message, "priority": _GOTIFY_PRIORITY}
    ).encode("utf-8")
    # URL validée http(s) ci-dessus et par argparse.
    request = urllib.request.Request(  # noqa: S310
        url=f"{url.rstrip('/')}/message",
        data=payload,
        headers={"Content-Type": "application/json", "X-Gotify-Key": token},
        method="POST",
    )
    try:
        opened: Any = ctx.urlopen(request, timeout=_GOTIFY_TIMEOUT_S)
        with opened as response:
            status = response.status
    except (OSError, ValueError):  # URLError et HTTPError sont des OSError
        status = 0
    if status != 200:  # noqa: PLR2004 (HTTP 200, comme GotifyNotifier)
        _log("notification Gotify échouée (réseau ou réponse refusée)")


def _desktop_argv(title: str, message: str) -> list[str]:
    """Construit l'appel ``busctl --user ... Notify`` (urgence critique)."""
    return [
        BUSCTL,
        "--user",
        "call",
        "org.freedesktop.Notifications",
        "/org/freedesktop/Notifications",
        "org.freedesktop.Notifications",
        "Notify",
        "susssasa{sv}i",
        "linuxtools-chain",
        "0",  # nouvelle notification
        "dialog-error",
        title,
        message,
        "0",  # aucune action
        "1",  # un seul hint ...
        "urgency",
        "y",
        "2",  # ... d'urgence critique
        "0",  # expire = 0 : reste affichée jusqu'à lecture
    ]


def notify_desktop(ctx: Ctx, title: str, message: str) -> None:
    """Notification bureau par ``busctl --user ... Notify``.

    Args:
        ctx: Dépendances du runtime.
        title: Titre de la notification.
        message: Corps de la notification.
    """
    try:
        result = ctx.run(_desktop_argv(title, message))
        failed = result.returncode != 0
    except OSError:
        failed = True
    if failed:
        _log("notification bureau impossible (busctl ou bus de session indisponible)")


def default_ctx() -> Ctx:
    """Contexte réel : processus, environnement, nom d'hôte et HTTP du système."""
    return Ctx(
        run=default_run,
        environ=os.environ,
        hostname=socket.gethostname(),
        urlopen=urllib.request.urlopen,
    )


def _pattern_type(pattern: re.Pattern[str], label: str) -> Callable[[str], str]:
    """Fabrique un ``type=`` argparse qui exige que tout l'argument suive un motif."""

    def check(value: str) -> str:
        if not pattern.fullmatch(value):
            msg = f"{label} invalide"
            raise argparse.ArgumentTypeError(msg)
        return value

    return check


def _step_arg(value: str) -> tuple[str, int | None]:
    """Analyse ``<unité>[=<code>]`` (unité au motif ``UNIT_RE``, code 1-255)."""
    unit, separator, code = value.partition("=")
    if not UNIT_RE.fullmatch(unit):
        msg = "unité invalide"
        raise argparse.ArgumentTypeError(msg)
    if not separator:
        return unit, None
    if not (code.isascii() and code.isdigit() and 1 <= int(code) <= MAX_EXIT_CODE):
        msg = "code de sortie invalide (entier de 1 à 255)"
        raise argparse.ArgumentTypeError(msg)
    return unit, int(code)


def _build_parser() -> argparse.ArgumentParser:
    """Construit l'analyseur : sous-commandes ``run`` et ``trigger``."""
    parser = argparse.ArgumentParser(prog="runtime")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "trigger"):
        sub = commands.add_parser(command)
        sub.add_argument("name", type=_pattern_type(NAME_RE, "nom de chaîne"))
        sub.add_argument("--user", action="store_true")
        channel = sub.add_mutually_exclusive_group(required=True)
        channel.add_argument("--gotify", type=_pattern_type(URL_RE, "URL"))
        channel.add_argument("--desktop", action="store_true")
        sub.add_argument(
            "--token-env", type=_pattern_type(TOKEN_ENV_RE, "nom de variable")
        )
        if command == "run":
            sub.add_argument("--policy", choices=("stop", "continue"), required=True)
            sub.add_argument("--step", action="append", type=_step_arg, required=True)
    return parser


def _safe(notify: Callable[[str], None]) -> Callable[[str], None]:
    """Protège l'appelant d'un notifieur qui lève : ligne stderr fixe, rien d'autre."""

    def guarded(text: str) -> None:
        try:
            notify(text)
        except Exception:  # noqa: BLE001 (une notification ne casse jamais la chaîne)
            _log("notification abandonnée (erreur interne du notifieur)")

    return guarded


def _gotify_notify(ctx: Ctx, args: argparse.Namespace) -> Callable[[str], None]:
    """Notifieur Gotify de la chaîne."""
    return lambda text: notify_gotify(
        ctx, args.gotify, args.token_env, f"chaîne {args.name}", text
    )


def _desktop_notify(ctx: Ctx, args: argparse.Namespace) -> Callable[[str], None]:
    """Notifieur bureau de la chaîne."""
    return lambda text: notify_desktop(ctx, f"chaîne {args.name}", text)


# Canaux : table fermée ; un troisième canal = une entrée et un ADR.
CHANNELS: dict[str, Callable[[Ctx, argparse.Namespace], Callable[[str], None]]] = {
    "gotify": _gotify_notify,
    "desktop": _desktop_notify,
}


def _readable_channel(argv: Sequence[str]) -> argparse.Namespace | None:
    """Lit le canal dans un argv invalide, sans rien exiger d'autre.

    Seuls un ``--desktop`` ou un couple ``--gotify`` / ``--token-env`` aux
    motifs valides sont retenus (formes ``--opt valeur`` et ``--opt=valeur``).

    Returns:
        Un espace de noms (``name``, ``gotify``, ``token_env``), ou None si le
        canal est absent, ambigu ou invalide : la notification est alors
        impossible et la limite assumée (erreur sur stderr, code 2).
    """
    gotify: list[str] = []
    token_env: list[str] = []
    desktop = False
    tokens = list(argv)
    for index, token in enumerate(tokens):
        option, equal, inline = token.partition("=")
        following = tokens[index + 1 : index + 2]
        value = inline if equal else (following[0] if following else "")
        if option == "--desktop" and not equal:
            desktop = True
        elif option == "--gotify":
            gotify.append(value)
        elif option == "--token-env":
            token_env.append(value)
    name = tokens[1] if len(tokens) > 1 and NAME_RE.fullmatch(tokens[1]) else "inconnue"
    if desktop and not gotify and not token_env:
        return argparse.Namespace(name=name, gotify=None, token_env=None)
    if (
        not desktop
        and len(gotify) == 1
        and len(token_env) == 1
        and URL_RE.fullmatch(gotify[0])
        and TOKEN_ENV_RE.fullmatch(token_env[0])
    ):
        return argparse.Namespace(name=name, gotify=gotify[0], token_env=token_env[0])
    return None


def _parse(argv: Sequence[str], ctx: Ctx) -> argparse.Namespace:
    """Analyse l'argv ; sur erreur, notifie si le canal est lisible puis sort (2).

    Un run cassé échouerait sinon en silence (le déclencheur rend 0 en
    ``--no-block``). Limite : sans canal lisible dans l'argv invalide, aucune
    notification n'est possible, seule la ligne d'erreur de stderr reste.

    Raises:
        SystemExit: Code 2 si les arguments sont invalides ; l'aide (code 0)
            n'est jamais notifiée.
    """
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
        if bool(args.gotify) != bool(args.token_env):
            parser.error("--gotify et --token-env vont ensemble")
    except SystemExit as exit_:
        if exit_.code != 2:  # noqa: PLR2004 (code d'erreur d'argparse)
            raise
        channel = _readable_channel(argv)
        if channel is not None:
            _safe(CHANNELS["gotify" if channel.gotify else "desktop"](ctx, channel))(
                "arguments du runtime invalides : voir le journal de la chaîne"
            )
        raise
    return args


def main(argv: Sequence[str], ctx: Ctx | None = None) -> int:
    """Point d'entrée : sous-commandes ``run`` et ``trigger`` (argparse).

    Args:
        argv: Arguments, sans le nom du programme.
        ctx: Dépendances ; le contexte réel si None.

    Returns:
        Le code de sortie de la sous-commande (0, 1 ou 2).

    Raises:
        SystemExit: Code 2 si les arguments sont invalides (argparse), après
            une notification quand le canal est lisible dans l'argv.
    """
    ctx = ctx or default_ctx()
    args = _parse(argv, ctx)
    notify = _safe(CHANNELS["gotify" if args.gotify else "desktop"](ctx, args))
    if args.command == "trigger":
        return trigger(ctx, args.name, notify, user=args.user)
    return run_chain(ctx, args.name, args.policy, args.step, notify, user=args.user)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
