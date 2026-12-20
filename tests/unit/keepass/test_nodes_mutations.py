"""Mutations : `update`, champs personnalisés, `add_*`, `move_to`, `delete`."""

import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

import pytest

from linuxtools.keepass import _nodes
from linuxtools.keepass._kdbx import parse_xml
from linuxtools.keepass._nodes import Entry, Group

from .conftest import uuid_b64


def _groupe(arbre: ET.Element, nom: str) -> Group:
    """Le groupe `nom` de l'arbre de test."""
    return next(
        Group(arbre, g, []) for g in arbre.iter("Group") if g.findtext("Name") == nom
    )


def _entree(arbre: ET.Element, titre: str) -> Entry:
    """L'entrée de titre `titre` (hors historique) de l'arbre de test."""
    return next(
        e
        for g in arbre.iter("Group")
        for e in Group(arbre, g, []).entries
        if e.title == titre
    )


@pytest.mark.parametrize("cle", ["Title", "UserName", "Password", "URL", "Notes", ""])
def test_set_custom_property_cle_reservee_leve_valueerror(
    arbre: ET.Element, cle: str
) -> None:
    entree = _entree(arbre, "site")

    with pytest.raises(ValueError, match="clé"):
        entree.set_custom_property(cle, "x")

    assert entree.custom_properties == {"Perso": "valeur"}


def _valeur(entree: Entry, cle: str) -> ET.Element:
    """L'élément `Value` du champ `cle` (pour lire l'attribut `Protected`)."""
    for string in entree._element.findall("String"):
        if string.findtext("Key") == cle:
            valeur = string.find("Value")
            assert valeur is not None
            return valeur
    pytest.fail("champ absent")


def test_set_custom_property_cree_remplace_et_protege(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")

    entree.set_custom_property("api", "v1")
    entree.set_custom_property("api", "v2", protect=True)

    assert entree.custom_properties == {"api": "v2"}
    assert _valeur(entree, "api").get("Protected") == "True"
    entree.set_custom_property("api", "v3")
    assert _valeur(entree, "api").get("Protected") is None


def test_delete_custom_property_retire_ou_leve_keyerror(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")

    entree.delete_custom_property("Perso")

    assert entree.custom_properties == {}
    with pytest.raises(KeyError):
        entree.delete_custom_property("Perso")
    with pytest.raises(KeyError):
        entree.delete_custom_property("Title")
    assert entree.title == "site"


def test_cle_reservee_refusee_sous_O() -> None:
    code = (
        "import xml.etree.ElementTree as ET\n"
        "from linuxtools.keepass._nodes import Entry\n"
        "r = ET.fromstring('<KeePassFile><Entry/></KeePassFile>')\n"
        "e = Entry(r, r[0], [])\n"
        "try:\n"
        "    e.set_custom_property('Password', 'x')\n"
        "except ValueError:\n"
        "    print('refusé')\n"
    )

    resultat = subprocess.run(  # noqa: S603 - interpréteur courant, code constant
        [sys.executable, "-O", "-c", code], capture_output=True, text=True, check=True
    )

    assert resultat.stdout.strip() == "refusé"


def test_update_protege_selon_memoryprotection(arbre: ET.Element) -> None:
    entree = _entree(arbre, "autre")

    entree.update(title="t", password="p", notes="n")

    assert (entree.title, entree.password, entree.notes) == ("t", "p", "n")
    assert _valeur(entree, "Password").get("Protected") == "True"
    assert _valeur(entree, "Title").get("Protected") is None
    memoire = arbre.find("Meta/MemoryProtection/ProtectTitle")
    assert memoire is not None
    memoire.text = "True"
    entree.update(title="t2")
    assert _valeur(entree, "Title").get("Protected") == "True"


def test_update_cle_inconnue_leve_typeerror(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")

    update: Callable[..., None] = entree.update  # contourne le typage voulu
    with pytest.raises(TypeError, match="inconnu"):
        update(titre="x")

    assert entree.title == "site"


def test_update_horodate_la_modification(
    arbre: ET.Element, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_nodes, "_now", lambda: datetime(2026, 1, 1, tzinfo=UTC))
    entree = _entree(arbre, "autre")

    entree.update(url="u")

    assert entree._element.findtext("Times/LastModificationTime") == "ALDn4A4AAAA="


def test_group_update_et_cle_inconnue(arbre: ET.Element) -> None:
    groupe = _groupe(arbre, "Web")

    groupe.update(name="Sites", notes="n")

    assert (groupe.name, groupe.notes) == ("Sites", "n")
    update: Callable[..., None] = groupe.update  # contourne le typage voulu
    with pytest.raises(TypeError, match="inconnu"):
        update(icone=1)


def test_add_entry_cree_une_entree_lisible(arbre: ET.Element) -> None:
    web = _groupe(arbre, "Web")

    entree = web.add_entry("neuf", username="u", password="p")

    assert entree in web.entries
    assert (entree.title, entree.username, entree.url) == ("neuf", "u", "")
    assert entree.uuid not in {UUID(int=n) for n in (10, 11, 12, 13)}
    assert _valeur(entree, "Password").get("Protected") == "True"
    assert entree.autotype.enabled
    assert entree.path == ["Web", "neuf"]


def test_add_custom_zero_version(arbre: ET.Element) -> None:
    web = _groupe(arbre, "Web")

    entree = web.add_entry("neuf", custom={"tag": "scripts", "service": "s"})

    assert entree.custom_properties == {"tag": "scripts", "service": "s"}
    assert entree.history == []


def test_update_custom_une_version(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")
    avant = len(entree.history)

    entree.update(custom={"tag": "scripts", "service": "s"})

    assert entree.custom_properties["tag"] == "scripts"
    assert len(entree.history) == avant + 1


@pytest.mark.parametrize("cle", ["", "Password", "a\x00b"])
def test_add_custom_cle_reservee_laisse_l_arbre_intact(
    arbre: ET.Element, cle: str
) -> None:
    web = _groupe(arbre, "Web")
    avant = ET.tostring(arbre)

    with pytest.raises(ValueError, match=r"clé|XML"):
        web.add_entry("neuf", custom={cle: "v"})

    assert ET.tostring(arbre) == avant


def test_add_group_cree_un_groupe_lisible(arbre: ET.Element) -> None:
    web = _groupe(arbre, "Web")

    groupe = web.add_group("Neuf", notes="n")

    assert groupe in web.subgroups
    assert (groupe.name, groupe.notes, groupe.icon) == ("Neuf", "n", 48)
    assert groupe.path == ["Web", "Neuf"]


def test_move_to_deplace_et_horodate(
    arbre: ET.Element, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_nodes, "_now", lambda: datetime(2026, 1, 1, tzinfo=UTC))
    entree, web = _entree(arbre, "site"), _groupe(arbre, "Web")

    entree.move_to(web)

    assert entree.parent == web
    assert entree not in _groupe(arbre, "Racine").entries
    assert entree._element.findtext("Times/LocationChanged") == "ALDn4A4AAAA="


def test_move_to_cycle_leve(arbre: ET.Element) -> None:
    web, profond = _groupe(arbre, "Web"), _groupe(arbre, "Profond")

    with pytest.raises(ValueError, match="déplacement impossible"):
        web.move_to(profond)
    with pytest.raises(ValueError, match="déplacement impossible"):
        web.move_to(web)

    assert profond.path == ["Web", "Profond"]


def test_move_to_groupe_etranger_leve(arbre: ET.Element) -> None:
    autre = parse_xml(ET.tostring(arbre))

    with pytest.raises(ValueError, match="déplacement impossible"):
        _entree(arbre, "site").move_to(_groupe(autre, "Web"))


def test_delete_ajoute_deletedobject_pour_chaque_descendant(arbre: ET.Element) -> None:
    _groupe(arbre, "Web").delete()

    supprimes = [
        u.text for u in arbre.iterfind("Root/DeletedObjects/DeletedObject/UUID")
    ]
    attendus = [uuid_b64(n) for n in (2, 11, 3, 13)]
    assert sorted(t or "" for t in supprimes) == sorted(attendus)
    assert [g.name for g in _groupe(arbre, "Racine").subgroups] == ["Corbeille"]


def test_delete_cree_deletedobjects_et_ignore_l_historique(arbre: ET.Element) -> None:
    root = arbre.find("Root")
    assert root is not None
    assert root.find("DeletedObjects") is None

    _entree(arbre, "site").delete()

    uuids = [u.text for u in arbre.iterfind("Root/DeletedObjects/DeletedObject/UUID")]
    assert uuids == [uuid_b64(10)]


def test_delete_racine_leve(arbre: ET.Element) -> None:
    with pytest.raises(ValueError, match="racine"):
        _groupe(arbre, "Racine").delete()


_INTERDITS = ["\x00", "\x01", "\x0b", "\x1f", "\ud800", "￾", "￿"]
_SECRET = "S-SECRET"
_POINTS = [
    "update-titre",
    "update-mdp",
    "update-mdp-apres-valide",
    "perso-valeur",
    "perso-cle",
    "add-entry-titre",
    "add-entry-champ",
    "group-update-nom",
    "group-update-notes",
    "add-group-nom",
    "add-group-notes",
]


def _ecritures(arbre: ET.Element) -> dict[str, Callable[[str], object]]:
    """Chaque point d'entrée qui écrit un texte, avec la valeur à contrôler."""
    entree, racine = _entree(arbre, "site"), _groupe(arbre, "Racine")
    return {
        "update-titre": lambda v: entree.update(title=v),
        "update-mdp": lambda v: entree.update(password=v),
        "update-mdp-apres-valide": lambda v: entree.update(username="ok", notes=v),
        "perso-valeur": lambda v: entree.set_custom_property("k", v),
        "perso-cle": lambda v: entree.set_custom_property(v, "x"),
        "add-entry-titre": racine.add_entry,
        "add-entry-champ": lambda v: racine.add_entry("t", url=v),
        "group-update-nom": lambda v: racine.update(name=v),
        "group-update-notes": lambda v: racine.update(notes=v),
        "add-group-nom": racine.add_group,
        "add-group-notes": lambda v: racine.add_group("g", notes=v),
    }


@pytest.mark.parametrize("interdit", _INTERDITS)
@pytest.mark.parametrize("point", _POINTS)
def test_ecriture_caractere_hors_xml_leve_sans_valeur_ni_trace(
    arbre: ET.Element, point: str, interdit: str
) -> None:
    avant = ET.tostring(arbre)
    ecrire = _ecritures(arbre)[point]

    with pytest.raises(ValueError, match=r"XML 1\.0") as erreur:
        ecrire(_SECRET + interdit)

    assert _SECRET not in str(erreur.value)
    assert ET.tostring(arbre) == avant


def test_ecriture_caracteres_xml_valides_acceptes(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")
    texte = "tab\t nl\n cr\r \xe9 \U0001f600 \ud7ff \ue000 \ufffd"

    entree.update(title=texte)

    assert entree.title == texte


def test_update_valeur_non_texte_leve_typeerror(arbre: ET.Element) -> None:
    entree = _entree(arbre, "site")
    update: Callable[..., None] = entree.update

    with pytest.raises(TypeError):
        update(password=None)

    assert entree.password == "s3cret"


@pytest.mark.parametrize("nom", ["entree", "groupe"])
def test_vue_detachee_leve_valueerror(arbre: ET.Element, nom: str) -> None:
    noeud = _entree(arbre, "autre") if nom == "entree" else _groupe(arbre, "Web")
    cible = _groupe(arbre, "Racine")
    noeud.delete()

    with pytest.raises(ValueError, match="détaché"):
        noeud.parent  # noqa: B018 - l'accès lève
    with pytest.raises(ValueError, match="détaché"):
        noeud.move_to(cible)
    with pytest.raises(ValueError, match="détaché"):
        noeud.delete()


def test_delete_custom_property_absente_ne_cite_pas_le_nom(
    arbre: ET.Element,
) -> None:
    entree = _entree(arbre, "site")

    with pytest.raises(KeyError) as erreur:
        entree.delete_custom_property("S-SECRET")

    assert "S-SECRET" not in str(erreur.value)
