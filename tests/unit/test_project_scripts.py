"""Commandes installées par ``uv tool install`` : ``[project.scripts]``."""

from __future__ import annotations

import importlib
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"

# Attendu écrit à la main (plans 6.2.0 et avenant 9 T9), pas relu depuis le code.
COMMANDES = {
    "linuxtools-keepassxc": "linuxtools.keepassxc.cli:main",
    "linuxtools-chain": "linuxtools.chain.__main__:main",
    "linuxtools-gpgkeys": "linuxtools.gpgkeys.workstation:main",
    "linuxtools-pki": "linuxtools.pki.cli:main",
}
# Aide de ssh-add (SSH_ASKPASS) : sans argument ni --help
SCRIPTS_ATTENDUS = {
    **COMMANDES,
    "linuxtools-keepassxc-askpass": "linuxtools.keepassxc.cli:askpass",
}


@pytest.fixture(scope="module")
def scripts() -> dict[str, str]:
    """Table ``[project.scripts]``, lue une seule fois pour le module."""
    with PYPROJECT.open("rb") as fichier:
        table: dict[str, str] = tomllib.load(fichier)["project"].get("scripts", {})
    return table


def test_project_scripts_declare_les_commandes(scripts: dict[str, str]) -> None:
    # Assert
    assert scripts == SCRIPTS_ATTENDUS


def _cible(cible: str) -> Callable[[list[str]], int]:
    """Résout la cible déclarée comme le fait le script généré par l'installeur."""
    module, _, attribut = cible.partition(":")
    fonction: Callable[[list[str]], int] = getattr(
        importlib.import_module(module), attribut
    )
    return fonction


@pytest.mark.parametrize("commande", sorted(COMMANDES))
def test_project_scripts_help_sort_en_code_0(
    commande: str, scripts: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    main = _cible(scripts[commande])

    # Act
    code = main(["--help"])

    # Assert
    assert code == 0
    # L'usage affiche la commande installée, pas « python -m … » (F2)
    assert capsys.readouterr().out.startswith(f"usage: {commande} ")
