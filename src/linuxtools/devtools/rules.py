"""Règles de conformité : une fonction pure par exigence, rangées dans ``RULES``.

Contrat de toute règle (``Rule``) : fonction **pure** (aucune E/S), qui ne
lève **jamais** (clé absente ou de type inattendu = écart, jamais exception)
et qui renvoie des **messages** (``str``). ``RuleSpec.evaluate`` ne l'appelle que
si les fichiers de ``needs`` sont ``Loaded`` (le moteur signale les autres) et
fabrique les ``Ecart``. Ajouter une règle = une fonction + une entrée de ``RULES``.
"""

import re
import reprlib
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import NamedTuple

from linuxtools.devtools.policy import Policy
from linuxtools.devtools.snapshot import (
    IGNORES_ERRORS_RE,
    HookData,
    Loaded,
    MakefileData,
    ProjectFiles,
)

_MAX_MESSAGE = 200  # plafond d'un message d'écart
_SHOWN_CHARS = 60  # caractères cités au plus pour une chaîne ou un autre objet
_SHOWN_ITEMS = 60  # éléments cités au plus pour une liste, un tuple ou un dict
# ``repr()`` complet d'une valeur lue énorme coûte très cher : ``reprlib`` borne la
# profondeur (2 niveaux), le nombre d'éléments et la taille de chaque élément
_BOUNDED_REPR = reprlib.Repr()
_BOUNDED_REPR.maxlevel = 2
_BOUNDED_REPR.maxdict = _BOUNDED_REPR.maxlist = _BOUNDED_REPR.maxtuple = _SHOWN_ITEMS
_BOUNDED_REPR.maxstring = _BOUNDED_REPR.maxother = _SHOWN_CHARS
_DEV_TOOLS = ("mypy", "pytest", "ruff")  # outils de dev : groupes, jamais extras
_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_MAKE_DEPTH = 3  # profondeur maximale du suivi de ``make <cible>``
_MAKE_WORDS = ("make", "$(MAKE)")
# Préfixes qui lancent le programme suivant (``uv tool install`` n'en est pas un)
_WRAPPERS = (["uv", "tool", "run"], ["uv", "run"], ["uvx"], ["exec"])
# Options de uv qui prennent une valeur : la valeur n'est pas le programme lancé
_UV_VALUE_OPTIONS = frozenset(
    {
        "--group",
        "--no-group",
        "--only-group",
        "--extra",
        "--no-extra",
        "--with",
        "-w",
        "--with-editable",
        "--with-requirements",
        "--package",
        "--python",
        "-p",
        "--project",
        "--directory",
        "--env-file",
        "--config-file",
        "--from",
    }
)
_MAKE_VARIABLE_USE_RE = re.compile(r"\$[({]([A-Za-z_][A-Za-z0-9_.-]*)[)}]")
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")  # ``VAR=valeur`` en tête
_VARIABLE_DEPTH = 3  # profondeur maximale de résolution de ``$(NOM)``
_MAX_COMMAND = 2000  # une ligne plus longue (avant ou après résolution) est abandonnée
_BUDGET_GAP = "budget d'analyse dépassé"
_BUDGET = 200_000  # caractères résolus au plus par projet, tous lancements confondus
# Révision 6 : on énumère les formes reconnues comme BLOQUANTES (ou, pour R-12, comme
# advisory) ; tout le reste est douteux, jamais un faux « conforme ».
_SEPARATOR_RE = re.compile(r"[|;&]")  # hors ``&&`` : pipe, ``||``, ``;``, arrière-plan
_ADVISORY_TAIL_RE = re.compile(r"\s\|\|\s+(?:true|:)$")  # seule fin advisory exacte
_ADVISORY_LITERALS = ("true", "${{ true }}")  # seuls ``continue-on-error`` advisory
_SET_PLUS_E_RE = re.compile(r"\bset\s+(?:\+\w*e|\+o\s+errexit)")
_SET_MINUS_E_RE = re.compile(r"\bset\s+(?:-\w*e|-o\s+errexit)")
_EXIT_GUARD_RE = re.compile(r"\s\|\|\s+exit\s+[1-9]\d*$")  # ``cmd || exit N``
_AT_VERSION_RE = re.compile(r"(?<![\w.-])(?:ruff|mypy)@\S*")
_HOOK_TARGETS = ("lint", "test")  # cibles que le hook doit lancer
_NEEDS_PYPROJECT = ("pyproject",)


class _Launch(NamedTuple):
    """Lancement stocké sous forme compacte (jamais la ligne ni ses jetons)."""

    program: str  # programme reconnu, ``""`` sinon
    ll: bool  # l'option ``-ll`` figure parmi les jetons
    blocking: bool  # de forme reconnue comme bloquante
    advisory: bool  # de forme reconnue comme advisory (R-12)


class _Mode(NamedTuple):
    """Effet d'un lancement sur le CI, hérité de son job, de son étape, de sa ligne."""

    blocking: bool
    advisory: bool


@dataclass
class _Analysis:
    """Lancements d'un projet, écarts d'analyse et budget restant (calculé une fois)."""

    launches: list[_Launch] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)  # lignes abandonnées, budget
    spent: int = 0  # caractères résolus jusqu'ici
    expanded: set[tuple[str, _Mode, int]] = field(default_factory=set)

    @property
    def exhausted(self) -> bool:
        """Le budget d'analyse du projet est-il épuisé ?"""
        return self.spent > _BUDGET


@dataclass(frozen=True)
class Ecart:
    """Écart d'un projet à une règle ; le message est borné à 200 caractères."""

    rule: str  # "R-04"
    message: str  # français, sans contenu de fichier hors valeur lue de la clé

    def __post_init__(self) -> None:
        """Borne le message à 200 caractères (les valeurs citées le sont déjà)."""
        short = self.message[: _MAX_MESSAGE - 1] + "…"
        message = short if len(self.message) > _MAX_MESSAGE else self.message
        object.__setattr__(self, "message", message)


Rule = Callable[[ProjectFiles, Policy], list[str]]


@dataclass(frozen=True)
class RuleSpec:
    """Entrée de la table des règles."""

    id: str  # "R-01"
    requirement: str  # identifiant d'exigence du CDC ("F-02")
    description: str  # une phrase, pour le rapport
    needs: tuple[str, ...]  # champs requis de ProjectFiles (doivent être Loaded)
    check: Rule

    def evaluate(self, files: ProjectFiles, policy: Policy) -> list[Ecart] | None:
        """Applique la règle ; seul endroit où la garde ``needs`` est testée.

        Returns:
            ``None`` si un fichier requis n'est pas ``Loaded`` (règle non
            évaluable), sinon les écarts (``[]`` si conforme).
        """
        if not all(isinstance(getattr(files, need), Loaded) for need in self.needs):
            return None
        return [Ecart(self.id, message) for message in self.check(files, policy)]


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
    """Retourne ``data`` d'un ``Loaded``, sinon ``None``."""
    return state.data if isinstance(state, Loaded) else None


def _strings(value: object) -> list[str]:
    """Éléments ``str`` d'une liste ; ``[]`` si ``value`` n'est pas une liste."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _shown(value: object) -> str:
    """Représentation bornée d'une valeur lue (jamais ``repr()`` complet)."""
    return _BOUNDED_REPR.repr(value)


def _expect(label: str, value: object | None, expected: object) -> list[str]:
    """Écart si ``value`` diffère de ``expected`` (valeur lue et attendue citées).

    Le type compte : un ``bool`` n'est pas un entier, ``1`` n'est pas ``True``.
    """
    if value == expected and type(value) is type(expected):
        return []
    shown = "absent" if value is None else f"= {_shown(value)}"
    return [f"{label} {shown}, attendu {expected!r}"]


def _missing(label: str, wanted: Iterable[str], present: Iterable[str]) -> list[str]:
    """Message listant, triés, les ``wanted`` absents de ``present`` (sinon ``[]``)."""
    missing = sorted(set(wanted) - set(present))
    return [f"{label} : {', '.join(missing)}"] if missing else []


def _strip(value: object | None) -> object | None:
    """``value`` sans espaces de bord si c'est une chaîne."""
    return value.strip() if isinstance(value, str) else value


def _key_check(
    keys: tuple[str, ...],
    label: str,
    want: Callable[[Policy], object],
    clean: Callable[[object | None], object | None] = lambda value: value,
) -> Rule:
    """Règle « la clé ``keys`` de pyproject.toml vaut ``want(policy)`` »."""

    def check(files: ProjectFiles, policy: Policy) -> list[str]:
        value = clean(_dig(_loaded(files.pyproject), *keys))
        return _expect(label, value, want(policy))

    return check


def _r05_src_layout(files: ProjectFiles, _policy: Policy) -> list[str]:
    """R-05 : un seul paquet sous ``src/`` ; sous hatchling, déclaré dans la wheel.

    Le layout se vérifie quel que soit le backend ; la clé hatch n'a de sens que
    sous hatchling (R-04 signale déjà un autre backend).
    """
    backend = _dig(_loaded(files.pyproject), "build-system", "build-backend")
    packages = files.src_packages
    if len(packages) != 1:
        return [
            f"{len(packages)} paquet(s) sous src/ {_shown(list(packages))}, attendu 1"
        ]
    if backend != "hatchling.build":
        return []
    keys = ("tool", "hatch", "build", "targets", "wheel", "packages")
    value = _dig(_loaded(files.pyproject), *keys)
    return _expect("packages", value, [f"src/{packages[0]}"])


def _requirement_name(requirement: str) -> str | None:
    """Nom de paquet d'une exigence PEP 508, en minuscules (extras ignorés)."""
    match = _NAME_RE.match(requirement)
    return match.group(1).lower() if match else None


def _r06_dev_tools_in_groups(files: ProjectFiles, _policy: Policy) -> list[str]:
    """R-06 : ruff, mypy et pytest vivent dans ``dependency-groups.dev``."""
    data = _loaded(files.pyproject)
    extras = _dig(data, "project", "optional-dependencies")
    findings = [
        f"l'extra {_shown(name)} contient l'outil de dev {tool!r}"
        for name, requirements in sorted(
            extras.items() if isinstance(extras, Mapping) else ()
        )
        for tool in _DEV_TOOLS
        if tool in {_requirement_name(req) for req in _strings(requirements)}
    ]
    if not isinstance(_dig(data, "dependency-groups", "dev"), list):
        findings.append("dependency-groups.dev absent")
    return findings


def _pin_check(tool: str) -> Rule:
    """Règle « aucun groupe n'épingle ``tool`` à la version de la politique »."""
    pinned = re.compile(
        rf"^\s*{re.escape(tool)}\s*==\s*([0-9][^\s;]*)\s*$", re.IGNORECASE
    )

    def check(files: ProjectFiles, policy: Policy) -> list[str]:
        groups = _dig(_loaded(files.pyproject), "dependency-groups")
        requirements = [
            req
            for group in (groups.values() if isinstance(groups, Mapping) else ())
            for req in _strings(group)
        ]
        expected = policy.tools[tool]
        for requirement in requirements:
            match = pinned.match(requirement)
            if match and match.group(1) == expected:
                return []
        read = [req for req in requirements if _requirement_name(req) == tool]
        wanted = f"attendu '{tool}=={expected}'"
        if not read:
            return [f"{tool} absent des dependency-groups, {wanted}"]
        return [f"{tool} : exigence lue {_shown(read)}, {wanted}"]

    return check


def _iter_steps(
    ci: object,
) -> Iterator[tuple[str, Mapping[str, object], Mapping[str, object]]]:
    """Parcourt les étapes de ``ci.yml`` (jamais la clé ``on:``).

    Yields:
        ``(nom du job, job, étape)`` ; une étape qui n'est pas un mapping est
        ignorée.
    """
    jobs = _dig(ci, "jobs")
    for name, job in jobs.items() if isinstance(jobs, Mapping) else ():
        steps = _dig(job, "steps")
        for step in steps if isinstance(steps, list) else ():
            if isinstance(step, Mapping):
                yield str(name), job, step


def _run_lines(step: Mapping[str, object]) -> list[str]:
    """Lignes de ``run`` d'une étape, continuations jointes, sans commentaires."""
    run = step.get("run")
    if not isinstance(run, str):
        return []
    lines = (line.strip() for line in run.replace("\\\n", " ").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def _commands(line: str) -> list[list[str]]:
    """Découpe une ligne en commandes (``&&``, ``||``, ``|``, ``;``) puis en jetons.

    Aucune interprétation shell : ``str.split`` seulement. Le préfixe ``@``,
    ``-`` ou ``+`` d'une ligne de recette Makefile est toléré en tête.
    """
    parts = re.split(r"&&|\|\||\||;", line)
    commands = []
    for part in parts:
        tokens = part.split()
        if tokens:
            tokens[0] = tokens[0].lstrip("@-+")
            commands.append([token for token in tokens if token])
    return [command for command in commands if command]


def _make_targets(command: list[str]) -> list[str]:
    """Cibles d'une commande ``make …`` (options et affectations ignorées)."""
    program = _from_program(command)
    if not program or program[0] not in _MAKE_WORDS:
        return []
    return [tok for tok in program[1:] if not tok.startswith("-") and "=" not in tok]


def _makefile(state: object) -> MakefileData:
    """Données du Makefile chargé, un Makefile vide sinon."""
    data = _loaded(state)
    return data if isinstance(data, MakefileData) else MakefileData({})


def _owner_mode(lines: Iterable[str], *owners: Mapping[str, object]) -> _Mode:
    """Mode d'un job/étape (``owners``) ou d'un hook (aucun) pour ses ``lines``.

    Bloquant : ni ``continue-on-error`` autre que faux littéral, ni ``if:``, ni
    ``set +e``. Advisory : ``continue-on-error`` valant un des ``_ADVISORY_LITERALS``.
    """
    coe = [owner.get("continue-on-error") for owner in owners]
    blocking = (
        all(value is None or value is False or value == "false" for value in coe)
        and not any("if" in owner for owner in owners)
        and not any(_SET_PLUS_E_RE.search(line) for line in lines)
    )
    advisory = any(
        value is True or str(value).strip() in _ADVISORY_LITERALS for value in coe
    )
    return _Mode(blocking, advisory)


def _is_simple(text: str) -> bool:
    """``text`` est une commande ou une chaîne de ``&&``, sans autre séparateur."""
    return _SEPARATOR_RE.search(text.replace("&&", "")) is None


def _line_mode(line: str, outer: _Mode) -> _Mode:
    """Mode d'une ligne : ``outer`` restreint par la forme de la ligne.

    Le préfixe ``-`` de make, un antislash final ou un séparateur autre que ``&&``
    ne sont pas une forme bloquante ; seul ``|| true``/``|| :`` après une chaîne
    simple est une forme advisory.
    """
    prefix = line[: len(line) - len(line.lstrip("@-+"))]
    tail = _ADVISORY_TAIL_RE.search(line)
    return _Mode(
        outer.blocking
        and "-" not in prefix
        and not line.endswith("\\")
        and _is_simple(line),
        outer.advisory
        or (
            tail is not None and "-" not in prefix and _is_simple(line[: tail.start()])
        ),
    )


def _chain_modes(
    commands: list[list[str]], mode: _Mode, *, whole: bool = False
) -> list[tuple[list[str], _Mode]]:
    """Mode de chaque commande d'une chaîne de ``&&`` : seule la dernière décide.

    L'échec d'une commande non finale n'arrête rien (exception POSIX de ``set -e``) :
    elle ne compte pas bloquante, sauf si ``whole`` (chaîne suivie de ``|| exit N``).
    Règle partagée par R-13 et R-22.
    """
    last = len(commands) - 1
    return [
        (command, mode if whole or index == last else mode._replace(blocking=False))
        for index, command in enumerate(commands)
    ]


def _ignores_errors(command: list[str], makefile: MakefileData) -> bool:
    """Un ``make`` lancé ainsi ignore-t-il l'échec (``-i``, ``-k``, ``.IGNORE``…) ?"""
    return (
        makefile.ignores_errors
        or IGNORES_ERRORS_RE.search(" ".join(command)) is not None
    )


def _expand(
    line: str,
    mode: _Mode,
    makefile: MakefileData,
    depth: int,
    analysis: _Analysis,
) -> None:
    """Range dans ``analysis`` les lancements d'une ligne, ``make`` suivi à ``depth``.

    ``analysis.expanded`` mémorise les (cible, mode, profondeur restante)
    déjà développés : une cible n'est développée qu'une fois, le coût reste
    linéaire et les cycles s'arrêtent d'eux-mêmes. Une ligne au-delà de
    ``_MAX_COMMAND`` (brute ou résolue), ou le budget épuisé, devient un écart
    d'analyse : jamais un silence (échec fermé).
    """
    if analysis.exhausted:
        if _BUDGET_GAP not in analysis.gaps:
            analysis.gaps.append(_BUDGET_GAP)
        return
    resolved = _resolve_variables(line, makefile.variables)  # puis on découpe
    analysis.spent += len(resolved)
    if len(resolved) > _MAX_COMMAND:
        analysis.gaps.append(f"ligne de {len(resolved)} caractères non analysée")
        return
    mode = _line_mode(resolved, mode)
    for command, cmd_mode in _chain_modes(_commands(resolved), mode):
        analysis.launches.append(
            _Launch(_program(command), "-ll" in command, *cmd_mode)
        )
        if depth == 0:
            continue
        inner = cmd_mode._replace(
            blocking=cmd_mode.blocking and not _ignores_errors(command, makefile)
        )
        for target in _make_targets(command):
            key = (target, inner, depth)
            if key in analysis.expanded or target not in makefile.recipes:
                continue
            analysis.expanded.add(key)
            for recipe in makefile.recipes[target]:
                _expand(recipe, inner, makefile, depth - 1, analysis)


def _analyse(files: ProjectFiles) -> _Analysis:
    """Analyse les étapes du CI (``make`` suivi) : lancements et écarts d'analyse."""
    makefile = _makefile(files.makefile)
    analysis = _Analysis()
    for _name, job, step in _iter_steps(_loaded(files.ci)):
        lines = _run_lines(step)
        outer = _owner_mode(lines, job, step)
        for line in lines:
            _expand(line, outer, makefile, _MAKE_DEPTH, analysis)
    return analysis


# Les trois règles de lancement (R-12, R-13, R-20) lisent la même analyse : un seul
# calcul par projet, retrouvé par identité (``files`` est immuable). Une seule entrée,
# donc aucune mémoire retenue au-delà du projet en cours.
_last_analysis: list[tuple[ProjectFiles, _Analysis]] = []


def _analyse_cached(files: ProjectFiles) -> _Analysis:
    """Analyse du projet, calculée une seule fois pour toutes les règles."""
    if not _last_analysis or _last_analysis[0][0] is not files:
        _last_analysis[:] = [(files, _analyse(files))]
    return _last_analysis[0][1]


def _resolve_variables(text: str, variables: Mapping[str, str]) -> str:
    """Remplace ``$(NOM)`` et ``${NOM}`` par leur valeur (``variables`` du Makefile).

    La résolution s'arrête à ``_VARIABLE_DEPTH`` niveaux ; une variable inconnue
    reste telle quelle. Dès que le texte dépasse ``_MAX_COMMAND`` (avant ou après
    une substitution), il est rendu tel quel sans autre substitution : l'appelant
    abandonne la ligne. Aucune commande n'est exécutée.
    """
    for _level in range(_VARIABLE_DEPTH):
        if "$" not in text or len(text) > _MAX_COMMAND:
            break
        text = _MAKE_VARIABLE_USE_RE.sub(lambda m: variables.get(m[1], m[0]), text)
    return text


def _skip_options(words: list[str], start: int) -> int:
    """Indice du premier mot après les options de tête (valeur de uv comprise)."""
    index = start
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in _UV_VALUE_OPTIONS else 1
    return index


def _from_program(words: list[str]) -> list[str]:
    """``words`` à partir du programme lancé (``VAR=x``, préfixes et options sautés).

    Les préfixes de ``_WRAPPERS`` se retirent en boucle, jamais par récursion :
    la profondeur de la ligne lue ne peut pas faire échouer la règle.
    """
    index = 0
    stripped = True
    while stripped:
        stripped = False
        while index < len(words) and _ASSIGNMENT_RE.match(words[index]):
            index += 1
        for prefix in _WRAPPERS:
            end = index + len(prefix)
            if words[index:end] == prefix:
                index = _skip_options(words, end)
                stripped = True
    if words[index : index + 2] in (["python", "-m"], ["python3", "-m"]):
        index += 2
    return words[index:]


def _program(command: list[str]) -> str:
    """Programme lancé par une commande (``""`` si non reconnu), sans chemin ni version.

    Les ``VAR=valeur`` de tête, les préfixes de ``_WRAPPERS`` et leurs options sont
    sautés ; ``python -m outil`` désigne ``outil``. Les variables de make sont déjà
    résolues (``_expand``).
    """
    program = _from_program(command)
    return program[0].rsplit("/", 1)[-1].split("@")[0] if program else ""


def _launch_check(
    tool: str,
    ok: Callable[[list[_Launch]], bool],
    message: str,
    *,
    report_gaps: bool = False,
) -> Rule:
    """Règle sur les lancements de ``tool`` par le CI : présent, puis ``ok``.

    Les écarts d'analyse (ligne abandonnée, budget) concernent tout le projet : une
    seule règle (``report_gaps``, R-12) les émet, en tête, une ligne non analysée
    pouvant cacher le lancement qui comptait.
    """

    def check(files: ProjectFiles, _policy: Policy) -> list[str]:
        analysis = _analyse_cached(files)
        gaps = analysis.gaps if report_gaps else []
        launches = [item for item in analysis.launches if item.program == tool]
        if not launches:
            return [*gaps, f"aucune étape du CI ne lance {tool}"]
        return gaps if ok(launches) else [*gaps, message]

    return check


def _r09_uv_version(files: ProjectFiles, policy: Policy) -> list[str]:
    """R-09 : chaque étape ``setup-uv`` fixe la version d'uv de la politique."""
    steps = [
        (job, step)
        for job, _job_data, step in _iter_steps(_loaded(files.ci))
        if isinstance(uses := step.get("uses"), str) and "setup-uv" in uses
    ]
    if not steps:
        return ["aucune étape setup-uv dans le CI"]
    return [
        message
        for job, step in steps
        for message in _expect(
            f"job {_shown(job)} : setup-uv version",
            _dig(step, "with", "version"),
            policy.tools["uv"],
        )
    ]


def _r10_no_inline_version(files: ProjectFiles, _policy: Policy) -> list[str]:
    """R-10 : aucun ``ruff@``/``mypy@`` dans le CI, le Makefile ni le hook."""
    hook = _loaded(files.hook)
    sources = {
        "ci.yml": [
            line
            for _n, _j, step in _iter_steps(_loaded(files.ci))
            for line in _run_lines(step)
        ],
        "Makefile": [
            line
            for lines in _makefile(files.makefile).recipes.values()
            for line in lines
        ],
        "pre-commit": list(hook.lines) if isinstance(hook, HookData) else [],
    }
    findings = []
    for name, lines in sources.items():
        match = _AT_VERSION_RE.search("\n".join(lines))
        if match:
            findings.append(
                f"{_shown(match.group(0))} lu dans {name} : "
                "outil à épingler dans dependency-groups"
            )
    return findings


def _r11_ci_jobs(files: ProjectFiles, policy: Policy) -> list[str]:
    """R-11 : les jobs de la politique existent dans ``ci.yml`` (jobs en plus admis)."""
    jobs = _dig(_loaded(files.ci), "jobs")
    if not isinstance(jobs, Mapping):
        return ["aucun job lu (jobs absent ou de type inattendu)"]
    return _missing("jobs manquants", policy.ci_jobs, map(str, jobs))


def _r16_line_length(files: ProjectFiles, policy: Policy) -> list[str]:
    """R-16 : longueur de ligne de la politique, ``E501`` jamais ignorée."""
    ruff = _dig(_loaded(files.pyproject), "tool", "ruff")
    value = _dig(ruff, "line-length")
    findings = _expect("line-length", value, policy.ruff_line_length)
    if "E501" in _strings(_dig(ruff, "lint", "ignore")):
        findings.append("lint.ignore contient 'E501' (longueur de ligne non contrôlée)")
    return findings


def _modules(override: object) -> list[str]:
    """Noms de modules (``str``) d'un override mypy, ``module`` str ou liste."""
    module = _dig(override, "module")
    return [module] if isinstance(module, str) else _strings(module)


def _r18_mypy_strict(files: ProjectFiles, policy: Policy) -> list[str]:
    """R-18 : mypy strict, aucun contournement sur une lib maison."""
    mypy = _dig(_loaded(files.pyproject), "tool", "mypy")
    overrides = _dig(mypy, "overrides")
    findings = _expect("mypy.strict", _dig(mypy, "strict"), True)  # noqa: FBT003
    findings += [
        f"override ignore_missing_imports sur la lib maison {_shown(module)}"
        for override in (overrides if isinstance(overrides, list) else ())
        if _dig(override, "ignore_missing_imports") is True
        for module in _modules(override)
        if any(
            module == lib or module.startswith(f"{lib}.") for lib in policy.home_libs
        )
    ]
    if _dig(mypy, "disallow_subclassing_any") is False:
        findings.append("mypy.disallow_subclassing_any = False interdit")
    return findings


def _r19_coverage(files: ProjectFiles, policy: Policy) -> list[str]:
    """R-19 : couverture de branches et seuil de la politique."""
    cov = _dig(_loaded(files.pyproject), "tool", "coverage")
    return _expect(
        "coverage.run.branch",
        _dig(cov, "run", "branch"),
        True,  # noqa: FBT003
    ) + _expect(
        "coverage.report.fail_under",
        _dig(cov, "report", "fail_under"),
        policy.coverage_fail_under,
    )


def _r14_py_typed(files: ProjectFiles, _policy: Policy) -> list[str]:
    """R-14 : chaque paquet de ``src/`` livre ``py.typed`` (PEP 561)."""
    return [
        f"py.typed absent du paquet {_shown(package)}"
        for package in files.src_packages
        if package not in files.typed_packages
    ]


def _r21_makefile_targets(files: ProjectFiles, policy: Policy) -> list[str]:
    """R-21 : le Makefile définit toutes les cibles de la politique."""
    return _missing(
        "cibles Makefile manquantes",
        policy.makefile_targets,
        _makefile(files.makefile).recipes,
    )


def _r23_git_repository(files: ProjectFiles, _policy: Policy) -> list[str]:
    """R-23 : le dossier du projet est un dépôt git."""
    if _loaded(files.git) is True:
        return []
    return ["le dossier du projet n'est pas un dépôt git"]


def _stops_hook(command: list[str]) -> bool:
    """``exit`` autre qu'un code non nul littéral : la suite ne s'exécute pas."""
    code = command[1] if len(command) > 1 else ""
    return command[0] == "exit" and not (code.isdigit() and int(code) > 0)


def _hook_targets(hook: HookData, makefile: MakefileData) -> set[str]:
    """Cibles ``make`` lancées de façon bloquante par le hook.

    Un échec arrête le hook si ``set -e`` est actif (``set +e`` l'annule), si la ligne
    se termine par ``|| exit N`` (N non nul) ; dans une chaîne de ``&&``, seule la
    dernière commande compte (toute la chaîne avec ``|| exit N``). Un ``exit`` non
    nul littéral (garde) ne coupe pas l'analyse ; les autres, oui.
    """
    errexit = False
    launched: set[str] = set()
    for line in hook.lines:
        errexit = (errexit or _SET_MINUS_E_RE.search(line) is not None) and (
            _SET_PLUS_E_RE.search(line) is None
        )
        body = _EXIT_GUARD_RE.sub("", line)
        guarded = body != line  # ``|| exit N`` : toute la chaîne compte
        mode = _line_mode(body, _Mode(blocking=errexit or guarded, advisory=False))
        launched |= {
            target
            for command, cmd_mode in _chain_modes(_commands(body), mode, whole=guarded)
            if cmd_mode.blocking and not _ignores_errors(command, makefile)
            for target in _make_targets(command)
        }
        if any(_stops_hook(command) for command in _commands(line)):
            break
    return launched


def _r22_hook(files: ProjectFiles, _policy: Policy) -> list[str]:
    """R-22 : hook exécutable dont ``make lint`` et ``make test`` arrêtent le hook."""
    data = _loaded(files.hook)
    hook = data if isinstance(data, HookData) else HookData(False, ())  # noqa: FBT003
    launched = _hook_targets(hook, _makefile(files.makefile))
    findings = [] if hook.executable else ["le hook pre-commit n'est pas exécutable"]
    return findings + [
        f"le hook ne lance pas 'make {target}' de façon bloquante"
        for target in _HOOK_TARGETS
        if target not in launched
    ]


RULES: tuple[RuleSpec, ...] = (
    RuleSpec(
        "R-01",
        "F-02",
        "requires-python aligné sur la base commune",
        _NEEDS_PYPROJECT,
        _key_check(
            ("project", "requires-python"),
            "requires-python",
            lambda p: p.requires_python,
            _strip,
        ),
    ),
    RuleSpec(
        "R-02",
        "F-02",
        "target-version de ruff aligné sur la base commune",
        _NEEDS_PYPROJECT,
        _key_check(
            ("tool", "ruff", "target-version"),
            "target-version",
            lambda p: p.ruff_target,
        ),
    ),
    RuleSpec(
        "R-03",
        "F-02",
        "python_version de mypy aligné sur la base commune",
        _NEEDS_PYPROJECT,
        _key_check(
            ("tool", "mypy", "python_version"), "python_version", lambda p: p.python_min
        ),
    ),
    RuleSpec(
        "R-04",
        "F-03",
        "backend de build de la base commune",
        _NEEDS_PYPROJECT,
        _key_check(
            ("build-system", "build-backend"),
            "build-backend",
            lambda p: p.build_backend,
        ),
    ),
    RuleSpec(
        "R-05",
        "F-03",
        "un seul paquet sous src/, déclaré dans la wheel sous hatchling",
        ("pyproject", "src"),
        _r05_src_layout,
    ),
    RuleSpec(
        "R-06",
        "F-03",
        "outils de dev dans dependency-groups.dev, jamais dans un extra",
        _NEEDS_PYPROJECT,
        _r06_dev_tools_in_groups,
    ),
    RuleSpec(
        "R-07",
        "F-03",
        "ruff épinglé == à la version de la base commune",
        _NEEDS_PYPROJECT,
        _pin_check("ruff"),
    ),
    RuleSpec(
        "R-08",
        "F-04",
        "mypy épinglé == à la version de la base commune",
        _NEEDS_PYPROJECT,
        _pin_check("mypy"),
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
        _launch_check(
            "pip-audit",
            lambda launches: all(item.advisory for item in launches),
            "pip-audit n'est pas reconnu comme advisory "
            "(continue-on-error: true ou || true seul)",
            report_gaps=True,
        ),
    ),
    RuleSpec(
        "R-13",
        "F-05",
        "mypy lancé par le CI, sans mode advisory",
        ("ci", "makefile"),
        _launch_check(
            "mypy",
            lambda launches: any(item.blocking for item in launches),
            "aucun lancement de mypy n'est de forme bloquante reconnue "
            "(advisory ou forme douteuse)",
        ),
    ),
    RuleSpec(
        "R-14",
        "F-06",
        "py.typed livré par chaque paquet de src/",
        ("src",),
        _r14_py_typed,
    ),
    RuleSpec(
        "R-15",
        "F-08",
        "sélection ruff de la base commune",
        _NEEDS_PYPROJECT,
        _key_check(
            ("tool", "ruff", "lint", "select"),
            "lint.select",
            lambda p: list(p.ruff_select),
        ),
    ),
    RuleSpec(
        "R-16",
        "F-08",
        "longueur de ligne ruff, E501 jamais ignorée",
        _NEEDS_PYPROJECT,
        _r16_line_length,
    ),
    RuleSpec(
        "R-17",
        "F-08",
        "convention pydocstyle de la base commune",
        _NEEDS_PYPROJECT,
        _key_check(
            ("tool", "ruff", "lint", "pydocstyle", "convention"),
            "lint.pydocstyle.convention",
            lambda p: p.ruff_convention,
        ),
    ),
    RuleSpec(
        "R-18",
        "F-08",
        "mypy strict, sans contournement sur une lib maison",
        _NEEDS_PYPROJECT,
        _r18_mypy_strict,
    ),
    RuleSpec(
        "R-19",
        "F-08",
        "couverture de branches et seuil de la base commune",
        _NEEDS_PYPROJECT,
        _r19_coverage,
    ),
    RuleSpec(
        "R-20",
        "F-08",
        "bandit lancé par le CI avec -ll",
        ("ci", "makefile"),
        _launch_check(
            "bandit",
            lambda launches: any(item.ll for item in launches),
            "bandit lancé sans le jeton -ll",
        ),
    ),
    RuleSpec(
        "R-21",
        "F-08",
        "cibles Makefile de la base commune",
        ("makefile",),
        _r21_makefile_targets,
    ),
    RuleSpec(
        "R-22",
        "F-08",
        "hook pre-commit exécutable, lançant make lint et make test (bloquants)",
        ("hook",),
        _r22_hook,
    ),
    RuleSpec(
        "R-23",
        "F-13",
        "dossier du projet = dépôt git",
        ("git",),
        _r23_git_repository,
    ),
)
