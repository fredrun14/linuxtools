"""Tests de la sous-commande ``check-conformity`` (T10)."""

import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from linuxtools.devtools.cli import _StderrLogger, main

_POLITIQUE = """\
schema = 1

[python]
min = "3.12"

[outils]
ruff = "0.17.6"
mypy = "2.4.1"
uv = "0.12.24"

[build]
backend = "hatchling.build"

[ruff]
line-length = 88
select = ["ALL"]
convention = "google"

[couverture]
fail_under = 100

[ci]
jobs = ["test"]

[makefile]
cibles = ["test"]

[maison]
libs = ["linuxtools"]

[[projet]]
nom = "demo"
"""


def _lancer(monkeypatch: pytest.MonkeyPatch, root: Path, *args: str) -> int:
    """Appelle ``main()`` sur ``check-conformity`` et retourne le code de sortie."""
    argv = ["linuxtools-dev", "check-conformity", "--root", str(root), *args]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as sortie:
        main()
    assert isinstance(sortie.value.code, int)
    return sortie.value.code


@pytest.fixture
def base(tmp_path: Path, projet_conforme: Callable[[Path, str], Path]) -> Path:
    """Racine avec un projet conforme et la politique à son emplacement par défaut."""
    projet_conforme(tmp_path, "demo")
    (tmp_path / "python-base").mkdir()
    (tmp_path / "python-base" / "base-commune.toml").write_text(
        _POLITIQUE, encoding="utf-8"
    )
    return tmp_path


def test_main_sort_en_2_si_politique_invalide_sans_rapport_partiel(
    base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (base / "python-base" / "base-commune.toml").write_text(
        "schema = 99\n", encoding="utf-8"
    )

    code = _lancer(monkeypatch, base)

    sortie = capsys.readouterr()
    assert code == 2
    assert sortie.out == ""
    assert "linuxtools-dev :" in sortie.err


def test_main_sort_en_2_si_pyyaml_absent(
    base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "yaml", None)

    code = _lancer(monkeypatch, base)

    sortie = capsys.readouterr()
    assert code == 2
    assert sortie.out == ""
    assert sortie.err == (
        "linuxtools-dev : PyYAML est requis : installer l'extra conformity\n"
    )


def test_main_sort_en_0_sans_ecart(base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _lancer(monkeypatch, base) == 0


def test_main_sort_en_1_s_il_y_a_un_ecart(
    base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (base / "demo" / "Makefile").unlink()

    assert _lancer(monkeypatch, base) == 1


def test_main_rend_le_tableau_sur_stdout(
    base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (base / "demo" / "Makefile").unlink()

    _lancer(monkeypatch, base)

    assert "| Projet | Règle | Écart |" in capsys.readouterr().out


def test_main_only_et_exclude_exclusifs_sortie_2(
    base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _lancer(monkeypatch, base, "--only", "demo", "--exclude", "x") == 2


def test_main_aucun_projet_a_controler_sortie_2_sans_rapport(
    base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = _lancer(monkeypatch, base, "--exclude", "demo")

    sortie = capsys.readouterr()
    assert code == 2
    assert sortie.out == ""
    assert "aucun projet à contrôler" in sortie.err


def test_main_projet_inconnu_sortie_2(
    base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _lancer(monkeypatch, base, "--only", "inexistant") == 2


def test_main_root_inexistant_sortie_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _lancer(monkeypatch, tmp_path / "absent") == 2


def test_main_politique_explicite(
    base: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (base / "python-base" / "base-commune.toml").unlink()
    autre = tmp_path_factory.mktemp("politique") / "p.toml"
    autre.write_text(_POLITIQUE, encoding="utf-8")

    assert _lancer(monkeypatch, base, "--policy", str(autre)) == 0


def test_check_conformity_n_ecrit_aucun_journal(
    base: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    etat = tmp_path_factory.mktemp("etat")
    monkeypatch.setenv("XDG_STATE_HOME", str(etat))

    _lancer(monkeypatch, base)

    assert list(etat.iterdir()) == []


def test_main_stdout_est_le_tableau_seul_et_le_journal_va_sur_stderr(
    base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _lancer(monkeypatch, base)

    sortie = capsys.readouterr()
    assert sortie.out == (
        "| Projet | Règle | Écart |\n"
        "|---|---|---|\n"
        "| demo | - | OK |\n"
        "\n"
        "1 projet(s), 0 écart(s), 0 non évaluée(s), 0 dérogation(s)\n"
    )
    assert sortie.err == "demo : 0 écart(s)\n"


def test_journal_stderr_ecrit_sans_couleur_sur_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    logger = _StderrLogger()

    logger.log_info("a")
    logger.log_warning("b")
    logger.log_error("c")

    sortie = capsys.readouterr()
    assert sortie.out == ""
    assert sortie.err == "a\nWARNING: b\nERROR: c\n"


def test_main_un_projet_piege_n_empeche_pas_le_rapport_de_l_autre(
    base: Path,
    tmp_path_factory: pytest.TempPathFactory,
    projet_conforme: Callable[[Path, str], Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Deux projets dont un piégé (``src`` en lien) : rapport des deux, code 1."""
    piege = projet_conforme(base, "piege")
    shutil.rmtree(piege / "src")
    dehors = tmp_path_factory.mktemp("dehors")
    (dehors / "piege").mkdir()
    (dehors / "piege" / "__init__.py").write_text("", encoding="utf-8")
    (piege / "src").symlink_to(dehors)
    politique = base / "python-base" / "base-commune.toml"
    politique.write_text(
        politique.read_text(encoding="utf-8") + '\n[[projet]]\nnom = "piege"\n',
        encoding="utf-8",
    )

    code = _lancer(monkeypatch, base)

    sortie = capsys.readouterr().out
    assert code == 1
    assert "| demo | - | OK |" in sortie
    assert "| piege | - | non évalué : R-05, R-14 (src illisible) |" in sortie
