"""Pièces jointes : pool de binaires porté par les vues, lecture et écriture."""

from pathlib import Path
from typing import Any

import pytest

from linuxtools.keepass import Database, Entry
from linuxtools.keepass.exceptions import CorruptedDatabaseError


@pytest.fixture
def riche(dossier_fixtures: Path) -> Database:
    """Fixture KeePassXC riche ouverte (pièce jointe `pj.txt` sur `site`)."""
    cle = (dossier_fixtures / "fichier_cle_binaire.key").read_bytes()
    donnees = (dossier_fixtures / "kdbx4_riche_chacha20_argon2d_cle.kdbx").read_bytes()
    return Database.from_bytes(donnees, keyfile=cle)


def _site(base: Database) -> Entry:
    """L'entrée `site` de la fixture riche."""
    return base.root.find_entries(title="site")[0]


def test_attachments_lecture_fixture_keepassxc(riche: Database) -> None:
    site = _site(riche)
    pj = {"pj.txt": b"contenu pj\n"}

    assert site.attachments == pj
    # La première version précède l'ajout ; les suivantes partagent `Ref="0"`
    assert [v.attachments for v in site.history] == [{}, pj, pj, pj]


def test_add_entry_attachments_zero_version(riche: Database) -> None:
    entree = riche.root.add_entry("cle", attachments={"id_ed25519": b"\x00secret"})

    assert entree.attachments == {"id_ed25519": b"\x00secret"}
    assert entree.history == []
    # Format KeePassXC : Binary avant AutoType et History, octet d'indicateurs 0x01
    assert [c.tag for c in entree._element][-3:] == ["Binary", "AutoType", "History"]
    ref = int(entree._element.findall("Binary/Value")[0].get("Ref", ""))
    assert entree._pool[ref] == b"\x01\x00secret"


def test_update_attachments_une_version_ancien_ref_en_historique(
    riche: Database,
) -> None:
    site = _site(riche)
    versions = len(site.history)

    site.update(attachments={"pj.txt": b"neuf", "autre.bin": b"\xff"})

    assert site.attachments == {"pj.txt": b"neuf", "autre.bin": b"\xff"}
    assert len(site.history) == versions + 1
    assert site.history[-1].attachments == {"pj.txt": b"contenu pj\n"}


def test_delete_attachment_absente_keyerror(riche: Database) -> None:
    site = _site(riche)
    versions = len(site.history)

    with pytest.raises(KeyError):
        site.delete_attachment("absente")
    site.delete_attachment("pj.txt")

    assert site.attachments == {}
    assert len(site.history) == versions + 1
    assert site.history[-1].attachments == {"pj.txt": b"contenu pj\n"}


_SANS_VALUE = "<Binary> sans <Value>"


@pytest.mark.parametrize(
    "ref",
    ["x", "99", "-1", "²", pytest.param("1" * 5000, id="geant"), None, _SANS_VALUE],
)
def test_attachment_ref_invalide_corrupted(riche: Database, ref: str | None) -> None:
    site = _site(riche)
    binaire = site._element.findall("Binary")[0]
    valeur = binaire.findall("Value")[0]
    del valeur.attrib["Ref"]
    if ref == _SANS_VALUE:
        binaire.remove(valeur)
    elif ref is not None:
        valeur.set("Ref", ref)

    with pytest.raises(CorruptedDatabaseError) as erreur:
        _ = site.attachments

    assert "contenu pj" not in str(erreur.value)


@pytest.mark.parametrize("valeur", ["texte", bytearray(b"x"), None])
def test_attachment_valeur_non_bytes_typeerror(riche: Database, valeur: Any) -> None:
    site = _site(riche)
    versions = len(site.history)

    with pytest.raises(TypeError):
        site.update(attachments={"pj.txt": valeur})
    with pytest.raises(TypeError):
        riche.root.add_entry("cle", attachments={"k": valeur})

    assert site.attachments == {"pj.txt": b"contenu pj\n"}
    assert len(site.history) == versions


def test_attachments_roundtrip_octets_exacts(
    riche: Database, dossier_fixtures: Path
) -> None:
    octets = bytes(range(256)) + b"\r\n"
    _site(riche).update(attachments={"pj.txt": octets})
    cle = (dossier_fixtures / "fichier_cle_binaire.key").read_bytes()

    relue = Database.from_bytes(riche.to_bytes(), keyfile=cle)

    assert _site(relue).attachments == {"pj.txt": octets}
    assert _site(relue).history[-1].attachments == {"pj.txt": b"contenu pj\n"}


def test_update_custom_nouveau_string_avant_binary(riche: Database) -> None:
    site = _site(riche)
    ordre = ["String", "Binary", "AutoType", "History"]

    site.update(custom={"nouveau": "x"})

    balises = [c.tag for c in site._element if c.tag in ordre]
    assert balises == sorted(balises, key=ordre.index)
    assert site.custom_properties["nouveau"] == "x"
