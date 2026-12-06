"""Tests de ``linuxtools.devtools.rules`` (règles de conformité, socle et R-01…R-08).

Le seam est la table publique ``RULES`` : chaque test retrouve la règle par son
identifiant. Les projets sont construits en mémoire, sans système de fichiers.
"""

import time
import tracemalloc
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import replace

import pytest

from linuxtools.devtools import rules
from linuxtools.devtools.policy import Policy
from linuxtools.devtools.rules import (
    _MAX_COMMAND,
    RULES,
    Ecart,
    RuleSpec,
    _analyse_cached,
)
from linuxtools.devtools.snapshot import (
    Absent,
    FileState,
    HookData,
    Loaded,
    MakefileData,
    ProjectFiles,
    Unreadable,
)


def _policy() -> Policy:
    """Politique de test, valeurs littérales."""
    return Policy(
        python_min="3.12",
        tools={"ruff": "0.17.6", "mypy": "2.4.1", "uv": "0.12.24"},
        build_backend="hatchling.build",
        ruff_line_length=88,
        ruff_select=("ALL",),
        ruff_convention="google",
        coverage_fail_under=100,
        ci_jobs=("test", "lint", "security", "automerge", "promote"),
        makefile_targets=("help", "install", "test", "lint"),
        home_libs=("linuxtools", "webapitools"),
        projects=(),
    )


def _project(
    pyproject: FileState | None = None,
    *,
    src_packages: tuple[str, ...] = ("demo",),
    ci: FileState | None = None,
    makefile: FileState | None = None,
    hook: FileState | None = None,
    typed_packages: tuple[str, ...] | None = None,
    has_git: bool = True,
    git: FileState | None = None,
) -> ProjectFiles:
    """Projet en mémoire ; fichiers absents par défaut."""
    return ProjectFiles(
        name="demo",
        pyproject=Absent() if pyproject is None else pyproject,
        ci=Absent() if ci is None else ci,
        makefile=Absent() if makefile is None else makefile,
        hook=Absent() if hook is None else hook,
        git=Loaded(has_git) if git is None else git,
        src=Loaded(None),
        src_packages=src_packages,
        typed_packages=src_packages if typed_packages is None else typed_packages,
    )


def _ecarts(rule_id: str, files: ProjectFiles) -> list[Ecart]:
    """Évalue la règle ``rule_id`` de la table ``RULES`` (``[]`` si non évaluable)."""
    spec = next(spec for spec in RULES if spec.id == rule_id)
    return spec.evaluate(files, _policy()) or []


def test_r01_ecart_si_requires_python_311() -> None:
    files = _project(Loaded({"project": {"requires-python": ">=3.11"}}))

    assert _ecarts("R-01", files) == [
        Ecart("R-01", "requires-python = '>=3.11', attendu '>=3.12'")
    ]


def test_r01_conforme_si_requires_python_312() -> None:
    files = _project(Loaded({"project": {"requires-python": " >=3.12 "}}))

    assert _ecarts("R-01", files) == []


def test_r01_ecart_si_requires_python_absent() -> None:
    files = _project(Loaded({"project": {}}))

    assert _ecarts("R-01", files) == [
        Ecart("R-01", "requires-python absent, attendu '>=3.12'")
    ]


@pytest.mark.parametrize(
    ("rule_id", "keys", "good", "bad", "message"),
    [
        (
            "R-02",
            ("tool", "ruff", "target-version"),
            "py312",
            "py311",
            "target-version = 'py311', attendu 'py312'",
        ),
        (
            "R-03",
            ("tool", "mypy", "python_version"),
            "3.12",
            "3.11",
            "python_version = '3.11', attendu '3.12'",
        ),
        (
            "R-04",
            ("build-system", "build-backend"),
            "hatchling.build",
            "setuptools.build_meta",
            "build-backend = 'setuptools.build_meta', attendu 'hatchling.build'",
        ),
        (
            "R-15",
            ("tool", "ruff", "lint", "select"),
            ["ALL"],
            ["E", "F"],
            "lint.select = ['E', 'F'], attendu ['ALL']",
        ),
        (
            "R-15",
            ("tool", "ruff", "lint", "select"),
            ["ALL"],
            ["E", "F", "I", "W", "UP", "B"],
            "lint.select = ['E', 'F', 'I', 'W', 'UP', 'B'], attendu ['ALL']",
        ),
        (
            "R-17",
            ("tool", "ruff", "lint", "pydocstyle", "convention"),
            "google",
            "numpy",
            "lint.pydocstyle.convention = 'numpy', attendu 'google'",
        ),
    ],
)
def test_regles_a_cle_unique_conforme_ou_ecart(
    rule_id: str, keys: tuple[str, ...], good: object, bad: object, message: str
) -> None:
    def pyproject(value: object) -> ProjectFiles:
        data: object = value
        for key in reversed(keys):
            data = {key: data}
        assert isinstance(data, dict)
        return _project(Loaded(data))

    assert _ecarts(rule_id, pyproject(good)) == []
    assert _ecarts(rule_id, pyproject(bad)) == [Ecart(rule_id, message)]


def _wheel(*packages: str) -> dict[str, object]:
    """``pyproject`` minimal portant ``tool.hatch.build.targets.wheel.packages``."""
    wheel = {"packages": list(packages)}
    return {
        "build-system": {"build-backend": "hatchling.build"},
        "tool": {"hatch": {"build": {"targets": {"wheel": wheel}}}},
    }


def test_r05_ecart_sans_src() -> None:
    files = _project(Loaded(_wheel("src/demo")), src_packages=())

    assert _ecarts("R-05", files) == [
        Ecart("R-05", "0 paquet(s) sous src/ [], attendu 1")
    ]


def test_r05_ecart_deux_paquets() -> None:
    files = _project(Loaded(_wheel("src/a")), src_packages=("a", "b"))

    assert _ecarts("R-05", files) == [
        Ecart("R-05", "2 paquet(s) sous src/ ['a', 'b'], attendu 1")
    ]


def test_r05_ecart_packages_incorrect() -> None:
    files = _project(Loaded(_wheel("demo")), src_packages=("demo",))

    assert _ecarts("R-05", files) == [
        Ecart("R-05", "packages = ['demo'], attendu ['src/demo']")
    ]


def test_r05_ecart_packages_absent() -> None:
    pyproject = {"build-system": {"build-backend": "hatchling.build"}}
    files = _project(Loaded(pyproject), src_packages=("demo",))

    assert _ecarts("R-05", files) == [
        Ecart("R-05", "packages absent, attendu ['src/demo']")
    ]


def test_r05_verifie_le_layout_quel_que_soit_le_backend() -> None:
    pyproject = {"build-system": {"build-backend": "setuptools.build_meta"}}
    files = _project(Loaded(pyproject), src_packages=("a", "b"))

    assert _ecarts("R-05", files) == [
        Ecart("R-05", "2 paquet(s) sous src/ ['a', 'b'], attendu 1")
    ]


def test_r05_n_exige_pas_la_cle_hatch_hors_hatchling() -> None:
    pyproject = {"build-system": {"build-backend": "setuptools.build_meta"}}
    files = _project(Loaded(pyproject), src_packages=("demo",))

    assert _ecarts("R-05", files) == []


def test_r05_conforme() -> None:
    files = _project(Loaded(_wheel("src/demo")), src_packages=("demo",))

    assert _ecarts("R-05", files) == []


def _deps(
    extras: dict[str, list[str]] | None = None,
    groups: dict[str, list[object]] | None = None,
) -> Loaded:
    """``pyproject`` minimal portant extras et groupes de dépendances."""
    data: dict[str, object] = {}
    if extras is not None:
        data["project"] = {"optional-dependencies": extras}
    if groups is not None:
        data["dependency-groups"] = groups
    return Loaded(data)


def test_r06_ecart_si_extra_dev_contient_ruff() -> None:
    files = _project(_deps({"dev": ["Ruff[x]>=0.15"]}, {"dev": ["ruff==0.17.6"]}))

    assert _ecarts("R-06", files) == [
        Ecart("R-06", "l'extra 'dev' contient l'outil de dev 'ruff'")
    ]


def test_r06_ecart_si_extra_contient_pytest() -> None:
    files = _project(_deps({"test": ["pytest>=8"]}, {"dev": []}))

    assert _ecarts("R-06", files) == [
        Ecart("R-06", "l'extra 'test' contient l'outil de dev 'pytest'")
    ]


def test_r06_ecart_sans_groupe_dev() -> None:
    files = _project(_deps({"network": ["httpx"]}, {"docs": []}))

    assert _ecarts("R-06", files) == [Ecart("R-06", "dependency-groups.dev absent")]


def test_r06_conforme() -> None:
    files = _project(_deps({"network": ["httpx>=0.27"]}, {"dev": ["ruff==0.17.6"]}))

    assert _ecarts("R-06", files) == []


def test_r07_ecart_si_ruff_non_epingle() -> None:
    files = _project(_deps(groups={"dev": ["ruff>=0.15", "pytest"]}))

    assert _ecarts("R-07", files) == [
        Ecart("R-07", "ruff : exigence lue ['ruff>=0.15'], attendu 'ruff==0.17.6'")
    ]


def test_r07_ecart_si_mauvaise_version() -> None:
    files = _project(_deps(groups={"dev": ["ruff==0.15.15"]}))

    assert _ecarts("R-07", files) == [
        Ecart("R-07", "ruff : exigence lue ['ruff==0.15.15'], attendu 'ruff==0.17.6'")
    ]


def test_r07_ecart_si_ruff_absent_des_groupes() -> None:
    files = _project(_deps(groups={"dev": [{"include-group": "test"}, "pytest"]}))

    assert _ecarts("R-07", files) == [
        Ecart("R-07", "ruff absent des dependency-groups, attendu 'ruff==0.17.6'")
    ]


def test_r07_conforme_dans_un_groupe_quelconque() -> None:
    files = _project(_deps(groups={"lint": ["Ruff == 0.17.6"], "dev": []}))

    assert _ecarts("R-07", files) == []


def test_r08_ecart_si_mypy_borne_basse() -> None:
    files = _project(_deps(groups={"dev": ["mypy>=1.9.0"]}))

    assert _ecarts("R-08", files) == [
        Ecart("R-08", "mypy : exigence lue ['mypy>=1.9.0'], attendu 'mypy==2.4.1'")
    ]


def test_r08_ecart_si_mypy_absent_sans_groupes() -> None:
    files = _project(Loaded({}))

    assert _ecarts("R-08", files) == [
        Ecart("R-08", "mypy absent des dependency-groups, attendu 'mypy==2.4.1'")
    ]


def test_r08_conforme() -> None:
    files = _project(_deps(groups={"dev": ["mypy==2.4.1"]}))

    assert _ecarts("R-08", files) == []


def test_rules_ne_levent_pas_sur_un_pyproject_de_type_inattendu() -> None:
    inattendus: list[dict[str, object]] = [
        {"tool": [], "project": "x", "build-system": 3},
        {"project": {"requires-python": 3, "optional-dependencies": [1]}},
        {"dependency-groups": {"dev": "ruff", "x": [None, 3]}, "tool": {"hatch": 2}},
    ]

    for data in inattendus:
        files = _project(Loaded(data), src_packages=("demo",))
        for spec in RULES:
            ecarts = spec.evaluate(files, _policy()) or []
            assert all(isinstance(ecart, Ecart) for ecart in ecarts)


def test_r01_ecart_si_requires_python_de_type_inattendu() -> None:
    files = _project(Loaded({"project": {"requires-python": 3}}))

    assert _ecarts("R-01", files) == [
        Ecart("R-01", "requires-python = 3, attendu '>=3.12'")
    ]


def test_r04_ecart_tronque_une_valeur_lue_trop_longue() -> None:
    files = _project(Loaded({"build-system": {"build-backend": "x" * 100}}))

    assert _ecarts("R-04", files) == [
        Ecart(
            "R-04",
            f"build-backend = '{'x' * 27}...{'x' * 28}', attendu 'hatchling.build'",
        )
    ]


# --- Règles CI : R-09 à R-13 et R-20 -------------------------------------------


def _step(run: str | None = None, **extra: object) -> dict[str, object]:
    """Étape de workflow ; ``run`` facultatif, autres clés en plus."""
    step: dict[str, object] = dict(extra)
    if run is not None:
        step["run"] = run
    return step


def _job(*steps: object, **extra: object) -> dict[str, object]:
    """Job de workflow portant ces étapes."""
    return {"steps": list(steps), **extra}


def _ci(
    jobs: object,
    makefile: Mapping[str, tuple[str, ...]] | None = None,
    variables: Mapping[str, str] | None = None,
) -> ProjectFiles:
    """Projet dont le ``ci.yml`` et le Makefile (vide par défaut) sont chargés."""
    return _project(
        ci=Loaded({"jobs": jobs}),
        makefile=Loaded(MakefileData(dict(makefile or {}), dict(variables or {}))),
    )


def test_r13_ecart_si_continue_on_error_au_niveau_du_job() -> None:
    files = _ci({"lint": _job(_step("uv run mypy src"), **{"continue-on-error": True})})

    assert _ecarts("R-13", files) == [
        Ecart(
            "R-13",
            "aucun lancement de mypy n'est de forme bloquante reconnue "
            "(advisory ou forme douteuse)",
        )
    ]


def test_r13_ecart_si_mypy_suffixe_or_true() -> None:
    files = _ci({"lint": _job(_step("uv run mypy src || true"))})

    assert [e.rule for e in _ecarts("R-13", files)] == ["R-13"]


def test_r13_ecart_si_continue_on_error_texte_sur_l_etape() -> None:
    step = _step("mypy src", **{"continue-on-error": "true"})

    assert [e.rule for e in _ecarts("R-13", _ci({"lint": _job(step)}))] == ["R-13"]


def test_r13_conforme_quand_mypy_est_lance_via_make_lint() -> None:
    files = _ci(
        {"lint": _job(_step("make lint"))},
        {"lint": ("@uv run mypy src",)},
    )

    assert _ecarts("R-13", files) == []


def test_r13_ignore_le_mot_mypy_dans_un_nom_d_etape() -> None:
    files = _ci({"lint": _job(_step(name="mypy", uses="actions/checkout@v4"))})

    assert _ecarts("R-13", files) == [Ecart("R-13", "aucune étape du CI ne lance mypy")]


def test_r13_conforme_si_une_seule_etape_mypy_est_bloquante() -> None:
    files = _ci(
        {
            "a": _job(_step("mypy src || true")),
            "b": _job(_step("echo ok && mypy src")),
        }
    )

    assert _ecarts("R-13", files) == []


def test_r13_suivi_de_make_borne_a_trois_niveaux() -> None:
    recipes = {
        "a": ("make b",),
        "b": ("make c",),
        "c": ("make d",),
        "d": ("mypy src",),
    }
    files = _ci({"lint": _job(_step("make a"))}, recipes)

    assert [e.rule for e in _ecarts("R-13", files)] == ["R-13"]


def test_r13_suivi_de_make_ignore_les_cycles_et_les_cibles_inconnues() -> None:
    recipes = {"a": ("make b", "make a", "make inconnue"), "b": ("make a",)}
    files = _ci({"lint": _job(_step("make a -j2 JOBS=2"))}, recipes)

    assert [e.rule for e in _ecarts("R-13", files)] == ["R-13"]


def test_r13_suit_make_lance_par_exec() -> None:
    files = _ci(
        {"lint": _job(_step("exec make lint"))},
        {"lint": ("uv run mypy src",)},
    )

    assert _ecarts("R-13", files) == []


def test_r13_continuation_de_ligne_jointe() -> None:
    files = _ci({"lint": _job(_step("uv run \\\n  mypy src"))})

    assert _ecarts("R-13", files) == []


def test_r13_ecart_si_ci_de_type_inattendu() -> None:
    expected = [Ecart("R-13", "aucune étape du CI ne lance mypy")]

    assert _ecarts("R-13", _ci([1])) == expected
    assert _ecarts("R-13", _ci({"a": 3, "b": _job("x", {"run": 5})})) == expected
    assert _ecarts("R-13", _ci({"a": {"steps": "x"}})) == expected


def test_r12_conforme_si_pip_audit_continue_on_error() -> None:
    step = _step("uv run pip-audit", **{"continue-on-error": True})

    assert _ecarts("R-12", _ci({"security": _job(step)})) == []


def test_r12_conforme_si_pip_audit_continue_on_error_sur_le_job() -> None:
    job = _job(_step("pip-audit"), **{"continue-on-error": "true"})

    assert _ecarts("R-12", _ci({"security": job})) == []


def test_r12_conforme_si_pip_audit_or_true() -> None:
    files = _ci({"security": _job(_step("pip-audit -r req.txt || true"))})

    assert _ecarts("R-12", files) == []


def test_r12_ecart_si_pip_audit_bloquant() -> None:
    files = _ci({"security": _job(_step("pip-audit"))})

    assert _ecarts("R-12", files) == [
        Ecart(
            "R-12",
            "pip-audit n'est pas reconnu comme advisory "
            "(continue-on-error: true ou || true seul)",
        )
    ]


def test_r12_ecart_si_pip_audit_absent() -> None:
    files = _ci({"security": _job(_step("echo pip-audit-later"))})

    assert _ecarts("R-12", files) == [
        Ecart("R-12", "aucune étape du CI ne lance pip-audit")
    ]


def test_r11_ecart_liste_les_jobs_manquants() -> None:
    files = _ci({"test": _job(), "lint": _job()})

    assert _ecarts("R-11", files) == [
        Ecart("R-11", "jobs manquants : automerge, promote, security")
    ]


def test_r11_conforme_avec_jobs_en_plus() -> None:
    names = ("test", "lint", "security", "automerge", "promote", "build", "x")
    files = _ci({name: _job() for name in names})

    assert _ecarts("R-11", files) == []


def test_r11_ecart_si_jobs_de_type_inattendu() -> None:
    assert _ecarts("R-11", _ci([1])) == [
        Ecart("R-11", "aucun job lu (jobs absent ou de type inattendu)")
    ]


def _setup_uv(version: object, **extra: object) -> dict[str, object]:
    """Étape ``setup-uv`` avec cette version."""
    return {"uses": "astral-sh/setup-uv@v5", "with": {"version": version}, **extra}


def test_r09_ecart_version_uv_differente() -> None:
    files = _ci({"test": _job(_setup_uv("0.12.0"))})

    assert _ecarts("R-09", files) == [
        Ecart("R-09", "job 'test' : setup-uv version = '0.12.0', attendu '0.12.24'")
    ]


def test_r09_ecart_deux_etapes_dont_une_fausse() -> None:
    files = _ci({"test": _job(_setup_uv("0.12.24")), "lint": _job(_setup_uv("0.11.0"))})

    assert _ecarts("R-09", files) == [
        Ecart("R-09", "job 'lint' : setup-uv version = '0.11.0', attendu '0.12.24'")
    ]


def test_r09_ecart_si_version_absente() -> None:
    files = _ci({"test": _job({"uses": "astral-sh/setup-uv@v5"})})

    assert _ecarts("R-09", files) == [
        Ecart("R-09", "job 'test' : setup-uv version absent, attendu '0.12.24'")
    ]


def test_r09_ecart_aucun_setup_uv() -> None:
    files = _ci({"test": _job(_step("make test"), {"uses": 3})})

    assert _ecarts("R-09", files) == [Ecart("R-09", "aucune étape setup-uv dans le CI")]


def test_r09_conforme() -> None:
    files = _ci(
        {"test": _job(_setup_uv("0.12.24")), "lint": _job(_setup_uv("0.12.24"))}
    )

    assert _ecarts("R-09", files) == []


def _hook(*lines: str) -> Loaded:
    """Hook chargé portant ces lignes de commande."""
    return Loaded(HookData(executable=True, lines=lines))


def _tooled(
    *,
    run: str = "make test",
    makefile: Mapping[str, tuple[str, ...]] | None = None,
    hook: tuple[str, ...] = ("make lint",),
) -> ProjectFiles:
    """Projet avec CI, Makefile et hook chargés (R-10)."""
    return _project(
        ci=Loaded({"jobs": {"t": _job(_step(run))}}),
        makefile=Loaded(
            MakefileData({"test": ("pytest",)} if makefile is None else dict(makefile))
        ),
        hook=_hook(*hook),
    )


def test_r10_ecart_uvx_ruff_dans_la_ci() -> None:
    files = _tooled(run="uvx ruff@0.15.0 check")

    assert _ecarts("R-10", files) == [
        Ecart(
            "R-10",
            "'ruff@0.15.0' lu dans ci.yml : outil à épingler dans dependency-groups",
        )
    ]


def test_r10_ecart_dans_le_makefile() -> None:
    files = _tooled(makefile={"lint": ("@uvx mypy@1.9 src",)})

    assert _ecarts("R-10", files) == [
        Ecart(
            "R-10",
            "'mypy@1.9' lu dans Makefile : outil à épingler dans dependency-groups",
        )
    ]


def test_r10_ecart_dans_le_hook() -> None:
    files = _tooled(hook=("uvx ruff@0.1 check",))

    assert [e.message[:22] for e in _ecarts("R-10", files)] == [
        "'ruff@0.1' lu dans pre"
    ]


def test_r10_conforme_ligne_commentee_ignoree() -> None:
    files = _tooled(run="# uvx ruff@0.15 check\nmake test")

    assert _ecarts("R-10", files) == []


def test_r10_ignore_un_hook_ou_un_makefile_de_type_inattendu() -> None:
    files = _project(ci=Loaded({}), makefile=Loaded(3), hook=Loaded("x"))

    assert _ecarts("R-10", files) == []


def test_r20_ecart_sans_ll() -> None:
    files = _ci({"security": _job(_step("uv run bandit -r src"))})

    assert _ecarts("R-20", files) == [Ecart("R-20", "bandit lancé sans le jeton -ll")]


def test_r20_ecart_si_bandit_absent() -> None:
    files = _ci({"security": _job(_step("pip-audit"))})

    assert _ecarts("R-20", files) == [
        Ecart("R-20", "aucune étape du CI ne lance bandit")
    ]


def test_r20_conforme_directement() -> None:
    files = _ci({"security": _job(_step("bandit -r src -ll"))})

    assert _ecarts("R-20", files) == []


def test_r20_conforme_via_make() -> None:
    files = _ci(
        {"security": _job(_step("make security"))},
        {"security": ("@uv run bandit -r src -ll -q",)},
    )

    assert _ecarts("R-20", files) == []


def test_r13_separateurs_en_trop_ne_sont_pas_une_forme_bloquante() -> None:
    files = _ci({"lint": _job(_step("echo a ;; @ mypy src ;"))})

    assert [e.rule for e in _ecarts("R-13", files)] == ["R-13"]


def _hook_project(*lines: str, executable: bool = True) -> ProjectFiles:
    """Projet dont seul le hook est chargé."""
    return _project(hook=Loaded(HookData(executable=executable, lines=lines)))


def test_r22_ne_se_laisse_pas_tromper_par_make_test_unit_en_commentaire() -> None:
    files = _hook_project("set -e", "make lint", "make test-unit")

    assert _ecarts("R-22", files) == [
        Ecart("R-22", "le hook ne lance pas 'make test' de façon bloquante")
    ]


def test_r22_ecart_si_hook_non_executable() -> None:
    files = _hook_project("set -e", "make lint", "make test", executable=False)

    assert _ecarts("R-22", files) == [
        Ecart("R-22", "le hook pre-commit n'est pas exécutable")
    ]


def test_r22_conforme_avec_exec_make() -> None:
    files = _hook_project("make lint && make test || exit 1")
    assert _ecarts("R-22", files) == []
    assert _ecarts("R-22", _hook_project("set -e", "make lint", "exec make test")) == []


def test_r22_ecart_sans_make_lint() -> None:
    files = _hook_project("set -e", "make test")

    assert _ecarts("R-22", files) == [
        Ecart("R-22", "le hook ne lance pas 'make lint' de façon bloquante")
    ]


def test_r22_ecart_si_donnees_du_hook_inattendues() -> None:
    files = _project(hook=Loaded({"x": 1}))

    assert len(_ecarts("R-22", files)) == 3


def test_r14_ecart_si_py_typed_absent() -> None:
    files = _project(src_packages=("a", "b"), typed_packages=("a",))

    assert _ecarts("R-14", files) == [Ecart("R-14", "py.typed absent du paquet 'b'")]


def test_r14_conforme() -> None:
    assert _ecarts("R-14", _project(src_packages=("a",))) == []


def test_r14_sans_paquet_src() -> None:
    assert _ecarts("R-14", _project(src_packages=())) == []


def test_r23_ecart_sans_depot_git() -> None:
    assert _ecarts("R-23", _project(has_git=False)) == [
        Ecart("R-23", "le dossier du projet n'est pas un dépôt git")
    ]


def test_r23_non_evaluee_si_la_presence_de_git_est_illisible() -> None:
    spec = next(spec for spec in RULES if spec.id == "R-23")

    assert spec.evaluate(_project(git=Unreadable("illisible")), _policy()) is None


def test_r23_conforme() -> None:
    assert _ecarts("R-23", _project()) == []


def _makefile(*targets: str) -> ProjectFiles:
    """Projet dont seul le Makefile est chargé."""
    recipes: dict[str, tuple[str, ...]] = dict.fromkeys(targets, ())
    return _project(makefile=Loaded(MakefileData(recipes=recipes)))


def test_r21_ecart_liste_les_cibles_manquantes() -> None:
    assert _ecarts("R-21", _makefile("help", "test")) == [
        Ecart("R-21", "cibles Makefile manquantes : install, lint")
    ]


def test_r21_conforme() -> None:
    assert _ecarts("R-21", _makefile("help", "install", "test", "lint", "x")) == []


def test_r21_ecart_si_donnees_inattendues() -> None:
    files = _project(makefile=Loaded({"x": 1}))

    assert _ecarts("R-21", files) == [
        Ecart("R-21", "cibles Makefile manquantes : help, install, lint, test")
    ]


def _py(tool: dict[str, object]) -> ProjectFiles:
    """Projet dont le pyproject ne porte que la table ``tool``."""
    return _project(Loaded({"tool": tool}))


def test_r16_conforme() -> None:
    files = _py({"ruff": {"line-length": 88, "lint": {"ignore": ["D100"]}}})

    assert _ecarts("R-16", files) == []


def test_r16_ecart_si_longueur_differente() -> None:
    assert _ecarts("R-16", _py({"ruff": {"line-length": 100}})) == [
        Ecart("R-16", "line-length = 100, attendu 88")
    ]


def test_r16_ecart_si_longueur_booleenne() -> None:
    assert len(_ecarts("R-16", _py({"ruff": {"line-length": True}}))) == 1


def test_r16_ecart_si_e501_ignore() -> None:
    files = _py({"ruff": {"line-length": 88, "lint": {"ignore": ["E501"]}}})

    assert _ecarts("R-16", files) == [
        Ecart("R-16", "lint.ignore contient 'E501' (longueur de ligne non contrôlée)")
    ]


def test_r16_ignore_qui_n_est_pas_une_liste_n_est_pas_un_ecart() -> None:
    files = _py({"ruff": {"line-length": 88, "lint": {"ignore": "E501"}}})

    assert _ecarts("R-16", files) == []


def _mypy(**options: object) -> ProjectFiles:
    """Projet dont la table ``tool.mypy`` vaut ``options`` (strict par défaut)."""
    return _py({"mypy": {"strict": True, **options}})


def test_r18_conforme() -> None:
    assert _ecarts("R-18", _mypy()) == []


def test_r18_ecart_si_strict_faux() -> None:
    assert _ecarts("R-18", _mypy(strict=False)) == [
        Ecart("R-18", "mypy.strict = False, attendu True")
    ]


def test_r18_ecart_override_ignore_missing_imports_sur_lib_maison() -> None:
    overrides = [{"module": "linuxtools.*", "ignore_missing_imports": True}]

    assert _ecarts("R-18", _mypy(overrides=overrides)) == [
        Ecart(
            "R-18",
            "override ignore_missing_imports sur la lib maison 'linuxtools.*'",
        )
    ]


def test_r18_ecart_module_en_liste() -> None:
    overrides = [{"module": ["x", "webapitools"], "ignore_missing_imports": True}]

    assert len(_ecarts("R-18", _mypy(overrides=overrides))) == 1


def test_r18_ecart_disallow_subclassing_any_false() -> None:
    assert _ecarts("R-18", _mypy(disallow_subclassing_any=False)) == [
        Ecart("R-18", "mypy.disallow_subclassing_any = False interdit")
    ]


def test_r18_tiers_sans_stubs_admis() -> None:
    overrides = [{"module": "keyring.*", "ignore_missing_imports": True}]

    assert _ecarts("R-18", _mypy(overrides=overrides)) == []


def test_r18_override_sans_ignore_missing_imports_sur_lib_maison_admis() -> None:
    overrides = [{"module": "linuxtools", "ignore_missing_imports": False}]

    assert _ecarts("R-18", _mypy(overrides=overrides)) == []


def test_r18_ne_leve_pas_sur_overrides_de_type_inattendu() -> None:
    odd = [3, {"module": 4, "ignore_missing_imports": True}, {"module": [5]}]

    assert _ecarts("R-18", _mypy(overrides=odd)) == []
    assert _ecarts("R-18", _mypy(overrides="x")) == []


def test_r18_lib_maison_au_nom_voisin_n_est_pas_visee() -> None:
    overrides = [{"module": "linuxtools_extra", "ignore_missing_imports": True}]

    assert _ecarts("R-18", _mypy(overrides=overrides)) == []


@pytest.mark.parametrize(
    ("branch", "fail_under", "messages"),
    [
        (True, 100, []),
        (False, 100, ["coverage.run.branch = False, attendu True"]),
        (True, 90, ["coverage.report.fail_under = 90, attendu 100"]),
        (True, True, ["coverage.report.fail_under = True, attendu 100"]),
    ],
)
def test_r19_branch_et_seuil(
    branch: object, fail_under: object, messages: list[str]
) -> None:
    coverage = {"run": {"branch": branch}, "report": {"fail_under": fail_under}}

    assert _ecarts("R-19", _py({"coverage": coverage})) == [
        Ecart("R-19", message) for message in messages
    ]


def test_r19_ecart_si_coverage_absente() -> None:
    assert len(_ecarts("R-19", _py({}))) == 2


# --- T7 : contrat de la table RULES (F-12) ---------------------------------

_CHAMPS_FICHIERS = ("pyproject", "ci", "makefile", "hook", "git", "src")
_LONG = "x" * 500
_MAX_MESSAGE = 200
_MAX_SHOWN_TEST = 61  # plafond de citation d'une valeur lue (60) + 1


def _avec(files: ProjectFiles, champs: Mapping[str, FileState]) -> ProjectFiles:
    """Copie de ``files`` dont certains fichiers prennent un autre état."""
    return replace(
        files,
        pyproject=champs.get("pyproject", files.pyproject),
        ci=champs.get("ci", files.ci),
        makefile=champs.get("makefile", files.makefile),
        hook=champs.get("hook", files.hook),
        git=champs.get("git", files.git),
        src=champs.get("src", files.src),
    )


def _etats_degeneres(champ: str) -> list[FileState]:
    """Entrées dégénérées d'un fichier, y compris ses données réelles vides."""
    etats: list[FileState] = [
        Loaded({}),
        Loaded(["a", 1, None]),
        Loaded({"project": "x", "tool": 3, "jobs": 5}),
        Absent(),
        Unreadable("x"),
    ]
    if champ == "makefile":
        etats.append(Loaded(MakefileData({})))
        etats.append(Loaded(MakefileData({"lint": (), "test": ()})))
    if champ == "hook":
        etats.append(Loaded(HookData(executable=False, lines=())))
        etats.append(Loaded(HookData(executable=True, lines=())))
    return etats


def _projets_degeneres() -> list[ProjectFiles]:
    """Un champ dégénéré à la fois, puis tous les champs dans le même état."""
    projets: list[ProjectFiles] = []
    projets.extend(
        _avec(_project(), {champ: etat})
        for champ in _CHAMPS_FICHIERS
        for etat in _etats_degeneres(champ)
    )
    projets.extend(
        _avec(_project(), dict.fromkeys(_CHAMPS_FICHIERS, etat))
        for etat in (Loaded({}), Loaded([]), Absent(), Unreadable("x"))
    )
    projets.append(_project(src_packages=(), typed_packages=(), has_git=False))
    return projets


def _projets_a_valeurs_longues() -> list[ProjectFiles]:
    """Valeurs lues démesurées : les messages ne doivent pas les recopier."""
    pyproject = Loaded(
        {
            "project": {
                "requires-python": _LONG,
                "optional-dependencies": {_LONG: ["ruff", "mypy", "pytest"]},
            },
            "build-system": {"build-backend": _LONG},
            "dependency-groups": {"dev": [f"ruff=={_LONG}", f"mypy>={_LONG}"]},
            "tool": {
                "ruff": {"line-length": _LONG, "lint": {"ignore": ["E501"]}},
                "mypy": {
                    "strict": _LONG,
                    "overrides": [
                        {
                            "module": [_LONG, "linuxtools"],
                            "ignore_missing_imports": True,
                        }
                    ],
                },
                "coverage": {"run": {"branch": _LONG}},
            },
        }
    )
    ci = Loaded(
        {
            "jobs": {
                _LONG: {
                    "steps": [
                        {"uses": f"setup-uv-{_LONG}", "with": {"version": _LONG}},
                        {"run": f"ruff@{_LONG}"},
                    ]
                }
            }
        }
    )
    makefile = Loaded(MakefileData({"lint": (f"uvx mypy@{_LONG}",)}))
    hook = Loaded(HookData(executable=False, lines=(f"ruff@{_LONG}",)))
    return [
        _project(
            pyproject,
            ci=ci,
            makefile=makefile,
            hook=hook,
            src_packages=(_LONG, "b"),
            typed_packages=(),
        )
    ]


def test_rules_ids_uniques_et_continus_de_r01_a_r23() -> None:
    ids = [spec.id for spec in RULES]

    assert len(ids) == len(set(ids))
    assert set(ids) == {f"R-{n:02d}" for n in range(1, 24)}


def test_rules_chaque_exigence_est_un_id_du_cdc() -> None:
    exigences = {"F-02", "F-03", "F-04", "F-05", "F-06", "F-08", "F-13"}

    assert {spec.requirement for spec in RULES} <= exigences


def test_rules_needs_sont_des_champs_de_project_files() -> None:
    champs = {"pyproject", "ci", "makefile", "hook", "git", "src"}

    for spec in RULES:
        assert set(spec.needs) <= champs, spec.id


@pytest.mark.parametrize("spec", RULES, ids=lambda spec: spec.id)
def test_rules_contrat_pur_et_sans_exception(spec: RuleSpec) -> None:
    for files in _projets_degeneres() + _projets_a_valeurs_longues():
        avant = deepcopy(files)

        ecarts = spec.evaluate(files, _policy())

        assert ecarts is None or all(isinstance(e, Ecart) for e in ecarts)
        assert files == avant


@pytest.mark.parametrize("spec", RULES, ids=lambda spec: spec.id)
def test_rules_aucun_ecart_ne_recopie_une_valeur_longue_du_projet(
    spec: RuleSpec,
) -> None:
    """Une valeur lue de 500 caractères n'est jamais citée au-delà de 60."""
    for files in _projets_a_valeurs_longues():
        for ecart in spec.evaluate(files, _policy()) or []:
            assert _LONG[:_MAX_SHOWN_TEST] not in ecart.message, ecart


def test_r01_valeur_en_bombe_d_alias_est_citee_sans_etre_developpee() -> None:
    """10 niveaux d'alias YAML (9 renvois chacun) : citation bornée et rapide."""
    bombe: object = ["x"]
    for _niveau in range(10):
        bombe = [bombe] * 9  # alias YAML : le même objet référencé 9 fois
    files = _project(Loaded({"project": {"requires-python": bombe}}))

    debut = time.perf_counter()
    ecarts = _ecarts("R-01", files)

    assert time.perf_counter() - debut < 2  # marge large : repr() complet = heures
    assert len(ecarts) == 1
    assert len(ecarts[0].message) <= _MAX_MESSAGE


def test_r13_makefile_de_20_ko_de_cibles_croisees_est_suivi_en_temps_borne() -> None:
    """4 cibles de 500 lignes qui s'appellent : chacune n'est développée qu'une fois."""
    appels = tuple(f"make t{n}" for n in range(4)) * 125
    recipes = {f"t{n}": appels for n in range(3)} | {"t3": (*appels, "mypy src")}
    files = _ci({"lint": _job(_step("make t0"))}, recipes)

    debut = time.perf_counter()
    ecarts = _ecarts("R-13", files)

    assert time.perf_counter() - debut < 2  # marge large : sans mémo, plusieurs minutes
    assert ecarts == []


@pytest.mark.parametrize("spec", RULES, ids=lambda spec: spec.id)
def test_rules_evaluate_none_si_un_fichier_requis_n_est_pas_charge(
    spec: RuleSpec,
) -> None:
    for champ in spec.needs:
        for etat in (Absent(), Unreadable("x")):
            autres = dict.fromkeys(spec.needs, Loaded({}))
            files = _avec(_project(), {**autres, champ: etat})

            assert spec.evaluate(files, _policy()) is None


def test_ecart_borne_un_message_de_plus_de_200_caracteres() -> None:
    ecart = Ecart("R-99", "é" * 500)

    assert ecart.message == "é" * 199 + "…"
    assert Ecart("R-99", "é" * 200).message == "é" * 200


@pytest.mark.parametrize(
    ("rule", "run"),
    [
        ("R-20", "uvx bandit@1.9.4 -r src -ll"),
        ("R-20", "uv tool run bandit -r src -ll"),
        ("R-13", "python -m mypy src"),
        ("R-13", "uv run --frozen mypy src"),
        ("R-12", "exec pip-audit"),
    ],
)
def test_regle_d_outil_reconnait_le_programme_lance(rule: str, run: str) -> None:
    files = _ci({"job": _job(_step(run))})

    assert not any(
        "aucune étape du CI ne lance" in ecart.message for ecart in _ecarts(rule, files)
    )


@pytest.mark.parametrize(
    ("rule", "run", "tool"),
    [
        ("R-13", "uv tool install mypy", "mypy"),
        ("R-12", "echo pip-audit", "pip-audit"),
        ("R-20", "uv pip install bandit -ll", "bandit"),
    ],
)
def test_regle_d_outil_ignore_un_outil_seulement_cite(
    rule: str, run: str, tool: str
) -> None:
    files = _ci({"job": _job(_step(run))})

    assert _ecarts(rule, files) == [Ecart(rule, f"aucune étape du CI ne lance {tool}")]


@pytest.mark.parametrize(
    ("rule", "run", "variables"),
    [
        ("R-13", "$(UV_RUN) mypy src", {"UV_RUN": "uv run"}),
        ("R-13", "${UV_RUN} mypy src", {"UV_RUN": "uv run"}),
        ("R-13", "$(MYPY) src", {"MYPY": "uv run mypy"}),
        ("R-13", "$(CHECK) src", {"CHECK": "$(UV_RUN) mypy", "UV_RUN": "uv run"}),
        ("R-13", "uv run --group dev mypy src", {}),
        ("R-13", "uv run --python 3.12 --frozen mypy src", {}),
        ("R-13", "MYPY_CACHE_DIR=x mypy src", {}),
        ("R-12", "uv export | uvx pip-audit", {}),
        ("R-12", "uv run --with pip-audit==2.7 pip-audit", {}),
        ("R-12", "uvx --from pip-audit pip-audit", {}),
        ("R-12", "echo début ; pip-audit", {}),
    ],
)
def test_programme_lance_resout_variables_options_et_separateurs(
    rule: str, run: str, variables: dict[str, str]
) -> None:
    files = _ci({"job": _job(_step(run))}, variables=variables)

    assert not any(
        "aucune étape du CI ne lance" in ecart.message for ecart in _ecarts(rule, files)
    )


@pytest.mark.parametrize(
    ("run", "variables"),
    [
        ("$(INCONNUE) mypy src", {}),
        ("$(MYPY) src", {"MYPY": "$(MYPY)"}),  # boucle : jamais résolue
        ("uv run --group mypy src", {}),  # la valeur de l'option n'est pas le programme
        (
            "$(A) src",
            {"A": "$(B)", "B": "$(C)", "C": "$(D)", "D": "mypy"},
        ),  # trop profond
    ],
)
def test_programme_lance_variable_inconnue_ou_trop_profonde_est_non_reconnue(
    run: str, variables: dict[str, str]
) -> None:
    files = _ci({"job": _job(_step(run))}, variables=variables)

    assert _ecarts("R-13", files) == [Ecart("R-13", "aucune étape du CI ne lance mypy")]


@pytest.mark.parametrize(
    "run",
    [
        "uv run --package foo mypy src",
        "uv run --only-group dev mypy src",
        "uv run --no-group docs mypy src",
        "uv run --directory sous-dossier mypy src",
        "uv run --env-file .env mypy src",
    ],
)
def test_programme_lance_saute_les_options_a_valeur_de_uv(run: str) -> None:
    files = _ci({"job": _job(_step(run))})

    assert _ecarts("R-13", files) == []


def test_programme_lance_resout_les_variables_puis_decoupe() -> None:
    files = _ci(
        {"job": _job(_step("$(LINT)"))}, variables={"LINT": "ruff check && mypy src"}
    )

    assert not any(
        "aucune étape du CI ne lance" in ecart.message
        for ecart in _ecarts("R-13", files)
    )


def test_programme_lance_400_prefixes_dans_le_ci() -> None:
    run = "uvx " * 200 + "exec " * 200 + "mypy src"
    files = _ci({"job": _job(_step(run))})

    assert not any(
        "aucune étape du CI ne lance" in ecart.message
        for ecart in _ecarts("R-13", files)
    )


def test_programme_lance_400_prefixes_dans_le_makefile() -> None:
    recette = "uvx " * 200 + "exec " * 200 + "make lint"
    files = _ci(
        {"job": _job(_step("make all"))},
        {"all": (recette,), "lint": ("mypy src",)},
    )

    assert not any(
        "aucune étape du CI ne lance" in ecart.message
        for ecart in _ecarts("R-13", files)
    )


def test_r13_suit_make_avec_variable_dans_la_recette() -> None:
    files = _ci(
        {"lint": _job(_step("make lint"))},
        {"lint": ("@$(UV_RUN) mypy src",)},
        {"UV_RUN": "uv run"},
    )

    assert _ecarts("R-13", files) == []


def test_r18_ecart_override_sur_un_module_de_la_lib_maison() -> None:
    overrides = [{"module": "linuxtools.logging", "ignore_missing_imports": True}]

    assert _ecarts("R-18", _mypy(overrides=overrides)) == [
        Ecart(
            "R-18",
            "override ignore_missing_imports sur la lib maison 'linuxtools.logging'",
        )
    ]


def test_r18_ignore_un_module_qui_a_seulement_le_meme_prefixe() -> None:
    overrides = [{"module": "linuxtoolsx", "ignore_missing_imports": True}]

    assert _ecarts("R-18", _mypy(overrides=overrides)) == []


@pytest.mark.parametrize("rule", ["R-05", "R-14"])
def test_regles_de_layout_non_evaluables_si_src_illisible(rule: str) -> None:
    files = _avec(_project(Loaded({}), src_packages=()), {"src": Unreadable("x")})
    spec = next(spec for spec in RULES if spec.id == rule)

    assert spec.evaluate(files, _policy()) is None


def _plus_long_lancement(files: ProjectFiles) -> int:
    """Longueur du plus long programme stocké (lancements compacts)."""
    return max(
        (len(item.program) for item in _analyse_cached(files).launches), default=0
    )


@pytest.mark.parametrize(
    ("run", "variables"),
    [
        ("a " * 500_000, {}),  # ~1 Mio sans variable : jamais stocké
        ("$(A)" * 400, {"A": "x" * 200}),  # substitution qui multiplie par 50
        ("$(A) mypy", {"A": "$(B)" * 50, "B": "$(C)" * 50, "C": "x" * 200}),
    ],
    ids=["1-mio-sans-variable", "substitution-x50", "trois-niveaux"],
)
def test_lancements_du_ci_amplificateur_restent_bornes(
    run: str, variables: dict[str, str]
) -> None:
    files = _ci({"job": _job(_step(run))}, variables=variables)

    debut = time.perf_counter()
    plus_long = _plus_long_lancement(files)

    assert plus_long <= _MAX_COMMAND
    assert time.perf_counter() - debut < 5


@pytest.mark.parametrize("suffixe", ["", " || true"])
def test_lancements_du_makefile_recursif_amplificateur_restent_bornes(
    suffixe: str,
) -> None:
    ligne = "$(A)" * 400
    cibles = {f"t{i}": (f"make t{i + 1} {ligne}{suffixe}",) for i in range(2000)}
    files = _ci(
        {"job": _job(_step("make t0")), "adv": _job(_step("make t1 || true"))},
        cibles,
        {"A": "x" * 200},
    )

    debut = time.perf_counter()
    plus_long = _plus_long_lancement(files)

    assert plus_long <= _MAX_COMMAND
    assert time.perf_counter() - debut < 5


def test_r12_ligne_bloquante_abandonnee_a_cote_d_un_advisory_court_est_un_ecart() -> (
    None
):
    """``pip-audit`` bloquant de plus de 2000 caractères : jamais un faux conforme."""
    longue = ("uv run pip-audit " + "--ignore-vuln X " * 400).strip()
    files = _ci(
        {"security": _job(_step(longue), _step("pip-audit || true"))},
    )

    assert _ecarts("R-12", files) == [
        Ecart("R-12", f"ligne de {len(longue)} caractères non analysée")
    ]


def test_r12_signale_une_ligne_trop_longue_apres_resolution_une_seule_fois() -> None:
    """Ligne courte, trop longue seulement une fois ``$(A)`` résolu (2005 car.).

    L'écart d'analyse est émis par R-12 seulement, jamais répété par R-13 ni R-20.
    """
    files = _ci({"job": _job(_step("$(A) mypy"))}, variables={"A": "x" * 2000})
    ecart = Ecart("R-12", "ligne de 2005 caractères non analysée")

    assert ecart in _ecarts("R-12", files)
    for rule in ("R-13", "R-20"):
        assert all("non analysée" not in e.message for e in _ecarts(rule, files))


def test_regles_de_lancement_partagent_une_seule_analyse_par_projet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    appels: list[ProjectFiles] = []
    reelle = rules._analyse

    def espion(files: ProjectFiles) -> rules._Analysis:
        appels.append(files)
        return reelle(files)

    monkeypatch.setattr(rules, "_analyse", espion)
    files = _ci({"job": _job(_step("uv run bandit -ll\nmypy"))})

    for rule in ("R-12", "R-13", "R-20"):
        _ecarts(rule, files)

    assert len(appels) == 1


def _pic_et_duree(files: ProjectFiles) -> tuple[int, float]:
    """Pic mémoire (octets, tracemalloc) et durée de R-12, R-13 et R-20."""
    tracemalloc.start()
    debut = time.perf_counter()
    try:
        for rule in ("R-12", "R-13", "R-20"):
            _ecarts(rule, files)
        duree = time.perf_counter() - debut
        _courant, pic = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return pic, duree


@pytest.mark.parametrize("forme", ["ci", "makefile"])
def test_ci_et_makefile_de_1_mio_restent_bornes_en_memoire_et_en_temps(
    forme: str,
) -> None:
    """~1 Mio de courtes commandes : budget épuisé, écart, ressources bornées."""
    lignes = ["uv run mypy src"] * 70_000  # ~1 Mio
    if forme == "ci":
        files = _ci({"job": _job(_step("\n".join(lignes)))})
    else:
        files = _ci({"job": _job(_step("make t"))}, {"t": tuple(lignes)})
    taille = sum(len(ligne) + 1 for ligne in lignes)
    assert taille > 1_000_000

    pic, duree = _pic_et_duree(files)

    assert Ecart("R-12", "budget d'analyse dépassé") in _ecarts("R-12", files)
    assert all("budget" not in e.message for e in _ecarts("R-13", files))
    assert pic < 30_000_000
    assert duree < 10


def _cas_advisory(forme: str, programme: str) -> ProjectFiles:
    """CI qui lance ``programme`` sous la forme advisory ``forme``."""
    cmd = f"uv run {programme} src"
    coe = "continue-on-error"
    if forme == "recette-moins":
        return _ci({"j": _job(_step("make c"))}, {"c": (f"-{cmd}",)})
    if forme == "recette-arobase-moins":
        return _ci({"j": _job(_step("make c"))}, {"c": (f"@-{cmd}",)})
    if forme == "expression-sur-l-etape":
        return _ci({"j": _job(_step(cmd, **{coe: "${{ matrix.experimental }}"}))})
    if forme == "expression-sur-le-job":
        return _ci({"j": _job(_step(cmd), **{coe: "${{ always() }}"})})
    suffixes = {
        "or-true-colle": "||true",
        "or-deux-points": "|| :",
        "or-exit-0": "|| exit 0",
        "point-virgule-true": "; true",
    }
    return _ci({"j": _job(_step(f"{cmd} {suffixes[forme]}"))})


_FORMES_ADVISORY = [
    "recette-moins",
    "recette-arobase-moins",
    "expression-sur-l-etape",
    "expression-sur-le-job",
    "or-true-colle",
    "or-deux-points",
    "or-exit-0",
    "point-virgule-true",
]


@pytest.mark.parametrize("forme", _FORMES_ADVISORY)
def test_r13_mypy_advisory_sous_chaque_forme_est_un_ecart(forme: str) -> None:
    files = _cas_advisory(forme, "mypy")

    assert [e.rule for e in _ecarts("R-13", files)] == ["R-13"]


def test_r12_pip_audit_or_deux_points_est_reconnu_advisory() -> None:
    assert _ecarts("R-12", _cas_advisory("or-deux-points", "pip-audit")) == []


@pytest.mark.parametrize(
    "forme", [forme for forme in _FORMES_ADVISORY if forme != "or-deux-points"]
)
def test_r12_pip_audit_forme_advisory_non_exacte_est_un_ecart(forme: str) -> None:
    files = _cas_advisory(forme, "pip-audit")

    assert [e.rule for e in _ecarts("R-12", files)] == ["R-12"]


@pytest.mark.parametrize("valeur", [False, "false"])
def test_r13_continue_on_error_faux_litteral_reste_bloquant(valeur: object) -> None:
    files = _ci({"j": _job(_step("mypy src", **{"continue-on-error": valeur}))})

    assert _ecarts("R-13", files) == []


def test_hook_a_5000_prefixes_n_est_pas_decoupe_par_recursion() -> None:
    """5000 préfixes sur une ligne de hook : R-22 sans ``RecursionError``."""
    ligne = "exec " * 5000 + "make lint && make test || exit 1"
    files = _hook_project(ligne)

    assert _ecarts("R-22", files) == []


# --- Révision 6 : bloquant seulement sous une forme reconnue (F45) -----------------

_COE = "continue-on-error"


def _ci_make(
    jobs: object, recipes: Mapping[str, tuple[str, ...]], *, ignore: bool = False
) -> ProjectFiles:
    """CI et Makefile dont ``ignore`` pose ``.IGNORE`` ou ``MAKEFLAGS += -i``."""
    makefile = MakefileData(dict(recipes), ignores_errors=ignore)
    return _project(ci=Loaded({"jobs": jobs}), makefile=Loaded(makefile))


_FORMES_R13_NON_RECONNUES = {
    "tee": _ci({"j": _job(_step("uv run mypy src | tee log"))}),
    "or-echo": _ci({"j": _job(_step("uv run mypy src || echo ko"))}),
    "exit-0": _ci({"j": _job(_step("uv run mypy src; exit 0"))}),
    "or-fin-de-ligne": _ci({"j": _job(_step("uv run mypy src ||\ntrue"))}),
    "set-plus-e": _ci({"j": _job(_step("set +e\nuv run mypy src"))}),
    "if-etape": _ci({"j": _job(_step("uv run mypy src", **{"if": "false"}))}),
    "if-job": _ci({"j": _job(_step("uv run mypy src"), **{"if": "false"})}),
    "esperluette": _ci({"j": _job(_step("uv run mypy src &"))}),
    "expression-faux": _ci({"j": _job(_step("mypy src", **{_COE: "${{ false }}"}))}),
    "recette-continuee": _ci_make(
        {"j": _job(_step("make tc"))}, {"tc": ("uv run mypy src || true",)}
    ),
    "ignore": _ci_make(
        {"j": _job(_step("make tc"))}, {"tc": ("uv run mypy src",)}, ignore=True
    ),
    "make-i": _ci_make({"j": _job(_step("make -i tc"))}, {"tc": ("mypy src",)}),
    "make-keep-going": _ci_make(
        {"j": _job(_step("make --keep-going tc"))}, {"tc": ("mypy src",)}
    ),
    "make-ik": _ci_make({"j": _job(_step("make -ik tc"))}, {"tc": ("mypy src",)}),
}


@pytest.mark.parametrize("forme", _FORMES_R13_NON_RECONNUES)
def test_r13_forme_non_reconnue_comme_bloquante_est_un_ecart(forme: str) -> None:
    files = _FORMES_R13_NON_RECONNUES[forme]

    assert [e.rule for e in _ecarts("R-13", files)] == ["R-13"]


@pytest.mark.parametrize(
    "ligne", ["make lint || true", "make lint | cat", "make lint; make test"]
)
def test_r22_lancement_non_bloquant_est_un_ecart(ligne: str) -> None:
    files = _hook_project("set -e", ligne, "make test")

    assert [e.rule for e in _ecarts("R-22", files)] == ["R-22"]


@pytest.mark.parametrize(
    "lignes",
    [
        ("exit 0", "make lint", "make test"),
        ("set +e", "make lint", "make test"),
        ("set -e", "set +e", "make lint", "make test"),
        ("set -e", "set +o errexit", "make lint", "make test"),
        ("make lint", "make test"),
        ("set -e", "make -i lint", "make test"),
        ("set -e", "make lint \\", "make test"),
        ("set -e", "exit", "make lint", "make test"),
        ("set -e", "exit $CODE", "make lint", "make test"),
        ("make lint || exit 0", "make test || exit 0"),
    ],
)
def test_r22_hook_qui_masque_l_echec_est_un_ecart(lignes: tuple[str, ...]) -> None:
    assert {e.rule for e in _ecarts("R-22", _hook_project(*lignes))} == {"R-22"}


def test_r22_makefile_qui_ignore_les_erreurs_est_un_ecart() -> None:
    makefile = Loaded(MakefileData({}, ignores_errors=True))
    hook = _hook_project("set -e", "make lint", "make test")
    files = replace(hook, makefile=makefile)

    assert {e.rule for e in _ecarts("R-22", files)} == {"R-22"}


@pytest.mark.parametrize(
    "coe", ["${{ false }}", "${{ github.event_name == 'push' }}", "${{ always() }}"]
)
def test_r12_expression_quelconque_n_est_pas_un_advisory_reconnu(coe: str) -> None:
    files = _ci({"s": _job(_step("uv run pip-audit", **{_COE: coe}))})

    assert [e.rule for e in _ecarts("R-12", files)] == ["R-12"]


@pytest.mark.parametrize(
    "ligne",
    [
        "uv run pip-audit; echo x || true",
        "uv run pip-audit | tee log || true",
        "uv run pip-audit || echo ko",
        "-uv run pip-audit",
        "uv run pip-audit ||true",
    ],
)
def test_r12_forme_advisory_non_exacte_est_un_ecart(ligne: str) -> None:
    files = _ci({"s": _job(_step(ligne))})

    assert [e.rule for e in _ecarts("R-12", files)] == ["R-12"]


def test_r12_expression_vrai_litterale_est_reconnue_advisory() -> None:
    files = _ci({"s": _job(_step("uv run pip-audit", **{_COE: "${{ true }}"}))})

    assert _ecarts("R-12", files) == []


def test_r13_chaine_de_et_logiques_reste_bloquante() -> None:
    files = _ci({"j": _job(_step("uv sync && uv run mypy src"))})

    assert _ecarts("R-13", files) == []


# --- Révision 7 : sémantique du hook (F48, F50) -------------------------------------


@pytest.mark.parametrize(
    "lignes",
    [
        ("set -e", "make lint", "make test"),
        ("set -eu", "make lint", "make test"),
        ("set -euo pipefail", "make lint", "make test"),
        ("set -o errexit", "make lint", "make test"),
        ("make lint && make test || exit 1",),
        ("make lint || exit 1", "make test || exit 1"),
        ("make lint || exit 2", "make test || exit 2"),
        # garde de sortie non nulle : ne coupe pas l'analyse (hook réel type)
        (
            "set -e",
            "if ! command -v uv >/dev/null 2>&1; then",
            "echo absent >&2",
            "exit 1",
            "fi",
            "make lint",
            "make test",
        ),
        ("command -v uv || exit 1", "set -e", "make lint", "make test"),
        ("set -e", "set +e", "set -e", "make lint", "make test"),
    ],
)
def test_r22_hook_dont_l_echec_arrete_le_hook_est_conforme(
    lignes: tuple[str, ...],
) -> None:
    assert _ecarts("R-22", _hook_project(*lignes)) == []


def test_r22_hook_sans_set_e_est_un_ecart_sur_les_deux_cibles() -> None:
    files = _hook_project("make lint", "make test")

    assert _ecarts("R-22", files) == [
        Ecart("R-22", "le hook ne lance pas 'make lint' de façon bloquante"),
        Ecart("R-22", "le hook ne lance pas 'make test' de façon bloquante"),
    ]


def test_r13_set_plus_o_errexit_annule_la_forme_bloquante() -> None:
    files = _ci({"j": _job(_step("set +o errexit\nuv run mypy src"))})

    assert [e.rule for e in _ecarts("R-13", files)] == ["R-13"]


# --- Révision 8 : une chaîne de && ne garde que sa dernière commande (F57) ----------


@pytest.mark.parametrize(
    "lignes",
    [
        ("make lint && make test", "echo fini"),
        ("make lint && make test", "exit 0"),
        ("set -e", "make lint && echo ok", "make test"),
        ("set -e", "make lint && make test", "echo fini"),
    ],
)
def test_r22_chaine_de_et_ne_garde_que_sa_derniere_commande(
    lignes: tuple[str, ...],
) -> None:
    ecarts = [e.message for e in _ecarts("R-22", _hook_project(*lignes))]

    assert "le hook ne lance pas 'make lint' de façon bloquante" in ecarts


@pytest.mark.parametrize(
    "lignes",
    [
        ("set -e", "make lint", "make test"),
        ("set -e", "echo ok && make lint", "make test"),
        ("set -e", "a && make lint", "make test"),
        ("make lint && make test || exit 1",),
        ("command -v uv || exit 1", "set -e", "make lint", "make test"),
    ],
)
def test_r22_temoins_conformes_de_la_chaine_de_et(lignes: tuple[str, ...]) -> None:
    assert _ecarts("R-22", _hook_project(*lignes)) == []


def test_r13_commande_non_finale_d_une_chaine_n_est_pas_bloquante() -> None:
    files = _ci({"j": _job(_step("uv run mypy src && echo ok\necho fini"))})

    assert [e.message for e in _ecarts("R-13", files)] == [
        (
            "aucun lancement de mypy n'est de forme bloquante reconnue "
            "(advisory ou forme douteuse)"
        )
    ]
