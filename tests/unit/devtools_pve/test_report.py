"""Tests de ``linuxtools.devtools.pve.report``."""

from __future__ import annotations

import pytest

from linuxtools.devtools.pve.node import Installed
from linuxtools.devtools.pve.report import (
    Issue,
    Outcome,
    closing_lines,
    exit_code,
    format_report,
)


@pytest.mark.parametrize(
    ("issue", "libelle"),
    [
        (Issue.UPGRADED, "à niveau"),
        (Issue.ALREADY_CURRENT, "déjà conforme"),
        (Issue.PLANNED, "à mettre à niveau"),
        (Issue.NOT_PROCESSED, "non traitée"),
        (Issue.ROLLED_BACK, "restaurée"),
        (Issue.ROLLBACK_FAILED, "restauration échouée"),
    ],
)
def test_format_report_liste_les_issues(issue: Issue, libelle: str) -> None:
    rendu = format_report([Outcome("outil", issue), Outcome("autre", issue)])

    assert rendu == f"outil : {libelle}\nautre : {libelle}"


def _installed(
    version: str = "1.0",
    commit: str | None = None,
    linuxtools: str | None = "6.5.0",
    packages: tuple[str, ...] = ("outil", "linuxtools"),
) -> Installed:
    return Installed(version, commit, linuxtools, frozenset(packages))


def test_format_report_donne_les_versions_avant_et_apres() -> None:
    outcome = Outcome(
        "outil",
        Issue.UPGRADED,
        before=_installed(),
        after=_installed("1.1", "0123456789abcdef", "6.6.0"),
    )

    assert format_report([outcome]).splitlines() == [
        "outil : à niveau",
        "  avant : 1.0, linuxtools 6.5.0, commit inconnu",
        "  après : 1.1, linuxtools 6.6.0, commit 0123456",
    ]


def test_format_report_signale_le_non_simule_les_messages_et_les_ecarts() -> None:
    outcome = Outcome(
        "outil",
        Issue.NOT_PROCESSED,
        before=_installed(linuxtools=None),
        simulated=False,
        messages=("premier", "second\nsuite"),
        diffs=("-a\n+b",),
    )

    assert format_report([outcome]).splitlines() == [
        "outil : non traitée",
        "  avant : 1.0, linuxtools absent, commit inconnu",
        "  non simulé",
        "  premier",
        "  second",
        "  suite",
        "  écarts :",
        "    -a",
        "    +b",
    ]


def test_format_report_liste_les_paquets_disparus() -> None:
    outcome = Outcome(
        "outil",
        Issue.UPGRADED,
        before=_installed(packages=("outil", "webapitools", "ancien")),
        after=_installed(packages=("outil", "neuf")),
    )

    assert "  paquets disparus : ancien, webapitools" in format_report([outcome])


def test_format_report_neutralise_les_sequences_d_echappement() -> None:
    piege = "\x1b[2J\r\x9b\u202e\tfin"
    outcome = Outcome(
        piege,
        Issue.NOT_PROCESSED,
        before=_installed(version=piege, packages=("outil", piege)),
        after=_installed(packages=("outil",)),
        messages=(piege,),
        diffs=(piege,),
    )

    rendu = format_report([outcome])

    assert all(c == "\n" or c.isprintable() for c in rendu)
    assert rendu.count("?[2J???") == 5


@pytest.mark.parametrize(
    ("issues", "code"),
    [
        ((Issue.UPGRADED, Issue.ALREADY_CURRENT, Issue.PLANNED), 0),
        ((Issue.UPGRADED, Issue.NOT_PROCESSED), 1),
        ((Issue.ROLLED_BACK,), 1),
        ((Issue.ROLLBACK_FAILED,), 1),
    ],
)
def test_exit_code_distingue_succes_et_echec(
    issues: tuple[Issue, ...], code: int
) -> None:
    assert exit_code([Outcome("outil", issue) for issue in issues]) == code


@pytest.mark.parametrize(
    ("issue", "renvoi"),
    [
        (Issue.UPGRADED, False),
        (Issue.ALREADY_CURRENT, False),
        (Issue.PLANNED, False),
        (Issue.NOT_PROCESSED, True),
        (Issue.ROLLED_BACK, True),
        (Issue.ROLLBACK_FAILED, True),
    ],
)
def test_closing_lines_renvoie_vers_un_chantier_apres_un_arret(
    issue: Issue, renvoi: bool
) -> None:
    lignes = closing_lines([Outcome("outil", issue, new_version=True)])

    assert ["ouvrir un chantier" in ligne for ligne in lignes] == [True] * renvoi


def test_closing_lines_sans_version_neuve_en_cause_ne_renvoie_pas() -> None:
    assert closing_lines([Outcome("outil", Issue.NOT_PROCESSED)]) == []
