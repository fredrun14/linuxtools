"""Contrat de sécurité du runtime ``gpgkeys/runtime.py`` (T4, [SEC]).

Le runtime est copié sur une clé USB puis lancé par ``/usr/bin/python3 -I`` dans
la session live, hors venv, et manipule la clé maître : ces tests lisent son
code source (analyse ``ast``, sans l'importer) et vérifient les propriétés qui
ne doivent jamais régresser : stdlib seule, aucun code dynamique, binaires en
chemins absolus, ``subprocess`` confiné à ``default_run``, syntaxe Python 3.11.
Modèle : ``tests/unit/chain/test_runtime_contrat.py``.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

import linuxtools.gpgkeys.runtime as runtime_module

_RUNTIME_PATH = Path(runtime_module.__file__)
_FORBIDDEN_NAMES = frozenset({"exec", "eval", "compile", "__import__", "importlib"})
_RUNNER_FUNCTION = "default_run"
_BINARIES = ("GPG", "GPGCONF", "KEEPASSXC_CLI")


@pytest.fixture(scope="module")
def tree() -> ast.Module:
    """Arbre syntaxique du runtime, analysé avec la grammaire de Python 3.11."""
    source = _RUNTIME_PATH.read_text(encoding="utf-8")
    return ast.parse(source, feature_version=(3, 11))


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


def _head_problems(node: ast.expr, constants: dict[str, str]) -> list[str]:
    """Raisons pour lesquelles la tête d'un argv n'est pas prouvée absolue."""
    if not isinstance(node, ast.List) or not node.elts:
        return [f"argv non littéral ({ast.unparse(node)})"]
    head = node.elts[0]
    if not isinstance(head, ast.Name):
        return [f"tête d'argv hors constante ({ast.unparse(head)})"]
    texte = constants.get(head.id)
    if texte is None or not texte.startswith("/"):
        return [f"binaire non absolu ({head.id} = {texte!r})"]
    return []


def _is_runner_call(node: ast.AST) -> bool:
    """``ctx.run(...)`` ou ``self._ctx.run(...)``."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    return node.func.attr == "run" and ast.unparse(node.func.value) in {
        "ctx",
        "self._ctx",
    }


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
    """Tout argv lancé par ``ctx.run`` a pour tête une constante absolue."""
    constants = _constants(tree)
    for nom in _BINARIES:
        assert constants.get(nom, "").startswith("/"), nom

    appels = [n for n in ast.walk(tree) if _is_runner_call(n)]
    assert appels, "les points de lancement ne sont plus détectés"
    problemes = [
        f"ligne {a.lineno}: {p}"
        for a in appels
        if isinstance(a, ast.Call)
        for p in _head_problems(a.args[0], constants)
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
    functions = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]

    assert hors_runner == []
    assert shell == []
    assert imports_from == []
    assert _RUNNER_FUNCTION in functions
