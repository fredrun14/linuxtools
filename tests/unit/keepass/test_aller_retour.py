"""A-09 : chaque fonction est persistée (écrire, `to_bytes`, `from_bytes`, relire).

La base de départ est la fixture KeePassXC riche : groupe `Web`, entrées `site`
(4 versions d'historique, pièce jointe, `{REF}`) et `autre`.
"""

from base64 import b64decode
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import pytest

from linuxtools.keepass import AutoType, Database, Entry

_RICHE = "kdbx4_riche_chacha20_argon2d_cle.kdbx"
_NOTES_SITE = ["", "", "v1", "v2 {REF:P@T:autre}"]


def _entree(base: Database, titre: str) -> Entry:
    """Première entrée de titre `titre` (hors corbeille)."""
    return base.root.find_entries(title=titre)[0]


def _corbeille(base: Database) -> list[str]:
    """Titres des entrées directes de la corbeille."""
    corbeille = base.recycle_bin
    return [] if corbeille is None else [e.title for e in corbeille.entries]


def _jette_et_vide(base: Database) -> None:
    _entree(base, "autre").trash()
    base.empty_recycle_bin()


def _renomme(base: Database) -> None:
    base.name = "Autre nom"


def _decrit(base: Database) -> None:
    base.description = "Autre"


def _sans_corbeille(base: Database) -> None:
    base.recycle_bin_enabled = False


def _personnalise(base: Database) -> None:
    entree = _entree(base, "site")
    entree.set_custom_property("A", "a")
    entree.set_custom_property("B", "b")
    entree.delete_custom_property("A")


# (écrire, lire, valeur avant, valeur après) : « avant » prouve que la lecture
# distingue l'état écrit de l'état d'origine
_CAS: dict[
    str,
    tuple[Callable[[Database], object], Callable[[Database], object], object, object],
] = {
    "F-03 recherche par tag": (
        lambda b: b.root.add_entry("nouvelle", tags=["t1", "t2"]),
        lambda b: [e.title for e in b.root.find_entries(tags=["t1"])],
        [],
        ["nouvelle"],
    ),
    "F-03 recherche par champ perso": (
        lambda b: b.root.add_entry("p").set_custom_property("Cle", "val"),
        lambda b: [e.title for e in b.root.find_entries(custom={"Cle": "val"})],
        [],
        ["p"],
    ),
    "F-03 groupe par chemin": (
        lambda b: b.root.add_group("a").add_group("b"),
        lambda b: b.root.group_at(["a", "b"]) is None,
        True,
        False,
    ),
    "F-08 ajout d'entrée": (
        lambda b: b.root.add_entry("neuve", username="u"),
        lambda b: [e.username for e in b.root.find_entries(title="neuve")],
        [],
        ["u"],
    ),
    "F-08 ajout de groupe": (
        lambda b: b.root.add_group("g", notes="n"),
        lambda b: [g.notes for g in b.root.find_groups(name="g")],
        [],
        ["n"],
    ),
    "F-08 modification": (
        lambda b: _entree(b, "autre").update(username="carol", url="https://u"),
        lambda b: (_entree(b, "autre").username, _entree(b, "autre").url),
        ("bob", "https://example.org/b"),
        ("carol", "https://u"),
    ),
    "F-08 déplacement": (
        lambda b: _entree(b, "autre").move_to(b.root),
        lambda b: _entree(b, "autre").path,
        ["Web", "autre"],
        ["autre"],
    ),
    "F-08 suppression": (
        lambda b: _entree(b, "autre").delete(),
        lambda b: [e.title for e in b.root.find_entries(title="autre")],
        ["autre"],
        [],
    ),
    "F-09 historique": (
        lambda b: _entree(b, "site").update(notes="v5"),
        lambda b: [h.notes for h in _entree(b, "site").history],
        _NOTES_SITE,
        [*_NOTES_SITE, "v3 {REF:U@T:autre}"],
    ),
    "F-10 corbeille": (
        lambda b: _entree(b, "autre").trash(),
        _corbeille,
        [],
        ["autre"],
    ),
    "F-10 corbeille vidée": (
        _jette_et_vide,
        lambda b: [e.title for e in b.root.find_entries(title="autre")] + _corbeille(b),
        ["autre"],
        [],
    ),
    "F-11 tags": (
        lambda b: _entree(b, "site").update(tags=["x", "y"]),
        lambda b: _entree(b, "site").tags,
        (),
        ("x", "y"),
    ),
    "F-11 icône": (
        lambda b: _entree(b, "site").update(icon=7),
        lambda b: _entree(b, "site").icon,
        0,
        7,
    ),
    "F-11 saisie automatique": (
        lambda b: _entree(b, "site").update(
            autotype=AutoType(
                enabled=False, sequence="{PASSWORD}", associations=(("w", "k"),)
            )
        ),
        lambda b: _entree(b, "site").autotype,
        AutoType(),
        AutoType(enabled=False, sequence="{PASSWORD}", associations=(("w", "k"),)),
    ),
    "F-12 deref": (
        lambda b: _entree(b, "autre").update(username="carol"),
        lambda b: b.deref(_entree(b, "site").notes),
        "v3 bob",
        "v3 carol",
    ),
    "F-14 nom": (
        _renomme,
        lambda b: b.name,
        "testpython2",
        "Autre nom",
    ),
    "F-14 description": (
        _decrit,
        lambda b: b.description,
        "test python avec fichier",
        "Autre",
    ),
    "F-14 corbeille désactivée": (
        _sans_corbeille,
        lambda b: b.recycle_bin_enabled,
        True,
        False,
    ),
    "F-15 champs personnalisés": (
        _personnalise,
        lambda b: _entree(b, "site").custom_properties,
        {},
        {"B": "b"},
    ),
}


@pytest.fixture
def cle(dossier_fixtures: Path) -> bytes:
    """Fichier-clé factice de la fixture riche."""
    return (dossier_fixtures / "fichier_cle_binaire.key").read_bytes()


@pytest.fixture
def riche(dossier_fixtures: Path, cle: bytes) -> Database:
    """Fixture riche ouverte."""
    return Database.from_bytes((dossier_fixtures / _RICHE).read_bytes(), keyfile=cle)


@pytest.mark.parametrize(("ecrire", "lire", "avant", "apres"), _CAS.values(), ids=_CAS)
def test_aller_retour_fonction_persistee(
    riche: Database,
    cle: bytes,
    ecrire: Callable[[Database], object],
    lire: Callable[[Database], object],
    avant: object,
    apres: object,
) -> None:
    assert lire(riche) == avant

    ecrire(riche)
    relue = Database.from_bytes(riche.to_bytes(), keyfile=cle)

    assert lire(relue) == apres


def test_aller_retour_conserve_les_pieces_jointes_octet_pour_octet(
    riche: Database, cle: bytes
) -> None:
    gros = bytes(range(256)) * 1024
    riche._kdbx.binaries.append(gros)
    _entree(riche, "site").update(notes="modifiée")

    relue = Database.from_bytes(riche.to_bytes(), keyfile=cle)

    # Premier binaire : contenu de la fixture (indicateur de protection + texte)
    assert relue._kdbx.binaries == [b"\x01contenu pj\n", gros]
    pieces = _entree(relue, "site")._element.findall("Binary")
    assert [p.findtext("Key") for p in pieces] == ["pj.txt"]


def test_aller_retour_conserve_les_deletedobjects(riche: Database, cle: bytes) -> None:
    supprimee, videe = _entree(riche, "autre"), _entree(riche, "site")
    uuids = {supprimee.uuid, videe.uuid}
    supprimee.delete()
    videe.trash()
    riche.empty_recycle_bin()

    relue = Database.from_bytes(riche.to_bytes(), keyfile=cle)

    noeuds = relue._kdbx.tree.iterfind("Root/DeletedObjects/DeletedObject/UUID")
    notes = {UUID(bytes=b64decode(n.text or "")) for n in noeuds}
    assert uuids <= notes


@pytest.mark.slow
def test_aller_retour_fixture_aeskdf_88m_tours(dossier_fixtures: Path) -> None:
    donnees = (dossier_fixtures / "kdbx4_aes_aeskdf_88m_mdp.kdbx").read_bytes()
    base = Database.from_bytes(donnees, password="test")
    base.root.add_entry("ajout", username="u")

    relue = Database.from_bytes(base.to_bytes(), password="test")

    assert relue.kdf == base.kdf
    assert [e.username for e in relue.root.find_entries(title="ajout")] == ["u"]
