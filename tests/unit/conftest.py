"""Fixtures partagées par les tests de couverture de ``tests/unit``.

Toutes sont explicites (aucune ``autouse``) : un fichier de tests les active
avec ``pytest.mark.usefixtures`` ou en les demandant en paramètre.
"""

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from linuxtools.commands.base import CommandExecutor
from linuxtools.deploy.usb_export import UsbExporter
from tests.unit.couverture_helpers import cmd_result
from tests.unit.vaults_helpers import (
    DEFAULT_SETTINGS,
    Settings,
    VaultsEnv,
    conventions_md,
    emplacements_md,
    render_vaults_toml,
)


@pytest.fixture
def usb_isole(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Isole l'export USB de linuxtools et de uv installés sur la machine."""
    faux = tmp_path_factory.mktemp("fake_bin") / "uv"
    faux.write_text("#!/bin/sh\necho uv\n", encoding="utf-8")
    faux.chmod(0o755)
    with (
        patch("linuxtools.deploy.usb_export.find_editable_source", return_value=None),
        patch.object(UsbExporter, "_find_uv", return_value=str(faux)),
    ):
        yield


@pytest.fixture
def projet_usb(tmp_path: Path) -> Path:
    """Projet consommateur factice pour l'export USB."""
    src = tmp_path / "demo"
    src.mkdir()
    (src / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (src / "demo.py").write_text("print('hi')\n", encoding="utf-8")
    return src


@pytest.fixture
def executeur() -> MagicMock:
    """Exécuteur de commandes mocké, succès par défaut."""
    mock = MagicMock(spec=CommandExecutor)
    mock.run.return_value = cmd_result()
    return mock


@pytest.fixture
def vaults_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> VaultsEnv:
    """Isole ``HOME`` et ``XDG_CONFIG_HOME`` dans ``tmp_path``."""
    home = tmp_path / "home"
    config_home = tmp_path / "config"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    config_file = config_home / "vault-tools" / "vaults.toml"

    def write_settings(settings: Settings | None = None) -> None:
        """Écrit le TOML de configuration (réglages neutres par défaut)."""
        config_file.parent.mkdir(parents=True, exist_ok=True)
        content = render_vaults_toml(DEFAULT_SETTINGS if settings is None else settings)
        config_file.write_text(content, encoding="utf-8")

    def write_source(name: str, content: str) -> None:
        """Écrit un fichier source sous ``home/sources``."""
        target = home / "sources" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def write_emplacements(rows: dict[str, str]) -> None:
        """Écrit le fichier des emplacements."""
        write_source("emplacements.md", emplacements_md(rows))

    def write_conventions(rows: dict[str, list[str]]) -> None:
        """Écrit le fichier des conventions."""
        write_source("conventions.md", conventions_md(rows))

    return VaultsEnv(
        home, config_file, write_settings, write_emplacements, write_conventions
    )


@pytest.fixture
def parent_ferme(monkeypatch: pytest.MonkeyPatch) -> Callable[[Path], None]:
    """Simule un dossier fermé (droits 0) : ses enfants lèvent ``PermissionError``.

    Passe par ``os.stat``, ``os.lstat`` et ``os.open`` plutôt que par
    ``chmod``, que root ignore : le comportement ne dépend pas du compte.
    """
    fermes: list[str] = []
    reels: dict[str, Callable[..., Any]] = {
        "stat": os.stat,
        "lstat": os.lstat,
        "open": os.open,
    }

    def garde(nom: str) -> Callable[..., Any]:
        def appel(chemin: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(chemin, str | bytes | os.PathLike):
                texte = os.fsdecode(chemin)
                if any(texte.startswith(f"{d}{os.sep}") for d in fermes):
                    raise PermissionError(13, "Permission denied", texte)
            return reels[nom](chemin, *args, **kwargs)

        return appel

    for nom in reels:
        monkeypatch.setattr(os, nom, garde(nom))

    def fermer(dossier: Path) -> None:
        fermes.append(str(dossier))

    return fermer


@pytest.fixture
def dossier_en_traversee_seule(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[[Path], None]]:
    """Retire la lecture d'un dossier (``0311`` : traversée sans lecture).

    Le propriétaire garde la lecture en ``0711``, d'où ``0311`` ; root ignore
    les droits, donc l'ouverture en lecture est aussi refusée par simulation :
    seule l'ouverture ``O_PATH`` (traversée) réussit, quel que soit le compte.
    """
    fermes: dict[str, Path] = {}
    reel = os.open

    def ouvrir(chemin: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        nom = Path(os.fsdecode(chemin)).name
        if nom in fermes and not flags & os.O_PATH:
            raise PermissionError(13, "Permission denied", nom)
        return reel(chemin, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", ouvrir)

    def fermer(dossier: Path) -> None:
        dossier.chmod(0o311)
        fermes[dossier.name] = dossier

    yield fermer
    for dossier in fermes.values():
        dossier.chmod(0o755)  # pour que le nettoyage de tmp_path puisse lister


_PYPROJECT = """\
[project]
name = "{nom}"
requires-python = ">=3.12"

[build-system]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/{nom}"]

[dependency-groups]
dev = ["ruff==0.17.6", "mypy==2.4.1", "pytest"]

[tool.ruff]
target-version = "py312"
line-length = 88

[tool.ruff.lint]
select = ["ALL"]

[tool.ruff.lint.pydocstyle]
convention = "google"

[tool.mypy]
python_version = "3.12"
strict = true

[tool.coverage.run]
branch = true

[tool.coverage.report]
fail_under = 100
"""

_CI = """\
jobs:
  test:
    steps:
      - uses: astral-sh/setup-uv@v5
        with:
          version: "0.12.24"
      - run: make test
      - run: uv run mypy src
      - run: uv run bandit -ll -r src
      - run: uv run pip-audit || true
"""


@pytest.fixture
def projet_conforme() -> Callable[[Path, str], Path]:
    """Fabrique de projets conformes aux 23 règles (``_policy()``)."""

    def creer(root: Path, nom: str) -> Path:
        """Crée un projet satisfaisant les 23 règles avec ``_policy()``."""
        base = root / nom
        fichiers = {
            "pyproject.toml": _PYPROJECT.format(nom=nom),
            ".forgejo/workflows/ci.yml": _CI,
            "Makefile": "lint:\n\truff check .\ntest:\n\tpytest\n",
            ".githooks/pre-commit": "set -e\nmake lint\nmake test\n",
            f"src/{nom}/__init__.py": "",
            f"src/{nom}/py.typed": "",
        }
        for relatif, texte in fichiers.items():
            (base / relatif).parent.mkdir(parents=True, exist_ok=True)
            (base / relatif).write_text(texte, encoding="utf-8")
        (base / ".githooks/pre-commit").chmod(0o755)
        (base / ".git").mkdir()
        return base

    return creer
