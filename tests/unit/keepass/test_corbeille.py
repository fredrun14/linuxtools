"""Corbeille : `trash()` et `Database.empty_recycle_bin()`."""

import base64
import xml.etree.ElementTree as ET
from uuid import UUID

import pytest

from linuxtools.keepass._crypto import KdfAlgorithm, KdfSettings
from linuxtools.keepass._nodes import Entry, Group
from linuxtools.keepass.database import Database

_RAPIDE = KdfSettings(
    algorithm=KdfAlgorithm.ARGON2ID, iterations=1, memory_kib=64, parallelism=1
)


def test_trash_cree_la_corbeille_a_la_demande() -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)
    entree = base.root.add_entry("jetee")
    avant = base.recycle_bin
    assert avant is None

    entree.trash()

    corbeille = base.recycle_bin
    assert corbeille is not None
    assert (corbeille.name, corbeille.icon, corbeille.parent) == (
        "Corbeille",
        43,
        base.root,
    )
    assert entree.parent == corbeille
    assert entree not in base.root.entries
    # Ni recherche ni saisie automatique dans la corbeille
    assert corbeille._element.findtext("EnableSearching") == "False"
    assert corbeille._element.findtext("EnableAutoType") == "False"


def _base_avec_corbeille() -> tuple[Database, Group, Entry]:
    """Base dont la corbeille existe, avec une entrée dans le groupe racine."""
    base = Database.create(password="pw", kdf=_RAPIDE)
    entree = base.root.add_entry("jetee")
    entree.trash()
    corbeille = base.recycle_bin
    assert corbeille is not None
    return base, corbeille, base.root.add_entry("autre")


def test_trash_reutilise_la_corbeille_existante() -> None:
    base, corbeille, autre = _base_avec_corbeille()

    autre.trash()

    assert [e.title for e in corbeille.entries] == ["jetee", "autre"]
    assert [g.name for g in base.root.subgroups] == ["Corbeille"]


def test_trash_corbeille_desactivee_leve() -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)
    entree = base.root.add_entry("x")
    actif = base._kdbx.tree.find("Meta/RecycleBinEnabled")
    assert actif is not None
    actif.text = "False"

    with pytest.raises(ValueError, match="désactivée"):
        entree.trash()

    assert entree.parent == base.root
    assert base.recycle_bin is None


def test_trash_de_la_corbeille_leve() -> None:
    _, corbeille, _ = _base_avec_corbeille()

    with pytest.raises(ValueError, match="corbeille"):
        corbeille.trash()


def test_trash_d_un_noeud_deja_a_la_corbeille_leve_sans_rien_deplacer() -> None:
    base, corbeille, _ = _base_avec_corbeille()
    sous = corbeille.add_group("sous")
    profonde = sous.add_entry("profonde")
    jetee = corbeille.entries[0]
    avant = ET.tostring(base._kdbx.tree)

    for noeud in (jetee, sous, profonde):
        with pytest.raises(ValueError, match="déjà dans la corbeille"):
            noeud.trash()

    assert ET.tostring(base._kdbx.tree) == avant


def test_trash_d_un_groupe_contenant_la_corbeille_leve_sans_rien_deplacer() -> None:
    base, corbeille, _ = _base_avec_corbeille()
    englobant = base.root.add_group("englobant")
    corbeille.move_to(englobant)
    avant = ET.tostring(base._kdbx.tree)

    with pytest.raises(ValueError, match="déplacement impossible"):
        englobant.trash()

    assert ET.tostring(base._kdbx.tree) == avant


def test_trash_racine_ou_version_d_historique_leve_sans_creer_la_corbeille() -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)
    entree = base.root.add_entry("x")
    entree.update(title="y")

    with pytest.raises(ValueError, match="racine"):
        base.root.trash()
    with pytest.raises(ValueError, match="lecture seule"):
        entree.history[0].trash()

    avant = base.recycle_bin
    assert avant is None


def test_trash_groupe_deplace_ses_descendants() -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)
    groupe = base.root.add_group("g")
    entree = groupe.add_entry("dedans")

    groupe.trash()

    assert entree.path == ["Corbeille", "g", "dedans"]


def test_empty_recycle_bin_ajoute_deletedobjects_et_retourne_le_nombre() -> None:
    base, corbeille, autre = _base_avec_corbeille()
    groupe = corbeille.add_group("sous")
    groupe.add_entry("profonde")
    uuids = {corbeille.entries[0].uuid, groupe.uuid, groupe.entries[0].uuid}

    nombre = base.empty_recycle_bin()

    assert nombre == 2  # une entrée et un groupe directs
    assert (corbeille.entries, corbeille.subgroups) == ([], [])
    assert base.recycle_bin == corbeille
    assert base.root.entries == [autre]
    supprimes = {
        UUID(bytes=base64.b64decode(u.text or ""))
        for u in base._kdbx.tree.iterfind("Root/DeletedObjects/DeletedObject/UUID")
    }
    assert supprimes == uuids


def test_empty_recycle_bin_sans_corbeille_retourne_zero() -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)

    assert base.empty_recycle_bin() == 0
