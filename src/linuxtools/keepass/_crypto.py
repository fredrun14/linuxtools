"""Primitives cryptographiques KeePass : chiffrements, KDF et flux protégés."""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from argon2.low_level import Type, hash_secret_raw
from Cryptodome.Cipher import AES, ChaCha20, Salsa20
from Cryptodome.Util.Padding import pad, unpad

from linuxtools.keepass.exceptions import UnsupportedFormatError

_MIN_MEMORY_KIB = 8  # minimum d'Argon2 (RFC 9106)
ARGON2_VERSION_13 = 0x13  # version 1.3 d'Argon2, celle par défaut
_ARGON2_VERSIONS = (0x10, ARGON2_VERSION_13)  # versions 1.0 et 1.3
# Bornes hautes contre un paramètre hostile (DoS CPU et mémoire avant tout HMAC)
MAX_ARGON2_ITERATIONS = 10_000
MAX_ARGON2_MEMORY_KIB = 4 * 1024 * 1024  # 4 Gio
MAX_ARGON2_PARALLELISM = 256
MAX_AES_KDF_ROUNDS = 1_000_000_000


class Cipher(StrEnum):
    """Chiffrements de base pris en charge."""

    AES256 = "AES-256"
    CHACHA20 = "ChaCha20"


class KdfAlgorithm(StrEnum):
    """Fonctions de dérivation de clé prises en charge."""

    ARGON2D = "Argon2d"
    ARGON2ID = "Argon2id"
    AES_KDF = "AES-KDF"


@dataclass(frozen=True, kw_only=True)
class KdfSettings:
    """Paramètres de dérivation de clé, validés à la construction.

    Attributes:
        algorithm: Fonction de dérivation.
        iterations: Passes (Argon2, au plus 10 000) ou tours (AES-KDF, au plus
            10^9), au moins 1.
        memory_kib: Mémoire en Kio (Argon2 seul), de 8 à 4 Gio.
        parallelism: Voies (Argon2 seul), de 1 à 256.
        version: Version d'Argon2 (0x10 ou 0x13), ignorée par l'AES-KDF.

    Raises:
        ValueError: Si un paramètre est hors bornes.
    """

    algorithm: KdfAlgorithm = KdfAlgorithm.ARGON2ID
    iterations: int = 10
    memory_kib: int = 65_536
    parallelism: int = 2
    version: int = ARGON2_VERSION_13

    def __post_init__(self) -> None:
        """Refuse les paramètres hors bornes."""
        if self.algorithm is KdfAlgorithm.AES_KDF:
            valid = 1 <= self.iterations <= MAX_AES_KDF_ROUNDS
        else:
            # argon2-cffi exige une mémoire >= 8 x voies (RFC 9106)
            min_memory = max(_MIN_MEMORY_KIB, 8 * self.parallelism)
            valid = (
                1 <= self.iterations <= MAX_ARGON2_ITERATIONS
                and 1 <= self.parallelism <= MAX_ARGON2_PARALLELISM
                and min_memory <= self.memory_kib <= MAX_ARGON2_MEMORY_KIB
                and self.version in _ARGON2_VERSIONS
            )
        if not valid:
            msg = "Paramètres de dérivation de clé hors bornes"
            raise ValueError(msg)


@dataclass(frozen=True)
class CipherSpec:
    """Un chiffrement de base : taille d'IV, chiffrement et déchiffrement.

    Les fonctions prennent (clé, IV, données). Le déchiffrement AES lève
    `ValueError` si le rembourrage est invalide (à traduire par l'appelant).
    """

    cipher: Cipher
    iv_size: int
    encrypt: Callable[[bytes, bytes, bytes], bytes]
    decrypt: Callable[[bytes, bytes, bytes], bytes]


def _chacha20(key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Applique le flux ChaCha20 (chiffrer et déchiffrer sont identiques)."""
    return ChaCha20.new(key=key, nonce=nonce).encrypt(data)


# Clé : UUID du chiffrement dans l'en-tête KDBX 4.
CIPHERS: dict[bytes, CipherSpec] = {
    bytes.fromhex("31c1f2e6bf714350be5805216afc5aff"): CipherSpec(
        Cipher.AES256,
        16,
        lambda key, iv, data: AES.new(key, AES.MODE_CBC, iv).encrypt(
            pad(data, AES.block_size)
        ),
        lambda key, iv, data: unpad(
            AES.new(key, AES.MODE_CBC, iv).decrypt(data), AES.block_size
        ),
    ),
    bytes.fromhex("d6038a2b8b6f4cb5a524339a31dbb59a"): CipherSpec(
        Cipher.CHACHA20, 12, _chacha20, _chacha20
    ),
}

# Chiffrements reconnus mais non pris en charge : UUID -> nom pour le message.
REFUSED: dict[bytes, str] = {
    bytes.fromhex("ad68f29f576f4bb9a36ad47af965346c"): "Twofish",
}


def _salsa20_stream(key: bytes) -> Callable[[bytes], bytes]:
    """Flux Salsa20 des valeurs protégées (clé SHA-256, IV fixe de KeePass)."""
    iv = bytes.fromhex("e830094b97205d2a")
    return Salsa20.new(hashlib.sha256(key).digest(), iv).encrypt


def _chacha20_stream(key: bytes) -> Callable[[bytes], bytes]:
    """Flux ChaCha20 des valeurs protégées (SHA-512 : clé 32 o, nonce 12 o)."""
    digest = hashlib.sha512(key).digest()
    return ChaCha20.new(key=digest[:32], nonce=digest[32:44]).encrypt


# Clé : identifiant du flux interne (en-tête). Valeur : clé de flux -> fonction
# à état qui chiffre ou déchiffre (identiques) les valeurs protégées en séquence.
STREAMS: dict[int, Callable[[bytes], Callable[[bytes], bytes]]] = {
    2: _salsa20_stream,
    3: _chacha20_stream,
}


class _Derive(Protocol):
    """Dérivation de clé : (clé, sel, paramètres, `secret`, `ad`) -> 32 octets."""

    def __call__(
        self,
        key: bytes,
        salt: bytes,
        settings: KdfSettings,
        *,
        secret: bytes = b"",
        ad: bytes = b"",
    ) -> bytes:
        """Retourne la clé dérivée."""


@dataclass(frozen=True)
class KdfSpec:
    """Une fonction de dérivation : algorithme et dérivation.

    `derive(clé, sel, paramètres, *, secret, ad)` retourne 32 octets. `secret` et
    `ad` (paramètres Argon2 `K` et `A`) ne sont pas pris en charge.
    """

    algorithm: KdfAlgorithm
    derive: _Derive


def _argon2(kind: Type) -> _Derive:
    """Construit la dérivation Argon2 du type demandé (version des paramètres)."""

    def derive(
        key: bytes,
        salt: bytes,
        settings: KdfSettings,
        *,
        secret: bytes = b"",
        ad: bytes = b"",
    ) -> bytes:
        if secret or ad:
            msg = "Paramètres Argon2 « secret » et « ad » non pris en charge"
            raise UnsupportedFormatError(msg)
        return hash_secret_raw(
            key,
            salt,
            time_cost=settings.iterations,
            memory_cost=settings.memory_kib,
            parallelism=settings.parallelism,
            hash_len=32,
            type=kind,
            version=settings.version,
        )

    return derive


def _aes_kdf(
    key: bytes, salt: bytes, settings: KdfSettings, **_options: bytes
) -> bytes:
    """Dérive par AES-KDF : `iterations` tours AES-ECB (clé = sel), puis SHA-256.

    Les paramètres `secret` et `ad` (Argon2) n'existent pas ici : ignorés.
    """
    ecb = AES.new(salt, AES.MODE_ECB)
    for _ in range(settings.iterations):
        key = ecb.encrypt(key)
    return hashlib.sha256(key).digest()


_AES_KDF = KdfSpec(KdfAlgorithm.AES_KDF, _aes_kdf)

# Clé : UUID de la KDF (l'AES-KDF a un UUID en KDBX 4 et un en KDBX 3).
KDFS: dict[bytes, KdfSpec] = {
    bytes.fromhex("ef636ddf8c29444b91f7a9a403e30a0c"): KdfSpec(
        KdfAlgorithm.ARGON2D, _argon2(Type.D)
    ),
    bytes.fromhex("9e298b1956db4773b23dfc3ec6f0a1e6"): KdfSpec(
        KdfAlgorithm.ARGON2ID, _argon2(Type.ID)
    ),
    bytes.fromhex("7c02bb8279a74ac0927d114a00648238"): _AES_KDF,
    bytes.fromhex("c9d9f39a628a4460bf740d08c18a4fea"): _AES_KDF,
}
