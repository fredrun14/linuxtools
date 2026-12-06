"""Codec KDBX 4 : XML sûr, clé composite, lecture et écriture."""

import base64
import copy
import gzip
import hashlib
import hmac
import secrets
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from argon2.exceptions import HashingError

from linuxtools.keepass._crypto import (
    ARGON2_VERSION_13,
    CIPHERS,
    KDFS,
    REFUSED,
    STREAMS,
    Cipher,
    KdfAlgorithm,
    KdfSettings,
)
from linuxtools.keepass.exceptions import (
    CorruptedDatabaseError,
    CredentialsError,
    UnsupportedFormatError,
)

_KEY_SIZE = 32
_SIGNATURE = bytes.fromhex("03d9a29a67fb4bb5")  # les deux signatures KeePass
_SIGNATURE_KDB = bytes.fromhex("03d9a29a65fb4bb5")  # KDB 1.x
_HEADER_MAC = 2**64 - 1  # indice du HMAC d'en-tête (les blocs : 0, 1, 2...)
_SALT_SIZE = 32  # octets tirés à chaque `dump`
_STREAM_KEY_SIZE = 64
_MAJOR = 4  # version majeure prise en charge (4.0 et 4.1)
# Champs de l'en-tête interne : flux, clé de flux, pièce jointe.
_STREAM_ID, _STREAM_KEY, _BINARY = 1, 2, 3
# Champs de l'en-tête externe : chiffrement, compression, graine, IV, paramètres KDF.
_CIPHER, _COMPRESSION, _SEED, _IV, _KDF = 2, 3, 4, 7, 11
_KDF_INVALID = "paramètres de dérivation invalides"


class DtdRefusedError(ET.ParseError):
    """Le document XML déclare une DTD (refusée)."""


class _RefusingTarget(ET.TreeBuilder):
    """Constructeur d'arbre qui refuse toute déclaration DOCTYPE."""

    def doctype(self, *_: str | None) -> None:
        """Refuse la DTD (entités internes, externes, bombes d'entités).

        Raises:
            DtdRefusedError: toujours.
        """
        raise DtdRefusedError("XML refusé : DTD non autorisée")


def parse_xml(data: bytes) -> ET.Element:
    """Analyse un XML non fiable : DTD refusée, commentaires conservés.

    Seul point d'entrée XML du module.

    Args:
        data: octets du document XML.

    Returns:
        L'élément racine, commentaires compris.

    Raises:
        DtdRefusedError: le document déclare une DTD.
        ET.ParseError: le document est mal formé.
    """
    parser = ET.XMLParser(target=_RefusingTarget(insert_comments=True))  # noqa: S314  # nosec B314
    # B314 : la cible refuse tout DOCTYPE, donc aucune entité n'est définissable
    parser.feed(data)
    root: ET.Element = parser.close()
    return root


def _xml_keyfile_key(keyfile: bytes) -> bytes | None:
    """Extrait la clé d'un fichier-clé XML 1.0 ou 2.0, `None` si ce n'en est pas un.

    Raises:
        CredentialsError: encodage illisible (base64 ou hexadécimal) ou hachage
            de contrôle faux (2.0).
    """
    try:
        root = parse_xml(keyfile)
    except ET.ParseError:
        return None  # XML mal formé ou avec DTD : fichier quelconque, haché tel quel
    data = root.find("Key/Data")
    version = root.findtext("Meta/Version", default="")
    if root.tag != "KeyFile" or data is None or not data.text:
        return None
    try:
        return _decode_key(data.text, version, data.get("Hash", ""))
    except ValueError:  # binascii.Error en dérive ; message sans le contenu
        raise CredentialsError("fichier-clé invalide : encodage illisible") from None


def _decode_key(text: str, version: str, check: str) -> bytes:
    """Décode la clé d'un fichier-clé XML (hex en 2.0, base64 en 1.0).

    Raises:
        ValueError: encodage invalide.
        CredentialsError: hachage de contrôle faux (2.0).
    """
    if version.startswith("2"):
        key = bytes.fromhex("".join(text.split()))
        if hashlib.sha256(key).digest()[:4].hex() != check.lower():
            raise CredentialsError("fichier-clé invalide : contrôle d'intégrité faux")
        return key
    return base64.b64decode(text)


def _keyfile_key(keyfile: bytes) -> bytes:
    """Extrait la clé de 32 octets d'un fichier-clé."""
    if (key := _xml_keyfile_key(keyfile)) is not None:
        return key
    if len(keyfile) == _KEY_SIZE:
        return keyfile
    if len(keyfile) == 2 * _KEY_SIZE:
        try:
            return bytes.fromhex(keyfile.decode("ascii"))
        except ValueError:
            pass  # pas de l'hexadécimal : traité comme un fichier quelconque
    return hashlib.sha256(keyfile).digest()


def composite_key(*, password: str | None, keyfile: bytes | None) -> bytes:
    """Calcule la clé composite à partir du mot de passe et/ou du fichier-clé.

    Args:
        password: mot de passe, ou `None`.
        keyfile: contenu du fichier-clé, ou `None`.

    Returns:
        La clé composite de 32 octets.

    Raises:
        ValueError: ni mot de passe ni fichier-clé.
    """
    if password is None and keyfile is None:
        raise ValueError("au moins un identifiant est requis")
    parts: list[bytes] = []
    if password is not None:
        parts.append(hashlib.sha256(password.encode()).digest())
    if keyfile is not None:
        parts.append(_keyfile_key(keyfile))
    return hashlib.sha256(b"".join(parts)).digest()


def _take(buf: bytes, pos: int, size: int) -> tuple[bytes, int]:
    """Lit `size` octets à `pos`, sans jamais dépasser les octets restants."""
    if pos + size > len(buf):
        raise CorruptedDatabaseError("base tronquée")
    return buf[pos : pos + size], pos + size


def _take_sized(buf: bytes, pos: int) -> tuple[bytes, int]:
    """Lit une valeur précédée de sa longueur sur 4 octets."""
    size, pos = _take(buf, pos, 4)
    return _take(buf, pos, int.from_bytes(size, "little"))


def _read_fields(buf: bytes, pos: int) -> tuple[list[tuple[int, bytes]], int]:
    """Lit des champs (id, longueur, valeur) jusqu'au champ de fin (id 0)."""
    fields: list[tuple[int, bytes]] = []
    while True:
        ident, pos = _take(buf, pos, 1)
        value, pos = _take_sized(buf, pos)
        if ident[0] == 0:
            return fields, pos
        fields.append((ident[0], value))


def _sized(value: bytes) -> bytes:
    """Préfixe une valeur de sa longueur sur 4 octets."""
    return len(value).to_bytes(4, "little") + value


def _write_field(ident: int, value: bytes) -> bytes:
    """Encode un champ (id, longueur sur 4 octets, valeur)."""
    return bytes([ident]) + _sized(value)


def _read_variant(data: bytes) -> list[tuple[int, bytes, bytes]]:
    """Lit un VariantDictionary en (type, nom, valeur brute), ordre conservé.

    Raises:
        UnsupportedFormatError: version majeure du dictionnaire autre que 1.
        CorruptedDatabaseError: dictionnaire tronqué.
    """
    entries: list[tuple[int, bytes, bytes]] = []
    version, pos = _take(data, 0, 2)
    if version[1] != 1:  # octet de poids fort : version majeure
        raise UnsupportedFormatError("version de VariantDictionary non prise en charge")
    while True:
        kind, pos = _take(data, pos, 1)
        if kind[0] == 0:
            return entries
        name, pos = _take_sized(data, pos)
        value, pos = _take_sized(data, pos)
        entries.append((kind[0], name, value))


def _write_variant(entries: list[tuple[int, bytes, bytes]]) -> bytes:
    """Encode un VariantDictionary (version 1.0)."""
    body = b"".join(
        b"".join([bytes([kind]), _sized(name), _sized(value)])
        for kind, name, value in entries
    )
    return b"\x00\x01" + body + b"\x00"


def _kdf_params(header: dict[int, bytes]) -> dict[bytes, bytes]:
    """Paramètres de la KDF (`$UUID`, `S`, `I`...), valeurs brutes."""
    return {name: value for _, name, value in _read_variant(header[_KDF])}


def _kdf_from_header(header: dict[int, bytes]) -> KdfSettings:
    """Paramètres de la KDF validés, lus dans l'en-tête (mémoire en octets).

    Raises:
        UnsupportedFormatError: fonction de dérivation inconnue.
        CorruptedDatabaseError: paramètre ou sel absent, ou hors bornes.
    """
    params = _kdf_params(header)
    if params.get(b"$UUID") not in KDFS:
        raise UnsupportedFormatError("fonction de dérivation inconnue")
    algorithm = KDFS[params[b"$UUID"]].algorithm
    try:
        if algorithm is KdfAlgorithm.AES_KDF:
            settings = KdfSettings(
                algorithm=algorithm, iterations=int.from_bytes(params[b"R"], "little")
            )
        else:
            settings = KdfSettings(
                algorithm=algorithm,
                iterations=int.from_bytes(params[b"I"], "little"),
                memory_kib=int.from_bytes(params[b"M"], "little") // 1024,
                parallelism=int.from_bytes(params[b"P"], "little"),
                version=int.from_bytes(
                    params.get(b"V", ARGON2_VERSION_13.to_bytes(4, "little")), "little"
                ),
            )
    except (KeyError, ValueError):
        settings = None
    if settings is None or b"S" not in params:  # le sel est requis (aucune KDF sans)
        raise CorruptedDatabaseError(_KDF_INVALID)
    return settings


def _protected_values(tree: ET.Element) -> Iterator[ET.Element]:
    """Valeurs protégées, dans l'ordre du document (celui du flux interne)."""
    return (v for v in tree.iter("Value") if v.get("Protected", "").lower() == "true")


@dataclass(repr=False)
class KdbxFile:
    """Base KDBX 4 décodée ; `repr` par défaut, sans le contenu.

    Attributes:
        version: (majeure, mineure), 4.0 ou 4.1 conservée à l'écriture.
        header: champs d'en-tête externe bruts, hors champ de fin.
        stream_id: flux des valeurs protégées (2 Salsa20, 3 ChaCha20).
        binaries: pièces jointes internes brutes (octet d'indicateurs compris).
        tree: document XML, valeurs protégées en clair.
    """

    version: tuple[int, int]
    header: dict[int, bytes]
    stream_id: int
    binaries: list[bytes]
    tree: ET.Element

    @property
    def cipher(self) -> Cipher:
        """Chiffrement de base, lu dans l'en-tête."""
        return CIPHERS[self.header[_CIPHER]].cipher

    @property
    def kdf(self) -> KdfSettings:
        """Paramètres de dérivation de clé, lus dans l'en-tête."""
        return _kdf_from_header(self.header)

    @classmethod
    def new(cls, cipher: Cipher, kdf: KdfSettings, tree: ET.Element) -> "KdbxFile":
        """Crée une base KDBX 4.0 (gzip, flux ChaCha20) ; graine, IV et sel vides.

        `dump` tire les valeurs aléatoires à chaque écriture.

        Args:
            cipher: chiffrement de base.
            kdf: paramètres de dérivation de clé.
            tree: document XML.

        Returns:
            La base, prête pour `dump`.
        """
        cipher_uuid = next(u for u, c in CIPHERS.items() if c.cipher == cipher)
        kdf_uuid = next(u for u, k in KDFS.items() if k.algorithm == kdf.algorithm)
        params = [(0x42, b"$UUID", kdf_uuid), (0x42, b"S", b"")]
        if kdf.algorithm is KdfAlgorithm.AES_KDF:
            params.append((0x05, b"R", kdf.iterations.to_bytes(8, "little")))
        else:
            params += [
                (0x04, b"P", kdf.parallelism.to_bytes(4, "little")),
                (0x05, b"M", (kdf.memory_kib * 1024).to_bytes(8, "little")),
                (0x05, b"I", kdf.iterations.to_bytes(8, "little")),
                (0x04, b"V", kdf.version.to_bytes(4, "little")),
            ]
        header = {
            _CIPHER: cipher_uuid,
            _COMPRESSION: (1).to_bytes(4, "little"),
            _SEED: b"",
            _IV: b"",
            _KDF: _write_variant(params),
        }
        return cls((4, 0), header, 3, [], tree)


def _check_header(header: dict[int, bytes]) -> None:
    """Refuse chiffrement ou compression non pris en charge ; champs requis.

    Raises:
        UnsupportedFormatError: algorithme refusé ou inconnu.
        CorruptedDatabaseError: champ requis absent ou IV invalide.
    """
    cipher = header.get(_CIPHER, b"")
    if cipher in REFUSED:
        raise UnsupportedFormatError(
            f"chiffrement {REFUSED[cipher]} non pris en charge"
        )
    if cipher not in CIPHERS:
        raise UnsupportedFormatError("chiffrement inconnu")
    if not {_COMPRESSION, _SEED, _IV, _KDF} <= header.keys():
        raise CorruptedDatabaseError("champ d'en-tête absent")
    if len(header[_IV]) != CIPHERS[cipher].iv_size:
        raise CorruptedDatabaseError("IV invalide")
    if int.from_bytes(header[_COMPRESSION], "little") not in {0, 1}:
        raise UnsupportedFormatError("compression inconnue")


def _derive(
    key: bytes, header: dict[int, bytes], kdf: KdfSettings
) -> tuple[bytes, bytes]:
    """Dérive la clé de chiffrement et la base des clés HMAC (SHA-512)."""
    params = _kdf_params(header)
    extra = {n: params[k] for n, k in (("secret", b"K"), ("ad", b"A")) if k in params}
    transformed = KDFS[params[b"$UUID"]].derive(key, params[b"S"], kdf, **extra)
    base = header[_SEED] + transformed
    return hashlib.sha256(base).digest(), hashlib.sha512(base + b"\x01").digest()


def _mac(hmac_base: bytes, index: int, data: bytes) -> bytes:
    """HMAC-SHA256 de `data` avec la clé du bloc `index`."""
    block_key = hashlib.sha512(index.to_bytes(8, "little") + hmac_base).digest()
    return hmac.new(block_key, data, "sha256").digest()


def _block_mac(hmac_base: bytes, index: int, payload: bytes) -> bytes:
    """HMAC d'un bloc de données (indice, taille puis contenu)."""
    return _mac(hmac_base, index, index.to_bytes(8, "little") + _sized(payload))


def _write_block(hmac_base: bytes, index: int, payload: bytes) -> bytes:
    """Encode un bloc de données (HMAC, taille puis contenu)."""
    return _block_mac(hmac_base, index, payload) + _sized(payload)


def _read_blocks(data: bytes, pos: int, hmac_base: bytes) -> bytes:
    """Vérifie le HMAC de chaque bloc puis les concatène (fin : bloc vide).

    Raises:
        CorruptedDatabaseError: bloc tronqué ou altéré.
    """
    blocks: list[bytes] = []
    while True:
        mac, pos = _take(data, pos, 32)
        payload, pos = _take_sized(data, pos)
        if not hmac.compare_digest(_block_mac(hmac_base, len(blocks), payload), mac):
            raise CorruptedDatabaseError("bloc altéré")
        if not payload:
            return b"".join(blocks)
        blocks.append(payload)


def _unprotect(text: str, stream: Callable[[bytes], bytes]) -> str | None:
    """Déchiffre une valeur protégée ; `None` si base64 ou UTF-8 invalide."""
    try:
        return stream(base64.b64decode(text, validate=True)).decode()
    except ValueError:  # binascii.Error et UnicodeDecodeError en dérivent
        return None


def _decrypt_values(tree: ET.Element, stream: Callable[[bytes], bytes]) -> None:
    """Déchiffre en place les valeurs protégées.

    Raises:
        CorruptedDatabaseError: valeur illisible (UUID et clé du champ).
    """
    for value in _protected_values(tree):
        clear = _unprotect(value.text or "", stream)
        if clear is None:
            uuid, field = next(
                (
                    (e.findtext("UUID", ""), s.findtext("Key", ""))
                    for e in tree.iter("Entry")
                    for s in e.findall("String")
                    if s.find("Value") is value
                ),
                ("", ""),
            )
            # Levée hors de `except` : ni cause ni contexte ne portent d'octets
            raise CorruptedDatabaseError(
                f"valeur protégée illisible (entrée {uuid}, champ {field})"
            ) from None
        value.text = clear


def _read_inner(plain: bytes) -> tuple[int, bytes, list[bytes], bytes]:
    """Lit l'en-tête interne : (flux, clé de flux, pièces jointes, XML).

    Raises:
        UnsupportedFormatError: champ interne inconnu.
        CorruptedDatabaseError: flux ou clé de flux absent.
    """
    fields, pos = _read_fields(plain, 0)
    if any(i not in {_STREAM_ID, _STREAM_KEY, _BINARY} for i, _ in fields):
        raise UnsupportedFormatError("champ d'en-tête interne inconnu")
    single = dict(fields)
    if not {_STREAM_ID, _STREAM_KEY} <= single.keys():
        raise CorruptedDatabaseError("en-tête interne incomplet")
    binaries = [v for i, v in fields if i == _BINARY]
    stream_id = int.from_bytes(single[_STREAM_ID], "little")
    return stream_id, single[_STREAM_KEY], binaries, plain[pos:]


def _read_header(data: bytes) -> tuple[tuple[int, int], dict[int, bytes], int]:
    """Lit signature, version et champs d'en-tête ; refuse KDB et KDBX 3.

    Returns:
        (majeure, mineure), champs bruts, position de fin de l'en-tête.

    Raises:
        UnsupportedFormatError: KDB 1.x ou KDBX 3.
        CorruptedDatabaseError: signature absente ou en-tête tronqué.
    """
    signature, pos = _take(data, 0, 8)
    if signature == _SIGNATURE_KDB:
        raise UnsupportedFormatError("format KDB 1.x non pris en charge")
    if signature != _SIGNATURE:
        raise CorruptedDatabaseError("signature KeePass absente")
    raw, pos = _take(data, pos, 4)
    minor, major = (int.from_bytes(raw[i : i + 2], "little") for i in (0, 2))
    if major != _MAJOR:
        raise UnsupportedFormatError(f"format KDBX {major} non pris en charge")
    fields, end = _read_fields(data, pos)
    return (major, minor), dict(fields), end


def load(data: bytes, key: bytes) -> KdbxFile:
    """Décode une base KDBX 4 (4.0 ou 4.1).

    Ordre : signature et version, en-tête, algorithmes, puis seulement la
    dérivation de clé ; HMAC d'en-tête puis de chaque bloc avant déchiffrement.

    Args:
        data: contenu du fichier.
        key: clé composite (`composite_key`).

    Returns:
        La base, valeurs protégées en clair.

    Raises:
        UnsupportedFormatError: KDB, KDBX 3, algorithme non pris en charge.
        CredentialsError: HMAC d'en-tête faux (identifiants incorrects).
        CorruptedDatabaseError: base tronquée, altérée ou illisible.
    """
    version, header, end = _read_header(data)
    _check_header(header)
    kdf = _kdf_from_header(header)
    checks, pos = _take(data, end, 64)
    header_bytes = data[:end]
    if hashlib.sha256(header_bytes).digest() != checks[:32]:
        raise CorruptedDatabaseError("en-tête altéré")
    try:
        cipher_key, hmac_base = _derive(key, header, kdf)
    except (ValueError, HashingError):  # sel hors tailles admises (AES ou Argon2)
        raise CorruptedDatabaseError(_KDF_INVALID) from None
    if not hmac.compare_digest(_mac(hmac_base, _HEADER_MAC, header_bytes), checks[32:]):
        raise CredentialsError("identifiants incorrects ou en-tête altéré")
    ciphertext = _read_blocks(data, pos, hmac_base)
    try:
        plain = CIPHERS[header[_CIPHER]].decrypt(cipher_key, header[_IV], ciphertext)
        if int.from_bytes(header[_COMPRESSION], "little"):
            plain = zlib.decompress(plain, wbits=31)
    except (ValueError, zlib.error):  # rembourrage AES invalide, gzip invalide
        raise CorruptedDatabaseError("contenu illisible") from None
    stream_id, stream_key, binaries, xml = _read_inner(plain)
    if stream_id not in STREAMS:
        raise UnsupportedFormatError("flux de valeurs protégées inconnu")
    try:
        tree = parse_xml(xml)
    except ET.ParseError:
        raise CorruptedDatabaseError("XML interne illisible") from None
    _decrypt_values(tree, STREAMS[stream_id](stream_key))
    return KdbxFile(version, header, stream_id, binaries, tree)


def _pack(header: dict[int, bytes], version: tuple[int, int]) -> bytes:
    """Sérialise signature, version et champs de l'en-tête externe."""
    major, minor = version
    fields = b"".join(_write_field(i, v) for i, v in header.items())
    return (
        _SIGNATURE
        + minor.to_bytes(2, "little")
        + major.to_bytes(2, "little")
        + fields
        + _write_field(0, b"\r\n\r\n")
    )


def dump(kdbx: KdbxFile, key: bytes) -> bytes:
    """Encode une base en KDBX 4, sur une copie de l'arbre.

    Graine, IV, sel de la KDF et clé du flux interne sont tirés par
    `secrets.token_bytes` à chaque appel (jamais de nonce réutilisé) ; le reste de
    l'en-tête, la version et les pièces jointes sont réécrits à l'identique.

    Args:
        kdbx: base à écrire (valeurs protégées en clair).
        key: clé composite (`composite_key`).

    Returns:
        Le contenu du fichier.
    """
    spec = CIPHERS[kdbx.header[_CIPHER]]
    params = [
        (kind, name, secrets.token_bytes(_SALT_SIZE) if name == b"S" else value)
        for kind, name, value in _read_variant(kdbx.header[_KDF])
    ]
    header = {
        **kdbx.header,
        _SEED: secrets.token_bytes(_SALT_SIZE),
        _IV: secrets.token_bytes(spec.iv_size),
        _KDF: _write_variant(params),
    }
    stream_key = secrets.token_bytes(_STREAM_KEY_SIZE)
    stream = STREAMS[kdbx.stream_id](stream_key)
    tree = copy.deepcopy(kdbx.tree)
    for value in _protected_values(tree):
        value.text = base64.b64encode(stream((value.text or "").encode())).decode()
    plain = b"".join(
        [
            _write_field(_STREAM_ID, kdbx.stream_id.to_bytes(4, "little")),
            _write_field(_STREAM_KEY, stream_key),
            *(_write_field(_BINARY, b) for b in kdbx.binaries),
            _write_field(0, b""),
            ET.tostring(tree, encoding="utf-8", xml_declaration=True),
        ]
    )
    if int.from_bytes(header[_COMPRESSION], "little"):
        plain = gzip.compress(plain, mtime=0)
    cipher_key, hmac_base = _derive(key, header, kdbx.kdf)
    packed = _pack(header, kdbx.version)
    # Un seul bloc de données, puis le bloc vide de fin
    blocks = (spec.encrypt(cipher_key, header[_IV], plain), b"")
    return b"".join(
        [
            packed,
            hashlib.sha256(packed).digest(),
            _mac(hmac_base, _HEADER_MAC, packed),
            *(_write_block(hmac_base, i, b) for i, b in enumerate(blocks)),
        ]
    )
