"""Règles de conformité : une fonction pure par exigence, rangées dans ``RULES``.

Contrat de toute règle (``Rule``) : fonction **pure** (aucune E/S), qui ne
lève **jamais** (clé absente ou de type inattendu = écart, jamais exception)
et qui renvoie ``[]`` si un fichier dont elle dépend n'est pas ``Loaded`` (le
moteur signale déjà ce fichier). Ajouter une règle = une fonction + une entrée
de ``RULES``.
"""

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass

from linuxtools.devtools.policy import Policy
from linuxtools.devtools.snapshot import (
    HookData,
    Loaded,
    MakefileData,
    ProjectFiles,
)

_MAX_SHOWN = 60  # plafond d'affichage d'une valeur lue dans un message
_DEV_TOOLS = ("mypy", "pytest", "ruff")  # outils de dev : groupes, jamais extras
_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_MAKE_DEPTH = 3  # profondeur maximale du suivi de ``make <cible>``
_ADVISORY_TAIL = "|| true"
_MAKE_WORDS = ("make", "$(MAKE)")
_AT_VERSION_RE = re.compile(r"(?<![\w.-])(?:ruff|mypy)@\S*")

_Launch = tuple[list[str], bool]  # (jetons de la commande, advisory ?)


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


def _clip(text: str, limit: int = _MAX_SHOWN) -> str:
    """Tronque ``text`` à ``limit`` caractères (``…`` en fin si coupé)."""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _jobs(ci: object) -> dict[str, Mapping[str, object]]:
    """Jobs (mappings) de ``ci.yml`` ; ``{}`` si ``jobs`` est inexploitable."""
    jobs = _dig(ci, "jobs")
    if not isinstance(jobs, Mapping):
        return {}
    return {str(name): job for name, job in jobs.items() if isinstance(job, Mapping)}


def _iter_steps(
    ci: object,
) -> Iterator[tuple[str, Mapping[str, object], Mapping[str, object]]]:
    """Parcourt les étapes de ``ci.yml`` (jamais la clé ``on:``).

    Yields:
        ``(nom du job, job, étape)`` ; une étape qui n'est pas un mapping est
        ignorée.
    """
    for name, job in _jobs(ci).items():
        steps = job.get("steps")
        if isinstance(steps, list):
            for step in steps:
                if isinstance(step, Mapping):
                    yield name, job, step


def _run_lines(step: Mapping[str, object]) -> list[str]:
    """Lignes de ``run`` d'une étape, continuations jointes, sans commentaires."""
    run = step.get("run")
    if not isinstance(run, str):
        return []
    lines = (line.strip() for line in run.replace("\\\n", " ").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def _commands(line: str) -> list[list[str]]:
    """Découpe une ligne en commandes (``&&``, ``||``, ``;``) puis en jetons.

    Aucune interprétation shell : ``str.split`` seulement. Le préfixe ``@``,
    ``-`` ou ``+`` d'une ligne de recette Makefile est toléré en tête.
    """
    parts = line.replace("&&", ";").replace("||", ";").split(";")
    commands = []
    for part in parts:
        tokens = part.split()
        if tokens:
            tokens[0] = tokens[0].lstrip("@-+")
            commands.append([token for token in tokens if token])
    return [command for command in commands if command]


def _make_targets(command: list[str]) -> list[str]:
    """Cibles d'une commande ``make …`` (options et affectations ignorées)."""
    if command[0] not in _MAKE_WORDS:
        return []
    return [tok for tok in command[1:] if not tok.startswith("-") and "=" not in tok]


def _recipes(state: object) -> dict[str, tuple[str, ...]]:
    """Recettes du Makefile chargé, ``{}`` sinon."""
    data = _loaded(state)
    return data.recipes if isinstance(data, MakefileData) else {}


def _expand(
    line: str,
    advisory: bool,  # noqa: FBT001 — drapeau interne hérité de l'étape
    recipes: Mapping[str, tuple[str, ...]],
    depth: int,
    seen: frozenset[str],
) -> list[_Launch]:
    """Commandes lancées par une ligne, ``make <cible>`` suivi jusqu'à ``depth``."""
    advisory = advisory or line.rstrip().endswith(_ADVISORY_TAIL)
    launches: list[_Launch] = []
    for command in _commands(line):
        launches.append((command, advisory))
        if depth == 0:
            continue
        for target in _make_targets(command):
            if target in seen or target not in recipes:
                continue
            for recipe in recipes[target]:
                launches += _expand(
                    recipe, advisory, recipes, depth - 1, seen | {target}
                )
    return launches


def _is_true(value: object) -> bool:
    """``continue-on-error`` actif : booléen ``True`` ou chaîne ``"true"``."""
    return value is True or value == "true"


def _launches(files: ProjectFiles) -> list[_Launch]:
    """Toutes les commandes lancées par les étapes du CI (``make`` suivi)."""
    data = _loaded(files.ci)
    recipes = _recipes(files.makefile)
    launches: list[_Launch] = []
    for _name, job, step in _iter_steps(data):
        flagged = _is_true(job.get("continue-on-error")) or _is_true(
            step.get("continue-on-error")
        )
        for line in _run_lines(step):
            launches += _expand(line, flagged, recipes, _MAKE_DEPTH, frozenset())
    return launches


def _runs(command: list[str], tool: str) -> bool:
    """La commande contient le jeton ``tool`` (ou un chemin finissant par lui)."""
    return any(token == tool or token.endswith(f"/{tool}") for token in command)


def _r09_uv_version(files: ProjectFiles, policy: Policy) -> list[Ecart]:
    """R-09 : chaque étape ``setup-uv`` fixe la version d'uv de la politique."""
    data = _loaded(files.ci)
    if data is None:
        return []
    findings: list[Ecart] = []
    found = False
    for job, _job_data, step in _iter_steps(data):
        uses = step.get("uses")
        if not isinstance(uses, str) or "setup-uv" not in uses:
            continue
        found = True
        label = f"{_clip(job)} : setup-uv version"
        findings += _expect(
            "R-09", label, _dig(step, "with", "version"), policy.tools["uv"]
        )
    if not found:
        return [Ecart("R-09", "aucune étape setup-uv dans le CI")]
    return findings


def _at_version(lines: list[str]) -> str | None:
    """Premier ``ruff@…`` ou ``mypy@…`` lu dans ces lignes, ``None`` sinon."""
    for line in lines:
        match = _AT_VERSION_RE.search(line)
        if match:
            return match.group(0)
    return None


def _r10_no_inline_version(files: ProjectFiles, _policy: Policy) -> list[Ecart]:
    """R-10 : aucun ``ruff@``/``mypy@`` dans le CI, le Makefile ni le hook."""
    ci, makefile, hook = (_loaded(s) for s in (files.ci, files.makefile, files.hook))
    if ci is None or makefile is None or hook is None:
        return []
    sources = {
        "ci.yml": [line for _n, _j, st in _iter_steps(ci) for line in _run_lines(st)],
        "Makefile": [
            line for lines in _recipes(files.makefile).values() for line in lines
        ],
        "pre-commit": list(hook.lines) if isinstance(hook, HookData) else [],
    }
    findings = []
    for name, lines in sources.items():
        found = _at_version(lines)
        if found:
            shown = _clip(repr(found))
            message = (
                f"{shown} lu dans {name} : outil à épingler dans dependency-groups"
            )
            findings.append(Ecart("R-10", message))
    return findings


def _r11_ci_jobs(files: ProjectFiles, policy: Policy) -> list[Ecart]:
    """R-11 : les jobs de la politique existent dans ``ci.yml`` (jobs en plus admis)."""
    data = _loaded(files.ci)
    if data is None:
        return []
    jobs = _dig(data, "jobs")
    if not isinstance(jobs, Mapping):
        return [Ecart("R-11", "aucun job lu (jobs absent ou de type inattendu)")]
    missing = sorted(set(policy.ci_jobs) - {str(name) for name in jobs})
    if not missing:
        return []
    return [Ecart("R-11", _clip(f"jobs manquants : {', '.join(missing)}", 120))]


def _flags(files: ProjectFiles, tool: str) -> list[bool]:
    """Drapeaux advisory de chaque lancement de ``tool`` par le CI."""
    return [advisory for cmd, advisory in _launches(files) if _runs(cmd, tool)]


def _r12_pip_audit_advisory(files: ProjectFiles, _policy: Policy) -> list[Ecart]:
    """R-12 : pip-audit est lancé par le CI, en mode advisory."""
    if _loaded(files.ci) is None:
        return []
    flags = _flags(files, "pip-audit")
    if not flags:
        return [Ecart("R-12", "aucune étape du CI ne lance pip-audit")]
    if not all(flags):
        return [Ecart("R-12", "pip-audit est bloquant, il doit être advisory")]
    return []


def _r20_bandit_ll(files: ProjectFiles, _policy: Policy) -> list[Ecart]:
    """R-20 : une étape lance bandit avec le jeton ``-ll``."""
    if _loaded(files.ci) is None:
        return []
    commands = [cmd for cmd, _adv in _launches(files) if _runs(cmd, "bandit")]
    if not commands:
        return [Ecart("R-20", "aucune étape du CI ne lance bandit")]
    if any("-ll" in cmd for cmd in commands):
        return []
    return [Ecart("R-20", "bandit lancé sans le jeton -ll")]


def _r13_mypy_blocking(files: ProjectFiles, _policy: Policy) -> list[Ecart]:
    """R-13 : une étape lance mypy sans mode advisory."""
    if _loaded(files.ci) is None:
        return []
    flags = _flags(files, "mypy")
    if not flags:
        return [Ecart("R-13", "aucune étape du CI ne lance mypy")]
    if all(flags):
        message = "mypy n'est lancé qu'en mode advisory (continue-on-error ou || true)"
        return [Ecart("R-13", message)]
    return []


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
    RuleSpec(
        "R-09",
        "F-04",
        "version d'uv de setup-uv alignée sur la base commune",
        ("ci",),
        _r09_uv_version,
    ),
    RuleSpec(
        "R-10",
        "F-04",
        "aucun ruff@/mypy@ dans le CI, le Makefile ni le hook",
        ("ci", "makefile", "hook"),
        _r10_no_inline_version,
    ),
    RuleSpec(
        "R-11",
        "F-05",
        "jobs de la base commune présents dans ci.yml",
        ("ci",),
        _r11_ci_jobs,
    ),
    RuleSpec(
        "R-12",
        "F-05",
        "pip-audit lancé par le CI, en mode advisory",
        ("ci",),
        _r12_pip_audit_advisory,
    ),
    RuleSpec(
        "R-13",
        "F-05",
        "mypy lancé par le CI, sans mode advisory",
        ("ci", "makefile"),
        _r13_mypy_blocking,
    ),
    RuleSpec(
        "R-20",
        "F-08",
        "bandit lancé par le CI avec -ll",
        ("ci", "makefile"),
        _r20_bandit_ll,
    ),
)
