"""Commandes installées par ``uv tool install`` : ``[project.scripts]``."""

from __future__ import annotations

import importlib
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"

# Attendu écrit à la main (plan 6.2.0), pas relu depuis le code.
SCRIPTS_ATTENDUS = {
    "linuxtools-keepassxc": "linuxtools.keepassxc.cli:main",
    "linuxtools-chain": "linuxtools.chain.__main__:main",
}


def test_project_scripts_declare_les_deux_commandes() -> None:
    # Arrange
    with PYPROJECT.open("rb") as fichier:
        projet = tomllib.load(fichier)["project"]

    # Act
    scripts = projet.get("scripts", {})

    # Assert
    assert scripts == SCRIPTS_ATTENDUS


def _cible(commande: str) -> Callable[[list[str]], int]:
    """Résout la cible déclarée comme le fait le script généré par l'installeur."""
    with PYPROJECT.open("rb") as fichier:
        cible = tomllib.load(fichier)["project"]["scripts"][commande]
    module, _, attribut = cible.partition(":")
    fonction: Callable[[list[str]], int] = getattr(
        importlib.import_module(module), attribut
    )
    return fonction


@pytest.mark.parametrize("commande", sorted(SCRIPTS_ATTENDUS))
def test_project_scripts_help_sort_en_code_0(
    commande: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    main = _cible(commande)

    # Act
    code = main(["--help"])

    # Assert
    assert code == 0
    # L'usage affiche la commande installée, pas « python -m … » (F2)
    assert capsys.readouterr().out.startswith(f"usage: {commande} ")
