"""Instantané immuable d'un projet : seul module qui lit les fichiers d'un projet.

``read_project`` ne lève jamais d'exception pour un fichier de projet : chaque
fichier vaut ``Loaded``, ``Absent`` ou ``Unreadable`` (motif court, sans contenu).
Rien n'est écrit, exécuté ni importé depuis le projet lu.

PyYAML (extra ``conformity``) n'est importé qu'à l'analyse d'un ``ci.yml`` :
le module s'importe sans cet extra.
"""

import os
import re
import stat
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from linuxtools.devtools.safefile import UnsafeFileError, read_regular_text

_MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*)\s*:(?!=)")
# Affectation simple : ``NOM = v``, ``NOM := v`` ou ``NOM ?= v`` (pas ``+=``)
_MAKE_VARIABLE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*)\s*(\?=|:=|=)\s*([^#]*)")
_MAX_VARIABLE = 200  # au-delà, la valeur est ignorée (borne l'expansion des règles)


class MissingExtraError(Exception):
    """PyYAML (extra ``conformity``) n'est pas installé."""


@dataclass(frozen=True)
class Loaded:
    """Fichier lu et analysé."""

    data: object  # dict TOML / YAML, MakefileData ou HookData


@dataclass(frozen=True)
class Absent:
    """Fichier inexistant."""


@dataclass(frozen=True)
class Unreadable:
    """Fichier présent mais inutilisable (motif court, sans contenu)."""

    reason: str


FileState = Loaded | Absent | Unreadable


@dataclass(frozen=True)
class MakefileData:
    """Cibles d'un Makefile, leurs recettes (commentaires retirés) et ses variables."""

    recipes: dict[str, tuple[str, ...]]
    variables: dict[str, str] = field(default_factory=dict)  # NOM = valeur


@dataclass(frozen=True)
class HookData:
    """Hook pre-commit : exécutable ? lignes de commande (hors commentaires)."""

    executable: bool
    lines: tuple[str, ...]


@dataclass(frozen=True)
class ProjectFiles:
    """Instantané immuable d'un projet."""

    name: str
    pyproject: FileState
    ci: FileState
    makefile: FileState
    hook: FileState
    git: FileState  # ``Loaded(bool)`` : ``.git`` existe ? ``Unreadable`` : inconnu
    src_packages: tuple[str, ...]
    typed_packages: tuple[str, ...]
    src: FileState = field(default_factory=lambda: Loaded(None))  # src/ lisible ?


def _load(file: Path, root: Path, parse: Callable[[str], FileState]) -> FileState:
    """Lit ``file`` (sous ``root``) avec le lecteur sûr, puis l'analyse."""
    try:
        text = read_regular_text(file, root)
    except FileNotFoundError:
        return Absent()
    except UnsafeFileError as exc:
        return Unreadable(exc.reason)
    try:
        return parse(text)
    except RecursionError:
        return Unreadable("imbrication trop profonde")
    except MissingExtraError:
        raise  # échec fermé : jamais un faux vert
    # Frontière d'entrées non fiables : un parseur peut lever n'importe quoi
    # (ValueError d'un entier énorme, d'une date invalide…) sur un fichier de projet.
    except Exception:  # noqa: BLE001
        return Unreadable("valeur invalide")


def _parse_toml(text: str) -> FileState:
    """Analyse un fichier TOML."""
    try:
        return Loaded(tomllib.loads(text))
    except tomllib.TOMLDecodeError:
        return Unreadable("TOML invalide")


def _parse_yaml(text: str) -> FileState:
    """Analyse un YAML avec un chargeur sûr qui refuse les alias (``*x``).

    Un alias permet d'amplifier un petit fichier en une structure énorme (le
    plafond de taille n'y change rien) : il est refusé, les ancres sans alias
    restent permises.

    Raises:
        MissingExtraError: PyYAML n'est pas installé.
    """
    try:
        import yaml  # noqa: PLC0415 — extra optionnel conformity
    except ImportError as exc:
        raise MissingExtraError(
            "PyYAML est requis : installer l'extra conformity"
        ) from exc

    class AliasRefused(yaml.YAMLError):
        """Le document contient un alias."""

    class NoAliasLoader(yaml.SafeLoader):
        """``SafeLoader`` qui lève ``AliasRefused`` à la lecture d'un alias."""

        def compose_node(self, parent: Any, index: Any) -> Any:  # noqa: ANN401
            """Refuse les alias, délègue le reste."""
            if self.check_event(yaml.AliasEvent):
                raise AliasRefused
            return super().compose_node(parent, index)

    loader = NoAliasLoader(text)
    try:
        data = loader.get_single_data()
    except AliasRefused:
        return Unreadable("alias YAML refusé")
    except yaml.YAMLError:
        return Unreadable("YAML invalide")
    finally:
        loader.dispose()
    if not isinstance(data, dict):
        return Unreadable("racine YAML inattendue")
    return Loaded(data)


def _parse_makefile(text: str) -> FileState:
    """Extrait cibles, recettes (sans commentaires) et variables d'un Makefile."""
    recipes: dict[str, list[str]] = {}
    variables: dict[str, str] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("\t"):
            stripped = line.strip()
            if current and stripped and not stripped.startswith(("#", "@#")):
                recipes[current].append(stripped)
            continue
        if not line.strip():
            continue
        match = _MAKE_TARGET_RE.match(line)
        current = match.group(1) if match else None
        if current is not None:
            recipes.setdefault(current, [])
        elif assignment := _MAKE_VARIABLE_RE.match(line):
            name, operator, value = assignment.groups()
            value = value.strip()
            if len(value) <= _MAX_VARIABLE and (
                operator != "?=" or name not in variables
            ):
                variables[name] = value
    return Loaded(
        MakefileData({name: tuple(cmds) for name, cmds in recipes.items()}, variables)
    )


def _is_link(path: Path) -> bool:
    """``path`` est-il un lien symbolique ? Une erreur système vaut « non »."""
    try:
        return stat.S_ISLNK(path.lstat().st_mode)
    except OSError:
        return False


def _is_real_file(path: Path) -> bool:
    """Fichier régulier, lien symbolique non suivi."""
    return path.is_file() and not path.is_symlink()


def _git_state(path: Path) -> FileState:
    """``Loaded(bool)`` : ``.git`` existe-t-il (lien non suivi) ? Sinon ``Unreadable``.

    Un dossier de projet en lien n'est pas traversé : ``.git`` n'y est pas évalué.
    """
    if _is_link(path):
        return Unreadable("lien symbolique refusé")
    try:
        (path / ".git").stat(follow_symlinks=False)
    except FileNotFoundError:
        return Loaded(data=False)
    except OSError:
        return Unreadable("illisible")
    return Loaded(data=True)


def _scan_src(path: Path) -> tuple[FileState, tuple[str, ...], tuple[str, ...]]:
    """Observe ``src/`` : paquets et ``py.typed``, sans suivre de lien.

    Un projet ou un ``src/`` en lien, ou une ``OSError``, rend l'état
    ``Unreadable`` (règles non évaluables) : jamais « 0 paquet » par défaut.
    Sans ``src/`` (ou si ce n'est pas un dossier), l'état est ``Loaded(None)``
    avec 0 paquet : c'est un constat, pas une erreur.

    Returns:
        ``(état de src/, paquets triés, paquets typés)``.
    """
    src = path / "src"
    if _is_link(path) or _is_link(src):
        return Unreadable("lien symbolique refusé"), (), ()
    try:
        if not src.is_dir():
            return Loaded(None), (), ()
        packages = tuple(
            sorted(
                child.name
                for child in src.iterdir()
                if not child.is_symlink()
                and child.is_dir()
                and not child.name.endswith(".egg-info")
                and (child / "__init__.py").is_file()
            )
        )
        typed = tuple(pkg for pkg in packages if _is_real_file(src / pkg / "py.typed"))
    except OSError:
        return Unreadable("illisible"), (), ()
    return Loaded(None), packages, typed


def read_project(path: Path) -> ProjectFiles:
    """Lit un projet sans jamais lever d'exception pour un de ses fichiers.

    Args:
        path: Racine du dépôt du projet.

    Returns:
        L'instantané ; chaque fichier vaut ``Loaded``, ``Absent`` ou
        ``Unreadable``.

    Raises:
        MissingExtraError: PyYAML absent (échec fermé, jamais un faux vert).
    """
    src, packages, typed_packages = _scan_src(path)
    root = path.parent
    hook = path / ".githooks" / "pre-commit"

    def parse_hook(text: str) -> FileState:
        """Hook : exécutable ? lignes de commande hors commentaires."""
        stripped = (line.strip() for line in text.splitlines())
        lines = tuple(line for line in stripped if line and not line.startswith("#"))
        return Loaded(HookData(executable=os.access(hook, os.X_OK), lines=lines))

    return ProjectFiles(
        name=path.name,
        pyproject=_load(path / "pyproject.toml", root, _parse_toml),
        ci=_load(path / ".forgejo" / "workflows" / "ci.yml", root, _parse_yaml),
        makefile=_load(path / "Makefile", root, _parse_makefile),
        hook=_load(hook, root, parse_hook),
        git=_git_state(path),
        src=src,
        src_packages=packages,
        typed_packages=typed_packages,
    )
