"""Tests de ``linuxtools.devtools.conformity`` (moteur de contrôle et rapport).

Le seam est ``check_projects`` / ``format_markdown`` / ``exit_code_for`` : les
projets sont de vrais dossiers sous ``tmp_path``.
"""

import hashlib
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from linuxtools.devtools.conformity import (
    ProjectReport,
    check_projects,
    exit_code_for,
    format_markdown,
)
from linuxtools.devtools.policy import Derogation, Policy, PolicyError, ProjectEntry
from linuxtools.devtools.rules import Ecart, RuleSpec
from linuxtools.devtools.snapshot import ProjectFiles
from linuxtools.logging.base import Logger

_Fabrique = Callable[[Path, str], Path]

_FILES = {
    "pyproject.toml": "[project]\nname = 'demo'\n",
    ".forgejo/workflows/ci.yml": "jobs: {}\n",
    "Makefile": "test:\n\techo ok\n",
    ".githooks/pre-commit": "make test\n",
}


class _MemoryLogger(Logger):
    """Journal en mémoire."""

    def __init__(self) -> None:
        self.infos: list[str] = []
        self.warnings: list[str] = []

    def log_info(self, message: str) -> None:
        self.infos.append(message)

    def log_warning(self, message: str) -> None:
        self.warnings.append(message)

    def log_error(self, message: str) -> None:
        raise AssertionError(message)


def _policy(*entries: ProjectEntry) -> Policy:
    """Politique de test, valeurs littérales."""
    return Policy(
        python_min="3.12",
        tools={"ruff": "0.17.6", "mypy": "2.4.1", "uv": "0.12.24"},
        build_backend="hatchling.build",
        ruff_line_length=88,
        ruff_select=("ALL",),
        ruff_convention="google",
        coverage_fail_under=100,
        ci_jobs=("test",),
        makefile_targets=("test",),
        home_libs=("linuxtools",),
        projects=entries,
    )


def _make_project(root: Path, name: str, files: dict[str, str] | None = None) -> None:
    """Crée un projet réel ; ``files`` vaut les quatre fichiers par défaut."""
    for relative, text in (_FILES if files is None else files).items():
        target = root / name / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _rule(rule_id: str, *needs: str, message: str = "écart de test") -> RuleSpec:
    """Règle de test qui produit toujours un écart."""

    def check(_files: ProjectFiles, _policy: Policy) -> list[str]:
        return [message]

    return RuleSpec(rule_id, "F-12", "règle de test", needs, check)


def test_check_projects_applique_une_regle_injectee(tmp_path: Path) -> None:
    _make_project(tmp_path, "demo")
    policy = _policy(ProjectEntry("demo"))

    reports = check_projects(
        tmp_path,
        policy,
        rules=[_rule("R-90", "pyproject")],
        logger=_MemoryLogger(),
    )

    assert reports == [ProjectReport("demo", (Ecart("R-90", "écart de test"),), (), ())]


def test_check_projects_fichier_absent_donne_r00_et_regles_non_evaluees(
    tmp_path: Path,
) -> None:
    _make_project(tmp_path, "demo", {"pyproject.toml": "x = 1\n"})
    logger = _MemoryLogger()

    (report,) = check_projects(
        tmp_path,
        _policy(ProjectEntry("demo")),
        rules=[_rule("R-90", "pyproject"), _rule("R-91", "makefile")],
        logger=logger,
    )

    assert [(e.rule, e.message) for e in report.ecarts] == [
        ("R-00", "ci.yml absent"),
        ("R-00", "Makefile absent"),
        ("R-00", "pre-commit absent"),
        ("R-90", "écart de test"),
    ]
    assert report.not_evaluated == ("R-91",)
    assert logger.infos == ["demo : 4 écart(s)"]
    assert len(logger.warnings) == 1
    assert "R-91" in logger.warnings[0]


def test_check_projects_yaml_illisible_donne_r00_avec_motif(tmp_path: Path) -> None:
    _make_project(tmp_path, "demo", _FILES | {".forgejo/workflows/ci.yml": "a: [\n"})

    (report,) = check_projects(
        tmp_path,
        _policy(ProjectEntry("demo")),
        rules=[_rule("R-91", "ci")],
        logger=_MemoryLogger(),
    )

    assert report.ecarts == (Ecart("R-00", "ci.yml illisible : YAML invalide"),)
    assert report.not_evaluated == ("R-91",)


def test_check_projects_applique_les_derogations(tmp_path: Path) -> None:
    _make_project(tmp_path, "demo")
    entry = ProjectEntry("demo", (Derogation("R-90", "migration en cours"),))

    reports = check_projects(
        tmp_path,
        _policy(entry),
        rules=[_rule("R-90", "pyproject")],
        logger=_MemoryLogger(),
    )

    assert reports == [ProjectReport("demo", (), (), (("R-90", "migration en cours"),))]
    assert "migration en cours" in format_markdown(reports)


def test_check_projects_derogation_inutile_n_est_pas_listee(tmp_path: Path) -> None:
    _make_project(tmp_path, "demo")
    entry = ProjectEntry("demo", (Derogation("R-90", "inutile"),))
    conforme = RuleSpec("R-90", "F-12", "règle conforme", (), lambda _f, _p: [])

    (report,) = check_projects(
        tmp_path, _policy(entry), rules=[conforme], logger=_MemoryLogger()
    )

    assert report.waived == ()


def test_check_projects_derogation_a_r00_est_refusee(tmp_path: Path) -> None:
    """R-00 (fichier absent, illisible, contrôle interrompu) n'est pas dérogeable."""
    entry = ProjectEntry("demo", (Derogation("R-00", "x"),))

    with pytest.raises(PolicyError, match="R-00 n'est pas dérogeable"):
        check_projects(tmp_path, _policy(entry), rules=[], logger=_MemoryLogger())


def test_check_projects_derogation_vers_regle_inconnue_leve_policy_error(
    tmp_path: Path,
) -> None:
    entry = ProjectEntry("demo", (Derogation("R-99", "x"),))

    with pytest.raises(PolicyError, match="R-99"):
        check_projects(tmp_path, _policy(entry), rules=[], logger=_MemoryLogger())


def test_check_projects_only_et_exclude_exclusifs(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="mutuellement exclusifs"):
        check_projects(
            tmp_path,
            _policy(ProjectEntry("demo")),
            only=["demo"],
            exclude=["demo"],
            logger=_MemoryLogger(),
        )


def test_check_projects_liste_tous_les_projets_inconnus(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="projet inconnu : ghost, zombie"):
        check_projects(
            tmp_path,
            _policy(ProjectEntry("demo")),
            only=["zombie", "ghost"],
            logger=_MemoryLogger(),
        )


@pytest.mark.parametrize(
    ("only", "exclude"), [(["ghost"], []), ([], ["ghost"])], ids=["only", "exclude"]
)
def test_check_projects_projet_inconnu(
    tmp_path: Path, only: list[str], exclude: list[str]
) -> None:
    with pytest.raises(ValueError, match="projet inconnu : ghost"):
        check_projects(
            tmp_path,
            _policy(ProjectEntry("demo")),
            only=only,
            exclude=exclude,
            logger=_MemoryLogger(),
        )


def test_check_projects_ordre_de_la_politique(tmp_path: Path) -> None:
    policy = _policy(ProjectEntry("zeta"), ProjectEntry("alpha"), ProjectEntry("mu"))

    all_names = [
        r.project
        for r in check_projects(tmp_path, policy, rules=[], logger=_MemoryLogger())
    ]
    only = check_projects(
        tmp_path, policy, rules=[], only=["mu", "zeta"], logger=_MemoryLogger()
    )
    rest = check_projects(
        tmp_path, policy, rules=[], exclude=["mu"], logger=_MemoryLogger()
    )

    assert all_names == ["zeta", "alpha", "mu"]
    assert [r.project for r in only] == ["zeta", "mu"]
    assert [r.project for r in rest] == ["zeta", "alpha"]


def test_format_markdown_tableau_et_bilan() -> None:
    reports = [
        ProjectReport("b", (Ecart("R-02", "deux"), Ecart("R-01", "un")), ("R-05",), ()),
        ProjectReport("a", (), (), (("R-03", "raison"),)),
    ]

    assert format_markdown(reports) == (
        "| Projet | Règle | Écart |\n"
        "|---|---|---|\n"
        "| a | - | OK |\n"
        "| b | R-01 | un |\n"
        "| b | R-02 | deux |\n"
        "\n"
        "Règles non évaluées :\n"
        "- b : R-05\n"
        "\n"
        "Dérogations appliquées :\n"
        "- a : R-03 — raison\n"
        "\n"
        "2 projet(s), 2 écart(s), 1 non évaluée(s), 1 dérogation(s)\n"
    )


def test_format_markdown_echappe_le_pipe() -> None:
    reports = [ProjectReport("p", (Ecart("R-01", "a|b\nc"),), (), ())]

    assert "| p | R-01 | a\\|b c |" in format_markdown(reports)


def test_exit_code_for_zero_sans_ecart_un_avec_ecart() -> None:
    waived_only = ProjectReport("a", (), (), (("R-01", "m"),))
    failing = ProjectReport("b", (Ecart("R-01", "x"),), (), ())

    assert exit_code_for([waived_only]) == 0
    assert exit_code_for([waived_only, failing]) == 1


def test_exit_code_for_regle_non_evaluee_donne_un() -> None:
    """Jamais un faux « conforme » : une règle non évaluée interdit la sortie 0."""
    unproven = ProjectReport("a", (), ("R-05",), ())

    assert exit_code_for([unproven]) == 1


def test_format_markdown_regle_non_evaluee_n_affiche_pas_ok() -> None:
    reports = [ProjectReport("a", (), ("R-05", "R-14"), ())]

    sortie = format_markdown(reports)

    assert "| a | - | non évalué : R-05, R-14 |" in sortie
    assert "OK" not in sortie
    assert sortie.endswith(
        "1 projet(s), 0 écart(s), 2 non évaluée(s), 0 dérogation(s)\n"
    )


def _empreinte_arbre(racine: Path) -> str:
    """SHA-256 de (chemin relatif, octets, mode, mtime_ns) de tout l'arbre."""
    digest = hashlib.sha256()
    for chemin in sorted(racine.rglob("*")):
        info = chemin.lstat()
        octets = b"" if chemin.is_dir() else chemin.read_bytes()
        digest.update(
            repr(
                (
                    str(chemin.relative_to(racine)),
                    octets,
                    info.st_mode,
                    info.st_mtime_ns,
                )
            ).encode()
        )
    return digest.hexdigest()


def test_projet_conforme_ne_donne_aucun_ecart(
    tmp_path: Path, projet_conforme: _Fabrique
) -> None:
    projet_conforme(tmp_path, "demo")

    reports = check_projects(
        tmp_path, _policy(ProjectEntry("demo")), logger=_MemoryLogger()
    )

    assert reports == [ProjectReport("demo", (), (), ())]
    assert exit_code_for(reports) == 0


def test_projet_hors_norme_est_detecte_avec_chaque_motif(
    tmp_path: Path, projet_conforme: _Fabrique
) -> None:
    base = projet_conforme(tmp_path, "demo")
    pyproject = base / "pyproject.toml"
    texte = pyproject.read_text(encoding="utf-8")
    for ancien, nouveau in (
        (">=3.12", ">=3.11"),
        ("py312", "py311"),
        ('python_version = "3.12"', 'python_version = "3.11"'),
        ("hatchling.build", "setuptools.build_meta"),
    ):
        texte = texte.replace(ancien, nouveau)
    pyproject.write_text(
        texte + '\n[project.optional-dependencies]\ndev = ["ruff"]\n', encoding="utf-8"
    )
    (base / "src/demo/py.typed").unlink()

    (report,) = check_projects(
        tmp_path, _policy(ProjectEntry("demo")), logger=_MemoryLogger()
    )

    assert [(e.rule, e.message) for e in report.ecarts] == [
        ("R-01", "requires-python = '>=3.11', attendu '>=3.12'"),
        ("R-02", "target-version = 'py311', attendu 'py312'"),
        ("R-03", "python_version = '3.11', attendu '3.12'"),
        ("R-04", "build-backend = 'setuptools.build_meta', attendu 'hatchling.build'"),
        ("R-06", "l'extra 'dev' contient l'outil de dev 'ruff'"),
        ("R-14", "py.typed absent du paquet 'demo'"),
    ]
    assert report.not_evaluated == ()
    assert exit_code_for([report]) == 1


def test_projet_malforme_n_interrompt_pas_les_autres(
    tmp_path: Path, projet_conforme: _Fabrique
) -> None:
    for nom in ("a", "b", "c"):
        projet_conforme(tmp_path, nom)
    (tmp_path / "b/pyproject.toml").write_text("[project\nname = ", encoding="utf-8")
    policy = _policy(ProjectEntry("a"), ProjectEntry("b"), ProjectEntry("c"))

    reports = check_projects(tmp_path, policy, logger=_MemoryLogger())

    assert [r.project for r in reports] == ["a", "b", "c"]
    assert reports[0] == ProjectReport("a", (), (), ())
    assert reports[2] == ProjectReport("c", (), (), ())
    assert reports[1].ecarts == (
        Ecart("R-00", "pyproject.toml illisible : TOML invalide"),
    )
    assert reports[1].not_evaluated == (
        "R-01", "R-02", "R-03", "R-04", "R-05", "R-06", "R-07", "R-08",
        "R-15", "R-16", "R-17", "R-18", "R-19",
    )  # fmt: skip


def test_check_projects_regle_qui_leve_n_interrompt_pas_les_autres(
    tmp_path: Path, projet_conforme: _Fabrique
) -> None:
    """Une règle qui lève sur un projet : R-00 sans le message, les autres suivent."""
    for nom in ("a", "b"):
        projet_conforme(tmp_path, nom)

    def piegee(files: ProjectFiles, _policy: Policy) -> list[str]:
        if files.name == "a":
            raise ValueError("contenu secret du projet")
        return []

    regle = RuleSpec("R-91", "F-12", "règle piégée", ("pyproject",), piegee)

    logger = _MemoryLogger()

    reports = check_projects(
        tmp_path,
        _policy(ProjectEntry("a"), ProjectEntry("b")),
        rules=[regle],
        logger=logger,
    )

    assert reports[0].ecarts == (Ecart("R-00", "contrôle interrompu : ValueError"),)
    assert logger.warnings == ["a : contrôle interrompu : ValueError"]
    assert reports[1] == ProjectReport("b", (), (), ())


def test_check_projects_ne_modifie_aucun_fichier(
    tmp_path: Path, projet_conforme: _Fabrique
) -> None:
    projet_conforme(tmp_path, "demo")
    (tmp_path / "demo/Makefile").write_text("lint:\n", encoding="utf-8")  # des écarts
    avant = _empreinte_arbre(tmp_path)

    check_projects(tmp_path, _policy(ProjectEntry("demo")), logger=_MemoryLogger())

    assert _empreinte_arbre(tmp_path) == avant


def test_check_projects_n_execute_rien(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, projet_conforme: _Fabrique
) -> None:
    def interdit(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("exécution interdite")

    for module, noms in (
        (subprocess, ["Popen"]),
        (os, ["system", *(n for n in dir(os) if n.startswith("exec"))]),
    ):
        for nom in noms:
            monkeypatch.setattr(module, nom, interdit)
    projet_conforme(tmp_path, "demo")

    reports = check_projects(
        tmp_path, _policy(ProjectEntry("demo")), logger=_MemoryLogger()
    )

    assert exit_code_for(reports) == 0


def test_check_projects_ignore_un_dossier_hors_politique(
    tmp_path: Path, projet_conforme: _Fabrique
) -> None:
    projet_conforme(tmp_path, "demo")
    projet_conforme(tmp_path, "intrus")
    (tmp_path / "intrus/pyproject.toml").write_text("[project\n", encoding="utf-8")
    logger = _MemoryLogger()

    reports = check_projects(tmp_path, _policy(ProjectEntry("demo")), logger=logger)

    assert [r.project for r in reports] == ["demo"]
    assert logger.infos == ["demo : 0 écart(s)"]
    assert logger.warnings == []


def test_src_en_lien_vers_un_src_sans_py_typed_n_est_pas_conforme(
    tmp_path: Path, projet_conforme: _Fabrique
) -> None:
    """Un ``src`` en lien n'est pas lu : R-05 et R-14 non évaluées, sortie non nulle."""
    base = projet_conforme(tmp_path / "racine", "demo")
    shutil.rmtree(base / "src")
    (tmp_path / "dehors" / "demo").mkdir(parents=True)
    (tmp_path / "dehors" / "demo" / "__init__.py").write_text("", encoding="utf-8")
    (base / "src").symlink_to(tmp_path / "dehors")

    reports = check_projects(
        tmp_path / "racine", _policy(ProjectEntry("demo")), logger=_MemoryLogger()
    )

    assert reports[0].not_evaluated == ("R-05", "R-14")
    assert "| demo | - | non évalué : R-05, R-14 (src illisible) |" in (
        format_markdown(reports)
    )
    assert exit_code_for(reports) == 1


def test_format_markdown_indique_le_motif_de_chaque_fichier_illisible() -> None:
    rapport = ProjectReport(
        "a",
        (),
        ("R-05", "R-07", "R-14", "R-23"),
        (),
        (
            ("R-05", "src illisible"),
            ("R-14", "src illisible"),
            ("R-23", ".git illisible"),
        ),
    )

    sortie = format_markdown([rapport])

    expected = "R-05, R-14 (src illisible), R-07, R-23 (.git illisible)"
    assert f"| a | - | non évalué : {expected} |" in sortie
    assert f"- a : {expected}" in sortie


def test_check_projects_sans_aucun_projet_a_controler_est_refuse(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="aucun projet à contrôler"):
        check_projects(
            tmp_path,
            _policy(ProjectEntry("demo")),
            exclude=["demo"],
            logger=_MemoryLogger(),
        )


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les droits")
def test_paquet_illisible_n_est_pas_conforme(
    tmp_path: Path, projet_conforme: _Fabrique
) -> None:
    """``src/pkg`` sans droits : règles non évaluées, jamais « 0 paquet » conforme."""
    base = projet_conforme(tmp_path, "demo")
    paquet = base / "src" / "demo"
    paquet.chmod(0o000)
    try:
        reports = check_projects(
            tmp_path, _policy(ProjectEntry("demo")), logger=_MemoryLogger()
        )
    finally:
        paquet.chmod(0o755)

    assert reports[0].not_evaluated == ("R-05", "R-14")
    assert exit_code_for(reports) == 1
