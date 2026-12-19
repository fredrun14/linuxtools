"""Commandes installées par ``uv tool install`` : ``[project.scripts]``."""

from __future__ import annotations

import tomllib
from pathlib import Path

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
