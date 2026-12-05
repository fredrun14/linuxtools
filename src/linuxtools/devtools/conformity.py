"""Moteur de conformité : isolation par projet, dérogations, rapport Markdown.

Le moteur ne connaît aucune règle : il applique la table qu'on lui donne
(``RULES`` par défaut). Ajouter une règle ne le modifie donc pas.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from linuxtools.devtools.policy import Derogation, Policy, PolicyError
from linuxtools.devtools.rules import RULES, Ecart, RuleSpec
from linuxtools.devtools.snapshot import (
    Absent,
    Loaded,
    ProjectFiles,
    Unreadable,
    read_project,
)
from linuxtools.logging.base import Logger

_FILES = (
    ("pyproject", "pyproject.toml"),
    ("ci", "ci.yml"),
    ("makefile", "Makefile"),
    ("hook", "pre-commit"),
)  # (champ de ProjectFiles, nom affiché)


@dataclass(frozen=True)
class ProjectReport:
    """Résultat du contrôle d'un projet."""

    project: str
    ecarts: tuple[Ecart, ...]  # y compris R-00 ; hors dérogations
    not_evaluated: tuple[str, ...]  # ids de règles dont un fichier requis manque
    waived: tuple[tuple[str, str], ...]  # (id de règle, motif) appliqués


def _validate_selection(
    policy: Policy,
    rules: Sequence[RuleSpec],
    only: Sequence[str],
    exclude: Sequence[str],
) -> None:
    """Valide la sélection de projets et les dérogations de la politique.

    Raises:
        ValueError: ``only`` et ``exclude`` ensemble, ou nom inconnu.
        PolicyError: dérogation à une règle inconnue.
    """
    if only and exclude:
        raise ValueError("--only et --exclude sont mutuellement exclusifs")
    names = {entry.name for entry in policy.projects}
    for name in (*only, *exclude):
        if name not in names:
            raise ValueError(f"projet inconnu : {name}")
    known = {"R-00"} | {rule.id for rule in rules}
    for entry in policy.projects:
        for derogation in entry.derogations:
            if derogation.rule not in known:
                raise PolicyError(
                    f"dérogation à une règle inconnue : {derogation.rule}"
                )


def _root_findings(files: ProjectFiles) -> list[Ecart]:
    """R-00 : un écart par fichier de projet absent ou illisible."""
    findings: list[Ecart] = []
    for attribute, label in _FILES:
        state = getattr(files, attribute)
        if isinstance(state, Absent):
            findings.append(Ecart("R-00", f"{label} absent"))
        elif isinstance(state, Unreadable):
            findings.append(Ecart("R-00", f"{label} illisible : {state.reason}"))
    return findings


def _check_one(
    files: ProjectFiles,
    policy: Policy,
    rules: Sequence[RuleSpec],
    derogations: Sequence[Derogation],
) -> ProjectReport:
    """Évalue les règles d'un projet puis applique ses dérogations."""
    ecarts = _root_findings(files)
    not_evaluated: list[str] = []
    for rule in rules:
        if all(isinstance(getattr(files, need), Loaded) for need in rule.needs):
            ecarts += rule.check(files, policy)
        else:
            not_evaluated.append(rule.id)
    reasons = {derogation.rule: derogation.reason for derogation in derogations}
    kept = tuple(ecart for ecart in ecarts if ecart.rule not in reasons)
    waived = tuple(
        (rule_id, reasons[rule_id])
        for rule_id in sorted({ecart.rule for ecart in ecarts} & set(reasons))
    )
    return ProjectReport(files.name, kept, tuple(not_evaluated), waived)


def check_projects(  # noqa: PLR0913 — signature fixée par le plan (F-12, sélection)
    root: Path,
    policy: Policy,
    *,
    rules: Sequence[RuleSpec] = RULES,
    only: Sequence[str] = (),
    exclude: Sequence[str] = (),
    logger: Logger,
) -> list[ProjectReport]:
    """Contrôle les projets de la politique, sans rien modifier.

    Args:
        root: Dossier contenant les dépôts.
        policy: Politique de conformité.
        rules: Règles à évaluer (injectable : F-12).
        only: Ne contrôler que ces projets (noms de la politique).
        exclude: Ignorer ces projets.
        logger: Journal (une ligne par projet).

    Returns:
        Un rapport par projet, dans l'ordre de la politique.

    Raises:
        ValueError: ``only`` et ``exclude`` donnés ensemble, ou nom inconnu.
        PolicyError: dérogation visant une règle inconnue de ``rules``.
        MissingExtraError: PyYAML absent (remontée de ``read_project``).
    """
    _validate_selection(policy, rules, only, exclude)
    reports: list[ProjectReport] = []
    for entry in policy.projects:
        if (only and entry.name not in only) or entry.name in exclude:
            continue
        report = _check_one(
            read_project(root / entry.name), policy, rules, entry.derogations
        )
        logger.log_info(f"{entry.name} : {len(report.ecarts)} écart(s)")
        if report.not_evaluated:
            logger.log_warning(
                f"{entry.name} : règles non évaluées : "
                + ", ".join(report.not_evaluated)
            )
        reports.append(report)
    return reports


def _cell(text: str) -> str:
    """Neutralise une cellule de tableau : pas de retour ligne, ``|`` échappé."""
    return " ".join(text.split()).replace("|", "\\|")


def format_markdown(reports: Sequence[ProjectReport]) -> str:
    """Rend le tableau d'écarts en Markdown.

    Args:
        reports: Rapports des projets contrôlés.

    Returns:
        Tableau ``| Projet | Règle | Écart |`` trié par projet puis règle,
        puis les règles non évaluées et les dérogations appliquées (motif
        affiché), puis une ligne de bilan.
    """
    rows = sorted(
        [(r.project, e.rule, e.message) for r in reports for e in r.ecarts]
        + [(r.project, "-", "OK") for r in reports if not r.ecarts]
    )
    lines = ["| Projet | Règle | Écart |", "|---|---|---|"]
    lines += [f"| {' | '.join(map(_cell, row))} |" for row in rows]
    skipped = [
        f"- {_cell(r.project)} : {', '.join(r.not_evaluated)}"
        for r in reports
        if r.not_evaluated
    ]
    waived = [
        f"- {_cell(r.project)} : {rule_id} — {_cell(reason)}"
        for r in reports
        for rule_id, reason in r.waived
    ]
    if skipped:
        lines += ["", "Règles non évaluées :", *skipped]
    if waived:
        lines += ["", "Dérogations appliquées :", *waived]
    lines += [
        "",
        f"{len(reports)} projet(s), {sum(len(r.ecarts) for r in reports)} écart(s), "
        f"{sum(len(r.not_evaluated) for r in reports)} non évaluée(s), "
        f"{len(waived)} dérogation(s)",
    ]
    return "\n".join(lines) + "\n"


def exit_code_for(reports: Sequence[ProjectReport]) -> int:
    """Code de sortie du contrôle.

    Args:
        reports: Rapports des projets contrôlés.

    Returns:
        0 si aucun écart (dérogations exclues), sinon 1.
    """
    return int(any(report.ecarts for report in reports))
