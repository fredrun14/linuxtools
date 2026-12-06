"""Codec KDBX 4 : XML sûr, clé composite, lecture et écriture."""

import base64
import hashlib
import xml.etree.ElementTree as ET

from linuxtools.keepass.exceptions import CorruptedDatabaseError, CredentialsError

_KEY_SIZE = 32


class _RefusingTarget(ET.TreeBuilder):
    """Constructeur d'arbre qui refuse toute déclaration DOCTYPE."""

    def doctype(self, *_: str | None) -> None:
        """Refuse la DTD (entités internes, externes, bombes d'entités).

        Raises:
            CorruptedDatabaseError: toujours.
        """
        raise CorruptedDatabaseError("XML refusé : DTD non autorisée")


def parse_xml(data: bytes) -> ET.Element:
    """Analyse un XML non fiable : DTD refusée, commentaires conservés.

    Seul point d'entrée XML du module.

    Args:
        data: octets du document XML.

    Returns:
        L'élément racine, commentaires compris.

    Raises:
        CorruptedDatabaseError: le document déclare une DTD.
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
        return None  # XML mal formé : fichier quelconque, haché tel quel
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
