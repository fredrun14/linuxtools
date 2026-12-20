"""Recherche : `find_entries`, `find_groups`, `group_at` (aucune XPath)."""

import ast
import inspect
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from types import ModuleType
from uuid import UUID

import pytest

from linuxtools.keepass import _nodes, database
from linuxtools.keepass._nodes import Group

_HOSTILES = ['"', '" or "1"="1', "']", "$x", "//*", ".*"]


def _groupe(arbre: ET.Element, nom: str) -> Group:
    """Le groupe `nom` de l'arbre de test."""
    return next(
        Group(arbre, g, []) for g in arbre.iter("Group") if g.findtext("Name") == nom
    )


def _titres(entrees: list[_nodes.Entry]) -> list[str]:
    """Titres des entrées trouvées, triés."""
    return sorted(e.title for e in entrees)


@pytest.mark.parametrize("hostile", _HOSTILES)
def test_find_entries_valeurs_xpath_hostiles_resultats_inchanges(
    arbre: ET.Element, hostile: str
) -> None:
    racine = _groupe(arbre, "Racine")
    piege = racine.add_entry(hostile, username=hostile)
    piege.set_custom_property("Perso", hostile)

    assert racine.find_entries(title=hostile) == [piege]
    assert racine.find_entries(username=hostile) == [piege]
    assert racine.find_entries(custom={"Perso": hostile}) == [piege]
    assert racine.find_groups(name=hostile) == []
    assert _titres(racine.find_entries(title="site")) == ["site"]


@pytest.mark.parametrize("module", [_nodes, database])
def test_find_sans_xpath_ast(module: ModuleType) -> None:
    arbre = ast.parse(inspect.getsource(module))
    appels = [
        n
        for n in ast.walk(arbre)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr in {"find", "findall", "findtext", "iter", "iterfind"}
    ]

    assert appels
    for appel in appels:
        for argument in appel.args:
            assert not isinstance(argument, ast.BinOp | ast.JoinedStr | ast.Call)


@pytest.mark.parametrize(
    ("criteres", "attendus"),
    [
        ({"title": "site"}, ["site"]),
        ({"username": "bob"}, ["autre"]),
        ({"uuid": UUID(int=13)}, ["fond"]),
        ({"tags": ["a"]}, ["site"]),
        ({"tags": ["a", "b"]}, ["site"]),
        ({"tags": ["a", "zzz"]}, []),
        ({"custom": {"Perso": "valeur"}}, ["site"]),
        ({"custom": {"Perso": "autre"}}, []),
        ({"custom": {"Absent": "x"}}, []),
        ({"title": re.compile("^(a|f)"), "username": "bob"}, ["autre"]),
        ({"url": re.compile("example")}, ["site"]),
        ({"title": "Site"}, []),
        ({"title": "sit"}, []),
        ({}, ["autre", "fond", "site"]),
    ],
)
def test_find_entries_par_titre_utilisateur_uuid_tag_perso(
    arbre: ET.Element, criteres: dict[str, object], attendus: list[str]
) -> None:
    find: Callable[..., list[_nodes.Entry]] = _groupe(arbre, "Racine").find_entries

    assert _titres(find(**criteres)) == attendus


def test_find_entries_critere_inconnu_leve_typeerror(arbre: ET.Element) -> None:
    find: Callable[..., list[_nodes.Entry]] = _groupe(arbre, "Web").find_entries

    with pytest.raises(TypeError, match="inconnu"):
        find(path="x")


def test_find_recursive_false(arbre: ET.Element) -> None:
    web = _groupe(arbre, "Web")

    assert _titres(web.find_entries(recursive=False)) == ["autre"]
    assert _titres(web.find_entries()) == ["autre", "fond"]
    racine = _groupe(arbre, "Racine")
    assert [g.name for g in racine.find_groups(recursive=False)] == ["Web"]
    assert [g.name for g in racine.find_groups()] == ["Web", "Profond"]


def test_find_exclut_historique_et_corbeille(arbre: ET.Element) -> None:
    racine = _groupe(arbre, "Racine")

    assert racine.find_entries(title="ancien") == []
    assert racine.find_entries(title="vieux") == []
    assert racine.find_groups(name="Corbeille") == []
    assert _groupe(arbre, "Corbeille").find_entries(title="vieux") != []


def test_find_groups_par_nom_notes_uuid(arbre: ET.Element) -> None:
    racine = _groupe(arbre, "Racine")

    assert [g.name for g in racine.find_groups(name="Profond")] == ["Profond"]
    assert [g.name for g in racine.find_groups(uuid=UUID(int=2))] == ["Web"]
    assert [g.name for g in racine.find_groups(name=re.compile("^P"))] == ["Profond"]
    assert racine.find_groups(notes="absent") == []


def test_find_groups_critere_inconnu_leve_typeerror(arbre: ET.Element) -> None:
    find: Callable[..., list[Group]] = _groupe(arbre, "Racine").find_groups

    with pytest.raises(TypeError, match="inconnu"):
        find(title="x")


def test_group_at_retrouve_ou_none(arbre: ET.Element) -> None:
    racine = _groupe(arbre, "Racine")

    assert racine.group_at(["Web", "Profond"]) == _groupe(arbre, "Profond")
    assert racine.group_at(["Web", "Absent"]) is None


def test_group_at_homonymes_leve(arbre: ET.Element) -> None:
    racine = _groupe(arbre, "Racine")
    racine.add_group("Web")

    with pytest.raises(ValueError, match="même nom"):
        racine.group_at(["Web"])


def test_find_entries_tags_str_leve_typeerror_meme_sans_entree(
    arbre: ET.Element,
) -> None:
    find: Callable[..., list[_nodes.Entry]] = _groupe(arbre, "Profond").find_entries

    with pytest.raises(TypeError, match="tags"):
        find(tags="ab", recursive=False)


def test_group_at_str_leve_typeerror(arbre: ET.Element) -> None:
    racine = _groupe(arbre, "Racine")
    group_at: Callable[..., Group | None] = racine.group_at

    with pytest.raises(TypeError, match="path"):
        group_at("Web")
