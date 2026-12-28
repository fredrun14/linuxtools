"""Tests de la cible Makefile ``bump-consumers`` (T20)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_RACINE = Path(__file__).resolve().parents[2]
_MAKE = shutil.which("make")

pytestmark = pytest.mark.skipif(_MAKE is None, reason="make absent")


def _lancer(
    tmp_path: Path, *variables: str, cible: str = "bump-consumers", code_uv: int = 0
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Lance ``make <cible>`` avec un faux ``uv`` (argv noté, sortie ``code_uv``)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    journal = tmp_path / "argv.txt"
    faux_uv = bin_dir / "uv"
    faux_uv.write_text(
        f'#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a" >> "{journal}"; done\n'
        f"exit {code_uv}\n"
    )
    faux_uv.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
    }
    assert _MAKE is not None
    # args fixes, sans entrée externe
    result = subprocess.run(  # noqa: S603
        [_MAKE, "-C", str(_RACINE), cible, *variables],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    argv = journal.read_text().splitlines() if journal.exists() else []
    return result, argv


def test_tag_malicieux_n_est_pas_execute_par_le_shell(
    tmp_path: Path,
) -> None:
    piege = tmp_path / "pwned"

    result, argv = _lancer(tmp_path, f"TAG=v1;touch {piege}")

    assert not piege.exists()
    assert result.returncode == 0
    assert argv[-1] == f"v1;touch {piege}"


def test_tag_avec_guillemet_n_echappe_pas_au_test_de_presence(
    tmp_path: Path,
) -> None:
    piege = tmp_path / "pwned"

    _, argv = _lancer(tmp_path, f'TAG=x"; touch {piege}; "')

    assert not piege.exists()
    assert argv[-1] == f'x"; touch {piege}; "'


def test_args_decoupes_en_mots_sans_interpretation_du_shell(
    tmp_path: Path,
) -> None:
    piege = tmp_path / "pwned"

    _, argv = _lancer(
        tmp_path,
        "TAG=v2.11.1",
        f"ARGS=--dry-run --only app; touch {piege}",
    )

    assert not piege.exists()
    assert argv == [
        "run",
        "python",
        "-m",
        "linuxtools.devtools",
        "bump-consumers",
        "v2.11.1",
        "--dry-run",
        "--only",
        "app;",
        "touch",
        str(piege),
    ]


def test_sans_tag_affiche_l_usage_et_sort_en_2(tmp_path: Path) -> None:
    result, argv = _lancer(tmp_path)

    assert result.returncode == 2
    assert "Usage" in result.stdout + result.stderr
    assert argv == []


def test_check_conformity_args_passes_par_l_environnement(
    tmp_path: Path,
) -> None:
    piege = tmp_path / "pwned"

    _, argv = _lancer(
        tmp_path, f"ARGS=--only x; touch {piege}", cible="check-conformity"
    )

    assert not piege.exists()
    assert argv == [
        "run",
        "python",
        "-m",
        "linuxtools.devtools",
        "check-conformity",
        "--only",
        "x;",
        "touch",
        str(piege),
    ]


@pytest.mark.parametrize("cible", ["bump-consumers", "check-conformity", "upgrade-pve"])
def test_args_n_est_jamais_developpe_par_make(tmp_path: Path, cible: str) -> None:
    piege = tmp_path / "pwned"

    _, argv = _lancer(tmp_path, "TAG=v1", f"ARGS=$(shell touch {piege}) x", cible=cible)

    assert not piege.exists()
    assert argv[-4:] == ["$(shell", "touch", f"{piege})", "x"]


def test_tag_n_est_jamais_developpe_par_make(tmp_path: Path) -> None:
    piege = tmp_path / "pwned"

    _, argv = _lancer(tmp_path, f"TAG=$(shell touch {piege})")

    assert not piege.exists()
    assert argv[-1] == f"$(shell touch {piege})"


def _make_n(cible: str) -> str:
    """Commandes que ``make <cible>`` lancerait (``-n`` : rien n'est exécuté)."""
    assert _MAKE is not None
    # args fixes, sans entrée externe
    result = subprocess.run(  # noqa: S603
        [_MAKE, "-n", "-C", str(_RACINE), cible],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def test_lint_porte_un_seul_gate_de_format() -> None:
    commandes = _make_n("lint")

    assert commandes.count("ruff format --check src/ tests/") == 1


def test_format_corrige_le_meme_perimetre_que_lint() -> None:
    commandes = _make_n("format")

    assert "ruff check --fix src/ tests/" in commandes
    assert "ruff format src/ tests/" in commandes


@pytest.mark.parametrize(
    "fichier", [".forgejo/workflows/ci.yml", ".githooks/pre-commit"]
)
def test_ci_et_hook_appellent_make_lint(fichier: str) -> None:
    texte = (_RACINE / fichier).read_text(encoding="utf-8")

    # commentaires exclus : seul le code compte
    code = "\n".join(
        ligne for ligne in texte.splitlines() if not ligne.lstrip().startswith("#")
    )
    assert "make lint" in code
    # pas de copie du gate qui dériverait du Makefile
    assert "ruff format" not in code.lower()


def test_ci_est_un_yaml_valide_avec_ses_jobs() -> None:
    # un nom d'étape avec « : » non quoté rendait ci.yml illisible (R-00)
    texte = (_RACINE / ".forgejo/workflows/ci.yml").read_text(encoding="utf-8")

    jobs = yaml.safe_load(texte)["jobs"]

    assert {"lint", "test"} <= set(jobs)


_MESSAGE_CODE_1 = "check-conformity : écarts ou règles non évaluées (code 1)"


def test_check_conformity_code_1_dit_pourquoi_sans_masquer_l_echec(
    tmp_path: Path,
) -> None:
    result, _ = _lancer(tmp_path, cible="check-conformity", code_uv=1)

    assert _MESSAGE_CODE_1 in result.stderr
    assert "Error 1" in result.stderr  # le code de la commande reste celui de make
    assert result.returncode != 0


@pytest.mark.parametrize("code_uv", [0, 2])
def test_check_conformity_autres_codes_sans_message(
    tmp_path: Path, code_uv: int
) -> None:
    result, _ = _lancer(tmp_path, cible="check-conformity", code_uv=code_uv)

    assert _MESSAGE_CODE_1 not in result.stderr
    assert (result.returncode == 0) == (code_uv == 0)
