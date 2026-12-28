"""Compte rendu de la mise à niveau : issues, rendu et code de sortie."""

# stdlib
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

# local
from linuxtools.devtools.pve.forge import Release
from linuxtools.devtools.pve.node import Installed

_SHORT = 7
# CDC Q-8 : ce que la commande ne fait pas passe par un chantier.
_REFERRAL = (
    "arrêt : si la nouvelle version demande un changement d'unité, de "
    "configuration ou de secret, ouvrir un chantier avant de relancer"
)


class Issue(StrEnum):
    """Ce qu'est devenue une installation."""

    UPGRADED = "à niveau"
    ALREADY_CURRENT = "déjà conforme"
    PLANNED = "à mettre à niveau"
    NOT_PROCESSED = "non traitée"
    ROLLED_BACK = "restaurée"
    ROLLBACK_FAILED = "restauration échouée"


_SUCCESSES = (Issue.UPGRADED, Issue.ALREADY_CURRENT, Issue.PLANNED)


@dataclass(frozen=True, slots=True)
class Outcome:
    """Issue d'une installation et de quoi la justifier.

    ``new_version`` : une version neuve est en cause (``release`` appelé) ;
    faux, un échec ne renvoie pas vers un chantier.
    """

    name: str
    issue: Issue
    before: Installed | None = None
    after: Installed | None = None
    simulated: bool = True
    messages: tuple[str, ...] = ()
    diffs: tuple[str, ...] = ()
    new_version: bool = False


def versions(found: Installed | Release) -> str:
    """Versions de l'outil et de linuxtools, commit court.

    Args:
        found: Version lue dans un venv, ou version publiée.

    Returns:
        Les trois champs sur une ligne.
    """
    linuxtools = found.linuxtools_version or "absent"
    commit = found.commit[:_SHORT] if found.commit else "inconnu"
    return f"{found.version}, linuxtools {linuxtools}, commit {commit}"


def _indent(text: str, margin: str) -> list[str]:
    """Décale chaque ligne d'un texte."""
    return [f"{margin}{line}" for line in text.split("\n")]


def neutralize(line: str) -> str:
    """Remplace les caractères de contrôle venus de pve.

    Args:
        line: Une ligne de texte, sans son retour à la ligne.

    Returns:
        La ligne, chaque caractère non imprimable remplacé par « ? ».
    """
    return "".join(c if c.isprintable() else "?" for c in line)


def _lines(outcome: Outcome) -> list[str]:
    """Lignes d'une installation."""
    lines = [f"{outcome.name} : {outcome.issue}"]
    if outcome.before:
        lines.append(f"  avant : {versions(outcome.before)}")
    if outcome.after:
        lines.append(f"  après : {versions(outcome.after)}")
    if outcome.before and outcome.after:
        gone = sorted(outcome.before.packages - outcome.after.packages)
        if gone:
            lines.append(f"  paquets disparus : {', '.join(gone)}")
    if not outcome.simulated:
        lines.append("  non simulé")
    for message in outcome.messages:
        lines += _indent(message, "  ")
    if outcome.diffs:
        lines.append("  écarts :")
        for diff in outcome.diffs:
            lines += _indent(diff, "    ")
    return lines


def format_report(outcomes: Sequence[Outcome]) -> str:
    """Rend le compte rendu lisible.

    Args:
        outcomes: Une entrée par installation, dans l'ordre de traitement.

    Returns:
        Texte sur plusieurs lignes, sans caractère de contrôle.
    """
    return "\n".join(
        neutralize(line) for outcome in outcomes for line in _lines(outcome)
    )


def exit_code(outcomes: Sequence[Outcome]) -> int:
    """Code de retour de la commande.

    Args:
        outcomes: Issues des installations.

    Returns:
        0 si tout est à niveau, conforme ou prévu ; 1 sinon.
    """
    return int(any(outcome.issue not in _SUCCESSES for outcome in outcomes))


def closing_lines(outcomes: Sequence[Outcome]) -> list[str]:
    """Dernières lignes du compte rendu.

    Args:
        outcomes: Issues des installations.

    Returns:
        Le renvoi vers un chantier après un arrêt où une version neuve peut
        être en cause, sinon rien.
    """
    stopped = [outcome for outcome in outcomes if outcome.new_version]
    return [_REFERRAL] if exit_code(stopped) else []
