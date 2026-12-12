"""Exceptions de `linuxtools.keepassxc`."""

from linuxtools.errors.exceptions import ApplicationError


class KeePassXCError(ApplicationError):
    """Erreur de configuration, de base dédiée, de secret ou de presse-papiers."""


class EntryNotFoundError(KeePassXCError):
    """Aucune entrée ne correspond à la requête."""


class AmbiguousEntryError(KeePassXCError):
    """Plusieurs entrées correspondent à la requête.

    Attributes:
        paths: Chemins ``dossier/…/libellé`` des entrées trouvées.
    """

    def __init__(self, message: str, paths: tuple[str, ...]) -> None:
        """Initialise l'erreur.

        Args:
            message: Message d'erreur.
            paths: Chemins des entrées trouvées.
        """
        super().__init__(message)
        self.paths = paths


class EntryExistsError(KeePassXCError):
    """Une entrée de même libellé existe déjà dans le dossier."""


class DatabaseChangedError(KeePassXCError):
    """Le fichier de la base a été modifié depuis sa lecture."""
