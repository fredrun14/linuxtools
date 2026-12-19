"""Tags, icônes et saisie automatique : écriture."""

import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

import pytest

from linuxtools.keepass._nodes import AutoType, Entry, Group


def _entree(arbre: ET.Element, titre: str) -> Entry:
    """L'entrée de titre `titre` (hors historique) de l'arbre de test."""
    return next(
        e
        for g in arbre.iter("Group")
        for e in Group(arbre, g, []).entries
        if e.title == titre
    )


def _groupe(arbre: ET.Element, nom: str) -> Group:
    """Le groupe `nom` de l'arbre de test."""
    return next(
        Group(arbre, g, []) for g in arbre.iter("Group") if g.findtext("Name") == nom
    )


def test_tags_ecriture_separateur_point_virgule(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")

    entree.update(tags=["x", "y z"])

    assert entree._element.findtext("Tags") == "x;y z"
    assert entree.tags == ("x", "y z")
    entree.update(tags=[])
    assert len(entree.tags) == 0


@pytest.mark.parametrize("tag", ["", "  ", " a", "a ", "\tb", "a;b", "a,b", "a\x00"])
def test_tag_invalide_leve(arbre: ET.Element, tag: str) -> None:
    entree = _entree(arbre, "site")
    avant = ET.tostring(arbre)

    with pytest.raises(ValueError, match=r"tag|XML"):
        entree.update(title="x", tags=["ok", tag])

    assert ET.tostring(arbre) == avant


def test_tags_en_str_leve_typeerror(arbre: ET.Element) -> None:
    update: Callable[..., None] = _entree(arbre, "site").update

    with pytest.raises(TypeError, match="collection"):
        update(tags="abc")


def test_tags_cree_la_balise_avant_times(arbre: ET.Element) -> None:
    entree = _groupe(arbre, "Web").add_entry("neuf", tags=["t"])

    noms = [c.tag for c in entree._element]
    assert noms.index("Tags") < noms.index("Times")
    assert entree.tags == ("t",)


@pytest.mark.parametrize("icone", [-1, 69])
def test_icon_hors_plage_leve(arbre: ET.Element, icone: int) -> None:
    entree, groupe = _entree(arbre, "site"), _groupe(arbre, "Web")

    with pytest.raises(ValueError, match="icône"):
        entree.update(icon=icone)
    with pytest.raises(ValueError, match="icône"):
        groupe.update(icon=icone)

    assert (entree.icon, groupe.icon) == (3, 1)


@pytest.mark.parametrize("icone", [True, False])
def test_icon_booleen_refuse(arbre: ET.Element, icone: bool) -> None:
    entree, groupe = _entree(arbre, "site"), _groupe(arbre, "Web")
    avant = ET.tostring(arbre)

    with pytest.raises(TypeError, match="icône"):
        entree.update(icon=icone)
    with pytest.raises(TypeError, match="icône"):
        groupe.update(icon=icone)
    with pytest.raises(TypeError, match="icône"):
        groupe.add_entry("e", icon=icone)

    assert ET.tostring(arbre) == avant


def test_icon_retire_custom_icon(arbre: ET.Element) -> None:
    entree, groupe = _entree(arbre, "site"), _groupe(arbre, "Web")
    for noeud in (entree, groupe):
        ET.SubElement(noeud._element, "CustomIconUUID").text = "AAAA"

    entree.update(icon=0)
    groupe.update(icon=68)

    assert (entree.icon, groupe.icon) == (0, 68)
    assert entree._element.find("CustomIconUUID") is None
    assert groupe._element.find("CustomIconUUID") is None


def test_icon_a_la_creation(arbre: ET.Element) -> None:
    web = _groupe(arbre, "Web")

    assert web.add_entry("e", icon=5).icon == 5
    assert web.add_group("g", icon=7).icon == 7


def test_autotype_conserve_le_reste(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")
    auto = entree._element.find("AutoType")
    assert auto is not None
    ET.SubElement(auto, "DataTransferObfuscation").text = "1"

    entree.update(
        autotype=AutoType(
            enabled=False, sequence="{PASSWORD}", associations=(("w", "k"),)
        )
    )

    assert entree.autotype == AutoType(
        enabled=False, sequence="{PASSWORD}", associations=(("w", "k"),)
    )
    assert auto.findtext("DataTransferObfuscation") == "1"


def test_autotype_cree_la_balise_manquante_avant_history(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")
    entree.update(url="u")  # crée `History`
    assert entree._element.find("AutoType") is None

    entree.update(autotype=AutoType(sequence="s"))

    noms = [c.tag for c in entree._element]
    assert noms.index("AutoType") < noms.index("History")
    assert entree.autotype == AutoType(sequence="s")


@pytest.mark.parametrize("enabled", [1, 0, "True", None])
def test_autotype_enabled_non_booleen_leve(arbre: ET.Element, enabled: Any) -> None:
    entree = _entree(arbre, "site")
    avant = ET.tostring(arbre)

    with pytest.raises(TypeError, match="booléen"):
        entree.update(autotype=AutoType(enabled=enabled))

    assert ET.tostring(arbre) == avant


def test_autotype_texte_hors_xml_leve(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")
    avant = ET.tostring(arbre)

    for auto in (
        AutoType(sequence="\x00"),
        AutoType(associations=(("\x00", "k"),)),
        AutoType(associations=(("w", "\x00"),)),
    ):
        with pytest.raises(ValueError, match="XML"):
            entree.update(autotype=auto)

    assert ET.tostring(arbre) == avant
