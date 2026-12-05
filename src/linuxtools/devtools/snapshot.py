"""Instantané immuable d'un projet : seul module qui lit les fichiers d'un projet.

``read_project`` ne lève jamais d'exception pour un fichier de projet : chaque
fichier vaut ``Loaded``, ``Absent`` ou ``Unreadable`` (motif court, sans contenu).
Rien n'est écrit, exécuté ni importé depuis le projet lu.

PyYAML (extra ``conformity``) n'est importé qu'à l'analyse d'un ``ci.yml`` :
le module s'importe sans cet extra.
"""

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_BYTES = 1_048_576  # 1 Mio : au-delà, le fichier est illisible

_MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*)\s*:(?!=)")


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
    """Cibles d'un Makefile et leurs recettes (commentaires retirés)."""

    recipes: dict[str, tuple[str, ...]]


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
    has_git: bool
    src_packages: tuple[str, ...]
    typed_packages: tuple[str, ...]


def _check_file(file: Path) -> Absent | Unreadable | None:
    """Gardes avant lecture : lien symbolique, absence, type, taille.

    Returns:
        ``Absent`` ou ``Unreadable`` si le fichier ne doit pas être lu,
        ``None`` s'il peut l'être.
    """
    if file.is_symlink():
        return Unreadable("lien symbolique refusé")
    if not file.exists():
        return Absent()
    if not file.is_file():
        return Unreadable("n'est pas un fichier")
    try:
        too_big = file.stat().st_size > MAX_FILE_BYTES
    except OSError:
        return Unreadable("lecture impossible")
    return Unreadable("fichier trop gros") if too_big else None


def _read_text(file: Path) -> str | Absent | Unreadable:
    """Lit un fichier de projet avec les gardes communes.

    Refuse les liens symboliques et les fichiers au-delà de ``MAX_FILE_BYTES``
    (avant toute lecture).

    Args:
        file: Chemin du fichier à lire.

    Returns:
        Le texte UTF-8, ``Absent`` ou ``Unreadable`` (motif court).
    """
    refusal = _check_file(file)
    if refusal is not None:
        return refusal
    try:
        return file.read_bytes().decode("utf-8")
    except OSError:
        return Unreadable("lecture impossible")
    except UnicodeDecodeError:
        return Unreadable("UTF-8 invalide")


def _load_toml(file: Path) -> FileState:
    """Lit et analyse un fichier TOML."""
    text = _read_text(file)
    if not isinstance(text, str):
        return text
    try:
        return Loaded(tomllib.loads(text))
    except tomllib.TOMLDecodeError:
        return Unreadable("TOML invalide")


def _load_yaml(file: Path) -> FileState:
    """Lit un fichier YAML avec ``yaml.safe_load`` uniquement.

    Raises:
        MissingExtraError: PyYAML n'est pas installé.
    """
    text = _read_text(file)
    if not isinstance(text, str):
        return text
    try:
        import yaml  # noqa: PLC0415 — extra optionnel conformity
    except ImportError as exc:
        raise MissingExtraError(
            "PyYAML est requis : installer l'extra conformity"
        ) from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return Unreadable("YAML invalide")
    if not isinstance(data, dict):
        return Unreadable("racine YAML inattendue")
    return Loaded(data)


def _is_comment(line: str) -> bool:
    """Indique si une ligne de recette ou de hook est un commentaire."""
    return line.startswith(("#", "@#"))


def _parse_makefile(text: str) -> MakefileData:
    """Extrait les cibles d'un Makefile et leurs recettes sans commentaires."""
    recipes: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("\t"):
            stripped = line.strip()
            if current is not None and stripped and not _is_comment(stripped):
                recipes[current].append(stripped)
            continue
        if not line.strip():
            continue
        match = _MAKE_TARGET_RE.match(line)
        current = match.group(1) if match else None
        if current is not None:
            recipes.setdefault(current, [])
    return MakefileData({name: tuple(lines) for name, lines in recipes.items()})


def _load_makefile(file: Path) -> FileState:
    """Lit un Makefile."""
    text = _read_text(file)
    if not isinstance(text, str):
        return text
    return Loaded(_parse_makefile(text))


def _load_hook(file: Path) -> FileState:
    """Lit le hook pre-commit (exécutable ? lignes hors commentaires)."""
    text = _read_text(file)
    if not isinstance(text, str):
        return text
    lines = tuple(
        stripped
        for stripped in (line.strip() for line in text.splitlines())
        if stripped and not stripped.startswith("#")
    )
    return Loaded(HookData(executable=os.access(file, os.X_OK), lines=lines))


def _src_packages(path: Path) -> tuple[str, ...]:
    """Liste triée des paquets ``src/<pkg>/`` contenant ``__init__.py``."""
    src = path / "src"
    if not src.is_dir():
        return ()
    return tuple(
        sorted(
            child.name
            for child in src.iterdir()
            if child.is_dir()
            and not child.name.endswith(".egg-info")
            and (child / "__init__.py").is_file()
        )
    )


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
    packages = _src_packages(path)
    return ProjectFiles(
        name=path.name,
        pyproject=_load_toml(path / "pyproject.toml"),
        ci=_load_yaml(path / ".forgejo" / "workflows" / "ci.yml"),
        makefile=_load_makefile(path / "Makefile"),
        hook=_load_hook(path / ".githooks" / "pre-commit"),
        has_git=(path / ".git").exists(),
        src_packages=packages,
        typed_packages=tuple(
            pkg for pkg in packages if (path / "src" / pkg / "py.typed").is_file()
        ),
    )
