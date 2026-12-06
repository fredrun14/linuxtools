"""Lecture et écriture des bases KeePass KDBX 4 (extra ``keepass``)."""

try:
    import argon2  # noqa: F401 - sonde de présence de l'extra
    import Cryptodome  # noqa: F401 - sonde de présence de l'extra

    from linuxtools.keepass._crypto import Cipher, KdfAlgorithm, KdfSettings
    from linuxtools.keepass._nodes import AutoType, Entry, Group
    from linuxtools.keepass.database import Database
    from linuxtools.keepass.exceptions import (
        CorruptedDatabaseError,
        CredentialsError,
        KeePassError,
        UnsupportedFormatError,
    )
except ModuleNotFoundError as exc:
    msg = (
        f"Le module « {exc.name} » est absent : "
        "installer avec : pip install 'linuxtools[keepass]'"
    )
    raise ModuleNotFoundError(msg, name=exc.name) from exc

__all__ = [
    "AutoType",
    "Cipher",
    "CorruptedDatabaseError",
    "CredentialsError",
    "Database",
    "Entry",
    "Group",
    "KdfAlgorithm",
    "KdfSettings",
    "KeePassError",
    "UnsupportedFormatError",
]
