"""Contrat de sécurité du runtime ``chain/runtime.py`` (T1, [SEC]).

Le runtime est copié puis exécuté, éventuellement en root, par
``/usr/bin/python3 -I`` hors venv : ces tests lisent son code source (analyse
``ast``, sans l'importer) et vérifient les propriétés qui ne doivent jamais
régresser : stdlib seule, aucun code dynamique, binaires en chemins absolus,
``subprocess`` confiné à ``default_run``, syntaxe Python 3.11.
Modèle : ``tests/unit/jobnotify/test_contrat_runtime.py``.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

import linuxtools.chain.runtime as runtime_module

_RUNTIME_PATH = Path(runtime_module.__file__)
_FORBIDDEN_NAMES = frozenset({"exec", "eval", "compile", "__import__", "importlib"})
_RUNNER_FUNCTION = "default_run"


@pytest.fixture(scope="module")
def tree() -> ast.Module:
    """Arbre syntaxique du runtime, analysé avec la grammaire de Python 3.11."""
    source = _RUNTIME_PATH.read_text(encoding="utf-8")
    return ast.parse(source, feature_version=(3, 11))


def _functions(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}


def _constants(tree: ast.Module) -> dict[str, str]:
    """Constantes de module de type ``NOM = "texte"``."""
    return {
        n.targets[0].id: n.value.value
        for n in tree.body
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and isinstance(n.value, ast.Constant)
        and isinstance(n.value.value, str)
    }


def _head_problems(  # noqa: PLR0911 (une sortie par cause de refus)
    node: ast.expr, constants: dict[str, str], functions: dict[str, ast.FunctionDef]
) -> list[str]:
    """Raisons pour lesquelles la tête d'un argv n'est pas prouvée absolue."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        cible = functions.get(node.func.id)
        retours = (
            [
                r.value
                for r in ast.walk(cible)
                if isinstance(r, ast.Return) and r.value is not None
            ]
            if cible
            else []
        )
        if not retours:
            return [f"argv non résolu ({ast.unparse(node)})"]
        return [p for r in retours for p in _head_problems(r, constants, functions)]
    if not isinstance(node, ast.List) or not node.elts:
        return [f"argv non littéral ({ast.unparse(node)})"]
    head = node.elts[0]
    if isinstance(head, ast.Starred):
        return ["tête d'argv étoilée"]
    if isinstance(head, ast.Name):
        texte: str | None = constants.get(head.id)
    elif isinstance(head, ast.Constant) and isinstance(head.value, str):
        texte = head.value
    else:
        return [f"tête d'argv dynamique ({ast.unparse(head)})"]
    if texte is None or not texte.startswith("/"):
        return [f"binaire non absolu ({ast.unparse(head)} = {texte!r})"]
    return []


def test_runtime_ne_depend_que_de_la_stdlib(tree: ast.Module) -> None:
    """Aucun import hors stdlib, aucun code dynamique ; syntaxe 3.11 respectée."""
    importes: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            importes += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            importes.append(node.module or "" if node.level == 0 else f".{node.module}")
    interdits = [
        n.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Name) and n.id in _FORBIDDEN_NAMES
    ]
    syntaxe_312 = [
        type(n).__name__
        for n in ast.walk(tree)
        if type(n).__name__ in {"TypeAlias", "TypeVar", "ParamSpec", "TypeVarTuple"}
    ]

    assert importes, "aucun import détecté : l'analyse ne lit plus le runtime"
    assert [n for n in importes if n.split(".")[0] not in sys.stdlib_module_names] == []
    assert not any(n.split(".")[0] == "linuxtools" for n in importes)
    assert interdits == []
    assert syntaxe_312 == []


def test_runtime_binaires_en_chemins_absolus(tree: ast.Module) -> None:
    """Tout argv lancé par ``ctx.run`` a pour tête un chemin absolu."""
    constants = _constants(tree)
    functions = _functions(tree)
    for nom in ("SYSTEMCTL", "BUSCTL", "JOURNALCTL"):
        assert constants.get(nom, "").startswith("/"), nom

    appels = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "run"
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "ctx"
    ]
    assert appels, "les points de lancement ne sont plus détectés"
    problemes = [
        f"ligne {a.lineno}: {p}"
        for a in appels
        for p in _head_problems(a.args[0], constants, functions)
    ]
    assert problemes == []


def test_runtime_subprocess_confine_a_default_run(tree: ast.Module) -> None:
    """``subprocess`` n'est lancé que dans ``default_run``, jamais en shell."""
    hors_runner: list[str] = []
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef) or func.name == _RUNNER_FUNCTION:
            continue
        hors_runner += [
            f"{node.value.id}.{node.attr} (l.{node.lineno})"
            for node in ast.walk(func)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in {"subprocess", "os"}
            and node.attr in {"run", "Popen", "call", "check_output", "system"}
        ]
    shell = [
        n for n in ast.walk(tree) if isinstance(n, ast.keyword) and n.arg == "shell"
    ]
    imports_from = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.module == "subprocess"
    ]

    assert hors_runner == []
    assert shell == []
    assert imports_from == []
    assert _RUNNER_FUNCTION in _functions(tree)


def test_default_run_lance_sans_shell_et_capture_la_sortie() -> None:
    result = runtime_module.default_run(["/usr/bin/echo", "$HOME;ls"])

    assert (result.returncode, result.stdout) == (0, "$HOME;ls\n")


def test_default_run_programme_introuvable_leve_oserror() -> None:
    with pytest.raises(OSError):  # noqa: PT011
        runtime_module.default_run(["/nonexistent/bin"])
