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
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from linuxtools.devtools.safefile import UnsafeFileError, read_regular_text

if TYPE_CHECKING:
    import yaml

_MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*)\s*:(?!=)")
# Affectation simple : ``NOM = v``, ``NOM := v`` ou ``NOM ?= v`` (pas ``+=``)
_MAKE_VARIABLE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*)\s*(\?=|:=|=)\s*([^#]*)")
# Option de make qui ignore l'échec d'une recette : ``-i``, ``-k`` (seuls ou groupés,
# ``-ik``), ``--ignore-errors``, ``--keep-going``
IGNORES_ERRORS_RE = re.compile(
    r"(?<![\w-])(?:--ignore-errors|--keep-going|-[A-Za-z]*[ik][A-Za-z0-9]*)(?![\w-])"
)
_MAKEFLAGS_RE = re.compile(r"^(?:(?:export|override)\s+)*MAKEFLAGS\s*[:+?]*=(.*)")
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
    # ``.IGNORE`` ou ``MAKEFLAGS`` avec ``-i``/``-k`` : l'échec d'une recette est ignoré
    ignores_errors: bool = False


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
    src: FileState  # ``Loaded(None)`` : src/ lisible ; ``Unreadable`` : non évaluable
    src_packages: tuple[str, ...]
    typed_packages: tuple[str, ...]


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
    except Exception as exc:  # noqa: BLE001
        # le type seul : le message de l'exception peut citer le contenu du fichier
        return Unreadable(f"valeur invalide : {type(exc).__name__}")


def _parse_toml(text: str) -> FileState:
    """Analyse un fichier TOML."""
    try:
        return Loaded(tomllib.loads(text))
    except tomllib.TOMLDecodeError:
        return Unreadable("TOML invalide")


@cache
def _yaml_loader() -> "tuple[type[Exception], type[yaml.SafeLoader]]":
    """Classes du chargeur YAML sûr, définies une seule fois (PyYAML importé ici)."""
    import yaml  # noqa: PLC0415 — extra optionnel conformity
    from yaml.nodes import Node  # noqa: PLC0415

    class AliasRefused(yaml.YAMLError):
        """Le document contient un alias."""

    class NoAliasLoader(yaml.SafeLoader):
        """``SafeLoader`` qui lève ``AliasRefused`` à la lecture d'un alias."""

        def compose_node(self, parent: Node | None, index: int) -> Node | None:
            """Refuse les alias, délègue le reste."""
            if self.check_event(yaml.AliasEvent):
                raise AliasRefused
            return super().compose_node(parent, index)

    return AliasRefused, NoAliasLoader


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
    alias_refused, loader_class = _yaml_loader()
    loader = loader_class(text)
    try:
        data = loader.get_single_data()
    except alias_refused:
        return Unreadable("alias YAML refusé")
    except yaml.YAMLError:
        return Unreadable("YAML invalide")
    finally:
        loader.dispose()
    if not isinstance(data, dict):
        return Unreadable("racine YAML inattendue")
    return Loaded(data)


def _join_continued(text: str) -> list[str]:
    """Lignes de ``text``, les lignes continuées (antislash final) jointes.

    Un seul passage sur les lignes : aucune regex à blancs répétés (coût quadratique
    sur un fichier de blancs).
    """
    lines = text.split("\n")
    joined: list[str] = []
    parts: list[str] = []
    for number, raw in enumerate(lines, 1):
        line = raw.lstrip(" \t") if parts else raw
        if line.endswith("\\") and number < len(lines):
            parts.append(line[:-1].rstrip(" \t"))
            continue
        parts.append(line)
        joined.append(" ".join(parts))
        parts = []
    return joined


def _parse_makefile(text: str) -> FileState:
    """Extrait cibles, recettes (sans commentaires) et variables d'un Makefile.

    Les lignes continuées (antislash en fin de ligne) sont jointes avant l'analyse.
    """
    recipes: dict[str, list[str]] = {}
    variables: dict[str, str] = {}
    ignores_errors = False
    current: str | None = None
    for line in "\n".join(_join_continued(text)).splitlines():
        if line.startswith("\t"):
            stripped = line.strip()
            if current and stripped and not stripped.startswith(("#", "@#")):
                recipes[current].append(stripped)
            continue
        if not line.strip():
            continue
        flags = _MAKEFLAGS_RE.match(line)
        ignores_errors |= line.startswith(".IGNORE") or bool(
            flags and IGNORES_ERRORS_RE.search(flags[1])
        )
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
        MakefileData(
            {name: tuple(cmds) for name, cmds in recipes.items()},
            variables,
            ignores_errors,
        )
    )


def _mode(path: Path) -> int | None:
    """Mode de ``path`` sans suivre de lien ; ``None`` si le chemin n'existe pas.

    Raises:
        OSError: autre erreur système (droits…) : l'appelant la rend non évaluable.
    """
    try:
        return os.lstat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None


def _has_type(path: Path, check: Callable[[int], bool]) -> bool:
    """``path`` existe-t-il avec ce type ? Le lien n'est jamais suivi (``lstat``).

    ``check`` est un prédicat de ``stat`` : ``S_ISDIR``, ``S_ISREG`` ou ``S_ISLNK``.
    """
    mode = _mode(path)
    return mode is not None and check(mode)


def _git_state(path: Path) -> FileState:
    """``Loaded(bool)`` : ``.git`` existe-t-il (lien non suivi) ? Sinon ``Unreadable``.

    Un dossier de projet en lien n'est pas traversé : ``.git`` n'y est pas évalué.
    """
    try:
        if _has_type(path, stat.S_ISLNK):
            return Unreadable("lien symbolique refusé")
        return Loaded(data=_mode(path / ".git") is not None)
    except OSError:
        return Unreadable("illisible")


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
    try:
        if _has_type(path, stat.S_ISLNK) or _has_type(src, stat.S_ISLNK):
            return Unreadable("lien symbolique refusé"), (), ()
        if not _has_type(src, stat.S_ISDIR):
            return Loaded(None), (), ()
        packages = tuple(
            child.name
            for child in sorted(src.iterdir())
            if _has_type(child, stat.S_ISDIR)
            and not child.name.endswith(".egg-info")
            and _has_type(child / "__init__.py", stat.S_ISREG)
        )
        typed = tuple(
            pkg for pkg in packages if _has_type(src / pkg / "py.typed", stat.S_ISREG)
        )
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
