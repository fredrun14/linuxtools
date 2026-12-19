"""Historique : une version par mutation, bornée, en lecture seule."""

import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, datetime

import pytest

from linuxtools.keepass import _nodes
from linuxtools.keepass._nodes import Entry, Group


def _entree(arbre: ET.Element, titre: str) -> Entry:
    """L'entrée de titre `titre` (hors historique) de l'arbre de test."""
    return next(
        e
        for g in arbre.iter("Group")
        for e in Group(arbre, g, []).entries
        if e.title == titre
    )


def test_update_sans_champ_ne_change_rien(
    arbre: ET.Element, monkeypatch: pytest.MonkeyPatch
) -> None:
    entree, groupe = _entree(arbre, "autre"), _entree(arbre, "autre").parent
    assert groupe is not None
    avant = ET.tostring(arbre)
    # Horloge changée : une date réécrite ferait diverger le XML
    monkeypatch.setattr(_nodes, "_now", lambda: datetime(2030, 1, 1, tzinfo=UTC))

    entree.update()
    groupe.update()

    assert ET.tostring(arbre) == avant
    assert entree.history == []


def test_update_ajoute_une_version(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")
    assert entree.history == []

    entree.update(title="renomme", url="u")

    assert [v.title for v in entree.history] == ["autre"]
    assert [v.url for v in entree.history] == [""]
    assert (entree.title, entree.url) == ("renomme", "u")


def _fixer_max(arbre: ET.Element, valeur: str) -> None:
    """Fixe `Meta/HistoryMaxItems` de l'arbre de test."""
    maxi = arbre.find("Meta/HistoryMaxItems")
    assert maxi is not None
    maxi.text = valeur


_MUTATIONS: dict[str, Callable[[Entry], None]] = {
    "update": lambda e: e.update(url="u"),
    "set_custom_property": lambda e: e.set_custom_property("k", "v"),
    "delete_custom_property": lambda e: e.delete_custom_property("a"),
}


@pytest.mark.parametrize("mutation", _MUTATIONS.values(), ids=_MUTATIONS)
@pytest.mark.parametrize("valeur", ["abc", "", "1.5"])
def test_history_max_items_invalide_leve_sans_rien_modifier(
    arbre: ET.Element, mutation: Callable[[Entry], None], valeur: str
) -> None:
    entree = _entree(arbre, "autre")
    entree.set_custom_property("a", "1")
    _fixer_max(arbre, valeur)
    avant = ET.tostring(arbre)

    with pytest.raises(ValueError, match="invalid literal"):
        mutation(entree)

    assert ET.tostring(arbre) == avant


def test_history_max_items(arbre: ET.Element) -> None:
    _fixer_max(arbre, "2")
    entree = _entree(arbre, "autre")

    for url in ("1", "2", "3"):
        entree.update(url=url)

    # Seules les 2 dernières versions restent, la plus ancienne d'abord
    assert [v.url for v in entree.history] == ["1", "2"]


def test_history_max_items_zero_ne_garde_rien(arbre: ET.Element) -> None:
    _fixer_max(arbre, "0")
    entree = _entree(arbre, "autre")

    entree.update(url="1")

    assert entree.history == []


def test_history_illimite(arbre: ET.Element) -> None:
    _fixer_max(arbre, "-1")
    entree = _entree(arbre, "autre")

    for n in range(15):
        entree.update(url=str(n))

    assert len(entree.history) == 15


def test_history_max_items_absent_vaut_dix(arbre: ET.Element) -> None:
    meta = arbre.find("Meta")
    maxi = arbre.find("Meta/HistoryMaxItems")
    assert meta is not None
    assert maxi is not None
    meta.remove(maxi)
    entree = _entree(arbre, "autre")

    for n in range(12):
        entree.update(url=str(n))

    assert len(entree.history) == 10


def test_champs_perso_ajoutent_une_version_chacun(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")

    entree.set_custom_property("api", "v1")
    entree.delete_custom_property("api")

    versions = entree.history
    assert [v.custom_properties for v in versions] == [{}, {"api": "v1"}]


def test_mutation_refusee_n_ajoute_pas_de_version(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")

    with pytest.raises(ValueError, match="XML 1"):
        entree.update(title="a\x00")
    with pytest.raises(ValueError, match="XML 1"):
        entree.set_custom_property("k", "a\x00")
    with pytest.raises(KeyError):
        entree.delete_custom_property("absent")

    assert entree.history == []


def test_version_ne_contient_pas_l_historique(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")

    entree.update(url="1")
    entree.update(url="2")

    assert [v.history for v in entree.history] == [[], []]


def test_add_entry_n_archive_rien(arbre: ET.Element) -> None:
    entree = next(g for g in _groupes(arbre) if g.name == "Web").add_entry("neuf")

    assert entree.history == []


def _groupes(arbre: ET.Element) -> list[Group]:
    """Tous les groupes de l'arbre de test."""
    return [Group(arbre, g, []) for g in arbre.iter("Group")]


def test_vue_historique_lecture_seule(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")
    version = entree.history[0]
    racine = _groupes(arbre)[0]
    avant = ET.tostring(arbre)
    actions: list[Callable[[], None]] = [
        lambda: version.update(title="x"),
        lambda: version.set_custom_property("k", "v"),
        lambda: version.delete_custom_property("Perso"),
        lambda: version.move_to(racine),
        version.delete,
    ]

    for action in actions:
        with pytest.raises(ValueError, match="lecture seule"):
            action()

    # `delete` n'a pas déclaré l'entrée courante supprimée
    assert ET.tostring(arbre) == avant


def test_vue_historique_differente_de_l_entree_courante(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")
    versions = entree.history

    assert versions[0].uuid == entree.uuid
    assert versions[0] != entree
    assert entree not in versions
    assert versions[0] == entree.history[0]
    assert len({entree, *versions}) == 2


def test_move_to_n_ajoute_pas_de_version(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")

    entree.move_to(_groupes(arbre)[0])

    assert entree.history == []


def test_vue_historique_hors_du_parcours_parent_leve(arbre: ET.Element) -> None:
    version = _entree(arbre, "site").history[0]

    with pytest.raises(ValueError, match="détaché"):
        version.parent  # noqa: B018 - l'accès lève
