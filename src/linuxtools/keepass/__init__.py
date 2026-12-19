"""Lecture et écriture des bases KeePass KDBX 4 (extra ``keepass``).

Les ``TypedDict`` des signatures publiques (``EntryFields``, ``EntryUpdate``,
``EntryCriteria``, ``GroupFields``, ``GroupUpdate``, ``GroupCriteria``,
``CreateOptions``) sont exportés pour typer les appelants.
"""

try:
    # Sonde des seules dépendances externes de l'extra : un import interne en
    # échec ne doit pas être présenté comme un extra manquant.
    import argon2  # noqa: F401 - sonde de présence de l'extra
    import Cryptodome  # noqa: F401 - sonde de présence de l'extra
except ModuleNotFoundError as exc:
    msg = (
        f"Le module « {exc.name} » est absent : l'extra « keepass » est requis. "
        "Venv : pip install 'linuxtools[keepass]' ; commande installée par "
        'uv tool : uv tool install --force "linuxtools[keepass] @ '
        'git+https://git.ricfasohel.fr/fred/linuxtools.git@vX.Y.Z"'
    )
    raise ModuleNotFoundError(msg, name=exc.name) from exc

from linuxtools.keepass._crypto import Cipher, KdfAlgorithm, KdfSettings
from linuxtools.keepass._nodes import (
    AutoType,
    Entry,
    EntryCriteria,
    EntryFields,
    EntryUpdate,
    Group,
    GroupCriteria,
    GroupFields,
    GroupUpdate,
)
from linuxtools.keepass.database import CreateOptions, Database
from linuxtools.keepass.exceptions import (
    CorruptedDatabaseError,
    CredentialsError,
    KeePassError,
    UnsupportedFormatError,
)

__all__ = [
    "AutoType",
    "Cipher",
    "CorruptedDatabaseError",
    "CreateOptions",
    "CredentialsError",
    "Database",
    "Entry",
    "EntryCriteria",
    "EntryFields",
    "EntryUpdate",
    "Group",
    "GroupCriteria",
    "GroupFields",
    "GroupUpdate",
    "KdfAlgorithm",
    "KdfSettings",
    "KeePassError",
    "UnsupportedFormatError",
]
