"""Lecture KDBX 4 : `load` (refus avant dérivation, fixtures KeePassXC)."""

import base64
import hashlib
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from Cryptodome.Cipher import ChaCha20

from linuxtools.keepass import _crypto
from linuxtools.keepass._crypto import Cipher, KdfAlgorithm, KdfSettings
from linuxtools.keepass._kdbx import composite_key, load
from linuxtools.keepass.exceptions import (
    CorruptedDatabaseError,
    CredentialsError,
    UnsupportedFormatError,
)

from .conftest import (
    _champ_tlv,
    forge_kdb1_header,
    forge_kdbx3_header,
    forge_kdbx4,
    forge_twofish_header,
    inner,
    kdf_aes,
    variant,
)

_CLE = bytes(32)


@pytest.fixture
def kdf_espionnee(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Remplace toutes les KDF par un espion qui note ses appels."""
    appels: list[bytes] = []

    def derive(key: bytes, *_: object, **__: object) -> bytes:
        appels.append(key)
        return bytes(32)

    for uuid, spec in _crypto.KDFS.items():
        monkeypatch.setitem(_crypto.KDFS, uuid, _crypto.KdfSpec(spec.algorithm, derive))
    return appels


@pytest.mark.parametrize(
    ("forge", "message"),
    [
        (forge_kdbx3_header, "KDBX 3"),
        (forge_kdb1_header, "KDB 1"),
        (forge_twofish_header, "Twofish"),
    ],
)
def test_load_format_refuse_avant_toute_derivation(
    forge: Callable[[], bytes], message: str, kdf_espionnee: list[bytes]
) -> None:
    with pytest.raises(UnsupportedFormatError, match=message):
        load(forge(), _CLE)

    assert kdf_espionnee == []


def _cle_fichier(dossier: Path) -> bytes:
    return composite_key(
        password=None, keyfile=(dossier / "fichier_cle_binaire.key").read_bytes()
    )


def test_load_fixture_chacha20_argon2d_fichier_cle(dossier_fixtures: Path) -> None:
    donnees = (dossier_fixtures / "kdbx4_chacha20_argon2d_cle.kdbx").read_bytes()

    kdbx = load(donnees, _cle_fichier(dossier_fixtures))

    assert kdbx.version == (4, 0)
    assert kdbx.cipher is Cipher.CHACHA20
    assert kdbx.kdf == KdfSettings(
        algorithm=KdfAlgorithm.ARGON2D,
        iterations=10,
        memory_kib=65_536,
        parallelism=4,
    )
    assert kdbx.tree.tag == "KeePassFile"


def test_load_fixture_riche_valeurs_protegees_et_binaire(
    dossier_fixtures: Path,
) -> None:
    donnees = (dossier_fixtures / "kdbx4_riche_chacha20_argon2d_cle.kdbx").read_bytes()

    kdbx = load(donnees, _cle_fichier(dossier_fixtures))

    protegees = [
        v.text
        for v in kdbx.tree.iter("Value")
        if v.get("Protected", "").lower() == "true"
    ]
    # Mots de passe saisis dans KeePassXC : un vide, puis « s1 » (courant + historique)
    assert protegees == ["", "s1", "s1", "s1", "s1", "s1"]
    assert len(kdbx.binaries) == 1
    assert kdbx.stream_id == 3


# --- Octets forgés depuis la spécification (AES-256, AES-KDF 1 tour) ---

_XML = (
    b"<KeePassFile><Root><Entry><UUID>u1</UUID><String><Key>Password</Key>"
    b'<Value Protected="True">%s</Value></String></Entry></Root></KeePassFile>'
)


def _chacha20(donnees: bytes) -> str:
    """Chiffre `donnees` avec le flux ChaCha20 de clé nulle (spécification)."""
    digest = hashlib.sha512(bytes(64)).digest()
    flux = ChaCha20.new(key=digest[:32], nonce=digest[32:44])
    return base64.b64encode(flux.encrypt(donnees)).decode()


def _forge(xml: bytes = b"<KeePassFile/>", **kwargs: Any) -> bytes:
    return forge_kdbx4(inner(xml), _CLE, **kwargs)


def test_load_forge_valeurs_protegees_dechiffrees_dans_l_ordre() -> None:
    xml = (
        b"<KeePassFile><Root>"
        b'<Value Protected="True">%s</Value><Value>clair</Value>'
        b'<Value Protected="True">%s</Value></Root></KeePassFile>'
    )
    flux = _chacha20(b"secretautre")
    # Un seul flux : la deuxième valeur continue la première (6 octets de décalage)
    premier = base64.b64encode(base64.b64decode(flux)[:6])
    second = base64.b64encode(base64.b64decode(flux)[6:])
    donnees = _forge(xml % (premier, second))

    kdbx = load(donnees, _CLE)

    assert [v.text for v in kdbx.tree.iter("Value")] == ["secret", "clair", "autre"]
    assert kdbx.version == (4, 0)
    assert kdbx.cipher is Cipher.AES256
    assert kdbx.kdf == KdfSettings(algorithm=KdfAlgorithm.AES_KDF, iterations=1)


def test_load_mauvais_mot_de_passe_leve_credentialserror() -> None:
    with pytest.raises(CredentialsError):
        load(_forge(), b"\x01" * 32)


def test_load_hmac_en_tete_altere() -> None:
    donnees = bytearray(_forge())
    fin_en_tete = donnees.index(b"\r\n\r\n") + 4
    donnees[fin_en_tete + 32] ^= 1  # premier octet du HMAC d'en-tête

    with pytest.raises(CredentialsError):
        load(bytes(donnees), _CLE)


def test_load_en_tete_altere_leve_corrupteddatabase() -> None:
    donnees = bytearray(_forge())
    donnees[donnees.index(b"\r\n\r\n") + 4] ^= 1  # premier octet du SHA-256

    with pytest.raises(CorruptedDatabaseError, match="en-tête"):
        load(bytes(donnees), _CLE)


@pytest.mark.parametrize("decalage", [0, 32, 40])  # HMAC, taille, données du bloc 0
def test_load_bloc_altere(decalage: int) -> None:
    donnees = bytearray(_forge())
    donnees[donnees.index(b"\r\n\r\n") + 4 + 64 + decalage] ^= 1

    with pytest.raises(CorruptedDatabaseError):
        load(bytes(donnees), _CLE)


def test_load_troncature_a_chaque_frontiere() -> None:
    donnees = _forge()

    for coupe in range(len(donnees)):
        with pytest.raises(CorruptedDatabaseError):
            load(donnees[:coupe], _CLE)


def test_load_signature_absente_leve_corrupteddatabase() -> None:
    with pytest.raises(CorruptedDatabaseError, match="signature"):
        load(b"PK\x03\x04" + bytes(40), _CLE)


def test_load_valeur_protegee_illisible_leve_sans_cause() -> None:
    donnees = _forge(_XML % b"pas du base64 !")

    with pytest.raises(CorruptedDatabaseError, match=r"u1.*Password") as info:
        load(donnees, _CLE)

    assert info.value.__cause__ is None
    assert info.value.__context__ is None


def test_load_valeur_protegee_utf8_invalide_leve_corrupteddatabase() -> None:
    # 0xFF seul n'est pas de l'UTF-8 : le clair attendu est celui qui est chiffré
    donnees = _forge(_XML % _chacha20(b"\xff").encode())

    with pytest.raises(CorruptedDatabaseError, match="illisible"):
        load(donnees, _CLE)


def test_load_valeur_protegee_hors_entree_leve_corrupteddatabase() -> None:
    donnees = _forge(b'<KeePassFile><Value Protected="True">!</Value></KeePassFile>')

    with pytest.raises(CorruptedDatabaseError, match="illisible"):
        load(donnees, _CLE)


@pytest.mark.parametrize(
    "altere",
    [
        {"chiffre": bytes(16)},  # rembourrage AES invalide
        {"gzip_actif": False},  # gzip annoncé mais absent
    ],
)
def test_load_contenu_illisible_leve_corrupteddatabase(altere: dict[str, Any]) -> None:
    with pytest.raises(CorruptedDatabaseError, match="illisible"):
        load(_forge(**altere), _CLE)


def test_load_xml_interne_mal_forme_leve_corrupteddatabase() -> None:
    with pytest.raises(CorruptedDatabaseError, match="XML"):
        load(_forge(b"<KeePassFile>"), _CLE)


def test_load_dtd_dans_l_xml_de_base_leve_corrupteddatabase() -> None:
    xml = b'<!DOCTYPE r [<!ENTITY x "y">]><KeePassFile>&x;</KeePassFile>'

    with pytest.raises(CorruptedDatabaseError, match="XML"):
        load(_forge(xml), _CLE)


@pytest.mark.parametrize(
    ("champs", "message"),
    [
        ({2: bytes(16)}, "chiffrement inconnu"),
        ({3: struct.pack("<I", 2)}, "compression"),
    ],
)
def test_load_en_tete_non_pris_en_charge(
    champs: dict[int, bytes | None], message: str
) -> None:
    with pytest.raises(UnsupportedFormatError, match=message):
        load(_forge(champs=champs), _CLE)


def test_load_kdf_inconnue_leve_unsupportedformat() -> None:
    kdf = [(0x42, b"$UUID", bytes(16))]

    with pytest.raises(UnsupportedFormatError, match="dérivation"):
        load(_forge(kdf=kdf), _CLE)


@pytest.mark.parametrize(
    ("champs", "kdf"),
    [
        ({7: None}, None),  # IV absent
        ({7: b"court"}, None),  # IV de mauvaise taille
        ({}, kdf_aes()[:1]),  # tours AES-KDF absents
        ({}, kdf_aes()[:2]),  # sel absent
        ({}, kdf_aes(sel=b"court")),  # sel de mauvaise taille
        ({}, kdf_aes(tours=0)),  # hors bornes
    ],
)
def test_load_en_tete_invalide_leve_corrupteddatabase(
    champs: dict[int, bytes | None], kdf: list[tuple[int, bytes, bytes]] | None
) -> None:
    with pytest.raises(CorruptedDatabaseError):
        load(_forge(champs=champs, kdf=kdf), _CLE)


_ARGON2D = bytes.fromhex("ef636ddf8c29444b91f7a9a403e30a0c")


def _argon2(
    *,
    sel: bytes = bytes(32),
    memoire: int = 65_536,
    iterations: int = 1,
    voies: int = 1,
    version: int | None = None,
    extra: bytes = b"",
) -> list[tuple[int, bytes, bytes]]:
    params = [
        (0x42, b"$UUID", _ARGON2D),
        (0x42, b"S", sel),
        (0x04, b"P", struct.pack("<I", voies)),
        (0x05, b"M", struct.pack("<Q", memoire)),
        (0x05, b"I", struct.pack("<Q", iterations)),
    ]
    if version is not None:
        params.append((0x04, b"V", struct.pack("<I", version)))
    return [*params, (0x42, extra, b"x")] if extra else params


@pytest.mark.parametrize("nom", [b"K", b"A"])
def test_load_argon2_secret_ou_ad_leve_unsupportedformat(nom: bytes) -> None:
    with pytest.raises(UnsupportedFormatError, match="non pris en charge"):
        load(_forge(kdf=_argon2(extra=nom)), _CLE)


@pytest.mark.parametrize(
    "kdf",
    [
        _argon2(memoire=2**63),  # Argon2 : mémoire hostile (octets)
        _argon2(iterations=2**40),  # Argon2 : passes hostiles
        _argon2(voies=2**20),  # Argon2 : voies hostiles
        _argon2(version=0x12),  # Argon2 : version inconnue
        kdf_aes(tours=2**40),  # AES-KDF : tours hostiles
    ],
)
def test_load_parametres_kdf_hostiles_refuses_avant_derivation(
    kdf: list[tuple[int, bytes, bytes]],
) -> None:
    # Le refus doit être immédiat : une dérivation de ces coûts ne finirait pas
    with pytest.raises(CorruptedDatabaseError, match="dérivation"):
        load(_forge(kdf=kdf), _CLE)


def test_load_argon2_version_10_est_acceptee_jusqu_au_controle_hmac() -> None:
    # Version 1.0 connue : la dérivation a lieu, la clé fausse est donc détectée
    with pytest.raises(CredentialsError):
        load(_forge(kdf=_argon2(memoire=65_536, version=0x10)), _CLE)


def test_load_argon2_sel_trop_court_leve_corrupteddatabase() -> None:
    with pytest.raises(CorruptedDatabaseError, match="dérivation"):
        load(_forge(kdf=_argon2(sel=b"abc")), _CLE)


def test_load_inner_champ_inconnu_leve_unsupportedformat() -> None:
    donnees = forge_kdbx4(inner(b"<KeePassFile/>", (9, b"?")), _CLE)

    with pytest.raises(UnsupportedFormatError, match="interne"):
        load(donnees, _CLE)


def test_load_inner_sans_flux_leve_corrupteddatabase() -> None:
    sans_flux = _champ_tlv(0, b"", taille_longueur=4) + b"<KeePassFile/>"

    with pytest.raises(CorruptedDatabaseError, match="interne"):
        load(forge_kdbx4(sans_flux, _CLE), _CLE)


def test_load_flux_inconnu_leve_unsupportedformat() -> None:
    donnees = forge_kdbx4(inner(b"<KeePassFile/>", flux=99), _CLE)

    with pytest.raises(UnsupportedFormatError, match="flux"):
        load(donnees, _CLE)


def test_load_conserve_les_pieces_jointes_brutes() -> None:
    donnees = forge_kdbx4(inner(b"<KeePassFile/>", (3, b"\x01abc"), (3, b"\x00")), _CLE)

    assert load(donnees, _CLE).binaries == [b"\x01abc", b"\x00"]


def test_load_forge_aes256_mot_de_passe_rapide() -> None:
    # Clé composite d'un mot de passe seul, calculée à la main : SHA-256(SHA-256(mdp))
    cle = hashlib.sha256(hashlib.sha256(b"test").digest()).digest()
    donnees = forge_kdbx4(inner(b"<KeePassFile/>"), cle)

    kdbx = load(donnees, composite_key(password="test", keyfile=None))

    assert kdbx.cipher is Cipher.AES256
    assert kdbx.kdf.algorithm is KdfAlgorithm.AES_KDF


def test_load_fixture_kdbx31_refusee_avant_derivation(dossier_fixtures: Path) -> None:
    donnees = (dossier_fixtures / "kdbx31_aes_aeskdf_mdp_cle.kdbx").read_bytes()

    with pytest.raises(UnsupportedFormatError, match="KDBX 3"):
        load(donnees, bytes(32))


def test_load_variantdictionary_version_inconnue_leve_unsupportedformat() -> None:
    champs = {11: variant(kdf_aes(), version=b"\x00\x02")}

    with pytest.raises(UnsupportedFormatError, match="VariantDictionary"):
        load(_forge(champs=champs), _CLE)


@pytest.mark.slow
def test_load_fixture_aes256_aeskdf_88m_tours(dossier_fixtures: Path) -> None:
    donnees = (dossier_fixtures / "kdbx4_aes_aeskdf_88m_mdp.kdbx").read_bytes()

    kdbx = load(donnees, composite_key(password="test", keyfile=None))

    assert kdbx.cipher is Cipher.AES256
    assert kdbx.kdf.algorithm is KdfAlgorithm.AES_KDF
    assert kdbx.kdf.iterations == 88_235_296


def test_load_sans_compression_lit_le_contenu_tel_quel() -> None:
    donnees = forge_kdbx4(
        inner(b"<KeePassFile/>"),
        _CLE,
        champs={3: struct.pack("<I", 0)},
        gzip_actif=False,
    )

    assert load(donnees, _CLE).tree.tag == "KeePassFile"
