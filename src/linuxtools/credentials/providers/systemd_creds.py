"""Provider de credentials depuis le dossier des secrets de systemd.

Ce module fournit SystemdCredentialProvider qui lit, en lecture seule,
les secrets déposés par systemd (``LoadCredential=`` et
``LoadCredentialEncrypted=``) dans ``$CREDENTIALS_DIRECTORY``.
"""

import os
from pathlib import Path

from linuxtools.credentials.base import CredentialProvider
from linuxtools.logging.base import Logger

_CREDENTIALS_ENV = "CREDENTIALS_DIRECTORY"


def _is_plain_name(name: str) -> bool:
    """Indique si ``name`` est un simple nom de fichier.

    Refuse le nom vide, ``.``, ``..``, tout séparateur de chemin et l'octet nul.

    Args:
        name: Nom de secret demandé (déjà en minuscules).

    Returns:
        True si le nom ne peut désigner qu'un fichier du dossier courant.
    """
    return name not in {"", ".", ".."} and name == Path(name).name and "\0" not in name


class SystemdCredentialProvider(CredentialProvider):
    """Lit les secrets déposés par systemd dans ``$CREDENTIALS_DIRECTORY``.

    Le nom du fichier est la clé demandée en minuscules ; ``service`` est
    ignoré (le dossier est déjà propre au service systemd). Lecture seule.

    Attributes:
        _logger: Logger optionnel.
    """

    def __init__(self, logger: Logger | None = None) -> None:
        """Initialise le provider.

        Args:
            logger: Logger optionnel (injection de dépendance).
        """
        self._logger = logger

    def _directory(self) -> Path | None:
        """Résout le dossier des secrets, relu à chaque appel.

        La valeur de la variable n'est pas fiable : elle doit être un chemin
        absolu vers un dossier lisible.

        Returns:
            Le dossier, ou None s'il est absent ou inutilisable.
        """
        raw = os.environ.get(_CREDENTIALS_ENV)
        if not raw:
            return None
        path = Path(raw)
        if not path.is_absolute() or not path.is_dir():
            return None
        if not os.access(path, os.R_OK | os.X_OK):
            return None
        return path

    def _refuse(self, key: str) -> None:
        """Journalise le refus d'un nom, sans jamais citer de valeur.

        Args:
            key: Nom demandé, cité entre ``repr``.
        """
        if self._logger is not None:
            self._logger.log_warning(
                f"Nom de secret refusé (hors du dossier des secrets) : {key!r}"
            )

    def get(self, service: str, key: str) -> str | None:
        """Lit ``$CREDENTIALS_DIRECTORY/<key en minuscules>``.

        Args:
            service: Non utilisé (contrat de l'interface).
            key: Nom du secret ; ``BORG_PASSPHRASE`` lit ``borg_passphrase``.

        Returns:
            Contenu du fichier, ou None s'il est absent, vide, ou si le nom est
            refusé (hors dossier) ou le provider indisponible.
        """
        del service  # contrat de l'ABC, non utilisé ici
        directory = self._directory()
        if directory is None:
            return None
        name = key.lower()
        if not _is_plain_name(name):
            self._refuse(key)
            return None
        path = (directory / name).resolve()
        if not path.is_relative_to(directory.resolve()):
            self._refuse(key)
            return None
        try:
            value = path.read_bytes().decode("utf-8")
        except FileNotFoundError:
            return None
        return value or None

    def is_available(self) -> bool:
        """Indique si le dossier des secrets de systemd est utilisable.

        Returns:
            True si ``$CREDENTIALS_DIRECTORY`` est un chemin absolu vers un
            dossier lisible.
        """
        return self._directory() is not None

    @property
    def source_name(self) -> str:
        """Nom court de la source.

        Returns:
            "systemd-creds"
        """
        return "systemd-creds"
