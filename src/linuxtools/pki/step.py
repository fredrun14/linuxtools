"""Échanges avec une CA privée par l'outil ``step``."""

import base64
import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from linuxtools.pki.certificate import _dns_name, _printable
from linuxtools.pki.exceptions import TokenError

_MAX_TOKEN_BYTES = 8 * 1024
# Trois parties en base64url : en-tête, charge, signature.
_JWT = re.compile(r"[A-Za-z0-9_-]+\.([A-Za-z0-9_-]+)\.[A-Za-z0-9_-]+")
_SHA256_HEX = re.compile(r"[0-9a-fA-F]{64}")
_UNREADABLE = "jeton illisible : ce n'est pas un jeton d'enrôlement de step"


@dataclass(frozen=True)
class Token:
    """Jeton d'enrôlement, à usage unique ; sa valeur ne s'affiche jamais.

    Sa signature n'est pas vérifiée : seule la CA le peut.
    """

    name: str
    root_sha256: str
    value: str = field(repr=False)

    @classmethod
    def load(cls, path: Path, name: str) -> Self:
        """Lit un jeton dans un fichier que nul autre compte ne peut lire.

        Raises:
            TokenError: Fichier absent ou trop ouvert, ou jeton refusé par ``parse``.
            ValueError: Nom vide, joker ou mal formé.
        """
        try:
            content = _read_private(path)
        except OSError as exc:
            msg = f"{path} : lecture impossible ({exc.strerror})"
            raise TokenError(msg) from exc
        # « replace » : un octet hors ASCII est refusé par ``parse``, sans
        # ``UnicodeDecodeError``, qui garderait le contenu du fichier.
        return cls.parse(content.decode("ascii", errors="replace"), name)

    @classmethod
    def parse(cls, text: str, name: str) -> Self:
        """Vérifie la forme d'un jeton et le nom qu'il autorise.

        Raises:
            TokenError: Jeton vide, mal formé, ou prévu pour un autre nom.
            ValueError: Nom vide, joker ou mal formé.
        """
        name = _dns_name(name)
        value = text.strip()
        if len(value) > _MAX_TOKEN_BYTES:
            msg = f"jeton trop gros ({_MAX_TOKEN_BYTES} octets au plus)"
            raise TokenError(msg)
        shape = _JWT.fullmatch(value)
        claims = _claims(shape[1]) if shape else None
        # Levé hors de tout ``except`` : les erreurs de décodage gardent le
        # contenu du jeton, qui resterait dans ``__context__``.
        if claims is None:
            raise TokenError(_UNREADABLE)
        subject, names = claims.get("sub"), claims.get("sans")
        # Exactement ce nom : un jeton à deux noms donne un certificat à deux noms.
        if subject != name or names != [name]:
            found = _printable(f"sub {subject!r}, sans {names!r}")
            msg = f"jeton prévu pour un autre usage : attendu {name}, trouvé {found}"
            raise TokenError(msg)
        root_sha256 = claims.get("sha")
        if not isinstance(root_sha256, str) or not _SHA256_HEX.fullmatch(root_sha256):
            msg = "jeton sans empreinte de racine : identité de la CA invérifiable"
            raise TokenError(msg)
        return cls(name, root_sha256.lower(), value)


def _read_private(path: Path) -> bytes:
    """Lit un fichier ordinaire, à soi ou à root, fermé aux autres comptes."""
    # ``O_NONBLOCK`` : l'ouverture d'un tube n'attend pas d'écrivain.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            msg = f"{path} : pas un fichier ordinaire"
            raise TokenError(msg)
        if info.st_uid not in (0, os.geteuid()):
            msg = f"{path} : appartient à un autre compte"
            raise TokenError(msg)
        if info.st_mode & 0o077:
            msg = f"{path} : fichier ouvert au groupe ou aux autres (attendu 0600)"
            raise TokenError(msg)
        with os.fdopen(fd, "rb", closefd=False) as file:
            content = file.read(_MAX_TOKEN_BYTES + 1)
    finally:
        os.close(fd)
    if len(content) > _MAX_TOKEN_BYTES:
        msg = f"{path} : fichier trop gros ({_MAX_TOKEN_BYTES} octets au plus)"
        raise TokenError(msg)
    return content


def _claims(payload: str) -> dict[str, object] | None:
    """Charge d'un jeton ; None si elle n'est pas un objet JSON lisible."""
    padding = "=" * (-len(payload) % 4)
    try:
        claims: object = json.loads(base64.urlsafe_b64decode(payload + padding))
    except (ValueError, RecursionError):
        return None
    return claims if isinstance(claims, dict) else None
