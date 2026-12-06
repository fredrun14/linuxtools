"""Références `{REF:...}` : `Database.deref`."""

from collections.abc import Callable

import pytest

from linuxtools.keepass import Database, KdfAlgorithm, KdfSettings

_RAPIDE = KdfSettings(
    algorithm=KdfAlgorithm.ARGON2ID, iterations=1, memory_kib=64, parallelism=1
)


@pytest.fixture
def base() -> Database:
    """Base à deux entrées : « Cible » (champs connus) et « Autre »."""
    base = Database.create(password="pw", kdf=_RAPIDE)
    base.root.add_entry(
        "Cible",
        username="alice",
        password="s3cret",
        url="https://exemple.test",
        notes="une note",
    )
    base.root.add_group("sous").add_entry("Autre", username="bob")
    return base


# (champ voulu, champ cherché, texte cherché) -> valeur, écrite à la main
_CAS = [
    ("T", "T", "Cible", "Cible"),
    ("U", "T", "Cible", "alice"),
    ("P", "T", "Cible", "s3cret"),
    ("A", "T", "Cible", "https://exemple.test"),
    ("N", "T", "Cible", "une note"),
    ("P", "U", "alice", "s3cret"),
    ("P", "P", "s3cret", "s3cret"),
    ("P", "A", "https://exemple.test", "s3cret"),
    ("P", "N", "une note", "s3cret"),
    ("U", "T", "Autre", "bob"),  # entrée d'un sous-groupe : recherche depuis la racine
]


@pytest.mark.parametrize(("voulu", "cherche", "texte", "attendu"), _CAS)
def test_deref_chaque_code_de_champ(
    base: Database, voulu: str, cherche: str, texte: str, attendu: str
) -> None:
    assert base.deref(f"{{REF:{voulu}@{cherche}:{texte}}}") == attendu


@pytest.mark.parametrize("casse", [str.lower, str.upper])
def test_deref_par_uuid_ignore_la_casse_et_rend_l_uuid_en_hexadecimal(
    base: Database, casse: Callable[[str], str]
) -> None:
    cible = base.root.find_entries(title="Cible")[0]
    hexa = str(cible.uuid).replace("-", "")

    assert base.deref(f"{{REF:U@I:{casse(hexa)}}}") == "alice"
    assert base.deref("{REF:I@T:Cible}") == hexa.upper()


@pytest.mark.parametrize(
    "texte",
    [
        "{REF:P@T:Inconnu}",
        "{REF:P@O:Cible}",  # champ cherché inconnu : KeePass le laisse tel quel
        "{REF:P@I:pas-un-uuid}",
        "sans référence",
    ],
)
def test_deref_reference_non_resolue_inchangee(base: Database, texte: str) -> None:
    assert base.deref(f"avant {texte} après") == f"avant {texte} après"


def test_deref_plusieurs_references_dans_un_texte(base: Database) -> None:
    resultat = base.deref("{REF:U@T:Cible}:{REF:P@T:Cible}")

    assert resultat == "alice:s3cret"


def test_deref_suit_une_reference_dans_la_valeur_trouvee(base: Database) -> None:
    base.root.add_entry("Relais", password="{REF:P@T:Cible}")

    assert base.deref("{REF:P@T:Relais}") == "s3cret"


def test_deref_cycle_borne_termine(base: Database) -> None:
    base.root.add_entry("A", password="{REF:P@T:B}")
    base.root.add_entry("B", password="{REF:P@T:A}")

    resultat = base.deref("{REF:P@T:A}")

    # Profondeur épuisée : la dernière référence est rendue telle quelle
    assert resultat in {"{REF:P@T:A}", "{REF:P@T:B}"}


def test_deref_auto_reference_termine(base: Database) -> None:
    base.root.add_entry("Soi", password="{REF:P@T:Soi}")

    assert base.deref("{REF:P@T:Soi}") == "{REF:P@T:Soi}"
