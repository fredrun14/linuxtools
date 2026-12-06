"""Écriture KDBX 4 : `dump`, `KdbxFile.new` (aller-retour et nonces)."""

import secrets
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

import pytest

from linuxtools.keepass._crypto import Cipher, KdfAlgorithm, KdfSettings
from linuxtools.keepass._kdbx import KdbxFile, composite_key, dump, load

_CLE = bytes(range(32))
_AES_KDF = KdfSettings(algorithm=KdfAlgorithm.AES_KDF, iterations=1000)
_ARGON2ID = KdfSettings(
    algorithm=KdfAlgorithm.ARGON2ID, iterations=2, memory_kib=64, parallelism=2
)
_XML = (
    b"<KeePassFile><!-- note --><Meta><Inconnu a='1'/></Meta>"
    b"<Root><Entry><UUID>u1</UUID>"
    b'<String><Key>Password</Key><Value Protected="True">s\xc3\xa9same</Value></String>'
    b'<String><Key>Vide</Key><Value Protected="True"/></String>'
    b"</Entry></Root></KeePassFile>"
)


def _empreinte(kdbx: KdbxFile) -> tuple[str, list[bytes], dict[int, bytes]]:
    """XML canonique (commentaires compris), binaires et champs d'en-tête stables."""
    xml = ET.canonicalize(ET.tostring(kdbx.tree), with_comments=True)
    stables = {k: v for k, v in kdbx.header.items() if k not in {4, 7, 11}}
    return xml, kdbx.binaries, stables


@pytest.mark.parametrize(
    "fixture",
    ["kdbx4_chacha20_argon2d_cle.kdbx", "kdbx4_riche_chacha20_argon2d_cle.kdbx"],
)
def test_dump_aller_retour_empreintes_egales(
    dossier_fixtures: Path, fixture: str
) -> None:
    cle = composite_key(
        password=None,
        keyfile=(dossier_fixtures / "fichier_cle_binaire.key").read_bytes(),
    )
    origine = load((dossier_fixtures / fixture).read_bytes(), cle)

    relue = load(dump(origine, cle), cle)

    assert _empreinte(relue) == _empreinte(origine)
    assert (relue.version, relue.stream_id, relue.kdf) == (
        origine.version,
        origine.stream_id,
        origine.kdf,
    )


@pytest.mark.parametrize(
    ("cipher", "kdf", "flux"),
    [
        (Cipher.AES256, _AES_KDF, 3),
        (Cipher.CHACHA20, _ARGON2ID, 3),
        (
            Cipher.AES256,
            _ARGON2ID,
            2,
        ),  # Salsa20 : aucune base réelle, aller-retour seul
    ],
)
def test_dump_new_aller_retour_toutes_les_combinaisons(
    cipher: Cipher, kdf: KdfSettings, flux: int
) -> None:
    kdbx = KdbxFile.new(cipher, kdf, ET.fromstring(_XML))  # noqa: S314  # littéral
    kdbx.stream_id = flux
    kdbx.binaries = [b"\x01piece"]

    relue = load(dump(kdbx, _CLE), _CLE)

    assert (relue.cipher, relue.kdf, relue.stream_id) == (cipher, kdf, flux)
    assert relue.binaries == [b"\x01piece"]
    assert [v.text for v in relue.tree.iter("Value")] == ["sésame", ""]


def test_dump_ne_modifie_pas_l_arbre_source() -> None:
    kdbx = KdbxFile.new(Cipher.AES256, _AES_KDF, ET.fromstring(_XML))  # noqa: S314

    dump(kdbx, _CLE)

    assert kdbx.tree.findtext("Root/Entry/String/Value") == "sésame"


def test_dump_deux_fois_renouvelle_les_quatre_valeurs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tirages: list[bytes] = []
    reel: Callable[[int], bytes] = secrets.token_bytes

    def espion(taille: int) -> bytes:
        tirages.append(reel(taille))
        return tirages[-1]

    monkeypatch.setattr(secrets, "token_bytes", espion)
    kdbx = KdbxFile.new(Cipher.AES256, _AES_KDF, ET.fromstring(_XML))  # noqa: S314

    premier, second = dump(kdbx, _CLE), dump(kdbx, _CLE)

    assert len(tirages) == 8
    assert len(set(tirages)) == 8  # graine, IV, sel KDF, clé de flux, deux fois
    assert load(premier, _CLE).header[4] != load(second, _CLE).header[4]


def test_dump_conserve_version_41() -> None:
    kdbx = KdbxFile.new(Cipher.AES256, _AES_KDF, ET.fromstring(_XML))  # noqa: S314
    kdbx.version = (4, 1)

    assert load(dump(kdbx, _CLE), _CLE).version == (4, 1)


def test_dump_sans_compression_conserve_le_champ() -> None:
    kdbx = KdbxFile.new(Cipher.AES256, _AES_KDF, ET.fromstring(_XML))  # noqa: S314
    kdbx.header[3] = bytes(4)

    relue = load(dump(kdbx, _CLE), _CLE)

    assert relue.header[3] == bytes(4)
