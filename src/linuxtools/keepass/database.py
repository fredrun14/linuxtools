"""Base KeePass ouverte : cycle de vie, sauvegarde atomique et journal.

`Database` est la seule classe du module qui journalise : jamais de titre, de
nom d'utilisateur, de valeur de champ, de clé ni de mot de passe, le chemin
seul. Elle ne garde que la clé composite, pas le mot de passe.
"""

import os
import re
import stat
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Self, TypedDict, Unpack
from uuid import UUID

from linuxtools.keepass._crypto import Cipher, KdfSettings
from linuxtools.keepass._kdbx import (
    KdbxFile,
    composite_key,
    dump,
    load,
    parse_xml,
)
from linuxtools.keepass._nodes import (
    Group,
    check_fields,
    checked_bool,
    checked_text,
    find_recycle_bin,
    new_group_element,
    write_meta,
)
from linuxtools.keepass.exceptions import CorruptedDatabaseError, KeePassError
from linuxtools.logging.base import Logger
from linuxtools.logging.console_logger import ConsoleLogger

_NEW_FILE_MODE = 0o600
_NO_PATH = "<mémoire>"
_REF = re.compile(r"\{REF:([TUPANI])@([TUPANI]):([^}]*)\}")
# Code de champ d'une référence -> attribut de `Entry`
_REF_FIELDS = {
    "T": "title",
    "U": "username",
    "P": "password",
    "A": "url",
    "N": "notes",
    "I": "uuid",
}
_MAX_REF_DEPTH = 10
_MAX_REFS = 1000
_MAX_OUTPUT = 1024 * 1024
_NEW_META = """<KeePassFile><Meta>
<Generator>linuxtools</Generator><DatabaseName/>
<DatabaseDescription/>
<MemoryProtection><ProtectTitle>False</ProtectTitle>
<ProtectUserName>False</ProtectUserName><ProtectPassword>True</ProtectPassword>
<ProtectURL>False</ProtectURL><ProtectNotes>False</ProtectNotes></MemoryProtection>
<RecycleBinEnabled>True</RecycleBinEnabled>
<RecycleBinUUID>AAAAAAAAAAAAAAAAAAAAAA==</RecycleBinUUID>
<HistoryMaxItems>10</HistoryMaxItems><HistoryMaxSize>6291456</HistoryMaxSize>
</Meta></KeePassFile>"""


@dataclass
class _Budget:
    """Travail restant d'un appel à `deref` : résolutions et caractères."""

    refs: int
    chars: int


class CreateOptions(TypedDict, total=False):
    """Options de `Database.create`."""

    name: str
    cipher: Cipher
    kdf: KdfSettings


class Database:
    """Base KeePass KDBX 4 ouverte en mémoire.

    Construire par `create`, `open` ou `from_bytes`, pas directement.
    """

    def __init__(
        self,
        kdbx: KdbxFile,
        key: bytes,
        *,
        path: Path | None = None,
        logger: Logger | None = None,
    ) -> None:
        """Enveloppe une base décodée.

        Args:
            kdbx: base décodée.
            key: clé composite (jamais le mot de passe).
            path: dernier chemin connu de la base.
            logger: journal (`ConsoleLogger` par défaut).

        Raises:
            CorruptedDatabaseError: groupe racine absent.
        """
        element = kdbx.tree.find("Root/Group")
        if element is None:
            msg = "groupe racine absent"
            raise CorruptedDatabaseError(msg)
        self._kdbx = kdbx
        self._key = key
        self._path = path
        self._root = Group(kdbx.tree, element)
        self._logger = logger or ConsoleLogger()

    @classmethod
    def create(
        cls,
        *,
        password: str | None = None,
        keyfile: bytes | None = None,
        logger: Logger | None = None,
        **options: Unpack[CreateOptions],
    ) -> Self:
        """Crée une base vide (KDBX 4.0, gzip, corbeille activée, 10 versions).

        Args:
            password: mot de passe, ou `None`.
            keyfile: contenu du fichier-clé, ou `None`.
            logger: journal.
            **options: `name` (nom de la base), `cipher` (AES-256 par défaut),
                `kdf` (Argon2id, 64 Mio, 10 passes, 2 voies par défaut).

        Returns:
            La base, non enregistrée.

        Raises:
            ValueError: ni mot de passe ni fichier-clé, ou nom hors XML 1.0.
            TypeError: option inconnue.
        """
        check_fields(options, CreateOptions.__annotations__)
        key = composite_key(password=password, keyfile=keyfile)
        tree = parse_xml(_NEW_META.encode())
        # Le nom est affecté au nœud : le sérialiseur échappe, rien n'est formaté
        tree.findall("Meta/DatabaseName")[0].text = checked_text(
            options.get("name", "")
        )
        ET.SubElement(tree, "Root").append(new_group_element("Root"))
        kdbx = KdbxFile.new(
            options.get("cipher", Cipher.AES256),
            options.get("kdf", KdfSettings()),
            tree,
        )
        database = cls(kdbx, key, logger=logger)
        database._logger.log_info("Base créée en mémoire")
        return database

    @classmethod
    def open(
        cls,
        path: Path,
        *,
        password: str | None = None,
        keyfile: bytes | None = None,
        logger: Logger | None = None,
    ) -> Self:
        """Ouvre une base.

        Args:
            path: fichier KDBX.
            password: mot de passe, ou `None`.
            keyfile: contenu du fichier-clé, ou `None`.
            logger: journal.

        Returns:
            La base ouverte.

        Raises:
            ValueError: ni mot de passe ni fichier-clé.
            CredentialsError: identifiants incorrects.
            CorruptedDatabaseError: base corrompue.
            UnsupportedFormatError: format ou algorithme non pris en charge.
        """
        return cls._read(path.read_bytes(), password, keyfile, path=path, logger=logger)

    @classmethod
    def from_bytes(
        cls,
        data: bytes,
        *,
        password: str | None = None,
        keyfile: bytes | None = None,
        logger: Logger | None = None,
    ) -> Self:
        """Ouvre une base depuis son contenu (mêmes erreurs que `open`).

        Args:
            data: contenu du fichier KDBX.
            password: mot de passe, ou `None`.
            keyfile: contenu du fichier-clé, ou `None`.
            logger: journal.

        Returns:
            La base ouverte, sans chemin.
        """
        return cls._read(data, password, keyfile, path=None, logger=logger)

    @classmethod
    def _read(
        cls,
        data: bytes,
        password: str | None,
        keyfile: bytes | None,
        *,
        path: Path | None,
        logger: Logger | None,
    ) -> Self:
        """Décode `data` ; un refus est journalisé (chemin seul) puis relevé."""
        key = composite_key(password=password, keyfile=keyfile)
        journal = logger or ConsoleLogger()
        where = path or _NO_PATH
        try:
            kdbx = load(data, key)
            database = cls(kdbx, key, path=path, logger=journal)
        except KeePassError as exc:
            journal.log_warning(f"Ouverture refusée ({type(exc).__name__}) : {where}")
            raise
        major, minor = kdbx.version
        journal.log_info(
            f"Base ouverte : {where} (KDBX {major}.{minor}, {kdbx.cipher},"
            f" {kdbx.kdf.algorithm})"
        )
        return database

    def to_bytes(self) -> bytes:
        """Sérialise la base (graine, IV, sel et clé de flux renouvelés)."""
        return dump(self._kdbx, self._key)

    def save(self, path: Path | None = None) -> None:
        """Enregistre la base de façon atomique.

        Le contenu est sérialisé en entier avant d'ouvrir quoi que ce soit, écrit
        dans un temporaire du dossier cible (mode conservé, sinon 0600), puis
        substitué par `os.replace` ; fichier et dossier sont synchronisés. Un lien
        symbolique reste un lien. Le temporaire est supprimé sur toute exception.
        Le chemin retenu pour les enregistrements suivants est rendu absolu.

        Args:
            path: cible ; par défaut le dernier chemin connu.

        Raises:
            ValueError: aucun chemin connu.
            OSError: écriture impossible. Avant `os.replace` la base d'origine
                reste intacte ; si seule la synchronisation du dossier échoue,
                la nouvelle base est déjà en place.
        """
        given = path or self._path
        if given is None:
            msg = "aucun chemin connu : préciser `path`"
            raise ValueError(msg)
        target = given.resolve()
        data = self.to_bytes()
        mode = (
            stat.S_IMODE(target.stat().st_mode) if target.exists() else _NEW_FILE_MODE
        )
        fd, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
        temp = Path(name)
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(data)
                file.flush()
                os.fchmod(file.fileno(), mode)
                os.fsync(file.fileno())
            temp.replace(target)
            dir_fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        self._path = given.absolute()
        self._logger.log_info(f"Base enregistrée : {given}")

    @property
    def root(self) -> Group:
        """Groupe racine."""
        return self._root

    @property
    def recycle_bin(self) -> Group | None:
        """Groupe corbeille, `None` s'il n'existe pas encore."""
        return find_recycle_bin(self._kdbx.tree)

    def empty_recycle_bin(self) -> int:
        """Supprime définitivement le contenu de la corbeille (elle-même reste).

        Returns:
            Nombre d'éléments directs supprimés (entrées et sous-groupes) ;
            leurs descendants le sont aussi, sans être comptés.
        """
        corbeille = self.recycle_bin
        nodes = [] if corbeille is None else [*corbeille.entries, *corbeille.subgroups]
        for node in nodes:
            node.delete()
        self._logger.log_info(f"Corbeille vidée : {len(nodes)} élément(s)")
        return len(nodes)

    def deref(self, text: str) -> str:
        """Résout les références `{REF:<voulu>@<cherché>:<texte>}` d'un texte.

        Les codes de champ sont `T` (titre), `U` (utilisateur), `P` (mot de
        passe), `A` (adresse), `N` (notes) et `I` (UUID, hexadécimal sans
        tiret). La recherche est exacte, depuis la racine, corbeille comprise
        (comme KeePassXC), et retient la première entrée trouvée. Une référence
        non résolue (entrée absente, code inconnu, UUID invalide) reste telle
        quelle ; les références imbriquées sont suivies sur dix niveaux au plus.

        Le travail est borné : au plus 1000 résolutions par appel et une sortie
        d'au plus 1 Mio (un texte d'entrée déjà plus long n'est pas résolu).
        Au-delà, la référence en cours est laissée telle quelle.

        Args:
            text: texte à résoudre.

        Returns:
            Le texte, références résolues.
        """
        budget = _Budget(_MAX_REFS, max(_MAX_OUTPUT - len(text), 0))
        return self._deref(text, _MAX_REF_DEPTH, budget)

    def _deref(self, text: str, depth: int, budget: _Budget) -> str:
        """Résout `text` sur `depth` niveaux d'imbrication restants."""
        if depth == 0:
            return text
        return _REF.sub(lambda ref: self._resolved(ref, depth, budget), text)

    def _resolved(self, ref: re.Match[str], depth: int, budget: _Budget) -> str:
        """Valeur d'une référence, ou la référence elle-même si non résolue."""
        if budget.refs == 0:
            return ref[0]
        budget.refs -= 1
        wanted, searched, value = ref.groups()
        try:
            sought: str | UUID = UUID(value) if searched == "I" else value
        except ValueError:
            return ref[0]
        attr = _REF_FIELDS[searched]
        corbeille = self.recycle_bin
        entries = [
            *self._root.find_entries(),
            *([] if corbeille is None else corbeille.find_entries()),
        ]
        entry = next((e for e in entries if getattr(e, attr) == sought), None)
        if entry is None:
            return ref[0]
        result: str | UUID = getattr(entry, _REF_FIELDS[wanted])
        found = result.hex.upper() if isinstance(result, UUID) else result
        if len(found) > budget.chars:
            return ref[0]
        budget.chars -= len(found)
        if isinstance(result, UUID):
            return found
        return self._deref(found, depth - 1, budget)

    @property
    def name(self) -> str:
        """Nom de la base (modifiable, avec `DatabaseNameChanged`)."""
        return self._kdbx.tree.findtext("Meta/DatabaseName", "")

    @name.setter
    def name(self, value: str) -> None:
        write_meta(self._kdbx.tree, "DatabaseName", value, "DatabaseNameChanged")

    @property
    def description(self) -> str:
        """Description de la base (modifiable, avec `DatabaseDescriptionChanged`)."""
        return self._kdbx.tree.findtext("Meta/DatabaseDescription", "")

    @description.setter
    def description(self, value: str) -> None:
        write_meta(
            self._kdbx.tree, "DatabaseDescription", value, "DatabaseDescriptionChanged"
        )

    @property
    def recycle_bin_enabled(self) -> bool:
        """Corbeille activée (modifiable, avec `SettingsChanged`).

        Raises:
            TypeError: à l'écriture, valeur qui n'est pas un `bool`.
        """
        return self._kdbx.tree.findtext("Meta/RecycleBinEnabled", "True") == "True"

    @recycle_bin_enabled.setter
    def recycle_bin_enabled(self, value: bool) -> None:
        write_meta(
            self._kdbx.tree,
            "RecycleBinEnabled",
            str(checked_bool(value)),
            "SettingsChanged",
        )

    @property
    def cipher(self) -> Cipher:
        """Chiffrement de base."""
        return self._kdbx.cipher

    @property
    def kdf(self) -> KdfSettings:
        """Paramètres de dérivation de clé."""
        return self._kdbx.kdf

    def __repr__(self) -> str:
        return f"Database({self._path or _NO_PATH})"
