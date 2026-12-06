"""Moteur de conformité : isolation par projet, dérogations, rapport Markdown.

Le moteur ne connaît aucune règle : il applique la table qu'on lui donne
(``RULES`` par défaut). Ajouter une règle ne le modifie donc pas.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from linuxtools.devtools.discovery import validate_selection
from linuxtools.devtools.policy import Derogation, Policy, PolicyError
from linuxtools.devtools.rules import RULES, Ecart, RuleSpec
from linuxtools.devtools.snapshot import (
    Absent,
    MissingExtraError,
    ProjectFiles,
    Unreadable,
    read_project,
)
from linuxtools.logging.base import Logger


@dataclass(frozen=True)
class ProjectReport:
    """Résultat du contrôle d'un projet."""

    project: str
    ecarts: tuple[Ecart, ...]  # y compris R-00 ; hors dérogations
    not_evaluated: tuple[str, ...]  # ids de règles dont un fichier requis manque
    waived: tuple[tuple[str, str], ...]  # (id de règle, motif) appliqués
    causes: tuple[tuple[str, str], ...] = ()  # (id, motif) : « src illisible »

    @property
    def not_evaluated_text(self) -> str:
        """Règles non évaluées et motif : ``R-05, R-14 (src illisible)``."""
        cause = dict(self.causes)
        groups: dict[str, list[str]] = {}
        for rule in self.not_evaluated:
            groups.setdefault(cause.get(rule, ""), []).append(rule)
        return ", ".join(
            f"{', '.join(rules)} ({why})" if why else ", ".join(rules)
            for why, rules in groups.items()
        )


def _validate_selection_and_waivers(
    policy: Policy,
    rules: Sequence[RuleSpec],
    only: Sequence[str],
    exclude: Sequence[str],
) -> None:
    """Valide la sélection de projets et les dérogations de la politique.

    Raises:
        ValueError: ``only`` et ``exclude`` ensemble, ou nom inconnu.
        PolicyError: dérogation à R-00 (jamais dérogeable : un fichier absent ou
            illisible, un contrôle interrompu ne se justifient pas) ou à une
            règle inconnue.
    """
    validate_selection({entry.name for entry in policy.projects}, only, exclude)
    known = {rule.id for rule in rules}
    for entry in policy.projects:
        for derogation in entry.derogations:
            if derogation.rule == "R-00":
                raise PolicyError("R-00 n'est pas dérogeable")
            if derogation.rule not in known:
                raise PolicyError(
                    f"dérogation à une règle inconnue : {derogation.rule}"
                )


def _root_findings(files: ProjectFiles) -> list[Ecart]:
    """R-00 : un écart par fichier de projet absent ou illisible."""
    findings: list[Ecart] = []
    for state, label in (
        (files.pyproject, "pyproject.toml"),
        (files.ci, "ci.yml"),
        (files.makefile, "Makefile"),
        (files.hook, "pre-commit"),
    ):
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
    causes: list[tuple[str, str]] = []
    for rule in rules:
        found = rule.evaluate(files, policy)
        if found is None:
            not_evaluated.append(rule.id)
            causes += [
                (rule.id, f"{label} illisible")
                for need, label in (("src", "src"), ("git", ".git"))
                if need in rule.needs and isinstance(getattr(files, need), Unreadable)
            ][:1]
        else:
            ecarts += found
    reasons = {derogation.rule: derogation.reason for derogation in derogations}
    fired = {ecart.rule for ecart in ecarts}
    kept = tuple(ecart for ecart in ecarts if ecart.rule not in reasons)
    waived = tuple(sorted(item for item in reasons.items() if item[0] in fired))
    return ProjectReport(files.name, kept, tuple(not_evaluated), waived, tuple(causes))


def _guarded_check(
    path: Path,
    policy: Policy,
    rules: Sequence[RuleSpec],
    derogations: Sequence[Derogation],
    logger: Logger,
) -> ProjectReport:
    """Contrôle un projet ; un défaut inattendu devient un écart R-00.

    Le message de l'exception n'est jamais repris : il peut citer le contenu
    d'un fichier de projet (A-06). Son type est écarté en R-00 et journalisé en
    avertissement.
    """
    try:
        return _check_one(read_project(path), policy, rules, derogations)
    except MissingExtraError:
        raise  # échec fermé : jamais un faux vert
    # Frontière d'entrées non fiables : un projet malformé ne doit pas faire
    # perdre le rapport des autres.
    except Exception as exc:  # noqa: BLE001
        message = f"contrôle interrompu : {type(exc).__name__}"
        logger.log_warning(f"{path.name} : {message}")
        return ProjectReport(path.name, (Ecart("R-00", message),), (), ())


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
        ValueError: ``only`` et ``exclude`` donnés ensemble, nom inconnu, ou aucun
            projet à contrôler (rien ne serait prouvé).
        PolicyError: dérogation à R-00 (non dérogeable) ou à une règle inconnue
            de ``rules``.
        MissingExtraError: PyYAML absent (remontée de ``read_project``).
    """
    _validate_selection_and_waivers(policy, rules, only, exclude)
    reports: list[ProjectReport] = []
    for entry in policy.projects:
        if (only and entry.name not in only) or entry.name in exclude:
            continue
        report = _guarded_check(
            root / entry.name, policy, rules, entry.derogations, logger
        )
        logger.log_info(f"{entry.name} : {len(report.ecarts)} écart(s)")
        if report.not_evaluated:
            logger.log_warning(
                f"{entry.name} : règles non évaluées : {report.not_evaluated_text}"
            )
        reports.append(report)
    if not reports:
        raise ValueError("aucun projet à contrôler")
    return reports


def _cell(text: str) -> str:
    """Neutralise une cellule de tableau : pas de retour ligne, ``|`` échappé."""
    return " ".join(text.split()).replace("|", "\\|")


def _verdict(report: ProjectReport) -> str:
    """« OK » seulement si aucune règle n'est restée non évaluée."""
    if report.not_evaluated:
        return f"non évalué : {report.not_evaluated_text}"
    return "OK"


def format_markdown(reports: Sequence[ProjectReport]) -> str:
    """Rend le tableau d'écarts en Markdown.

    Args:
        reports: Rapports des projets contrôlés.

    Returns:
        Tableau ``| Projet | Règle | Écart |`` trié par projet puis règle
        (« OK » seulement sans écart ni règle non évaluée), puis les règles
        non évaluées et les dérogations appliquées (motif affiché), puis une
        ligne de bilan.
    """
    rows = sorted(
        [(r.project, e.rule, e.message) for r in reports for e in r.ecarts]
        + [(r.project, "-", _verdict(r)) for r in reports if not r.ecarts]
    )
    lines = ["| Projet | Règle | Écart |", "|---|---|---|"]
    lines += [f"| {' | '.join(map(_cell, row))} |" for row in rows]
    skipped = [
        f"- {_cell(r.project)} : {r.not_evaluated_text}"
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
        (
            f"{len(reports)} projet(s), "
            f"{sum(len(r.ecarts) for r in reports)} écart(s), "
            f"{sum(len(r.not_evaluated) for r in reports)} non évaluée(s), "
            f"{len(waived)} dérogation(s)"
        ),
    ]
    return "\n".join(lines) + "\n"


def exit_code_for(reports: Sequence[ProjectReport]) -> int:
    """Code de sortie du contrôle.

    Args:
        reports: Rapports des projets contrôlés.

    Returns:
        0 si aucun écart (dérogations exclues) ET aucune règle non évaluée,
        sinon 1 : ce que le contrôle n'a pas pu prouver n'est pas conforme.
    """
    return int(any(report.ecarts or report.not_evaluated for report in reports))
