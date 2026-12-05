"""Tests de ``linuxtools.devtools.snapshot`` (instantané d'un projet)."""

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from linuxtools.devtools import safefile
from linuxtools.devtools.snapshot import (
    Absent,
    HookData,
    Loaded,
    MakefileData,
    MissingExtraError,
    Unreadable,
    read_project,
)

_CI = ".forgejo/workflows/ci.yml"


def _ecrire(projet: Path, relatif: str, contenu: str) -> Path:
    """Écrit un fichier de projet sous ``projet`` et le retourne."""
    fichier = projet / relatif
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(contenu, encoding="utf-8")
    return fichier


def test_read_project_ci_yaml_dangereux_n_est_pas_execute(tmp_path: Path) -> None:
    """Un tag YAML d'exécution est rejeté par ``safe_load``, rien n'est lancé."""
    projet = tmp_path / "p"
    temoin = tmp_path / "pwned"
    _ecrire(
        projet,
        ".forgejo/workflows/ci.yml",
        f'x: !!python/object/apply:os.system ["touch {temoin}"]\n',
    )

    fichiers = read_project(projet)

    assert fichiers.ci == Unreadable("YAML invalide")
    assert not temoin.exists()


def test_read_project_fichier_au_dela_du_plafond_est_illisible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un fichier plus gros que le plafond est refusé."""
    monkeypatch.setattr(safefile, "MAX_FILE_BYTES", 10)
    _ecrire(tmp_path, "pyproject.toml", "a" * 11)

    assert read_project(tmp_path).pyproject == Unreadable("fichier trop gros")


def test_read_project_lien_symbolique_est_refuse(tmp_path: Path) -> None:
    """Un fichier de projet qui est un lien symbolique n'est jamais suivi."""
    dehors = _ecrire(tmp_path / "dehors", "secret.toml", "a = 1\n")
    projet = tmp_path / "p"
    projet.mkdir()
    (projet / "pyproject.toml").symlink_to(dehors)

    assert read_project(projet).pyproject == Unreadable("lien symbolique refusé")


def test_read_project_chemin_qui_est_un_dossier_est_illisible(
    tmp_path: Path,
) -> None:
    """Un dossier à la place d'un fichier n'est pas lu."""
    (tmp_path / "Makefile").mkdir()

    assert read_project(tmp_path).makefile == Unreadable("n'est pas un fichier")


def test_read_project_toml_invalide_est_illisible(tmp_path: Path) -> None:
    """Un TOML tronqué est signalé sans recopier son contenu (A-06)."""
    _ecrire(tmp_path, "pyproject.toml", "[project\nname = ")

    assert read_project(tmp_path).pyproject == Unreadable("TOML invalide")


def test_read_project_utf8_invalide_est_illisible(tmp_path: Path) -> None:
    """Des octets non UTF-8 donnent ``Unreadable``."""
    (tmp_path / "pyproject.toml").write_bytes(b"\xff\xfe")

    assert read_project(tmp_path).pyproject == Unreadable("UTF-8 invalide")


def test_read_project_yaml_syntaxe_invalide_est_illisible(tmp_path: Path) -> None:
    """Un YAML mal formé donne ``Unreadable('YAML invalide')``."""
    _ecrire(tmp_path, _CI, "a: [1, 2\n")

    assert read_project(tmp_path).ci == Unreadable("YAML invalide")


@pytest.mark.parametrize("contenu", ["- a\n", "texte\n", ""])
def test_read_project_yaml_racine_non_mapping_est_illisible(
    tmp_path: Path, contenu: str
) -> None:
    """Une racine YAML liste, scalaire ou vide est refusée."""
    _ecrire(tmp_path, _CI, contenu)

    assert read_project(tmp_path).ci == Unreadable("racine YAML inattendue")


def test_read_project_fichiers_absents(tmp_path: Path) -> None:
    """Un dossier vide donne quatre ``Absent`` et aucun fait système."""
    fichiers = read_project(tmp_path)

    assert fichiers.pyproject == Absent()
    assert fichiers.ci == Absent()
    assert fichiers.makefile == Absent()
    assert fichiers.hook == Absent()
    assert fichiers.git == Loaded(False)
    assert fichiers.src_packages == ()
    assert fichiers.typed_packages == ()


def test_read_project_dossier_inexistant_donne_tout_absent(tmp_path: Path) -> None:
    """Un projet inexistant ne lève pas : tout est ``Absent``."""
    fichiers = read_project(tmp_path / "nulle-part")

    assert fichiers.name == "nulle-part"
    assert fichiers.pyproject == Absent()
    assert fichiers.git == Loaded(False)


def test_read_project_lit_pyproject_et_ci(tmp_path: Path) -> None:
    """Cas nominal ; la clé ``on:`` devient ``True`` (YAML 1.1, documenté)."""
    _ecrire(tmp_path, "pyproject.toml", '[project]\nname = "x"\n')
    _ecrire(tmp_path, _CI, "on: push\njobs:\n  test:\n    steps: []\n")
    (tmp_path / ".git").mkdir()

    fichiers = read_project(tmp_path)

    assert fichiers.name == tmp_path.name
    assert fichiers.pyproject == Loaded({"project": {"name": "x"}})
    assert fichiers.ci == Loaded({True: "push", "jobs": {"test": {"steps": []}}})
    assert fichiers.git == Loaded(True)


def test_read_project_makefile_cibles_et_recettes(tmp_path: Path) -> None:
    """Recettes sans commentaires ; ``.PHONY`` et affectations exclus."""
    _ecrire(
        tmp_path,
        "Makefile",
        ".PHONY: lint test\n"
        "VAR := x\n"
        "# commentaire\n"
        "lint: format-check\n"
        "\t@# note\n"
        "\t# autre note\n"
        "\n"
        "\truff check\n"
        "\t@mypy src\n"
        "a b:\n"
        "\tignoré\n"
        "test:\n"
        "\tpytest\n"
        "test:\n"
        "\tcoverage\n",
    )

    fichiers = read_project(tmp_path)

    assert fichiers.makefile == Loaded(
        MakefileData(
            {
                "lint": ("ruff check", "@mypy src"),
                "test": ("pytest", "coverage"),
            },
            {"VAR": "x"},
        )
    )


def test_read_project_makefile_variables_affectations_simples(
    tmp_path: Path,
) -> None:
    """``=``, ``:=``, ``?=`` sont lus ; ``+=``, ``export`` et recettes non."""
    _ecrire(
        tmp_path,
        "Makefile",
        "UV_RUN = uv run  # lance dans l'env\n"
        "MYPY:=$(UV_RUN) mypy\n"
        "PYTHON ?= python3\n"
        "PYTHON ?= python2\n"
        "FLAGS += -v\n"
        "export SECRET = x\n"
        "TROP_LONG = " + "x" * 201 + "\n"
        "lint:\n"
        "\tFOO = ignoré\n",
    )

    fichiers = read_project(tmp_path)

    assert fichiers.makefile == Loaded(
        MakefileData(
            {"lint": ("FOO = ignoré",)},
            {"UV_RUN": "uv run", "MYPY": "$(UV_RUN) mypy", "PYTHON": "python3"},
        )
    )


def test_read_project_makefile_recette_continuee_est_jointe(tmp_path: Path) -> None:
    _ecrire(tmp_path, "Makefile", "lint:\n\tuv run mypy src \\\n\t  || true\n")

    assert read_project(tmp_path).makefile == Loaded(
        MakefileData({"lint": ("uv run mypy src || true",)})
    )


@pytest.mark.parametrize(
    "ligne",
    [
        ".IGNORE:",
        ".IGNORE: tc",
        "MAKEFLAGS += -i",
        "MAKEFLAGS := -sk",
        "MAKEFLAGS=--keep-going",
        "export MAKEFLAGS += -i",
        "override MAKEFLAGS := -k",
        "export override MAKEFLAGS=--ignore-errors",
    ],
)
def test_read_project_makefile_qui_ignore_les_erreurs_est_signale(
    tmp_path: Path, ligne: str
) -> None:
    _ecrire(tmp_path, "Makefile", f"{ligne}\ntc:\n\tmypy src\n")

    data = read_project(tmp_path).makefile
    assert isinstance(data, Loaded)
    assert isinstance(data.data, MakefileData)
    assert data.data.ignores_errors


def test_read_project_makefile_makeflags_sans_i_ni_k_n_ignore_rien(
    tmp_path: Path,
) -> None:
    _ecrire(tmp_path, "Makefile", "MAKEFLAGS += -j4 --no-print-directory\n")

    data = read_project(tmp_path).makefile
    assert isinstance(data, Loaded)
    assert isinstance(data.data, MakefileData)
    assert not data.data.ignores_errors


def test_read_project_makefile_recette_sans_cible_est_ignoree(
    tmp_path: Path,
) -> None:
    """Une ligne de recette avant toute cible n'appartient à aucune cible."""
    _ecrire(tmp_path, "Makefile", "\torphelin\nhelp:\n\techo\n")

    assert read_project(tmp_path).makefile == Loaded(MakefileData({"help": ("echo",)}))


def test_read_project_hook_executable_et_lignes(tmp_path: Path) -> None:
    """Hook ``chmod 755`` : commentaires et lignes vides retirés."""
    hook = _ecrire(
        tmp_path,
        ".githooks/pre-commit",
        "#!/bin/sh\n# commentaire\n\n  make lint  \nmake test\n",
    )
    hook.chmod(0o755)

    assert read_project(tmp_path).hook == Loaded(
        HookData(executable=True, lines=("make lint", "make test"))
    )


def test_read_project_hook_non_executable(tmp_path: Path) -> None:
    """Un hook en ``644`` n'est pas exécutable."""
    hook = _ecrire(tmp_path, ".githooks/pre-commit", "make lint\n")
    hook.chmod(0o644)

    assert read_project(tmp_path).hook == Loaded(
        HookData(executable=False, lines=("make lint",))
    )


def test_read_project_paquets_src_et_py_typed(tmp_path: Path) -> None:
    """Paquets triés, ``py.typed`` repéré, ``.egg-info`` et non-paquets ignorés."""
    _ecrire(tmp_path, "src/b/__init__.py", "")
    _ecrire(tmp_path, "src/a/__init__.py", "")
    _ecrire(tmp_path, "src/a/py.typed", "")
    _ecrire(tmp_path, "src/x.egg-info/__init__.py", "")
    _ecrire(tmp_path, "src/sans_init/mod.py", "")
    _ecrire(tmp_path, "src/module.py", "")

    fichiers = read_project(tmp_path)

    assert fichiers.src_packages == ("a", "b")
    assert fichiers.typed_packages == ("a",)


def test_read_project_sans_pyyaml_leve_missing_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sans PyYAML, la lecture d'un ``ci.yml`` échoue fermé."""
    _ecrire(tmp_path, _CI, "jobs: {}\n")
    monkeypatch.setitem(sys.modules, "yaml", None)

    with pytest.raises(MissingExtraError, match="conformity"):
        read_project(tmp_path)


@pytest.mark.parametrize(
    ("cible", "champ"),
    [
        (".forgejo", "ci"),
        (".githooks", "hook"),
    ],
)
def test_read_project_lien_sur_un_dossier_de_projet_est_refuse(
    tmp_path: Path, cible: str, champ: str
) -> None:
    """Un dossier de projet en lien vers l'extérieur n'est jamais suivi."""
    dehors = tmp_path / "dehors"
    _ecrire(dehors, "workflows/ci.yml", "jobs: {}\n")
    _ecrire(dehors, "pre-commit", "make lint\n")
    projet = tmp_path / "racine" / "p"
    projet.mkdir(parents=True)
    (projet / cible).symlink_to(dehors)

    assert getattr(read_project(projet), champ) == Unreadable("lien symbolique refusé")


def test_read_project_lien_sur_src_n_expose_aucun_paquet(tmp_path: Path) -> None:
    """Un ``src`` en lien vers l'extérieur n'est pas parcouru."""
    _ecrire(tmp_path / "dehors", "pkg/__init__.py", "")
    projet = tmp_path / "racine" / "p"
    projet.mkdir(parents=True)
    (projet / "src").symlink_to(tmp_path / "dehors")

    assert read_project(projet).src_packages == ()


def test_read_project_lien_sur_le_dossier_projet_est_refuse(tmp_path: Path) -> None:
    """Le dossier du projet lui-même, en lien, n'est ni lu ni parcouru."""
    _ecrire(tmp_path / "dehors", "pyproject.toml", "a = 1\n")
    _ecrire(tmp_path / "dehors", "src/pkg/__init__.py", "")
    racine = tmp_path / "racine"
    racine.mkdir()
    (racine / "p").symlink_to(tmp_path / "dehors")

    fichiers = read_project(racine / "p")

    assert fichiers.pyproject == Unreadable("lien symbolique refusé")
    assert fichiers.src_packages == ()


def test_read_project_dossiers_en_traversee_seule_restent_lisibles(
    tmp_path: Path, dossier_en_traversee_seule: Callable[[Path], None]
) -> None:
    """``--root`` et dossier de projet sans lecture : ni R-00 ni R-23 faux."""
    projet = tmp_path / "racine" / "p"
    _ecrire(projet, "pyproject.toml", "a = 1\n")
    (projet / ".git").mkdir()
    dossier_en_traversee_seule(tmp_path / "racine")
    dossier_en_traversee_seule(projet)

    fichiers = read_project(projet)

    assert fichiers.pyproject == Loaded({"a": 1})
    assert fichiers.makefile == Absent()
    assert fichiers.git == Loaded(True)


def test_read_project_lien_sur_un_paquet_de_src_n_est_pas_suivi(
    tmp_path: Path,
) -> None:
    """Un paquet ou un ``py.typed`` en lien symbolique n'est ni compté ni typé."""
    _ecrire(tmp_path / "dehors", "__init__.py", "")
    _ecrire(tmp_path / "dehors", "py.typed", "")
    projet = tmp_path / "racine" / "p"
    _ecrire(projet, "src/vrai/__init__.py", "")
    (projet / "src" / "lien").symlink_to(tmp_path / "dehors")
    (projet / "src" / "vrai" / "py.typed").symlink_to(tmp_path / "dehors" / "py.typed")

    fichiers = read_project(projet)

    assert fichiers.src_packages == ("vrai",)
    assert fichiers.typed_packages == ()


def _lstat_refuse(monkeypatch: pytest.MonkeyPatch, nom: str) -> None:
    """``os.lstat`` lève ``PermissionError`` pour le chemin nommé ``nom``."""
    reel = os.lstat

    def _refus(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(os.fsdecode(path)).name == nom:
            raise PermissionError("secret")
        return reel(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", _refus)


def test_read_project_erreur_systeme_sur_git_est_non_evaluable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Une ``OSError`` de ``os.lstat`` sur ``.git`` n'est pas « pas de dépôt »."""
    _ecrire(tmp_path, "src/pkg/__init__.py", "")
    _lstat_refuse(monkeypatch, ".git")

    fichiers = read_project(tmp_path)

    assert fichiers.git == Unreadable("illisible")
    assert fichiers.src_packages == ("pkg",)


def test_read_project_git_lien_pendant_existe_sans_etre_suivi(tmp_path: Path) -> None:
    """``.git`` testé sans suivre le lien : un lien pendant est présent."""
    (tmp_path / ".git").symlink_to(tmp_path / "inexistant")

    assert read_project(tmp_path).git == Loaded(True)


def test_read_project_git_absent(tmp_path: Path) -> None:
    """Sans ``.git`` : dépôt absent (``Loaded(False)``), pas une erreur."""
    assert read_project(tmp_path).git == Loaded(False)


def test_read_project_git_n_est_pas_evalue_a_travers_un_lien(tmp_path: Path) -> None:
    """Dossier de projet en lien : le ``.git`` de la cible n'est pas évalué."""
    (tmp_path / "dehors" / ".git").mkdir(parents=True)
    racine = tmp_path / "racine"
    racine.mkdir()
    (racine / "p").symlink_to(tmp_path / "dehors")

    assert read_project(racine / "p").git == Unreadable("lien symbolique refusé")


@pytest.mark.parametrize("nom", ["src", "pkg", "__init__.py", "py.typed"])
def test_read_project_erreur_systeme_sur_src_est_non_evaluable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nom: str
) -> None:
    """Un test de ``src/`` qui échoue (``OSError``) : ``Unreadable``, pas 0 paquet."""
    _ecrire(tmp_path, "src/pkg/__init__.py", "")
    _ecrire(tmp_path, "src/pkg/py.typed", "")
    _lstat_refuse(monkeypatch, nom)

    fichiers = read_project(tmp_path)

    assert fichiers.src == Unreadable("illisible")
    assert fichiers.src_packages == ()
    assert fichiers.typed_packages == ()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les droits")
def test_read_project_paquet_sans_droits_est_non_evaluable(tmp_path: Path) -> None:
    """Vrai ``chmod 000`` sur ``src/pkg`` : ``Unreadable``, pas « pas un paquet »."""
    _ecrire(tmp_path, "src/pkg/__init__.py", "")
    paquet = tmp_path / "src" / "pkg"
    paquet.chmod(0o000)
    try:
        fichiers = read_project(tmp_path)
    finally:
        paquet.chmod(0o755)

    assert fichiers.src == Unreadable("illisible")


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignore les droits")
def test_read_project_src_sans_lecture_est_non_evaluable(tmp_path: Path) -> None:
    """Vrai ``chmod 000`` sur ``src/`` : listage impossible, ``Unreadable``."""
    _ecrire(tmp_path, "src/pkg/__init__.py", "")
    (tmp_path / "src").chmod(0o000)
    try:
        fichiers = read_project(tmp_path)
    finally:
        (tmp_path / "src").chmod(0o755)

    assert fichiers.src == Unreadable("illisible")


def test_read_project_src_fichier_ou_projet_fichier_vaut_absent(
    tmp_path: Path,
) -> None:
    """``NotADirectoryError`` et dossier manquant valent « absent », pas illisible."""
    _ecrire(tmp_path / "a", "src", "pas un dossier")
    fichier = _ecrire(tmp_path, "b", "pas un projet")

    assert read_project(tmp_path / "a").src == Loaded(None)
    assert read_project(tmp_path / "a").src_packages == ()
    assert read_project(fichier).src == Loaded(None)
    assert read_project(fichier).git == Loaded(False)


def test_read_project_src_lien_ou_projet_en_lien_est_non_evaluable(
    tmp_path: Path,
) -> None:
    """Un ``src`` ou un projet en lien n'est pas suivi : non évaluable."""
    _ecrire(tmp_path / "dehors", "src/pkg/__init__.py", "")
    avec_src_lien = tmp_path / "racine" / "a"
    avec_src_lien.mkdir(parents=True)
    (avec_src_lien / "src").symlink_to(tmp_path / "dehors" / "src")
    (tmp_path / "racine" / "b").symlink_to(tmp_path / "dehors")

    for projet in (avec_src_lien, tmp_path / "racine" / "b"):
        assert read_project(projet).src == Unreadable("lien symbolique refusé")


def test_read_project_src_absent_ou_lisible_est_evalue(tmp_path: Path) -> None:
    """Sans ``src/`` ou avec ``src/`` lisible : évaluable (0 ou n paquets)."""
    assert read_project(tmp_path).src == Loaded(None)
    _ecrire(tmp_path, "src/pkg/__init__.py", "")
    assert read_project(tmp_path).src == Loaded(None)


def test_read_project_toml_imbrique_trop_profond_est_illisible(
    tmp_path: Path,
) -> None:
    """Un TOML imbriqué sur 50 000 niveaux ne fait pas sortir de ``RecursionError``."""
    _ecrire(tmp_path, "pyproject.toml", "a = " + "[" * 50_000 + "]" * 50_000)

    assert read_project(tmp_path).pyproject == Unreadable("imbrication trop profonde")


def test_read_project_yaml_imbrique_trop_profond_est_illisible(
    tmp_path: Path,
) -> None:
    """Un YAML imbriqué sur 50 000 niveaux ne fait pas sortir de ``RecursionError``."""
    _ecrire(tmp_path, _CI, "[" * 50_000 + "]" * 50_000)

    assert read_project(tmp_path).ci == Unreadable("imbrication trop profonde")


def test_read_project_yaml_alias_simple_est_refuse(tmp_path: Path) -> None:
    """Un alias YAML (``*x``) est refusé : ``Unreadable``, donc R-00."""
    _ecrire(tmp_path, _CI, "a: &x 1\nb: *x\n")

    assert read_project(tmp_path).ci == Unreadable("alias YAML refusé")


def test_read_project_yaml_amplification_par_alias_est_refusee_vite(
    tmp_path: Path,
) -> None:
    """2000 alias sur les étapes ne se développent pas : refus rapide et borné."""
    alias = ", ".join(["*s"] * 2000)
    _ecrire(
        tmp_path,
        _CI,
        f"jobs:\n  j:\n    steps: [&s {{run: x}}, {alias}]\n",
    )
    debut = time.perf_counter()

    etat = read_project(tmp_path).ci

    assert etat == Unreadable("alias YAML refusé")
    assert time.perf_counter() - debut < 2


def test_read_project_yaml_amplification_imbriquee_est_refusee(
    tmp_path: Path,
) -> None:
    """Une bombe d'alias imbriquée (« billion laughs ») est refusée sans calcul."""
    niveaux = ["a: &a0 [x, x, x, x, x, x, x, x, x]"]
    niveaux.extend(
        f"a{i}: &a{i} [" + ", ".join([f"*a{i - 1}"] * 9) + "]" for i in range(1, 12)
    )
    _ecrire(tmp_path, _CI, "\n".join(niveaux) + "\n")

    assert read_project(tmp_path).ci == Unreadable("alias YAML refusé")


def test_read_project_yaml_ancre_sans_alias_reste_permise(tmp_path: Path) -> None:
    """Une ancre que rien ne référence n'est pas un alias : lecture normale."""
    _ecrire(tmp_path, _CI, "jobs:\n  j:\n    steps: [&s {run: x}]\n")

    assert read_project(tmp_path).ci == Loaded(
        {"jobs": {"j": {"steps": [{"run": "x"}]}}}
    )


_ENORME = "9" * 4301  # au-delà de la limite d'``int()`` : ``ValueError``


def test_read_project_toml_entier_enorme_est_illisible(tmp_path: Path) -> None:
    """Un entier de 4301 chiffres lève ``ValueError`` dans le parseur : barrière."""
    _ecrire(tmp_path, "pyproject.toml", f"x = {_ENORME}\n")

    assert read_project(tmp_path).pyproject == Unreadable(
        "valeur invalide : ValueError"
    )


@pytest.mark.parametrize(
    "contenu",
    [
        f"x: {_ENORME}\n",
        "x: 2001-13-45\n",
        "x: !!int abc\n",
        "x: !!timestamp 2001-02-30\n",
    ],
    ids=["entier-enorme", "date-hors-calendrier", "int-invalide", "timestamp-invalide"],
)
def test_read_project_yaml_valeur_invalide_est_illisible(
    tmp_path: Path, contenu: str
) -> None:
    """Une valeur que le constructeur YAML refuse (``ValueError``) : ``Unreadable``."""
    _ecrire(tmp_path, _CI, contenu)

    assert read_project(tmp_path).ci == Unreadable("valeur invalide : ValueError")


def test_read_project_makefile_de_1_mio_de_blancs_est_lu_en_temps_lineaire(
    tmp_path: Path,
) -> None:
    """Jonction des lignes continuées linéaire (F51) : pas de regex à blancs."""
    _ecrire(tmp_path, "Makefile", "tc:\n\tmypy src\n" + " \t" * 524_000)

    debut = time.monotonic()
    data = read_project(tmp_path).makefile
    duree = time.monotonic() - debut

    assert isinstance(data, Loaded)
    assert duree < 2


def test_read_project_makefile_joint_les_lignes_continuees(tmp_path: Path) -> None:
    _ecrire(tmp_path, "Makefile", "tc:\n\tmypy \\\n\t  src  \\\n  --strict\n")

    data = read_project(tmp_path).makefile
    assert isinstance(data, Loaded)
    assert isinstance(data.data, MakefileData)
    assert data.data.recipes["tc"] == ("mypy src --strict",)
