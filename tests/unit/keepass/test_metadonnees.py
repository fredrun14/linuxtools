"""Métadonnées de la base : nom, description, corbeille ; chiffrement et KDF fixes."""

from datetime import UTC, datetime
from typing import Any, cast

import pytest

from linuxtools.keepass import Database, KdfAlgorithm, KdfSettings, _nodes

_RAPIDE = KdfSettings(
    algorithm=KdfAlgorithm.ARGON2ID, iterations=1, memory_kib=64, parallelism=1
)
# 2026-01-01 UTC en secondes depuis l'an 1 (entier 64 bits petit-boutiste, base64)
_DATE_FIGEE = "ALDn4A4AAAA="


@pytest.fixture
def base(monkeypatch: pytest.MonkeyPatch) -> Database:
    """Base vide, horloge figée au 2026-01-01."""
    monkeypatch.setattr(_nodes, "_now", lambda: datetime(2026, 1, 1, tzinfo=UTC))
    return Database.create(password="pw", name="initial", kdf=_RAPIDE)


def test_metadata_name_modifie_et_horodate(base: Database) -> None:
    base.name = "Nouveau nom"

    assert base.name == "Nouveau nom"
    meta = base._kdbx.tree
    assert meta.findtext("Meta/DatabaseName") == "Nouveau nom"
    assert meta.findtext("Meta/DatabaseNameChanged") == _DATE_FIGEE


def test_metadata_description_modifiee_et_horodatee(base: Database) -> None:
    assert base.description == ""

    base.description = "Une description"

    assert base.description == "Une description"
    meta = base._kdbx.tree
    assert meta.findtext("Meta/DatabaseDescriptionChanged") == _DATE_FIGEE


def test_metadata_recycle_bin_enabled_modifie_et_horodate(base: Database) -> None:
    assert base.recycle_bin_enabled is True

    base.recycle_bin_enabled = False

    assert base.recycle_bin_enabled is False
    meta = base._kdbx.tree
    assert meta.findtext("Meta/RecycleBinEnabled") == "False"
    assert meta.findtext("Meta/SettingsChanged") == _DATE_FIGEE
    with pytest.raises(ValueError, match="désactivée"):
        base.root.add_entry("x").trash()


@pytest.mark.parametrize("valeur", [1, 0, "True", None])
def test_metadata_recycle_bin_enabled_non_booleen_leve(
    base: Database, valeur: object
) -> None:
    souple = cast("Any", base)  # contourne le typage : l'appelant peut se tromper

    with pytest.raises(TypeError, match="booléen"):
        souple.recycle_bin_enabled = valeur

    assert base.recycle_bin_enabled is True
    assert base._kdbx.tree.find("Meta/SettingsChanged") is None


def test_metadata_texte_hors_xml_leve_sans_rien_changer(base: Database) -> None:
    with pytest.raises(ValueError, match=r"XML 1\.0"):
        base.name = "mauvais\x01"

    assert base.name == "initial"
    assert base._kdbx.tree.find("Meta/DatabaseNameChanged") is None


def test_cipher_kdf_lecture_seule(base: Database) -> None:
    # Pas de mutateur : l'affectation lèverait AttributeError
    assert vars(Database)["cipher"].fset is None
    assert vars(Database)["kdf"].fset is None
    assert base.kdf == _RAPIDE
