"""Exceptions du module pki."""

from linuxtools.errors.exceptions import ApplicationError


class PkiError(ApplicationError):
    """Exception de base des erreurs du module pki."""


class AuthorityError(PkiError):
    """Autorité attendue absente, illisible ou qui n'est pas une CA."""


class FetchError(PkiError):
    """Aucun certificat obtenu du service interrogé."""


class SlotError(PkiError):
    """Emplacement refusé, ou dépôt impossible."""


class SlotBusyError(SlotError):
    """Une autre opération est en cours sur cet emplacement."""


class TokenError(PkiError):
    """Jeton d'enrôlement absent, mal protégé, mal formé ou pour un autre usage."""


class StepError(PkiError):
    """``step`` a échoué, n'a pas répondu, ou n'a rien rendu d'exploitable."""


class ConfigError(PkiError):
    """Configuration d'un composant illisible, mal protégée ou invalide."""
