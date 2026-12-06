"""Clé composite du module keepass : `composite_key` (vecteurs littéraux)."""

import pytest

from linuxtools.keepass._kdbx import composite_key
from linuxtools.keepass.exceptions import CredentialsError

# Clé de 32 octets 00..1f ; SHA-256 calculés hors code (sha256sum).
_CLE = bytes(range(32))
_SHA_CLE = bytes.fromhex(
    "630dcd2966c4336691125448bbb25b4ff412a49c732db2c8abc1b8581bd710dd"
)


def test_composite_key_aucun_identifiant_leve_valueerror() -> None:
    with pytest.raises(ValueError, match="identifiant"):
        composite_key(password=None, keyfile=None)


def test_composite_key_mot_de_passe_seul() -> None:
    attendu = bytes.fromhex(
        "12614d37799678de16472362d6221529f9ac30ad239b1ff7b9e87b0fd39dfbbb"
    )
    assert composite_key(password="motdepasse", keyfile=None) == attendu


def test_composite_key_fichier_cle_32_octets_bruts() -> None:
    assert composite_key(password=None, keyfile=_CLE) == bytes.fromhex(
        "630dcd2966c4336691125448bbb25b4ff412a49c732db2c8abc1b8581bd710dd"
    )


def test_composite_key_fichier_cle_64_caracteres_hex() -> None:
    assert composite_key(password=None, keyfile=_CLE.hex().encode()) == _SHA_CLE


def test_composite_key_fichier_cle_xml_v1() -> None:
    xml = (
        b'<?xml version="1.0"?><KeyFile><Meta><Version>1.00</Version></Meta>'
        b"<Key><Data>AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=</Data></Key>"
        b"</KeyFile>"
    )
    assert composite_key(password=None, keyfile=xml) == _SHA_CLE


def test_composite_key_fichier_cle_xml_v2() -> None:
    xml = (
        b'<?xml version="1.0"?><KeyFile><Meta><Version>2.0</Version></Meta>'
        b'<Key><Data Hash="630DCD29">'
        b"00010203 04050607 08090A0B 0C0D0E0F\n"
        b"10111213 14151617 18191A1B 1C1D1E1F</Data></Key></KeyFile>"
    )
    assert composite_key(password=None, keyfile=xml) == _SHA_CLE


def test_composite_key_hash_v2_faux() -> None:
    xml = (
        b'<KeyFile><Meta><Version>2.0</Version></Meta><Key><Data Hash="00000000">'
        b"000102030405060708090A0B0C0D0E0F101112131415161718191A1B1C1D1E1F"
        b"</Data></Key></KeyFile>"
    )
    with pytest.raises(CredentialsError):
        composite_key(password=None, keyfile=xml)


def test_composite_key_fichier_cle_quelconque_hache_le_contenu() -> None:
    attendu = bytes.fromhex(
        "a97c3c809fd815704998e6d7f5cc0cc1e210760b37cbf0a68dae85088aad640e"
    )
    assert composite_key(password=None, keyfile=b"n'importe quoi") == attendu


def test_composite_key_xml_mal_forme_hache_le_contenu() -> None:
    attendu = bytes.fromhex(
        "431ae0750064b166573fef23099d88977862264762ce93bb5201d87cce401535"
    )
    assert composite_key(password=None, keyfile=b"<KeyFile><Meta>") == attendu


def test_composite_key_fichier_cle_avec_doctype_hache_le_contenu() -> None:
    # Attendu : SHA-256(SHA-256(contenu)), calculé hors du module
    xml = (
        b'<!DOCTYPE KeyFile [<!ENTITY x "y">]>'
        b"<KeyFile><Key><Data>&x;</Data></Key></KeyFile>"
    )
    attendu = bytes.fromhex(
        "f9d64cd25f7baa214d5f7b812e1c0840aa3155de1f69b45b6bb17e9e2d31c578"
    )
    assert composite_key(password=None, keyfile=xml) == attendu


def test_composite_key_mot_de_passe_et_fichier_cle() -> None:
    attendu = bytes.fromhex(
        "4ba1dcf39674dcada7b9b8ec533f631883ff18a3064c4908f3f1a5dc349fd4ae"
    )
    assert composite_key(password="motdepasse", keyfile=_CLE) == attendu


def test_composite_key_xml_sans_structure_keyfile_hache_le_contenu() -> None:
    attendu = bytes.fromhex(
        "fef5c42e26c3172e5376c0721a32bd43379dadbdcb124f3ff320216209210167"
    )
    contenu = b"<autre><x>1</x></autre>"
    assert composite_key(password=None, keyfile=contenu) == attendu


def test_composite_key_64_octets_non_hex_hache_le_contenu() -> None:
    attendu = bytes.fromhex(
        "7a13bcd9ce9776cb331f7043df41dd24c0cfa163c5ec22d2ee5b79f7ae35f3b8"
    )
    assert composite_key(password=None, keyfile=b"z" * 64) == attendu


@pytest.mark.parametrize(
    "xml",
    [
        (
            b"<KeyFile><Meta><Version>1.00</Version></Meta>"
            b"<Key><Data>!!pas-du-base64!!</Data></Key></KeyFile>"
        ),
        (
            b"<KeyFile><Meta><Version>2.0</Version></Meta>"
            b'<Key><Data Hash="00000000">ZZ</Data></Key></KeyFile>'
        ),
    ],
)
def test_composite_key_encodage_invalide_leve_credentialserror(xml: bytes) -> None:
    with pytest.raises(CredentialsError) as exc:
        composite_key(password=None, keyfile=xml)
    assert "pas-du-base64" not in str(exc.value)
