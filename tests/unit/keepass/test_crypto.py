"""Primitives cryptographiques du module keepass (vecteurs autonomes)."""

import dataclasses
import hashlib
from typing import Any

import pytest

from linuxtools.keepass._crypto import (
    CIPHERS,
    KDFS,
    STREAMS,
    Cipher,
    KdfAlgorithm,
    KdfSettings,
)
from linuxtools.keepass.exceptions import UnsupportedFormatError


@pytest.mark.parametrize(
    "champs",
    [
        {"algorithm": KdfAlgorithm.ARGON2ID, "memory_kib": 7},
        {"algorithm": KdfAlgorithm.ARGON2D, "iterations": 0},
        {"algorithm": KdfAlgorithm.ARGON2ID, "parallelism": 0},
        {"algorithm": KdfAlgorithm.AES_KDF, "iterations": 0},
        # Bornes hautes de l'avenant de conception (F02)
        {"algorithm": KdfAlgorithm.ARGON2ID, "iterations": 10_001},
        {"algorithm": KdfAlgorithm.ARGON2ID, "memory_kib": 4 * 1024 * 1024 + 1},
        {"algorithm": KdfAlgorithm.ARGON2ID, "parallelism": 257, "memory_kib": 2**21},
        {"algorithm": KdfAlgorithm.AES_KDF, "iterations": 1_000_000_001},
        {"algorithm": KdfAlgorithm.ARGON2ID, "version": 0x12},
    ],
)
def test_kdfsettings_hors_bornes_leve_valueerror(champs: dict[str, Any]) -> None:
    # Act / Assert
    with pytest.raises(ValueError, match="hors bornes"):
        KdfSettings(**champs)


def test_kdfsettings_bornes_hautes_incluses_acceptees() -> None:
    KdfSettings(
        algorithm=KdfAlgorithm.ARGON2ID,
        iterations=10_000,
        memory_kib=4 * 1024 * 1024,
        parallelism=256,
    )
    KdfSettings(algorithm=KdfAlgorithm.AES_KDF, iterations=1_000_000_000)


def test_kdfsettings_argon2_memoire_inferieure_a_8_fois_parallelism() -> None:
    # Act / Assert : exigence d'argon2-cffi, mémoire >= 8 x voies
    with pytest.raises(ValueError, match="hors bornes"):
        KdfSettings(algorithm=KdfAlgorithm.ARGON2ID, memory_kib=8, parallelism=2)


_UUID_AES = bytes.fromhex("31c1f2e6bf714350be5805216afc5aff")
_UUID_CHACHA = bytes.fromhex("d6038a2b8b6f4cb5a524339a31dbb59a")


def test_ciphers_aes_et_chacha_aller_retour() -> None:
    # Arrange : AES-256-CBC (NIST SP 800-38A, F.2.5) et ChaCha20 (RFC 8439, A.1)
    cle_aes = bytes.fromhex(
        "603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4"
    )
    iv_aes = bytes(range(16))
    clair_aes = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
    aes = CIPHERS[_UUID_AES]
    chacha = CIPHERS[_UUID_CHACHA]

    # Act
    chiffre_aes = aes.encrypt(cle_aes, iv_aes, clair_aes)
    flux_chacha = chacha.encrypt(bytes(32), bytes(12), bytes(64))

    # Assert
    assert aes.cipher is Cipher.AES256
    assert aes.iv_size == 16
    assert chiffre_aes[:16].hex() == "f58c4c04d6e5f1ba779eabfb5f7bfbd6"
    assert aes.decrypt(cle_aes, iv_aes, chiffre_aes) == clair_aes
    assert chacha.cipher is Cipher.CHACHA20
    assert chacha.iv_size == 12
    assert flux_chacha[:16].hex() == "76b8e0ada0f13d90405d6ae55386bd28"
    assert chacha.decrypt(bytes(32), bytes(12), flux_chacha) == bytes(64)


def test_streams_salsa20_et_chacha20() -> None:
    # Arrange : flux ChaCha20 de la clé « abc » calculé hors du module (cryptography)
    attendu_chacha = (
        "51ec2b5f410f1b17d33d8dff23a45f2f4f3ca16ca9fa9b0e6f11638d4b060038"
        "961027404613eda3"
    )

    # Act
    chacha = STREAMS[3](b"abc")
    salsa = STREAMS[2](b"abc")
    clair = bytes(range(40))
    chiffre = STREAMS[2](b"abc")(clair)

    # Assert : le flux est continu d'un appel à l'autre
    assert chacha(bytes(40)).hex() == attendu_chacha
    assert salsa(clair[:25]) + salsa(clair[25:]) == chiffre
    assert chiffre != clair
    assert STREAMS[2](b"abc")(chiffre) == clair


_UUID_ARGON2D = bytes.fromhex("ef636ddf8c29444b91f7a9a403e30a0c")
_UUID_ARGON2ID = bytes.fromhex("9e298b1956db4773b23dfc3ec6f0a1e6")
_UUID_AES_KDF = bytes.fromhex("7c02bb8279a74ac0927d114a00648238")
_UUID_AES_KDF_V3 = bytes.fromhex("c9d9f39a628a4460bf740d08c18a4fea")


@pytest.mark.parametrize(
    ("uuid", "algorithme", "settings", "sel", "attendu"),
    [
        (
            _UUID_ARGON2D,
            KdfAlgorithm.ARGON2D,
            KdfSettings(
                algorithm=KdfAlgorithm.ARGON2D,
                iterations=2,
                memory_kib=64,
                parallelism=2,
            ),
            b"saltsaltsalt1234",
            "db80e412d2e405f87103f58b570725fc47595f079ea708fc78618459f2452e11",
        ),
        (
            _UUID_ARGON2ID,
            KdfAlgorithm.ARGON2ID,
            KdfSettings(
                algorithm=KdfAlgorithm.ARGON2ID,
                iterations=2,
                memory_kib=64,
                parallelism=2,
            ),
            b"saltsaltsalt1234",
            "ef9355bacc2fa249d952628e0758a8a4d0bd6159f75d22665f970c461b4db617",
        ),
        (
            _UUID_AES_KDF,
            KdfAlgorithm.AES_KDF,
            KdfSettings(algorithm=KdfAlgorithm.AES_KDF, iterations=3),
            bytes(range(32)),
            "8af6ccd4952f37a2ae43bbaa0460123e5a5e7623232393bbb6511cb259a19b19",
        ),
        (  # l'AES-KDF a deux UUID (KDBX 4 et KDBX 3), même dérivation
            _UUID_AES_KDF_V3,
            KdfAlgorithm.AES_KDF,
            KdfSettings(algorithm=KdfAlgorithm.AES_KDF, iterations=3),
            bytes(range(32)),
            "8af6ccd4952f37a2ae43bbaa0460123e5a5e7623232393bbb6511cb259a19b19",
        ),
    ],
)
def test_kdfs_derive_vecteurs_externes(
    uuid: bytes,
    algorithme: KdfAlgorithm,
    settings: KdfSettings,
    sel: bytes,
    attendu: str,
) -> None:
    # Arrange : attendus calculés hors du module (cryptography / OpenSSL)
    cle = hashlib.sha256(b"password").digest()

    # Act
    derivee = KDFS[uuid].derive(cle, sel, settings)

    # Assert
    assert KDFS[uuid].algorithm is algorithme
    assert derivee.hex() == attendu


def test_kdfs_argon2_version_10_differe_de_13() -> None:
    # Le vecteur externe de la version 1.3 est vérifié plus haut : la 1.0 doit
    # donner une autre sortie, sinon la version serait ignorée.
    cle, sel = hashlib.sha256(b"password").digest(), b"saltsaltsalt1234"
    v13 = KdfSettings(
        algorithm=KdfAlgorithm.ARGON2ID, iterations=2, memory_kib=64, parallelism=2
    )
    v10 = dataclasses.replace(v13, version=0x10)

    assert KDFS[_UUID_ARGON2ID].derive(cle, sel, v10) != KDFS[_UUID_ARGON2ID].derive(
        cle, sel, v13
    )


@pytest.mark.parametrize("extra", [{"secret": b"k"}, {"ad": b"a"}])
def test_argon2_secret_ou_ad_refuse(extra: dict[str, bytes]) -> None:
    # Arrange
    settings = KdfSettings(algorithm=KdfAlgorithm.ARGON2ID, iterations=1, memory_kib=16)

    # Act / Assert
    with pytest.raises(UnsupportedFormatError, match="Argon2"):
        KDFS[_UUID_ARGON2ID].derive(bytes(32), bytes(16), settings, **extra)
