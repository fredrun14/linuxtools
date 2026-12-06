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

    # Dix niveaux alternent A, B ; le dixième laisse la référence à A, telle quelle
    assert resultat == "{REF:P@T:A}"


def test_deref_auto_reference_termine(base: Database) -> None:
    base.root.add_entry("Soi", password="{REF:P@T:Soi}")

    assert base.deref("{REF:P@T:Soi}") == "{REF:P@T:Soi}"


def test_deref_cherche_aussi_dans_la_corbeille(base: Database) -> None:
    base.root.find_entries(title="Cible")[0].trash()

    assert base.deref("{REF:P@T:Cible}") == "s3cret"


def test_deref_fan_out_borne_le_nombre_de_resolutions(base: Database) -> None:
    # 4 niveaux, chacun cite dix fois le suivant : 10 000 « x » sans borne
    base.root.add_entry("L", password="x")
    suivant = "L"
    for niveau in range(3, -1, -1):
        base.root.add_entry(f"N{niveau}", password=f"{{REF:P@T:{suivant}}}" * 10)
        suivant = f"N{niveau}"

    resultat = base.deref("{REF:P@T:N0}")

    assert 0 < resultat.count("x") <= 1000
    assert "{REF:P@T:" in resultat  # le reste est laissé tel quel


def test_deref_sortie_bornee_a_1_mio(base: Database) -> None:
    base.root.add_entry("Gros", password="y" * 600_000)

    resultat = base.deref("{REF:P@T:Gros}{REF:P@T:Gros}")

    # La seconde résolution dépasserait 1 Mio : elle reste telle quelle
    assert resultat == "y" * 600_000 + "{REF:P@T:Gros}"
