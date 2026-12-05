"""Politique de conformité : lecture et validation de ``base-commune.toml``.

La politique est la source unique des valeurs de la base commune. Le schéma
est fermé : toute clé inconnue, manquante ou de mauvais type est une erreur.
"""

import re
import tomllib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from linuxtools.devtools.safefile import UnsafeFileError, read_regular_text

_PYTHON_MIN_RE = re.compile(r"^3\.\d+$")
_TOOL_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_RULE_ID_RE = re.compile(r"^R-\d{2}$")
_REQUIRED_TOOLS = ("ruff", "mypy", "uv")
_TOP_KEYS = frozenset(
    {
        "schema",
        "python",
        "outils",
        "build",
        "ruff",
        "couverture",
        "ci",
        "makefile",
        "maison",
        "projet",
    }
)


class PolicyError(Exception):
    """Politique de conformité absente ou invalide."""


@dataclass(frozen=True)
class Derogation:
    """Exception motivée à une règle pour un projet."""

    rule: str
    reason: str


@dataclass(frozen=True)
class ProjectEntry:
    """Projet du périmètre contrôlé."""

    name: str
    derogations: tuple[Derogation, ...] = ()


@dataclass(frozen=True)
class Policy:
    """Valeurs de la base commune, lues dans ``base-commune.toml``."""

    python_min: str
    tools: Mapping[str, str]
    build_backend: str
    ruff_line_length: int
    ruff_select: tuple[str, ...]
    ruff_convention: str
    coverage_fail_under: int
    ci_jobs: tuple[str, ...]
    makefile_targets: tuple[str, ...]
    home_libs: tuple[str, ...]
    projects: tuple[ProjectEntry, ...]

    @property
    def requires_python(self) -> str:
        """Valeur attendue de ``requires-python`` (``">=3.12"``)."""
        return ">=" + self.python_min

    @property
    def ruff_target(self) -> str:
        """Valeur attendue de ``target-version`` de ruff (``"py312"``)."""
        return "py" + self.python_min.replace(".", "")


def _table(
    parent: Mapping[str, object],
    key: str,
    expected: frozenset[str],
    where: str,
) -> Mapping[str, object]:
    """Retourne la sous-table ``key`` après contrôle de son jeu de clés."""
    table = parent.get(key)
    if not isinstance(table, dict):
        raise PolicyError(f"[{where}] doit être une table")
    _check_keys(table, expected, where)
    return table


def _check_keys(
    table: Mapping[str, object], expected: frozenset[str], where: str
) -> None:
    """Refuse toute clé inconnue ou manquante dans ``table``."""
    if unknown := set(table) - expected:
        raise PolicyError(f"clé inconnue [{where}].{min(unknown)}")
    if missing := expected - set(table):
        raise PolicyError(f"clé manquante [{where}].{min(missing)}")


def _text(table: Mapping[str, object], key: str, where: str) -> str:
    """Lit une chaîne de caractères."""
    value = table[key]
    if not isinstance(value, str):
        raise PolicyError(f"[{where}].{key} doit être une chaîne")
    return value


def _integer(table: Mapping[str, object], key: str, where: str) -> int:
    """Lit un entier (un booléen n'en est pas un)."""
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise PolicyError(f"[{where}].{key} doit être un entier")
    return value


def _string_list(table: Mapping[str, object], key: str, where: str) -> tuple[str, ...]:
    """Lit une liste non vide de chaînes."""
    value = table[key]
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) for item in value)
    ):
        raise PolicyError(f"[{where}].{key} doit être une liste non vide de chaînes")
    return tuple(value)


def _read_toml(path: Path) -> dict[str, object]:
    """Lit le fichier TOML de la politique avec le lecteur sûr."""
    try:
        return tomllib.loads(read_regular_text(path, path.parent))
    except UnsafeFileError as exc:
        raise PolicyError(f"politique illisible : {path.name} ({exc.reason})") from exc
    except (OSError, RecursionError, ValueError, tomllib.TOMLDecodeError) as exc:
        raise PolicyError(f"politique illisible : {path.name}") from exc


def _tools(data: Mapping[str, object]) -> dict[str, str]:
    """Valide ``[outils]`` : trois outils, versions ``X.Y.Z``."""
    table = _table(data, "outils", frozenset(_REQUIRED_TOOLS), "outils")
    tools = {name: _text(table, name, "outils") for name in _REQUIRED_TOOLS}
    for name, version in tools.items():
        if not _TOOL_VERSION_RE.match(version):
            raise PolicyError(f"[outils].{name} doit valoir X.Y.Z")
    return tools


def _derogation(raw: object) -> Derogation:
    """Valide une dérogation (identifiant ``R-NN``, motif non vide)."""
    if not isinstance(raw, dict):
        raise PolicyError("dérogation invalide")
    _check_keys(raw, frozenset({"regle", "motif"}), "projet.derogation")
    rule = _text(raw, "regle", "projet.derogation")
    reason = raw["motif"]
    if not _RULE_ID_RE.match(rule):
        raise PolicyError(f"dérogation à identifiant invalide : {rule}")
    if not isinstance(reason, str) or not reason.strip():
        raise PolicyError(f"dérogation sans motif : {rule}")
    return Derogation(rule=rule, reason=reason.strip())


def _duplicate(items: Sequence[str]) -> str | None:
    """Plus petit élément présent plusieurs fois, ``None`` s'il n'y en a pas."""
    return min(
        (item for item, count in Counter(items).items() if count > 1), default=None
    )


def _project(raw: object) -> ProjectEntry:
    """Valide un ``[[projet]]`` : nom sûr et dérogations."""
    if not isinstance(raw, dict):
        raise PolicyError("[[projet]] doit être une table")
    optional = {"derogation"} & set(raw)
    _check_keys(raw, frozenset({"nom"}) | optional, "projet")
    name = _text(raw, "nom", "projet")
    if not _PROJECT_NAME_RE.match(name) or ".." in name or "/" in name:
        raise PolicyError(f"nom de projet refusé : {name!r}")
    derogations = raw.get("derogation", [])
    if not isinstance(derogations, list):
        raise PolicyError("[[projet.derogation]] doit être une liste de tables")
    waivers = tuple(_derogation(item) for item in derogations)
    if (rule := _duplicate([waiver.rule for waiver in waivers])) is not None:
        raise PolicyError(f"dérogation en double : {rule} ({name})")
    return ProjectEntry(name, waivers)


def _projects(data: Mapping[str, object]) -> tuple[ProjectEntry, ...]:
    """Valide la liste des projets, sans doublon."""
    raw = data["projet"]
    if not isinstance(raw, list) or not raw:
        raise PolicyError("[[projet]] doit être une liste non vide de tables")
    projects = tuple(_project(item) for item in raw)
    if (name := _duplicate([project.name for project in projects])) is not None:
        raise PolicyError(f"projet en double : {name}")
    return projects


def load_policy(path: Path) -> Policy:
    """Lit et valide la politique de conformité.

    Args:
        path: Chemin de ``base-commune.toml``.

    Returns:
        La politique, immuable.

    Raises:
        PolicyError: Fichier absent, illisible, TOML invalide, ``schema``
            différent de 1, clé manquante, inconnue ou de mauvais type,
            nom de projet refusé, projet en double, dérogation sans motif,
            à identifiant invalide ou en double.
    """
    data = _read_toml(path)
    _check_keys(data, _TOP_KEYS, "racine")
    schema = data["schema"]
    if type(schema) is not int or schema != 1:  # ni 1.0 ni True
        raise PolicyError("schema doit valoir 1")
    python = _table(data, "python", frozenset({"min"}), "python")
    python_min = _text(python, "min", "python")
    if not _PYTHON_MIN_RE.match(python_min):
        raise PolicyError('[python].min doit valoir "3.<n>"')
    build = _table(data, "build", frozenset({"backend"}), "build")
    ruff = _table(
        data, "ruff", frozenset({"line-length", "select", "convention"}), "ruff"
    )
    coverage = _table(data, "couverture", frozenset({"fail_under"}), "couverture")
    ci = _table(data, "ci", frozenset({"jobs"}), "ci")
    make = _table(data, "makefile", frozenset({"cibles"}), "makefile")
    home = _table(data, "maison", frozenset({"libs"}), "maison")
    return Policy(
        python_min=python_min,
        tools=_tools(data),
        build_backend=_text(build, "backend", "build"),
        ruff_line_length=_integer(ruff, "line-length", "ruff"),
        ruff_select=_string_list(ruff, "select", "ruff"),
        ruff_convention=_text(ruff, "convention", "ruff"),
        coverage_fail_under=_integer(coverage, "fail_under", "couverture"),
        ci_jobs=_string_list(ci, "jobs", "ci"),
        makefile_targets=_string_list(make, "cibles", "makefile"),
        home_libs=_string_list(home, "libs", "maison"),
        projects=_projects(data),
    )
