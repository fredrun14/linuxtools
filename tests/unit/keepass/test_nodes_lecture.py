"""Modèle en lecture : `Entry`, `Group`, `AutoType` (vues sur l'arbre XML)."""

import xml.etree.ElementTree as ET
from uuid import UUID

import pytest

from linuxtools.keepass._kdbx import parse_xml
from linuxtools.keepass._nodes import AutoType, Entry, Group


def _groupe(arbre: ET.Element, nom: str) -> Group:
    """Le groupe `nom` de l'arbre de test."""
    return next(
        Group(arbre, g, []) for g in arbre.iter("Group") if g.findtext("Name") == nom
    )


def _entree(arbre: ET.Element, titre: str) -> Entry:
    """L'entrée de titre `titre` (hors historique) de l'arbre de test."""
    return next(e for g in _tous(arbre) for e in g.entries if e.title == titre)


def _tous(arbre: ET.Element) -> list[Group]:
    """Tous les groupes de l'arbre de test."""
    return [Group(arbre, g, []) for g in arbre.iter("Group")]


def test_entry_champs_absents_vides(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")

    assert (entree.url, entree.notes, entree.password) == ("", "", "")
    assert entree.tags == ()
    assert entree.custom_properties == {}


def test_entry_champs_lus(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")

    assert entree.uuid == UUID(int=10)
    assert (entree.username, entree.password) == ("alice", "s3cret")
    assert (entree.url, entree.notes) == ("https://example.org", "une note")
    assert entree.icon == 3
    assert entree.custom_properties == {"Perso": "valeur"}


@pytest.mark.parametrize(
    ("texte", "attendu"),
    [("a;b", ("a", "b")), (" x , y;z ;", ("x", "y", "z")), ("", ())],
)
def test_entry_tags_deux_separateurs(
    arbre: ET.Element, texte: str, attendu: tuple[str, ...]
) -> None:
    entree = _entree(arbre, "site")
    balise = entree._element.find("Tags")
    assert balise is not None
    balise.text = texte

    assert entree.tags == attendu


def test_entry_autotype_lu(arbre: ET.Element) -> None:
    assert _entree(arbre, "site").autotype == AutoType(
        enabled=True, sequence="{USERNAME}", associations=(("w1", "k1"),)
    )
    assert _entree(arbre, "autre").autotype == AutoType()


def test_entry_chemin_et_parent(arbre: ET.Element) -> None:
    entree = _entree(arbre, "fond")

    assert entree.path == ["Web", "Profond", "fond"]
    assert entree.parent == _groupe(arbre, "Profond")
    assert _entree(arbre, "site").parent == _groupe(arbre, "Racine")


def test_group_chemin_parent_et_navigation(arbre: ET.Element) -> None:
    racine, web = _groupe(arbre, "Racine"), _groupe(arbre, "Web")

    assert racine.parent is None
    assert racine.path == []
    assert web.parent == racine
    assert _groupe(arbre, "Profond").path == ["Web", "Profond"]
    assert [g.name for g in racine.subgroups] == ["Web", "Corbeille"]
    assert [e.title for e in racine.entries] == ["site"]
    assert (web.notes, web.icon, racine.notes) == ("", 1, "n-racine")


def test_node_repr_sans_secret(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")

    texte = repr(entree)
    assert texte == f"Entry({UUID(int=10)})"
    assert "s3cret" not in texte
    assert repr(_groupe(arbre, "Web")) == f"Group({UUID(int=2)})"


def test_node_egalite(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")

    assert entree == _entree(arbre, "site")
    assert hash(entree) == hash(_entree(arbre, "site"))
    assert entree != _entree(arbre, "autre")
    assert entree != "site"
    assert entree != Entry(parse_xml(ET.tostring(arbre)), entree._element, [])
