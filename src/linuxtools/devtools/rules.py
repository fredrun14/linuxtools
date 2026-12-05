"""Règles de conformité : une fonction pure par exigence, rangées dans ``RULES``.

Contrat de toute règle (``Rule``) : fonction **pure** (aucune E/S), qui ne
lève **jamais** (clé absente ou de type inattendu = écart, jamais exception)
et qui renvoie ``[]`` si un fichier dont elle dépend n'est pas ``Loaded`` (le
moteur signale déjà ce fichier). Ajouter une règle = une fonction + une entrée
de ``RULES``.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from linuxtools.devtools.policy import Policy
from linuxtools.devtools.snapshot import Loaded, ProjectFiles

_MAX_SHOWN = 60  # plafond d'affichage d'une valeur lue dans un message
_DEV_TOOLS = ("mypy", "pytest", "ruff")  # outils de dev : groupes, jamais extras
_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass(frozen=True)
class Ecart:
    """Écart d'un projet à une règle."""

    rule: str  # "R-04"
    message: str  # français, sans contenu de fichier hors valeur lue de la clé


Rule = Callable[[ProjectFiles, Policy], list[Ecart]]


@dataclass(frozen=True)
class RuleSpec:
    """Entrée de la table des règles."""

    id: str  # "R-01"
    requirement: str  # identifiant d'exigence du CDC ("F-02")
    description: str  # une phrase, pour le rapport
    needs: tuple[str, ...]  # champs requis de ProjectFiles (doivent être Loaded)
    check: Rule


def _dig(data: object, *keys: str) -> object | None:
    """Descend dans des mappings imbriqués.

    Args:
        data: Valeur de départ (en général un dict TOML ou YAML).
        *keys: Clés successives à suivre.

    Returns:
        La valeur atteinte, ou ``None`` si un niveau n'est pas un mapping ou
        si une clé manque.
    """
    current: object | None = data
    for key in keys:
        if not isinstance(current, Mapping) or key not in current:
            return None
        current = current[key]
    return current


def _loaded(state: object) -> object | None:
    """Retourne ``data`` d'un ``Loaded``, sinon ``None`` (règle non évaluable)."""
    return state.data if isinstance(state, Loaded) else None


def _found(label: str, value: object | None) -> str:
    """Formule la valeur lue de ``label`` (absente, ou ``repr`` plafonné)."""
    if value is None:
        return f"{label} absent"
    shown = repr(value)
    if len(shown) > _MAX_SHOWN:
        shown = shown[: _MAX_SHOWN - 1] + "…"
    return f"{label} = {shown}"


def _expect(
    rule: str, label: str, value: object | None, expected: object
) -> list[Ecart]:
    """Écart si ``value`` diffère de ``expected`` (valeur lue et attendue citées)."""
    if value == expected:
        return []
    return [Ecart(rule, f"{_found(label, value)}, attendu {expected!r}")]


def _r01_requires_python(files: ProjectFiles, policy: Policy) -> list[Ecart]:
    """R-01 : ``project.requires-python`` vaut la valeur de la politique."""
    data = _loaded(files.pyproject)
    if data is None:
        return []
    value = _dig(data, "project", "requires-python")
    if isinstance(value, str):
        value = value.strip()
    return _expect("R-01", "requires-python", value, policy.requires_python)


def _check_key(
    files: ProjectFiles,
    rule: str,
    keys: tuple[str, ...],
    expected: object,
) -> list[Ecart]:
    """Compare une clé de ``pyproject.toml`` à sa valeur attendue.

    Returns:
        ``[]`` si le fichier n'est pas ``Loaded`` ou si la valeur est conforme.
    """
    data = _loaded(files.pyproject)
    if data is None:
        return []
    return _expect(rule, keys[-1], _dig(data, *keys), expected)


def _r02_ruff_target(files: ProjectFiles, policy: Policy) -> list[Ecart]:
    """R-02 : ``tool.ruff.target-version`` vaut la cible de la politique."""
    keys = ("tool", "ruff", "target-version")
    return _check_key(files, "R-02", keys, policy.ruff_target)


def _r03_mypy_python(files: ProjectFiles, policy: Policy) -> list[Ecart]:
    """R-03 : ``tool.mypy.python_version`` vaut le Python minimal."""
    keys = ("tool", "mypy", "python_version")
    return _check_key(files, "R-03", keys, policy.python_min)


def _r04_build_backend(files: ProjectFiles, policy: Policy) -> list[Ecart]:
    """R-04 : ``build-system.build-backend`` vaut le backend de la politique."""
    keys = ("build-system", "build-backend")
    return _check_key(files, "R-04", keys, policy.build_backend)


def _r05_src_layout(files: ProjectFiles, _policy: Policy) -> list[Ecart]:
    """R-05 : un seul paquet sous ``src/``, déclaré dans la wheel hatch."""
    data = _loaded(files.pyproject)
    packages = files.src_packages
    if data is None:
        return []
    if len(packages) != 1:
        found = ", ".join(packages) or "aucun"
        return [
            Ecart("R-05", f"{len(packages)} paquet(s) sous src/ ({found}), attendu 1")
        ]
    keys = ("tool", "hatch", "build", "targets", "wheel", "packages")
    return _expect("R-05", "packages", _dig(data, *keys), [f"src/{packages[0]}"])


def _requirement_name(requirement: str) -> str | None:
    """Nom de paquet d'une exigence PEP 508, en minuscules (extras ignorés)."""
    match = _NAME_RE.match(requirement)
    return match.group(1).lower() if match else None


def _strings(value: object) -> list[str]:
    """Éléments ``str`` d'une liste ; ``[]`` si ``value`` n'est pas une liste."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _extras_with_dev_tools(extras: object) -> list[Ecart]:
    """Un écart R-06 par extra contenant un outil de dev."""
    if not isinstance(extras, Mapping):
        return []
    return [
        Ecart("R-06", f"l'extra {name!r} contient l'outil de dev {tool!r}")
        for name, requirements in sorted(extras.items())
        for tool in _DEV_TOOLS
        if tool in {_requirement_name(req) for req in _strings(requirements)}
    ]


def _r06_dev_tools_in_groups(files: ProjectFiles, _policy: Policy) -> list[Ecart]:
    """R-06 : ruff, mypy et pytest vivent dans ``dependency-groups.dev``."""
    data = _loaded(files.pyproject)
    if data is None:
        return []
    findings = _extras_with_dev_tools(_dig(data, "project", "optional-dependencies"))
    if not isinstance(_dig(data, "dependency-groups", "dev"), list):
        findings.append(Ecart("R-06", "dependency-groups.dev absent"))
    return findings


def _pinned(tool: str) -> re.Pattern[str]:
    """Motif d'une exigence épinglée ``<tool>==<version>`` (version capturée)."""
    return re.compile(
        rf"^\s*{re.escape(tool)}\s*==\s*([0-9][^\s;]*)\s*$", re.IGNORECASE
    )


def _group_requirements(data: object) -> list[str]:
    """Exigences (``str`` seulement) de toutes les listes de ``dependency-groups``."""
    groups = _dig(data, "dependency-groups")
    if not isinstance(groups, Mapping):
        return []
    return [req for group in groups.values() for req in _strings(group)]


def _check_pin(
    files: ProjectFiles, rule: str, tool: str, policy: Policy
) -> list[Ecart]:
    """Écart si aucun groupe n'épingle ``tool`` à la version de la politique."""
    data = _loaded(files.pyproject)
    if data is None:
        return []
    expected = policy.tools[tool]
    requirements = _group_requirements(data)
    pattern = _pinned(tool)
    for requirement in requirements:
        match = pattern.match(requirement)
        if match and match.group(1) == expected:
            return []
    read = [req for req in requirements if _requirement_name(req) == tool]
    wanted = f"attendu '{tool}=={expected}'"
    if not read:
        return [Ecart(rule, f"{tool} absent des dependency-groups, {wanted}")]
    lines = ", ".join(repr(req) for req in read)
    return [Ecart(rule, f"{tool} : exigence lue {lines}, {wanted}")]


def _r07_ruff_pin(files: ProjectFiles, policy: Policy) -> list[Ecart]:
    """R-07 : ruff épinglé ``==`` à la version de la politique."""
    return _check_pin(files, "R-07", "ruff", policy)


def _r08_mypy_pin(files: ProjectFiles, policy: Policy) -> list[Ecart]:
    """R-08 : mypy épinglé ``==`` à la version de la politique."""
    return _check_pin(files, "R-08", "mypy", policy)


RULES: tuple[RuleSpec, ...] = (
    RuleSpec(
        "R-01",
        "F-02",
        "requires-python aligné sur la base commune",
        ("pyproject",),
        _r01_requires_python,
    ),
    RuleSpec(
        "R-02",
        "F-02",
        "target-version de ruff aligné sur la base commune",
        ("pyproject",),
        _r02_ruff_target,
    ),
    RuleSpec(
        "R-03",
        "F-02",
        "python_version de mypy aligné sur la base commune",
        ("pyproject",),
        _r03_mypy_python,
    ),
    RuleSpec(
        "R-04",
        "F-03",
        "backend de build de la base commune",
        ("pyproject",),
        _r04_build_backend,
    ),
    RuleSpec(
        "R-05",
        "F-03",
        "un seul paquet sous src/, déclaré dans la wheel hatch",
        ("pyproject",),
        _r05_src_layout,
    ),
    RuleSpec(
        "R-06",
        "F-03",
        "outils de dev dans dependency-groups.dev, jamais dans un extra",
        ("pyproject",),
        _r06_dev_tools_in_groups,
    ),
    RuleSpec(
        "R-07",
        "F-03",
        "ruff épinglé == à la version de la base commune",
        ("pyproject",),
        _r07_ruff_pin,
    ),
    RuleSpec(
        "R-08",
        "F-04",
        "mypy épinglé == à la version de la base commune",
        ("pyproject",),
        _r08_mypy_pin,
    ),
)
