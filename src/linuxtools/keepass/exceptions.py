"""Exceptions du module keepass."""

from linuxtools.errors.exceptions import ApplicationError


class KeePassError(ApplicationError):
    """Exception de base des erreurs du module keepass."""


class CredentialsError(KeePassError):
    """Mot de passe ou fichier-clé incorrect."""


class CorruptedDatabaseError(KeePassError):
    """Base corrompue, tronquée ou altérée."""


class UnsupportedFormatError(KeePassError):
    """Format, version ou algorithme que le module ne prend pas en charge."""
