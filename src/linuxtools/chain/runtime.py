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
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

SYSTEMCTL = "/usr/bin/systemctl"
BUSCTL = "/usr/bin/busctl"
JOURNALCTL = "/usr/bin/journalctl"
# Identifiants de message de systemd (constants, vérifiés sur systemd 262).
SKIPPED_MESSAGE_ID = "0e4284a0caca4bfc81c0bb6786972673"  # « Skipped due to … »
JOB_DONE_MESSAGE_ID = "39f53479d3a045ac8e11786248231fbf"  # fin de job
# Suffixe d'argv ``--step <unité>=nothing`` : l'unité porte son ExecCondition=.
NOTHING_MARK = "nothing"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
UNIT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.service")  # sans % $ \ @ espace

URL_RE = re.compile(r"https?://[A-Za-z0-9.:/_-]+")
TOKEN_ENV_RE = re.compile(r"[A-Z][A-Z0-9_]*")
SAFE_PATH_RE = re.compile(r"/[A-Za-z0-9/._-]+")  # chemin absolu sûr

_WORD_RE = re.compile(r"[a-z-]+")
# Curseur de journald : champs hexadécimaux, motif strict avant tout réemploi.
_CURSOR_RE = re.compile(r"-- cursor: ((?:[a-z]=[0-9a-f]+;){5}[a-z]=[0-9a-f]+)")
_JOURNAL_ATTEMPTS = 10
_JOURNAL_DELAY_S = 0.5  # 10 essais, 9 pauses x 0,5 s = attente bornée de 4,5 s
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
    "success": ("chaîne {name} : {count} {steps} ; hôte {host} ; journal : {journal}"),
}
# Niveaux de notification : icône, urgence busctl, expiration (ms), priorité
# Gotify. L'échec reste affiché jusqu'à lecture (expire = 0, priorité 8 comme
# GotifyNotifier avec Urgency.CRITICAL) ; le succès suit le délai du serveur.
LEVELS: dict[str, tuple[str, int, int, int]] = {
    "failure": ("dialog-error", 2, 0, 8),
    "success": ("dialog-information", 1, -1, 5),
}
_NOT_CHAINABLE = "étape non chaînable"
_UNEXPECTED = "sortie systemctl inattendue"
_JOURNAL_UNREADABLE = "journal illisible"
_OUTCOME_UNREADABLE = "issue illisible"
# Champ d'invocation du gestionnaire et filtre de confiance, par scope : seuls
# des champs posés par journald (_PID, _UID) ne sont pas forgeables par l'unité.
_INVOCATION_FIELD = {False: "INVOCATION_ID", True: "USER_INVOCATION_ID"}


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
    sleep: Callable[[float], None]
    uid: int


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


def _journalctl(ctx: Ctx, *args: str, user: bool) -> str | None:
    """Lance ``journalctl`` ; None si le programme ou le journal est inutilisable."""
    try:
        result = ctx.run([JOURNALCTL, *(["--user"] if user else []), *args])
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def journal_cursor(ctx: Ctx, *, user: bool) -> str | None:
    """Lit le curseur de fin du journal, pris avant de démarrer l'étape.

    Args:
        ctx: Dépendances du runtime.
        user: Interroge le journal de l'utilisateur (``--user``).

    Returns:
        Le curseur (motif strict), ou None si le journal est illisible.
    """
    out = _journalctl(ctx, "-n", "0", "--show-cursor", user=user)
    if out is None:
        return None
    for line in out.splitlines():
        found = _CURSOR_RE.fullmatch(line)
        if found:
            return found.group(1)
    return None


def _read_entries(out: str, field: str) -> list[dict[str, object]] | None:
    """Décode les lignes JSON du journal ; None si l'une est invalide.

    Une valeur de ``field`` qui n'est pas une chaîne (tableau d'un champ
    multi-valué, nombre) rend l'issue illisible : jamais d'exception.
    """
    entries: list[dict[str, object]] = []
    for line in out.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            return None
        if not isinstance(entry, dict):
            return None
        if not isinstance(entry.get(field, ""), str):
            return None
        entries.append(entry)
    return entries


def _skipped(entries: list[dict[str, object]], field: str) -> bool | None:
    """Décide du saut dans les entrées ; None tant que la fin de job manque."""
    skipped = {
        e.get(field)
        for e in entries
        if e.get("MESSAGE_ID") == SKIPPED_MESSAGE_ID
        and e.get("UNIT_RESULT") == "exec-condition"
    }
    for entry in entries:
        if entry.get("MESSAGE_ID") == JOB_DONE_MESSAGE_ID:
            invocation = entry.get(field)
            return (
                isinstance(invocation, str)
                and invocation != ""
                and invocation in skipped
            )
    return None


def skipped_by_condition(
    ctx: Ctx, unit: str, cursor: str, *, user: bool
) -> bool | None:
    """Dit si l'invocation qui vient de finir a été sautée par ``ExecCondition=``.

    Lit le journal après ``cursor``, filtré sur des champs de confiance
    (``_PID=1`` en système, ``_UID`` en user), jusqu'à la fin du job ; attente
    bornée de 4,5 s (10 lectures, 9 pauses). La clé est l'invocation de la fin de job.

    Args:
        ctx: Dépendances du runtime.
        unit: Nom de l'unité de l'étape (motif ``UNIT_RE``).
        cursor: Curseur pris avant ``start`` (revalidé par motif).
        user: Interroge le journal de l'utilisateur (``--user``).

    Returns:
        True si saut par condition d'exécution, False sinon (succès franc ou
        ``Condition*=``), None si l'issue est illisible.
    """
    if not _CURSOR_RE.fullmatch(f"-- cursor: {cursor}"):
        return None
    field = _INVOCATION_FIELD[user]
    trusted = (
        [f"USER_UNIT={unit}", f"_UID={ctx.uid}"] if user else [f"UNIT={unit}", "_PID=1"]
    )
    for attempt in range(_JOURNAL_ATTEMPTS):
        if attempt:
            ctx.sleep(_JOURNAL_DELAY_S)
        out = _journalctl(
            ctx,
            f"--after-cursor={cursor}",
            "-o",
            "json",
            f"--output-fields=MESSAGE_ID,{field},UNIT_RESULT,JOB_RESULT",
            *trusted,
            user=user,
        )
        entries = None if out is None else _read_entries(out, field)
        if entries is None:
            return None
        decided = _skipped(entries, field)
        if decided is not None:
            return decided
    return None


def _unchainable(ctx: Ctx, unit: str, *, user: bool) -> str | None:
    """Message de refus si l'unité n'est pas un oneshot chaînable, sinon None."""
    kind = _show(ctx, unit, "Type", _WORD_RE, user=user)
    remain = _show(ctx, unit, "RemainAfterExit", _WORD_RE, user=user)
    if kind is None or remain is None:
        return _UNEXPECTED
    if kind != "oneshot" or remain == "yes":
        return _NOT_CHAINABLE
    return None


def _journal_outcome(
    ctx: Ctx, unit: str, cursor: str, result: str, *, user: bool
) -> tuple[StepOutcome, str]:
    """Issue d'une étape marquée dont le ``start`` a réussi, lue dans le journal."""
    skipped = skipped_by_condition(ctx, unit, cursor, user=user)
    if skipped is None:
        return StepOutcome.FAILURE, _OUTCOME_UNREADABLE
    if skipped:
        return StepOutcome.NOTHING, "rien à faire"
    return StepOutcome.SUCCESS, result


def classify_step(
    ctx: Ctx,
    unit: str,
    nothing_to_do: bool,  # noqa: FBT001 (signature décidée par la conception)
    *,
    user: bool,
) -> tuple[StepOutcome, str]:
    """Démarre l'étape et rend son issue et un message court.

    Toute sortie inattendue de ``systemctl`` ou du journal donne un échec
    (échec fermé) : jamais un « rien à faire » silencieux.

    Args:
        ctx: Dépendances du runtime.
        unit: Nom de l'unité de l'étape (motif ``UNIT_RE``).
        nothing_to_do: L'unité porte un ``ExecCondition=`` (1-254 = rien à
            faire) ; seule une étape marquée est lue dans le journal.
        user: Interroge le gestionnaire utilisateur (``--user``).

    Returns:
        L'issue de l'étape et un message court sans secret.
    """
    cursor = journal_cursor(ctx, user=user) if nothing_to_do else None
    if nothing_to_do and cursor is None:
        return StepOutcome.FAILURE, _JOURNAL_UNREADABLE
    refusal = _unchainable(ctx, unit, user=user)
    if refusal is not None:
        return StepOutcome.FAILURE, refusal
    started = ctx.run(_systemctl("start", "--", unit, user=user))
    result = _show(ctx, unit, "Result", _WORD_RE, user=user) or "unknown"
    if started.returncode != 0:
        return StepOutcome.FAILURE, result
    if cursor is None:
        return StepOutcome.SUCCESS, result
    return _journal_outcome(ctx, unit, cursor, result, user=user)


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
    steps: Sequence[tuple[str, bool]],
    notify: Callable[[str], None],
    *,
    user: bool,
    notify_success: Callable[[str], None] | None = None,
) -> int:
    """Exécute les étapes dans l'ordre ; rend 0, 1 (échec) ou 2 (erreur interne).

    Args:
        ctx: Dépendances du runtime.
        name: Nom de la chaîne.
        policy: ``"stop"`` (arrêt au premier échec) ou ``"continue"``.
        steps: Couples (unité, marquée ``ExecCondition=``), dans l'ordre.
        notify: Envoie le texte de la notification d'échec (une fois au plus).
        user: Pilote le gestionnaire utilisateur (``--user``).
        notify_success: Envoie le texte du succès (une fois, quand toutes les
            étapes sont en ``SUCCESS``) ; None = aucun succès notifié.

    Returns:
        0 si tout va bien ou si « rien à faire », 1 si une étape a échoué,
        2 en cas d'erreur interne (``systemctl`` introuvable).
    """
    failed: list[str] = []
    outcomes: list[StepOutcome] = []
    suite = "exécutée"
    for index, (unit, nothing_to_do) in enumerate(steps):
        try:
            outcome, message = classify_step(ctx, unit, nothing_to_do, user=user)
        except OSError:
            _log(f"chain={name} erreur interne : systemctl inutilisable")
            notify(_text(ctx, "internal", name, {}, user=user))
            return 2
        _log(f"chain={name} step={unit} issue={outcome.value} {message}")
        outcomes.append(outcome)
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
    if notify_success is not None and all(o is StepOutcome.SUCCESS for o in outcomes):
        count = len(steps)
        label = "étape terminée" if count == 1 else "étapes terminées"
        notify_success(
            _text(
                ctx, "success", name, {"count": str(count), "steps": label}, user=user
            )
        )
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


def notify_gotify(  # noqa: PLR0913, PLR0917 (un paramètre par donnée de la notification)
    ctx: Ctx, url: str, token_env: str, title: str, message: str, level: str
) -> None:
    """Envoie la notification Gotify (priorité du niveau, timeout 10 s).

    Le jeton est lu dans ``ctx.environ[token_env]`` et ne sort que dans
    l'en-tête HTTP : jamais en argv, jamais dans une ligne de journal. Toute
    erreur donne une ligne stderr à texte fixe (jamais le détail de l'exception).

    Args:
        ctx: Dépendances du runtime.
        url: URL de base du serveur Gotify (http ou https).
        token_env: Nom de la variable d'environnement portant le jeton.
        title: Titre de la notification.
        message: Corps de la notification.
        level: Clé de ``LEVELS`` (``failure`` ou ``success``) : la priorité.
    """
    token = ctx.environ.get(token_env)
    if not token:
        _log(f"notification Gotify impossible : variable {token_env} absente")
        return
    if not url.startswith(("http://", "https://")):
        _log("notification Gotify impossible : URL Gotify invalide")
        return
    payload = json.dumps(
        {"title": title, "message": message, "priority": LEVELS[level][3]}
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


def _desktop_argv(title: str, message: str, level: str) -> list[str]:
    """Construit l'appel ``busctl --user ... Notify`` (icône, urgence, expiration)."""
    icon, urgency, expire, _priority = LEVELS[level]
    return [
        BUSCTL,
        "--user",
        "--",  # fin des options : l'expiration « -1 » n'est pas une option
        "call",
        "org.freedesktop.Notifications",
        "/org/freedesktop/Notifications",
        "org.freedesktop.Notifications",
        "Notify",
        "susssasa{sv}i",
        "linuxtools-chain",
        "0",  # nouvelle notification
        icon,
        title,
        message,
        "0",  # aucune action
        "1",  # un seul hint ...
        "urgency",
        "y",
        str(urgency),  # ... d'urgence du niveau (2 = critique)
        str(expire),  # 0 : reste affichée jusqu'à lecture ; -1 : délai du serveur
    ]


def notify_desktop(ctx: Ctx, title: str, message: str, level: str) -> None:
    """Notification bureau par ``busctl --user ... Notify``.

    Args:
        ctx: Dépendances du runtime.
        title: Titre de la notification.
        message: Corps de la notification.
        level: Clé de ``LEVELS`` (``failure`` ou ``success``).
    """
    try:
        result = ctx.run(_desktop_argv(title, message, level))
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
        sleep=time.sleep,
        uid=os.getuid(),
    )


def _pattern_type(pattern: re.Pattern[str], label: str) -> Callable[[str], str]:
    """Fabrique un ``type=`` argparse qui exige que tout l'argument suive un motif."""

    def check(value: str) -> str:
        if not pattern.fullmatch(value):
            msg = f"{label} invalide"
            raise argparse.ArgumentTypeError(msg)
        return value

    return check


def _step_arg(value: str) -> tuple[str, bool]:
    """Analyse ``<unité>[=nothing]`` (unité au motif ``UNIT_RE``)."""
    unit, separator, mark = value.partition("=")
    if not UNIT_RE.fullmatch(unit):
        msg = "unité invalide"
        raise argparse.ArgumentTypeError(msg)
    if separator and mark != NOTHING_MARK:
        msg = f"marque invalide ({NOTHING_MARK!r} attendu)"
        raise argparse.ArgumentTypeError(msg)
    return unit, bool(separator)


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
            sub.add_argument("--notify-success", action="store_true")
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


def _gotify_notify(
    ctx: Ctx, args: argparse.Namespace, level: str
) -> Callable[[str], None]:
    """Notifieur Gotify de la chaîne, au niveau donné."""
    return lambda text: notify_gotify(
        ctx, args.gotify, args.token_env, f"chaîne {args.name}", text, level
    )


def _desktop_notify(
    ctx: Ctx, args: argparse.Namespace, level: str
) -> Callable[[str], None]:
    """Notifieur bureau de la chaîne, au niveau donné."""
    return lambda text: notify_desktop(ctx, f"chaîne {args.name}", text, level)


# Canaux : table fermée ; un troisième canal = une entrée et un ADR. Le
# troisième paramètre est la clé de LEVELS (« failure » ou « success »).
CHANNELS: dict[str, Callable[[Ctx, argparse.Namespace, str], Callable[[str], None]]] = {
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
            _safe(
                CHANNELS["gotify" if channel.gotify else "desktop"](
                    ctx, channel, "failure"
                )
            )("arguments du runtime invalides : voir le journal de la chaîne")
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
    channel = CHANNELS["gotify" if args.gotify else "desktop"]
    notify = _safe(channel(ctx, args, "failure"))
    if args.command == "trigger":
        return trigger(ctx, args.name, notify, user=args.user)
    notify_success = (
        _safe(channel(ctx, args, "success")) if args.notify_success else None
    )
    return run_chain(
        ctx,
        args.name,
        args.policy,
        args.step,
        notify,
        user=args.user,
        notify_success=notify_success,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
