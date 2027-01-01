"""Client d'une base KeePassXC dédiée aux scripts (extra ``keepass``)."""

import contextlib
import errno
import os
import re
import secrets
import stat
import string
import subprocess
import sysconfig
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from linuxtools.filesystem import write_bytes_atomic
from linuxtools.keepass import Database, Entry, EntryCriteria, Group
from linuxtools.keepassxc.config import DELAY_RANGE, KeePassXCConfig
from linuxtools.keepassxc.exceptions import (
    AmbiguousEntryError,
    DatabaseChangedError,
    EntryExistsError,
    EntryNotFoundError,
    KeePassXCError,
)
from linuxtools.keepassxc.models import (
    EntryQuery,
    EntryView,
    NewEntry,
    _check_names,
)
from linuxtools.logging.base import Logger
from linuxtools.logging.console_logger import ConsoleLogger

# Mot de la description qui désigne la base dédiée (F-18) : sans lui, refus.
SCRIPTS_DB_MARKER = "linuxtools-keepassxc:scripts"
# Attribut `custom` qui destine une entrée à `ssh-add` (F-31) : sans lui, refus.
SSH_KEY_ATTRIBUTE, SSH_KEY_KIND = "linuxtools:kind", "ssh-key"

# Préfixe des attributs réservés à la bibliothèque : jamais écrits par l'appelant
_RESERVED_PREFIX = "linuxtools:"

# Seam de processus : même signature que `subprocess.run` (faux dans les tests)
Spawn = Callable[..., subprocess.CompletedProcess[Any]]

_COMMAND_NOT_FOUND = 127  # convention shell
# En-tête d'une clé privée PEM ou OpenSSH (exclut clé publique et certificat)
_SSH_PRIVATE_KEY = re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----\n")
# Pièce jointe des réglages de l'agent SSH de KeePassXC (KeeAgentSettings.cpp)
_KEEAGENT_SETTINGS = "KeeAgent.settings"
# Aide installée avec le paquet (entry point) ; lit la phrase dans un tube hérité
_ASKPASS = "linuxtools-keepassxc-askpass"
# Phrase secrète transmise à ssh-add, au plus : OpenSSH (readpass.c) lit 1023
# octets de la sortie de l'aide et tronquerait le reste sans le dire
ASKPASS_MAX_BYTES = 1023
_OPEN_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_GROUP_OTHER_BITS = 0o077
_ALPHABET = string.ascii_letters + string.digits
_KEY_FILE_BYTES = 32
_PASSWORD_LENGTH = 32


def _create_exclusive(path: Path, data: bytes, created: list[Path]) -> None:
    """Écrit un fichier neuf en `0600`, sans jamais écraser ni suivre de lien.

    Args:
        path: fichier à créer ; son dossier parent doit exister.
        data: contenu complet.
        created: ajoute `path` dès le lien posé, avant le reste du ménage.

    Raises:
        KeePassXCError: chemin existant (fichier, lien, lien cassé), dossier
            parent absent, ou système de fichiers sans liens physiques.
    """
    # Création exclusive (ADR création exclusive) : temporaire 0600 du
    # dossier, puis `os.link`, qui échoue (EEXIST) sur toute entrée, lien
    # cassé compris, sans le suivre, même posée pendant la dérivation.
    try:
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    except (FileNotFoundError, NotADirectoryError) as exc:
        msg = f"{path.parent} : dossier parent absent"
        raise KeePassXCError(msg) from exc
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.link(temp, path)
        created.append(path)  # le lien est le point de validation
    except FileExistsError as exc:
        msg = f"{path} : existe déjà, création refusée"
        raise KeePassXCError(msg) from exc
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP):
            raise
        msg = (
            f"{path.parent} : liens physiques non pris en charge, "
            "création exclusive impossible"
        )
        raise KeePassXCError(msg) from None
    finally:
        temp.unlink(missing_ok=True)
    # Durabilité de l'entrée de dossier (comme `write_bytes_atomic`)
    dir_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _generate_password(length: int) -> str:
    """Tire un mot de passe aléatoire de `length` caractères de `_ALPHABET`."""
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def _read_file(path: Path, *, private: bool) -> bytes:
    """Lit un fichier par descripteur, sans suivre de lien symbolique.

    Args:
        path: fichier à lire.
        private: exige un propriétaire = euid et aucun droit groupe/autres
            (fichier-clé, mot de passe).

    Returns:
        Le contenu du fichier.

    Raises:
        KeePassXCError: lecture impossible, lien, fichier non régulier ou trop
            ouvert (le message cite le chemin, jamais le contenu).
    """
    try:
        with os.fdopen(os.open(path, _OPEN_FLAGS), "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode):
                msg = f"{path} : fichier régulier attendu"
                raise KeePassXCError(msg)
            if private and (
                info.st_uid != os.geteuid() or info.st_mode & _GROUP_OTHER_BITS
            ):
                msg = f"{path} : propriétaire et droits 0600 exigés"
                raise KeePassXCError(msg)
            return file.read()
    except OSError as exc:
        reason = (
            "lien symbolique refusé"
            if exc.errno == errno.ELOOP
            else "lecture impossible"
        )
        msg = f"{path} : {reason}"
        raise KeePassXCError(msg) from exc


def ssh_key_attachments(path: Path) -> dict[str, bytes]:
    """Pièces jointes d'une clé SSH, au format de l'agent SSH de KeePassXC.

    Args:
        path: fichier de la clé privée (propriétaire = euid, droits 0600, sans
            lien symbolique).

    Returns:
        ``{path.name: clé, "KeeAgent.settings": réglages XML}`` : clé proposée à
        l'agent sur demande, retirée à la fermeture de la base.

    Raises:
        KeePassXCError: fichier nommé ``KeeAgent.settings``, refusé, ou sans
            en-tête de clé privée PEM ou OpenSSH (le message cite le chemin,
            jamais le contenu).
    """
    if path.name == _KEEAGENT_SETTINGS:
        msg = f"{_KEEAGENT_SETTINGS} : nom réservé aux réglages, clé refusée"
        raise KeePassXCError(msg)
    key = _read_file(path, private=True)
    if not _SSH_PRIVATE_KEY.match(key):
        msg = f"{path} : clé privée PEM ou OpenSSH attendue"
        raise KeePassXCError(msg)
    settings = ET.Element(
        "EntrySettings",
        {
            "xmlns:xsd": "http://www.w3.org/2001/XMLSchema",
            "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
        },
    )
    # Éléments et ordre de KeeAgentSettings::toXml (KeePassXC 2.8.0)
    for tag, text in (
        ("AllowUseOfSshKey", "true"),
        ("AddAtDatabaseOpen", "false"),
        ("RemoveAtDatabaseClose", "true"),
        ("UseConfirmConstraintWhenAdding", "false"),
        ("UseLifetimeConstraintWhenAdding", "false"),
        ("LifetimeConstraintDuration", "600"),
    ):
        ET.SubElement(settings, tag).text = text
    location = ET.SubElement(settings, "Location")
    for tag, text in (
        ("SelectedType", "attachment"),
        ("AttachmentName", path.name),  # échappé par ET
        ("SaveAttachmentToTempFile", "false"),
        ("FileName", ""),
    ):
        ET.SubElement(location, tag).text = text
    xml = ET.tostring(settings, encoding="utf-8", xml_declaration=True)
    return {path.name: key, _KEEAGENT_SETTINGS: xml}


def _credentials(
    config: KeePassXCConfig, password: str | None
) -> tuple[str | None, bytes | None]:
    """Lit le mot de passe et le fichier-clé avec les contrôles de l'ouverture.

    Args:
        config: réglages (`password_file`, `key_file`).
        password: mot de passe de l'appelant ; à défaut, `config.password_file`.

    Returns:
        Le mot de passe (ou `None`) et le contenu du fichier-clé (ou `None`).

    Raises:
        KeePassXCError: fichier illisible ou non conforme, mot de passe vide
            ou non UTF-8 (le message ne cite jamais le contenu).
    """
    source = "mot de passe fourni"
    if password is None and config.password_file is not None:
        source = str(config.password_file)
        raw = _read_file(config.password_file, private=True)
        # Refus traité hors du bloc : aucun contexte ne garde le contenu
        with contextlib.suppress(UnicodeDecodeError):
            password = raw.decode("utf-8").rstrip("\r\n")
        if password is None:
            msg = f"{source} : mot de passe illisible (UTF-8 attendu)"
            raise KeePassXCError(msg)
    if password == "":
        msg = f"{source} : mot de passe vide"
        raise KeePassXCError(msg)
    keyfile = (
        None if config.key_file is None else _read_file(config.key_file, private=True)
    )
    return password, keyfile


class KeePassXC:
    """Accès à une base dédiée aux scripts (marqueur obligatoire).

    Chaque appel relit la base : le client ne garde aucun état.
    """

    def __init__(
        self,
        config: KeePassXCConfig,
        logger: Logger | None = None,
        *,
        password: str | None = None,
        spawn: Spawn = subprocess.run,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Prépare le client (aucune lecture avant le premier appel).

        Args:
            config: réglages validés (`load_config`).
            logger: journal (chemins d'entrée et noms seuls, jamais un secret) ;
                par défaut `ConsoleLogger`, qui écrit sur stdout : la CLI
                injecte un `StderrLogger` pour garder stdout au secret.
            password: mot de passe de la base ; à défaut, lu dans
                `config.password_file`.
            spawn: lanceur de processus (`subprocess.run` par défaut).
            sleep: attente (`time.sleep` par défaut).
        """
        self._config = config
        self._spawn = spawn
        self._sleep = sleep
        self._logger = logger or ConsoleLogger()
        self._password = password

    @classmethod
    def create(
        cls,
        config: KeePassXCConfig,
        logger: Logger | None = None,
        *,
        password: str | None = None,
        generate_key_file: bool = False,
        generate_password: bool = False,
    ) -> None:
        """Crée la base dédiée vide, avec son marqueur, en `0600` (avenants 7 et 11).

        Sans option, aucun secret n'est généré (avenant 7). Avec
        `generate_key_file` (resp. `generate_password`), le fichier
        `config.key_file` (resp. `config.password_file`) est d'abord **créé** :
        32 octets aléatoires (resp. un mot de passe de 32 caractères et un saut
        de ligne), en `0600`, sans jamais écraser. Si la création de la base
        échoue ensuite, les fichiers générés par cet appel sont retirés (sauf si
        la base est déjà liée : le lien est le point de validation) ; un fichier
        préexistant ne l'est jamais. Le dossier parent n'est jamais créé.

        Args:
            config: réglages ; `config.database` est le chemin à créer.
            logger: journal (les chemins seuls, jamais un secret).
            password: mot de passe de la base ; à défaut, `config.password_file`.
            generate_key_file: générer `config.key_file`.
            generate_password: générer `config.password_file`.

        Raises:
            KeePassXCError: chemin existant (base, fichier-clé ou mot de passe),
                dossier parent absent, liens physiques non pris en charge,
                identifiants absents ou non conformes, génération demandée sans
                `key_file` (resp. `password_file`) configuré, ou avec `password=`.
        """
        key_file, password_file = config.key_file, config.password_file
        if generate_key_file and key_file is None:
            msg = "key_file non configuré : génération impossible"
            raise KeePassXCError(msg)
        if generate_password and (password_file is None or password is not None):
            msg = (
                "password_file non configuré ou mot de passe fourni : "
                "génération impossible"
            )
            raise KeePassXCError(msg)
        logger = logger or ConsoleLogger()
        created: list[Path] = []
        try:
            # Un fichier entre dans `created` dès son lien posé (`_create_exclusive`) :
            # un préexistant (refusé par le lien) n'est jamais retiré.
            if generate_key_file and key_file is not None:
                _create_exclusive(
                    key_file, secrets.token_bytes(_KEY_FILE_BYTES), created
                )
                logger.log_info(f"Fichier-clé créé : {key_file}")
            if generate_password and password_file is not None:
                mot_de_passe = _generate_password(_PASSWORD_LENGTH)
                _create_exclusive(password_file, f"{mot_de_passe}\n".encode(), created)
                logger.log_info(f"Mot de passe créé : {password_file}")
            secret, keyfile = _credentials(config, password)
            database = Database.create(
                password=secret, keyfile=keyfile, name="Scripts", logger=logger
            )
            database.description = SCRIPTS_DB_MARKER
            _create_exclusive(config.database, database.to_bytes(), created)
        except BaseException:
            # Base liée : elle est valide, on ne retire rien. Sinon on retire les
            # fichiers générés ; une erreur de retrait ne masque pas l'origine.
            if config.database not in created:
                for fichier in created:
                    try:
                        fichier.unlink(missing_ok=True)
                    except OSError:
                        logger.log_error(f"Retrait impossible : {fichier}")
                    else:
                        logger.log_warning(f"Fichier retiré après échec : {fichier}")
            raise
        logger.log_info(f"Base créée : {config.database}")

    def _open(self) -> tuple[Database, bytes, Path]:
        """Ouvre la base et vérifie le marqueur avant toute recherche ou écriture.

        Returns:
            La base, ses octets d'origine (garde F-16) et son chemin.

        Raises:
            KeePassXCError: fichier illisible ou non conforme, mot de passe vide
                ou non UTF-8, marqueur absent.
            KeePassError: identifiants faux, base corrompue ou KDBX 3 (propagée).
        """
        config = self._config
        password, keyfile = _credentials(config, self._password)
        original = _read_file(config.database, private=False)
        database = Database.from_bytes(
            original, password=password, keyfile=keyfile, logger=self._logger
        )
        if SCRIPTS_DB_MARKER not in database.description.split():
            msg = (
                f"{config.database} : base non dédiée aux scripts ; poser "
                f"« {SCRIPTS_DB_MARKER} » dans sa description"
            )
            raise KeePassXCError(msg)
        return database, original, config.database

    @staticmethod
    def _find(database: Database, query: EntryQuery) -> Entry:
        """Désigne l'unique entrée qui répond à la requête (échec fermé).

        Le mot est cherché entier et sans casse dans le titre ; les attributs
        sont comparés à l'égalité exacte ; la corbeille est exclue.

        Args:
            database: base ouverte.
            query: critères (au moins un, garanti par `EntryQuery`).

        Returns:
            L'entrée trouvée.

        Raises:
            EntryNotFoundError: aucune correspondance.
            AmbiguousEntryError: plusieurs correspondances (chemins cités).
        """
        criteria: EntryCriteria = {}
        if query.word is not None:
            criteria["title"] = re.compile(
                rf"(?<!\w){re.escape(query.word)}(?!\w)", re.IGNORECASE
            )
        if query.attributes:
            criteria["custom"] = query.attributes
        found = database.root.find_entries(**criteria)
        if not found:
            msg = "aucune entrée ne correspond à la requête"
            raise EntryNotFoundError(msg)
        if len(found) > 1:
            paths = tuple("/".join(entry.path) for entry in found)
            msg = f"plusieurs entrées correspondent : {', '.join(paths)}"
            raise AmbiguousEntryError(msg, paths)
        return found[0]

    def get_secret(self, query: EntryQuery) -> str:
        """Rend le mot de passe de l'entrée désignée.

        Args:
            query: mot entier du titre et/ou attributs.

        Returns:
            Le secret (jamais journalisé).

        Raises:
            EntryNotFoundError: aucune correspondance.
            AmbiguousEntryError: plusieurs correspondances.
            KeePassXCError: base non conforme, ou secret de l'entrée vide.
        """
        database, _, _ = self._open()
        entry = self._find(database, query)
        if not entry.password:
            msg = f"secret vide : {'/'.join(entry.path)}"
            raise KeePassXCError(msg)
        return entry.password

    @staticmethod
    def _clear_attributes(entry: Entry) -> dict[str, str]:
        """Champs personnalisés de l'entrée, sans les champs protégés."""
        protected = entry.protected_properties
        return {
            name: value
            for name, value in entry.custom_properties.items()
            if name not in protected
        }

    def list_attributes(self, attributes: Mapping[str, str]) -> tuple[EntryView, ...]:
        """Rend les entrées dont les attributs sont égaux à ceux demandés.

        La corbeille est exclue. Un attribut protégé (graine OTP par exemple)
        n'est jamais rendu.

        Args:
            attributes: attributs à égalité exacte (au moins un).

        Returns:
            Les entrées trouvées, triées par libellé ; tuple vide si aucune.

        Raises:
            ValueError: aucun attribut demandé ou nom invalide (avant toute
                ouverture).
            KeePassXCError: base non conforme.
        """
        if not attributes:
            msg = "aucun attribut demandé"
            raise ValueError(msg)
        _check_names("attribut", attributes)
        database, _, _ = self._open()
        found = database.root.find_entries(custom=attributes)
        views = (
            EntryView(entry.title, self._clear_attributes(entry)) for entry in found
        )
        return tuple(sorted(views, key=lambda view: view.label))

    def _commit(self, database: Database, original: bytes, path: Path) -> None:
        """Écrit la base si le fichier n'a pas changé depuis sa lecture (F-16).

        Args:
            database: base modifiée en mémoire.
            original: octets lus à l'ouverture.
            path: fichier de la base.

        Raises:
            DatabaseChangedError: le fichier a changé (rien n'est écrit).
        """
        data = database.to_bytes()
        if _read_file(path, private=False) != original:
            msg = f"{path} : modifiée depuis sa lecture, écriture refusée"
            raise DatabaseChangedError(msg)
        write_bytes_atomic(path, data)

    @staticmethod
    def _resolve_folder(
        database: Database, folder: tuple[str, ...]
    ) -> tuple[Group, tuple[str, ...]]:
        """Situe un chemin de dossier dans la base.

        Args:
            database: base ouverte.
            folder: noms des niveaux, depuis la racine.

        Returns:
            Le groupe existant le plus profond du chemin et les noms restant à créer.

        Raises:
            KeePassXCError: chemin dans la corbeille, ou niveau ambigu.
        """
        bin_ = database.recycle_bin
        if bin_ is not None and list(folder[: len(bin_.path)]) == bin_.path:
            msg = "dossier dans la corbeille : refusé"
            raise KeePassXCError(msg)
        group = database.root
        for index, name in enumerate(folder):
            try:
                child = group.group_at([name])
            except ValueError as exc:
                msg = "dossier ambigu : plusieurs sous-groupes portent le même nom"
                raise KeePassXCError(msg) from exc
            if child is None:
                return group, folder[index:]
            group = child
        return group, ()

    def add(self, entry: NewEntry) -> None:
        """Inscrit une nouvelle entrée (n'écrase jamais une entrée existante).

        Le dossier doit exister : le créer par `mkdir`.

        Args:
            entry: entrée à inscrire ; secret généré s'il n'est pas fourni.

        Raises:
            KeePassXCError: base non conforme, dossier absent, homonyme ou dans
                la corbeille.
            EntryExistsError: le libellé existe déjà dans le dossier.
            DatabaseChangedError: le fichier a changé pendant l'opération.
        """
        database, original, path = self._open()
        group, missing = self._resolve_folder(database, entry.folder)
        if missing:
            msg = f"dossier absent : {'/'.join(entry.folder)}"
            raise KeePassXCError(msg)
        if group.find_entries(recursive=False, title=entry.label):
            msg = f"entrée déjà présente : {'/'.join([*entry.folder, entry.label])}"
            raise EntryExistsError(msg)
        secret = entry.secret or _generate_password(entry.length)
        group.add_entry(
            entry.label,
            username=entry.username,
            password=secret,
            custom=entry.attributes,
            attachments=entry.attachments,
        )
        self._commit(database, original, path)
        self._logger.log_info(
            f"Entrée inscrite : {'/'.join([*entry.folder, entry.label])}"
        )

    def mkdir(self, folder: tuple[str, ...]) -> bool:
        """Crée un dossier (et ses niveaux intermédiaires) dans la base dédiée.

        Args:
            folder: noms des niveaux, depuis la racine.

        Returns:
            True si au moins un niveau a été créé ; False si tout existait.

        Raises:
            TypeError: `folder` est une chaîne.
            ValueError: `folder` vide ou nom refusé.
            KeePassXCError: base non conforme, niveau ambigu, dossier dans la
                corbeille.
            DatabaseChangedError: le fichier a changé pendant l'opération.
        """
        # Vu comme `object` : pour mypy (`warn_unreachable`), un `tuple[str, ...]`
        # ne peut pas être une `str`, donc l'`isinstance` direct serait inatteignable
        # alors qu'un appelant non typé peut passer une chaîne.
        received: object = folder
        if isinstance(received, str):
            msg = "folder : tuple de noms attendu, pas une chaîne"
            raise TypeError(msg)
        if not folder:
            msg = "dossier : chemin vide refusé"
            raise ValueError(msg)
        _check_names("dossier", folder)
        database, original, path = self._open()
        group, missing = self._resolve_folder(database, folder)
        if not missing:
            self._logger.log_info(f"Dossier déjà présent : {'/'.join(folder)}")
            return False
        for name in missing:
            group = group.add_group(name)
        self._commit(database, original, path)
        self._logger.log_info(f"Dossier créé : {'/'.join(folder)}")
        return True

    def update_secret(self, query: EntryQuery, secret: str) -> None:
        """Remplace le mot de passe de l'entrée désignée (une version d'historique).

        Titre, utilisateur, dossier, attributs et tag restent inchangés ;
        ni l'ancien ni le nouveau secret n'est journalisé.

        Args:
            query: mot entier du titre et/ou attributs.
            secret: nouveau secret, non vide.

        Raises:
            ValueError: secret vide (avant toute ouverture).
            EntryNotFoundError: aucune correspondance.
            AmbiguousEntryError: plusieurs correspondances.
            KeePassXCError: base non conforme.
            DatabaseChangedError: le fichier a changé pendant l'opération.
        """
        if not secret:
            msg = "secret vide refusé"
            raise ValueError(msg)
        database, original, path = self._open()
        entry = self._find(database, query)
        entry.update(password=secret)
        self._commit(database, original, path)
        self._logger.log_info(f"Secret remplacé : {'/'.join(entry.path)}")

    def update_attributes(
        self,
        query: EntryQuery,
        attributes: Mapping[str, str],
        *,
        expected: Mapping[str, str] | None = None,
    ) -> None:
        """Écrit des attributs sur l'unique entrée désignée (les autres restent).

        Titre, utilisateur, mot de passe et dossier restent inchangés. Un attribut
        protégé ne peut pas être écrit ; les autres gardent leur protection.

        Args:
            query: mot entier du titre et/ou attributs.
            attributes: attributs à écrire.
            expected: `EntryView.attributes` lu auparavant ; l'écriture est refusée
                si les attributs non protégés de l'entrée relue en diffèrent.
                `None` : pas de contrôle.

        Raises:
            ValueError: dictionnaire vide, nom invalide ou préfixe réservé (avant
                toute ouverture) ; nom réservé par KeePass (`Password`, `Title`…),
                refusé après l'ouverture mais avant toute écriture.
            EntryNotFoundError: aucune correspondance.
            AmbiguousEntryError: plusieurs correspondances.
            KeePassXCError: base non conforme, ou attribut protégé visé (rien
                n'est écrit).
            DatabaseChangedError: le fichier a changé pendant l'opération, ou
                l'entrée diffère de `expected` (rien n'est écrit).
        """
        if not attributes:
            msg = "aucun attribut à écrire"
            raise ValueError(msg)
        _check_names("attribut", attributes)
        if any(name.startswith(_RESERVED_PREFIX) for name in attributes):
            msg = f"préfixe « {_RESERVED_PREFIX} » réservé : écriture refusée"
            raise ValueError(msg)
        database, original, path = self._open()
        entry = self._find(database, query)
        if not entry.protected_properties.isdisjoint(attributes):
            msg = f"attribut protégé : écriture refusée sur {'/'.join(entry.path)}"
            raise KeePassXCError(msg)
        if expected is not None and self._clear_attributes(entry) != dict(expected):
            msg = f"entrée modifiée depuis sa lecture : {'/'.join(entry.path)}"
            raise DatabaseChangedError(msg)
        entry.update(custom=attributes)
        self._commit(database, original, path)
        self._logger.log_info(f"Attributs écrits : {'/'.join(entry.path)}")

    def copy_to_clipboard(
        self,
        query: EntryQuery,
        delay: int | None = None,
        *,
        waiting: Callable[[], AbstractContextManager[object]] | None = None,
    ) -> None:
        """Copie le secret dans le presse-papiers, puis l'efface après un délai.

        L'effacement n'a lieu que si le presse-papiers contient encore le secret
        ou s'il est illisible (`wl-paste`), même si l'attente est interrompue.
        Wayland seul (`wl-clipboard`).

        Args:
            query: mot entier du titre et/ou attributs.
            delay: secondes avant effacement, dans [1, 300] ; à défaut,
                `config.clipboard_delay`.
            waiting: fabrique du contexte qui entoure la lecture du secret,
                puis l'attente (la CLI y rend SIGINT, SIGHUP et SIGTERM
                interrupteurs ; interrompue, la lecture ne copie rien) ; à
                défaut, aucun.

        Raises:
            ValueError: délai hors borne (avant toute ouverture).
            EntryNotFoundError: aucune correspondance.
            AmbiguousEntryError: plusieurs correspondances.
            KeePassXCError: base non conforme, secret vide, `wl-copy` en échec
                ou `wl-copy --clear` en échec (code non nul, ou tué).
            OSError: `wl-copy --clear` inutilisable (propagée). Un `wl-paste`
                en échec, lui, déclenche l'effacement sans lever d'erreur.
        """
        if delay is not None and (type(delay) is not int or delay not in DELAY_RANGE):
            msg = f"délai hors borne [{DELAY_RANGE[0]}, {DELAY_RANGE[-1]}] secondes"
            raise ValueError(msg)
        interruptible = waiting or contextlib.nullcontext
        with interruptible():
            secret = self.get_secret(query)
        try:
            # Liste fixe, jamais de shell ; le secret passe par stdin, pas par argv.
            # Groupe de processus propre (ici et plus bas) : un Ctrl-C du
            # terminal ne tue ni la copie, ni la lecture, ni l'effacement.
            self._spawn(
                ["wl-copy", "--sensitive", "--type", "text/plain"],
                input=secret.encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                process_group=0,
            )
        except (subprocess.CalledProcessError, FileNotFoundError) as exc:
            msg = "wl-copy a échoué : presse-papiers non alimenté"
            raise KeePassXCError(msg) from exc
        try:
            with interruptible():
                self._sleep(delay or self._config.clipboard_delay)
        finally:
            # Octets, sans `--type` : il fait échouer wl-paste sur un contenu
            # non texte (image copiée), qui serait alors effacé à tort.
            # Illisible (wl-paste en échec) : on efface par précaution. Seul
            # `wl-copy --clear` peut lever (OSError, ou code non nul) : son
            # erreur remplace alors l'exception de l'attente (gardée en
            # `__context__`). Voulu : un effacement raté doit se voir, on ne
            # l'avale pas.
            try:
                current = self._spawn(
                    ["wl-paste", "--no-newline"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    process_group=0,
                )
                still_ours = (
                    current.returncode != 0 or current.stdout == secret.encode()
                )
            except OSError:
                still_ours = True
            if still_ours:
                # Aucun descripteur du terminal (ici et pour wl-paste) : avec
                # `stty tostop`, un groupe d'arrière-plan qui y écrit est stoppé
                # (SIGTTOU) et l'attente ne finit pas. L'échec se voit au code.
                cleared = self._spawn(
                    ["wl-copy", "--clear"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    process_group=0,
                )
                if cleared.returncode:  # non nul, ou négatif si tué
                    msg = "wl-copy --clear a échoué : presse-papiers non effacé"
                    raise KeePassXCError(msg)

    def pipe_secret(self, query: EntryQuery, command: Sequence[str]) -> int:
        """Écrit le secret sur le stdin d'une commande, sans shell.

        Le secret est écrit en octets UTF-8 (indépendants de la locale) ; il ne
        passe ni par argv, ni par l'environnement, ni par un fichier. Stdout et
        stderr de la commande ne sont pas capturés.

        Args:
            query: mot entier du titre et/ou attributs.
            command: commande et arguments, fournis par le code appelant (jamais
                construits depuis une entrée non fiable).

        Returns:
            Le code de retour de la commande, ou 127 si elle est introuvable.

        Raises:
            TypeError: commande donnée en `str` (avant toute ouverture).
            ValueError: commande vide (avant toute ouverture).
            EntryNotFoundError: aucune correspondance (rien n'est lancé).
            AmbiguousEntryError: plusieurs correspondances (rien n'est lancé).
            KeePassXCError: base non conforme ou secret vide.
            PermissionError: exécutable non exécutable (propagée, comme toute
                `OSError` autre que « introuvable »).
        """
        if isinstance(command, str):
            msg = "commande : liste d'arguments attendue, pas une chaîne"
            raise TypeError(msg)
        if not command:
            msg = "commande vide refusée"
            raise ValueError(msg)
        return self._run(list(command), self.get_secret(query).encode())

    def ssh_add(self, query: EntryQuery, *, lifetime: int | None = None) -> int:
        """Restitue la clé SSH d'une entrée à l'agent par ``ssh-add -`` (stdin).

        Mode champ : la clé est le mot de passe ; ``ssh-add`` demande lui-même
        une éventuelle phrase. Mode pièce jointe (convention KeePassXC) : la
        clé est l'unique pièce jointe hors ``KeeAgent.settings`` et le mot de
        passe sa phrase, que l'aide ``linuxtools-keepassxc-askpass`` lit dans
        un tube hérité. La clé est envoyée terminée par un seul saut de ligne ;
        ni elle ni la phrase ne passent par argv, l'environnement ou un
        fichier. Stdout et stderr de ``ssh-add`` ne sont pas capturés.

        Args:
            query: mot entier du titre et/ou attributs.
            lifetime: durée de vie de la clé dans l'agent (``-t``), en secondes ;
                à défaut, celle de l'agent.

        Returns:
            Le code de retour de ``ssh-add``, ou 127 s'il est introuvable.

        Raises:
            ValueError: ``lifetime`` non entier, booléen ou inférieur à 1 (avant
                toute ouverture).
            EntryNotFoundError: aucune correspondance (rien n'est lancé).
            AmbiguousEntryError: plusieurs correspondances (rien n'est lancé).
            KeePassXCError: base non conforme, marqueur absent, contenu non
                reconnu ou plusieurs pièces jointes (message constant) ; aide
                askpass absente, phrase de plus de 1023 octets (rien n'est lancé).
            PermissionError: ``ssh-add`` non exécutable (propagée, comme toute
                `OSError` autre que « introuvable »).
        """
        # `type(...) is int` écarte aussi True/False (bool hérite de int)
        if lifetime is not None and (type(lifetime) is not int or lifetime < 1):
            msg = "lifetime : entier supérieur ou égal à 1 attendu"
            raise ValueError(msg)
        database, _, _ = self._open()
        entry = self._find(database, query)
        # Mode pièce jointe : l'unique pièce hors réglages est la clé, le mot de
        # passe sa phrase (convention KeePassXC) ; sinon la clé est le mot de passe
        keys = [v for k, v in entry.attachments.items() if k != _KEEAGENT_SETTINGS]
        key = keys[0] if keys else entry.password.encode()
        # Échec fermé (F-31) : marqueur posé ET en-tête de clé privée en tête
        marked = entry.custom_properties.get(SSH_KEY_ATTRIBUTE) == SSH_KEY_KIND
        if len(keys) > 1 or not marked or not _SSH_PRIVATE_KEY.match(key):
            msg = (
                f"ssh-add refusé : marqueur {SSH_KEY_ATTRIBUTE}={SSH_KEY_KIND} "
                "et clé privée PEM exigés, au plus une pièce jointe hors "
                f"{_KEEAGENT_SETTINGS}"
            )
            raise KeePassXCError(msg)
        option = ["-t", str(lifetime)] if lifetime else []
        command = ["ssh-add", *option, "-"]
        data = key.rstrip(b"\r\n") + b"\n"
        if not keys:
            return self._run(command, data)
        return self._run_with_passphrase(command, data, entry.password.encode())

    def _run_with_passphrase(
        self, command: list[str], data: bytes, passphrase: bytes
    ) -> int:
        """Lance ``command`` ; l'aide askpass lui lit ``passphrase`` dans un tube.

        Seuls le chemin de l'aide et le numéro du descripteur passent par
        l'environnement ; la phrase est écrite dans le tube, fermé en écriture
        avant le lancement et en lecture après.

        Returns:
            Le code de retour de la commande, ou 127 si elle est introuvable.

        Raises:
            KeePassXCError: aide absente ou non exécutable, phrase de plus de
                1023 octets (rien n'est lancé).
        """
        helper = Path(sysconfig.get_path("scripts")) / _ASKPASS
        if not (helper.is_file() and os.access(helper, os.X_OK)):
            msg = f"{helper} : aide askpass absente ou non exécutable"
            raise KeePassXCError(msg)
        if len(passphrase) > ASKPASS_MAX_BYTES:
            msg = f"phrase secrète de plus de {ASKPASS_MAX_BYTES} octets refusée"
            raise KeePassXCError(msg)
        read_fd, write_fd = os.pipe()
        try:
            # Au plus 1023 octets < PIPE_BUF : écriture atomique, sans blocage
            with os.fdopen(write_fd, "wb") as pipe:
                pipe.write(passphrase)
            env = {
                **os.environ,
                "SSH_ASKPASS": str(helper),
                "SSH_ASKPASS_REQUIRE": "force",
                "LINUXTOOLS_ASKPASS_FD": str(read_fd),
            }
            return self._run(command, data, env=env, pass_fds=(read_fd,))
        finally:
            os.close(read_fd)

    def _run(self, command: list[str], data: bytes, **options: object) -> int:
        """Lance ``command`` sans shell, ``data`` sur stdin, sorties héritées.

        Args:
            command: commande et arguments.
            data: octets écrits sur stdin.
            **options: options ajoutées à ``spawn`` (``env``, ``pass_fds``).

        Returns:
            Le code de retour de la commande, ou 127 si elle est introuvable.
        """
        try:
            return self._spawn(command, input=data, check=False, **options).returncode
        except FileNotFoundError:
            return _COMMAND_NOT_FOUND
