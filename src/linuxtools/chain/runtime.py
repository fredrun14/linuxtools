"""Runtime d'une chaîne de services systemd (stdlib seule, hors venv).

Ce fichier est copié tel quel sur la cible, puis lancé par
``/usr/bin/python3 -I`` : AUCUN import de ``linuxtools`` ni de tiers. Il lance
chaque étape par ``systemctl start``, classe son issue et notifie les échecs.
Syntaxe compatible Python 3.11.
"""

# stdlib uniquement : voir la docstring du module.
from __future__ import annotations

import enum
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

SYSTEMCTL = "/usr/bin/systemctl"
BUSCTL = "/usr/bin/busctl"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
UNIT_RE = re.compile(r"[A-Za-z0-9._-]+\.service")  # sans % $ \ @ espace

_WORD_RE = re.compile(r"[a-z-]+")
_NUMBER_RE = re.compile(r"[0-9]+")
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
    result = ctx.run(_systemctl("show", "-p", prop, "--value", unit, user=user))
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
    started = ctx.run(_systemctl("start", unit, user=user))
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
    for unit, nothing_exit in steps:
        try:
            outcome, message = classify_step(ctx, unit, nothing_exit, user=user)
        except OSError:
            _log(f"chain={name} erreur interne : systemctl inutilisable")
            notify(f"chaîne {name} : erreur interne (systemctl inutilisable)")
            return 2
        _log(f"chain={name} step={unit} issue={outcome.value} {message}")
        if outcome is StepOutcome.NOTHING:
            break
        if outcome is StepOutcome.FAILURE:
            failed.append(unit)
            if policy == "stop":
                break
    if failed:
        notify(f"chaîne {name} : échec de {', '.join(failed)}")
        return 1
    return 0
