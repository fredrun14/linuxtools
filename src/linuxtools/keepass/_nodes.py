"""Modèle d'une base KeePass : `Entry` et `Group`, vues sur l'arbre XML.

Un nœud ne porte que le document (`KeePassFile`), son élément et le pool de
binaires du document (pièces jointes) : pas de `Logger`, pas de copie des
données. Ni titre, ni nom, ni valeur de champ n'apparaissent dans un `repr`.
"""

import base64
import copy
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import chain
from typing import Any, Self, TypedDict, Unpack
from uuid import UUID, uuid4

from linuxtools.keepass.exceptions import CorruptedDatabaseError

# Attribut de `Entry` -> clé du `String` KeePass correspondant.
_STRING_KEYS = {
    "title": "Title",
    "username": "UserName",
    "password": "Password",
    "url": "URL",
    "notes": "Notes",
}
_RESERVED_KEYS = frozenset(_STRING_KEYS.values())
_GROUP_KEYS = {"name": "Name", "notes": "Notes"}
_TAG_SEPARATORS = re.compile(r"[;,]")
# Tout caractère hors de la production `Char` de XML 1.0.
_NOT_XML_CHAR = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_EPOCH = datetime(1, 1, 1, tzinfo=UTC)
_NO_UUID = base64.b64encode(bytes(16)).decode()
_DEFAULT_GROUP_ICON = 48
_MAX_ICON = 68
# Chiffres d'un `Ref` de pièce jointe, bornés avant `int()` (ValueError > 4300)
_MAX_REF_DIGITS = 18
_ROOT_REMOVAL = "le groupe racine ne peut pas être retiré"
_MOVE_REFUSED = "déplacement impossible : groupe cible étranger ou dans le nœud"


class EntryFields(TypedDict, total=False):
    """Champs d'une nouvelle entrée (`Group.add_entry`)."""

    username: str
    password: str
    url: str
    notes: str
    tags: Collection[str]
    icon: int
    autotype: "AutoType"
    custom: Mapping[str, str]  # champs personnalisés (non protégés)
    attachments: Mapping[str, bytes]  # pièces jointes, créées ou remplacées


class EntryUpdate(EntryFields, total=False):
    """Champs modifiables d'une entrée (`Entry.update`)."""

    title: str


class GroupFields(TypedDict, total=False):
    """Champs d'un nouveau groupe (`Group.add_group`)."""

    notes: str
    icon: int


class GroupUpdate(GroupFields, total=False):
    """Champs modifiables d'un groupe (`Group.update`)."""

    name: str


class EntryCriteria(TypedDict, total=False):
    """Critères de `find_entries` (tous doivent être satisfaits).

    `str` : égalité exacte ; `re.Pattern` : `search`.
    """

    title: str | re.Pattern[str]
    username: str | re.Pattern[str]
    password: str | re.Pattern[str]
    url: str | re.Pattern[str]
    notes: str | re.Pattern[str]
    uuid: UUID
    tags: Collection[str]
    custom: Mapping[str, str | re.Pattern[str]]


class GroupCriteria(TypedDict, total=False):
    """Critères de `find_groups` (tous doivent être satisfaits)."""

    name: str | re.Pattern[str]
    notes: str | re.Pattern[str]
    uuid: UUID


def _matches(value: str, wanted: str | re.Pattern[str]) -> bool:
    """Égalité exacte pour un `str`, `search` pour une expression régulière."""
    if isinstance(wanted, re.Pattern):
        return wanted.search(value) is not None
    return wanted == value


def _attr_test(attr: str) -> Callable[[Any, Any], bool]:
    """Critère sur l'attribut `attr` d'un nœud."""
    return lambda node, wanted: _matches(getattr(node, attr), wanted)


# Critère -> test (nœud, valeur cherchée) ; la valeur n'est jamais interprétée.
_ENTRY_TESTS: dict[str, Callable[["Entry", Any], bool]] = {
    **{a: _attr_test(a) for a in ("title", "username", "password", "url", "notes")},
    "uuid": lambda entry, wanted: bool(entry.uuid == wanted),
    "tags": lambda entry, wanted: set(entry.tags).issuperset(wanted),
    "custom": lambda entry, wanted: all(
        k in entry.custom_properties and _matches(entry.custom_properties[k], v)
        for k, v in wanted.items()
    ),
}
_GROUP_TESTS: dict[str, Callable[["Group", Any], bool]] = {
    "name": _attr_test("name"),
    "notes": _attr_test("notes"),
    "uuid": lambda group, wanted: bool(group.uuid == wanted),
}


def _subgroups(
    element: ET.Element, skip: str | None, *, deep: bool
) -> Iterator[ET.Element]:
    """Sous-groupes de `element` (descendants si `deep`), sauf le groupe `skip`."""
    for child in element.findall("Group"):
        if child.findtext("UUID") != skip:
            yield child
            if deep:
                yield from _subgroups(child, skip, deep=deep)


def _contains(outer: ET.Element, inner: ET.Element) -> bool:
    """`inner` est `outer` ou l'un de ses descendants."""
    return any(e is inner for e in outer.iter())


def _now() -> datetime:
    """Instant courant (UTC), remplaçable en test."""
    return datetime.now(UTC)


def _ticks(moment: datetime) -> str:
    """Date au format KDBX 4 : secondes depuis l'an 1, entier 64 bits, base64."""
    seconds = int((moment - _EPOCH).total_seconds())
    return base64.b64encode(seconds.to_bytes(8, "little")).decode()


def _child(
    element: ET.Element, tag: str, *, before: Collection[str] = ()
) -> ET.Element:
    """Sous-élément `tag`, créé s'il est absent (avant les balises `before`)."""
    found = element.find(tag)
    if found is None:
        found = ET.Element(tag)
        element.insert(_index_before(element, before), found)
    return found


def _index_before(element: ET.Element, tags: Collection[str]) -> int:
    """Position du premier enfant de balise `tags`, sinon la fin."""
    return next((i for i, c in enumerate(element) if c.tag in tags), len(element))


def checked_text(text: str) -> str:
    """Point de contrôle unique des textes écrits dans le document.

    Args:
        text: texte à écrire.

    Returns:
        `text`, inchangé.

    Raises:
        ValueError: caractère hors XML 1.0 (message sans la valeur).
    """
    if _NOT_XML_CHAR.search(text):
        msg = "caractère interdit en XML 1.0 dans un texte à écrire"
        raise ValueError(msg)
    return text


def _text_element(tag: str, text: str) -> ET.Element:
    """Élément `tag` portant `text` (contrôlé)."""
    element = ET.Element(tag)
    element.text = checked_text(text)
    return element


def check_fields(fields: Collection[str], allowed: Collection[str]) -> None:
    """Refuse un champ inconnu (message sans valeur).

    Raises:
        TypeError: champ absent de `allowed`.
    """
    if unknown := sorted(set(fields) - set(allowed)):
        msg = f"champ inconnu : {', '.join(unknown)}"
        raise TypeError(msg)


def _tags_text(tags: Collection[str]) -> str:
    """Tags au format du fichier (séparés par `;`).

    Raises:
        TypeError: `tags` est une `str`.
        ValueError: tag vide, à espace de tête ou de queue (relu sans), contenant
            `;` ou `,`, ou hors XML 1.0.
    """
    _refuse_str(tags, "tags")
    for tag in tags:
        if not tag or tag != tag.strip() or _TAG_SEPARATORS.search(tag):
            msg = "tag vide, bordé d'espaces ou contenant « ; » ou « , »"
            raise ValueError(msg)
    return checked_text(";".join(tags))


def checked_bool(value: object) -> bool:
    """Contrôle d'un booléen à écrire (`str(1)` donnerait `1`, refusé par KeePassXC).

    Args:
        value: valeur à écrire.

    Returns:
        `value`, inchangé.

    Raises:
        TypeError: `value` n'est pas un `bool`.
    """
    if not isinstance(value, bool):
        msg = "un booléen est attendu"
        raise TypeError(msg)
    return value


def _icon_number(icon: int) -> int:
    """Numéro d'icône standard.

    Raises:
        TypeError: `icon` est un booléen (sous-classe d'`int`).
        ValueError: hors de 0 à 68.
    """
    if isinstance(icon, bool):
        msg = "icône : un entier est attendu, pas un booléen"
        raise TypeError(msg)
    if not 0 <= icon <= _MAX_ICON:
        msg = f"icône hors de 0 à {_MAX_ICON}"
        raise ValueError(msg)
    return icon


def _checked_autotype(auto: "AutoType") -> "AutoType":
    """Saisie automatique dont les textes et le booléen sont contrôlés."""
    checked_bool(auto.enabled)
    checked_text(auto.sequence)
    for window, keys in auto.associations:
        checked_text(window)
        checked_text(keys)
    return auto


def _custom_key(key: str) -> str:
    """Nom de champ personnalisé contrôlé.

    Raises:
        ValueError: clé vide ou réservée, ou hors XML 1.0.
    """
    if not key or key in _RESERVED_KEYS:
        msg = "clé vide ou réservée"
        raise ValueError(msg)
    return checked_text(key)


def _checked_custom(custom: Mapping[str, str]) -> dict[str, str]:
    """Champs personnalisés dont clés et valeurs sont contrôlées."""
    return {_custom_key(k): checked_text(v) for k, v in custom.items()}


def _checked_attachments(attachments: Mapping[str, bytes]) -> dict[str, bytes]:
    """Pièces jointes dont les noms (comme une clé `custom`) et contenus sont contrôlés.

    Raises:
        TypeError: contenu autre que `bytes` (message sans la valeur).
        ValueError: nom vide, réservé ou hors XML 1.0.
    """
    if not all(isinstance(v, bytes) for v in attachments.values()):
        msg = "pièce jointe : des octets (bytes) sont attendus"
        raise TypeError(msg)
    return {_custom_key(k): v for k, v in attachments.items()}


# Champ -> contrôle et normalisation (appliqués avant toute écriture).
_ENTRY_PREPARE: dict[str, Callable[[Any], Any]] = {
    **dict.fromkeys(_STRING_KEYS, checked_text),
    "tags": _tags_text,
    "icon": _icon_number,
    "autotype": _checked_autotype,
    "custom": _checked_custom,
    "attachments": _checked_attachments,
}
_GROUP_PREPARE: dict[str, Callable[[Any], Any]] = {
    **dict.fromkeys(_GROUP_KEYS, checked_text),
    "icon": _icon_number,
}


def _prepared(
    fields: Mapping[str, object], table: Mapping[str, Callable[[Any], Any]]
) -> dict[str, Any]:
    """Champs contrôlés selon `table` : pas de mise à jour partielle ensuite.

    Raises:
        TypeError: champ inconnu, ou booléen attendu.
        ValueError: valeur refusée.
    """
    check_fields(fields, table)
    return {attr: table[attr](value) for attr, value in fields.items()}


def _refuse_str(value: object, name: str) -> None:
    """Refuse une `str` là où l'on attend une collection de textes.

    Raises:
        TypeError: `value` est une `str` (elle serait éclatée en caractères).
    """
    if isinstance(value, str):
        msg = f"`{name}` doit être une collection de textes, pas une str"
        raise TypeError(msg)


def find_recycle_bin(root: ET.Element, pool: list[bytes]) -> "Group | None":
    """Groupe désigné par `Meta/RecycleBinUUID`.

    Args:
        root: élément racine du document (`KeePassFile`).
        pool: binaires du document, portés par la vue rendue.

    Returns:
        Le groupe, ou `None` s'il n'existe pas.
    """
    found = _recycle_bin_element(root)
    return None if found is None else Group(root, found, pool)


def _recycle_bin_element(root: ET.Element) -> ET.Element | None:
    """Élément du groupe désigné par `Meta/RecycleBinUUID`, s'il existe."""
    uuid = root.findtext("Meta/RecycleBinUUID")
    return next((g for g in root.iter("Group") if g.findtext("UUID") == uuid), None)


def write_meta(root: ET.Element, tag: str, text: str, changed: str) -> None:
    """Écrit `Meta/<tag>` et date `Meta/<changed>` à l'instant courant.

    Args:
        root: élément racine du document (`KeePassFile`).
        tag: balise de `Meta` à écrire.
        text: valeur (contrôlée, avant toute modification).
        changed: balise de `Meta` portant la date de modification.

    Raises:
        ValueError: `text` contient un caractère hors XML 1.0.
    """
    value = checked_text(text)
    meta = _child(root, "Meta")
    _child(meta, tag).text = value
    _child(meta, changed).text = _ticks(_now())


def _walk(element: ET.Element) -> Iterator[ET.Element]:
    """L'élément puis tous ses `Group` et `Entry` descendants (hors historique)."""
    yield element
    for child in element:
        if child.tag in {"Group", "Entry"}:
            yield from _walk(child)


def new_group_element(name: str) -> ET.Element:
    """Crée un élément `Group` vide, avec un nouvel UUID.

    Args:
        name: nom du groupe.

    Returns:
        L'élément, à rattacher à son parent.
    """
    group = ET.Element("Group")
    group.extend(
        [
            _text_element("UUID", base64.b64encode(uuid4().bytes).decode()),
            _text_element("Name", name),
            _text_element("Notes", ""),
            _text_element("IconID", str(_DEFAULT_GROUP_ICON)),
            _new_times(),
            _text_element("IsExpanded", "True"),
            _text_element("DefaultAutoTypeSequence", ""),
            _text_element("EnableAutoType", "null"),
            _text_element("EnableSearching", "null"),
            _text_element("LastTopVisibleEntry", _NO_UUID),
        ]
    )
    return group


def _new_times() -> ET.Element:
    """Élément `Times` d'un nœud créé à l'instant."""
    now = _ticks(_now())
    times = ET.Element("Times")
    times.extend(
        _text_element(tag, value)
        for tag, value in (
            ("LastModificationTime", now),
            ("CreationTime", now),
            ("LastAccessTime", now),
            ("ExpiryTime", now),
            ("Expires", "False"),
            ("UsageCount", "0"),
            ("LocationChanged", now),
        )
    )
    return times


@dataclass(frozen=True, kw_only=True)
class AutoType:
    """Saisie automatique d'une entrée.

    Attributes:
        enabled: saisie automatique activée.
        sequence: séquence par défaut (vide : celle du groupe).
        associations: couples (fenêtre, séquence).
    """

    enabled: bool = True
    sequence: str = ""
    associations: tuple[tuple[str, str], ...] = ()


class _Node:
    """Identité et position d'un nœud (`Entry` ou `Group`) dans le document."""

    def __init__(
        self,
        root: ET.Element,
        element: ET.Element,
        pool: list[bytes],
        *,
        archived: bool = False,
    ) -> None:
        """Crée la vue.

        Args:
            root: élément racine du document (`KeePassFile`).
            element: élément `Entry` ou `Group` du nœud.
            pool: binaires du document (octet d'indicateurs compris), partagé.
            archived: vue d'une version de l'historique (lecture seule).
        """
        self._root = root
        self._element = element
        self._pool = pool
        self._archived = archived

    @property
    def uuid(self) -> UUID:
        """Identifiant du nœud."""
        return UUID(bytes=base64.b64decode(self._element.findtext("UUID", "")))

    @property
    def parent(self) -> "Group | None":
        """Groupe contenant le nœud, `None` pour le groupe racine."""
        parent = self._parent_element()
        return Group(self._root, parent, self._pool) if parent.tag == "Group" else None

    def _parent_element(self) -> ET.Element:
        """Élément parent, retrouvé depuis la racine du document.

        Raises:
            ValueError: nœud détaché du document (après `delete`).
        """
        # Seuls les groupes (et `Root`) contiennent des nœuds : ni champs ni historique
        containers = chain(self._root.iter("Group"), self._root.iter("Root"))
        parent = next(
            (p for p in containers if any(c is self._element for c in p)), None
        )
        if parent is None:
            msg = "nœud détaché du document"
            raise ValueError(msg)
        return parent

    def _write_icon(self, icon: int) -> None:
        """Écrit l'icône standard (retire l'icône personnalisée)."""
        _child(self._element, "IconID").text = str(icon)
        for custom in self._element.findall("CustomIconUUID"):
            self._element.remove(custom)

    def _stamp(self, tag: str) -> None:
        """Met la date `tag` de `Times` à l'instant courant."""
        _child(_child(self._element, "Times"), tag).text = _ticks(_now())

    def _require_live(self) -> None:
        """Refuse toute mutation d'une version de l'historique.

        Raises:
            ValueError: le nœud est une vue d'historique.
        """
        if self._archived:
            msg = "version d'historique en lecture seule"
            raise ValueError(msg)

    def _removable_parent(self) -> ET.Element:
        """Élément parent d'un nœud retirable (seul contrôle de la racine).

        Raises:
            ValueError: version de l'historique, nœud détaché, ou groupe racine.
        """
        self._require_live()
        parent = self._parent_element()
        if parent.tag != "Group":
            msg = _ROOT_REMOVAL
            raise ValueError(msg)
        return parent

    def move_to(self, group: "Group") -> None:
        """Déplace le nœud dans `group`.

        Args:
            group: groupe de destination.

        Raises:
            ValueError: `group` est d'un autre document, ou est le nœud ou l'un
                de ses descendants.
        """
        target = next(
            (
                g
                for g in self._root.iter("Group")
                if Group(self._root, g, self._pool) == group
            ),
            None,
        )
        if target is None or _contains(self._element, target):
            raise ValueError(_MOVE_REFUSED)
        self._relocate(self._removable_parent(), target)

    def _relocate(self, parent: ET.Element, target: ET.Element) -> None:
        """Passe le nœud de `parent` à `target` (déjà contrôlés) et date le geste."""
        parent.remove(self._element)
        target.append(self._element)
        self._stamp("LocationChanged")

    def trash(self) -> None:
        """Déplace le nœud dans la corbeille, créée si elle n'existe pas encore.

        Raises:
            ValueError: corbeille désactivée, nœud déjà dans la corbeille (ou
                la corbeille elle-même), nœud contenant la corbeille, groupe
                racine, ou version de l'historique.
        """
        parent = self._removable_parent()
        if self._root.findtext("Meta/RecycleBinEnabled", "True") != "True":
            msg = "corbeille désactivée"
            raise ValueError(msg)
        corbeille = _recycle_bin_element(self._root)
        if corbeille is None:
            corbeille = self._create_recycle_bin()
        if _contains(corbeille, self._element):
            msg = "déjà dans la corbeille"
            raise ValueError(msg)
        if _contains(self._element, corbeille):
            raise ValueError(_MOVE_REFUSED)
        self._relocate(parent, corbeille)

    def _create_recycle_bin(self) -> ET.Element:
        """Crée le groupe « Corbeille » sous la racine et le désigne dans `Meta`."""
        element = new_group_element("Corbeille")
        for tag, value in (
            ("IconID", "43"),
            ("EnableAutoType", "False"),
            ("EnableSearching", "False"),
        ):
            _child(element, tag).text = value
        self._root.findall("Root/Group")[0].append(element)
        meta = _child(self._root, "Meta")
        _child(meta, "RecycleBinUUID").text = element.findtext("UUID")
        _child(meta, "RecycleBinChanged").text = _ticks(_now())
        return element

    def delete(self) -> None:
        """Supprime définitivement le nœud et ses descendants.

        Un `DeletedObject` est ajouté pour le nœud et chacun de ses descendants.

        Raises:
            ValueError: groupe racine.
        """
        self._removable_parent().remove(self._element)
        deleted = _child(_child(self._root, "Root"), "DeletedObjects")
        when = _ticks(_now())
        for element in _walk(self._element):
            deleted.append(self._deleted_object(element, when))

    @staticmethod
    def _deleted_object(element: ET.Element, when: str) -> ET.Element:
        """Élément `DeletedObject` de `element`."""
        item = ET.Element("DeletedObject")
        item.extend(
            [
                _text_element("UUID", element.findtext("UUID", "")),
                _text_element("DeletionTime", when),
            ]
        )
        return item

    def _identity(self) -> tuple[int, UUID, int | None]:
        """Document, UUID et, pour une version d'historique, son élément."""
        return (
            id(self._root),
            self.uuid,
            id(self._element) if self._archived else None,
        )

    def __eq__(self, other: object) -> bool:
        """Même document et même UUID ; une version d'historique n'égale qu'elle.

        Une version porte l'UUID de l'entrée courante : sans son élément dans
        l'identité, elle lui serait égale (et `in`, `==` les confondraient).
        """
        return isinstance(other, _Node) and other._identity() == self._identity()

    def __hash__(self) -> int:
        return hash(self._identity())

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.uuid})"


class Entry(_Node):
    """Entrée d'un groupe (identifiant, mot de passe, champs personnalisés)."""

    def _strings(self) -> Iterator[tuple[str, str]]:
        """Couples (clé, valeur) des `String` de l'entrée."""
        for string in self._element.findall("String"):
            yield string.findtext("Key", ""), string.findtext("Value", "")

    def _string(self, key: str) -> str:
        """Valeur du `String` `key`, `""` si absent."""
        return dict(self._strings()).get(key, "")

    @property
    def title(self) -> str:
        """Titre."""
        return self._string("Title")

    @property
    def username(self) -> str:
        """Nom d'utilisateur."""
        return self._string("UserName")

    @property
    def password(self) -> str:
        """Mot de passe."""
        return self._string("Password")

    @property
    def url(self) -> str:
        """Adresse."""
        return self._string("URL")

    @property
    def notes(self) -> str:
        """Notes."""
        return self._string("Notes")

    def _is_protected(self, key: str) -> bool:
        """Champ standard protégé selon `Meta/MemoryProtection`."""
        flags = {c.tag: c.text for c in self._root.iterfind("Meta/MemoryProtection/*")}
        return flags.get(f"Protect{key}") == "True"

    def _keyed_child(self, tag: str, key: str, before: Collection[str]) -> ET.Element:
        """Enfant `tag` de clé `key`, créé au besoin avant les balises `before`."""
        found = next(
            (c for c in self._element.findall(tag) if c.findtext("Key") == key), None
        )
        if found is None:
            found = ET.Element(tag)
            found.append(_text_element("Key", key))
            self._element.insert(_index_before(self._element, before), found)
        return found

    def _set_string(self, key: str, value: str, *, protect: bool) -> None:
        """Écrit le `String` `key` (créé avant `Binary`, `AutoType` et `History`).

        `key` et `value` sont déjà contrôlés ; l'appelant horodate.
        """
        string = self._keyed_child("String", key, {"Binary", "AutoType", "History"})
        field = _child(string, "Value")
        field.text = value
        if protect:
            field.set("Protected", "True")
        else:
            field.attrib.pop("Protected", None)

    def update(self, **fields: Unpack[EntryUpdate]) -> None:
        """Modifie des champs ; la protection suit `Meta/MemoryProtection`.

        Args:
            **fields: champs à écrire (`EntryUpdate`).

        Raises:
            TypeError: champ inconnu, icône booléenne, `enabled` non booléen ou
                pièce jointe autre que `bytes`.
            ValueError: clé de `custom` ou nom de pièce jointe vide, réservé ou
                hors XML 1.0.
        """
        values = _prepared(fields, _ENTRY_PREPARE)
        if not values:
            return
        self._record_version()
        self._write(values)

    def _write(self, values: Mapping[str, Any]) -> None:
        """Écrit des champs déjà contrôlés, puis horodate."""
        for attr, value in values.items():
            if attr in _STRING_KEYS:
                key = _STRING_KEYS[attr]
                self._set_string(key, value, protect=self._is_protected(key))
            elif attr == "tags":
                _child(self._element, "Tags", before={"Times"}).text = value
            elif attr == "icon":
                self._write_icon(value)
            elif attr == "custom":
                for key, text in value.items():
                    self._set_string(key, text, protect=False)
            elif attr == "attachments":
                for name, data in value.items():
                    self._set_binary(name, data)
            else:
                self._write_autotype(value)
        self._stamp("LastModificationTime")

    def _set_binary(self, name: str, data: bytes) -> None:
        """Ajoute `data` au pool et y pointe la pièce jointe `name` (créée au besoin).

        `name` et `data` sont déjà contrôlés ; l'ancien binaire reste dans le pool.
        """
        binary = self._keyed_child("Binary", name, {"AutoType", "History"})
        # Octet d'indicateurs KDBX 4 : 0x01, protection en mémoire (comme KeePassXC)
        self._pool.append(b"\x01" + data)
        _child(binary, "Value").set("Ref", str(len(self._pool) - 1))

    def _write_autotype(self, auto: "AutoType") -> None:
        """Remplace `Enabled`, `DefaultSequence` et `Association`, garde le reste."""
        element = _child(self._element, "AutoType", before={"History"})
        _child(element, "Enabled").text = str(auto.enabled)
        _child(element, "DefaultSequence").text = auto.sequence
        for old in element.findall("Association"):
            element.remove(old)
        for window, keys in auto.associations:
            association = ET.SubElement(element, "Association")
            association.extend(
                [
                    _text_element("Window", window),
                    _text_element("KeystrokeSequence", keys),
                ]
            )

    def _record_version(self) -> None:
        """Archive l'état courant dans `History`, borné par `HistoryMaxItems`.

        `Meta/HistoryMaxItems` : -1 illimité, 10 (défaut de KeePassXC) si absent.

        Raises:
            ValueError: le nœud est une version de l'historique, ou
                `HistoryMaxItems` n'est pas un entier (avant toute écriture).
        """
        self._require_live()
        limit = int(self._root.findtext("Meta/HistoryMaxItems", "10"))
        history = _child(self._element, "History")
        version = ET.Element("Entry")
        version.extend(copy.deepcopy(c) for c in self._element if c.tag != "History")
        history.append(version)
        if limit >= 0:
            del history[: max(len(history) - limit, 0)]

    @property
    def history(self) -> list["Entry"]:
        """Versions antérieures, de la plus ancienne à la plus récente.

        Ce sont des vues en lecture seule, hors du parcours du document : `parent`
        et `path` y lèvent `ValueError`.
        """
        return [
            Entry(self._root, e, self._pool, archived=True)
            for e in self._element.findall("History/Entry")
        ]

    def set_custom_property(
        self, key: str, value: str, *, protect: bool = False
    ) -> None:
        """Crée ou remplace un champ personnalisé.

        Args:
            key: nom du champ.
            value: valeur.
            protect: valeur protégée dans le fichier.

        Raises:
            ValueError: clé vide ou réservée (`Title`, `UserName`, `Password`,
                `URL`, `Notes`), texte hors XML 1.0, ou version d'historique.
        """
        _custom_key(key)
        checked_text(value)
        self._record_version()
        self._set_string(key, value, protect=protect)
        self._stamp("LastModificationTime")

    def delete_custom_property(self, key: str) -> None:
        """Supprime un champ personnalisé.

        Args:
            key: nom du champ.

        Raises:
            KeyError: champ personnalisé absent.
            ValueError: version d'historique.
        """
        self._remove("String", key, "champ personnalisé absent", _RESERVED_KEYS)

    def delete_attachment(self, name: str) -> None:
        """Supprime une pièce jointe (son binaire reste dans le pool).

        Args:
            name: nom de la pièce jointe.

        Raises:
            KeyError: pièce jointe absente.
            ValueError: version d'historique.
        """
        self._remove("Binary", name, "pièce jointe absente")

    def _remove(
        self, tag: str, key: str, missing: str, reserved: Collection[str] = ()
    ) -> None:
        """Retire l'enfant `tag` de clé `key` en archivant une version.

        Raises:
            KeyError: aucun enfant `tag` de clé `key` hors `reserved` (`missing`).
            ValueError: version d'historique.
        """
        self._require_live()
        for item in self._element.findall(tag):
            if item.findtext("Key") == key and key not in reserved:
                self._record_version()
                self._element.remove(item)
                self._stamp("LastModificationTime")
                return
        raise KeyError(missing)

    @property
    def path(self) -> list[str]:
        """Noms des groupes depuis la racine (exclue), puis titre de l'entrée."""
        return [*Group(self._root, self._parent_element(), self._pool).path, self.title]

    @property
    def tags(self) -> tuple[str, ...]:
        """Étiquettes (séparées par `;` ou `,` dans le fichier)."""
        parts = _TAG_SEPARATORS.split(self._element.findtext("Tags", ""))
        return tuple(tag for p in parts if (tag := p.strip()))

    @property
    def icon(self) -> int:
        """Numéro de l'icône standard."""
        return int(self._element.findtext("IconID", "0"))

    @property
    def autotype(self) -> AutoType:
        """Saisie automatique."""
        auto = self._element.find("AutoType")
        if auto is None:
            return AutoType()
        return AutoType(
            enabled=auto.findtext("Enabled", "True") == "True",
            sequence=auto.findtext("DefaultSequence", ""),
            associations=tuple(
                (a.findtext("Window", ""), a.findtext("KeystrokeSequence", ""))
                for a in auto.findall("Association")
            ),
        )

    @property
    def custom_properties(self) -> dict[str, str]:
        """Champs personnalisés (clé -> valeur), hors champs standard."""
        return {k: v for k, v in self._strings() if k not in _RESERVED_KEYS}

    @property
    def protected_properties(self) -> frozenset[str]:
        """Noms des champs personnalisés protégés dans le fichier (casse ignorée)."""
        return (
            frozenset(
                string.findtext("Key", "")
                for string in self._element.findall("String")
                if any(
                    value.get("Protected", "").lower() == "true"
                    for value in string.findall("Value")
                )
            )
            - _RESERVED_KEYS
        )

    @property
    def attachments(self) -> dict[str, bytes]:
        """Pièces jointes (nom -> octets, sans l'octet d'indicateurs KDBX 4).

        Raises:
            CorruptedDatabaseError: `Ref` absent, non entier ou hors du pool.
        """
        return {
            b.findtext("Key", ""): self._pool[self._ref(b)][1:]
            for b in self._element.findall("Binary")
        }

    def _ref(self, binary: ET.Element) -> int:
        """Indice du pool désigné par `Binary/Value/@Ref`, contrôlé.

        Raises:
            CorruptedDatabaseError: `Ref` absent, non entier, trop long ou hors
                du pool (message sans contenu).
        """
        value = binary.find("Value")
        ref = "" if value is None else value.get("Ref", "")
        valid = ref.isascii() and ref.isdigit() and len(ref) <= _MAX_REF_DIGITS
        if not valid or int(ref) >= len(self._pool):
            msg = "pièce jointe : référence au pool absente ou invalide"
            raise CorruptedDatabaseError(msg)
        return int(ref)


class Group(_Node):
    """Groupe d'entrées et de sous-groupes."""

    @property
    def name(self) -> str:
        """Nom du groupe."""
        return self._element.findtext("Name", "")

    @property
    def path(self) -> list[str]:
        """Noms des groupes depuis la racine (exclue) jusqu'au groupe (inclus)."""
        parent = self.parent
        return [] if parent is None else [*parent.path, self.name]

    @property
    def notes(self) -> str:
        """Notes du groupe."""
        return self._element.findtext("Notes", "")

    @property
    def icon(self) -> int:
        """Numéro de l'icône standard."""
        return int(self._element.findtext("IconID", "0"))

    def update(self, **fields: Unpack[GroupUpdate]) -> None:
        """Modifie le nom ou les notes.

        Args:
            **fields: champs à écrire (`GroupUpdate`).

        Raises:
            TypeError: champ inconnu ou icône booléenne.
        """
        values = _prepared(fields, _GROUP_PREPARE)
        for attr, value in values.items():
            if attr == "icon":
                self._write_icon(value)
            else:
                _child(self._element, _GROUP_KEYS[attr]).text = value
        if values:
            self._stamp("LastModificationTime")

    def add_entry(self, title: str, **fields: Unpack[EntryFields]) -> Entry:
        """Ajoute une entrée.

        Args:
            title: titre.
            **fields: autres champs (`EntryFields`).

        Returns:
            L'entrée créée.

        Raises:
            TypeError: champ inconnu, icône booléenne, `enabled` non booléen ou
                pièce jointe autre que `bytes`.
            ValueError: clé de `custom` ou nom de pièce jointe vide, réservé ou
                hors XML 1.0.
        """
        values = _prepared({"title": title, **fields}, _ENTRY_PREPARE)
        auto = ET.Element("AutoType")
        auto.extend(
            [
                _text_element("Enabled", "True"),
                _text_element("DataTransferObfuscation", "0"),
            ]
        )
        element = ET.Element("Entry")
        element.extend(
            [
                _text_element("UUID", base64.b64encode(uuid4().bytes).decode()),
                _text_element("IconID", "0"),
                _new_times(),
                auto,
                ET.Element("History"),
            ]
        )
        entry = Entry(self._root, element, self._pool)
        entry._write(values)  # noqa: SLF001 - création : pas de version à archiver
        self._element.append(element)
        return entry

    def add_group(self, name: str, **fields: Unpack[GroupFields]) -> Self:
        """Ajoute un sous-groupe.

        Args:
            name: nom.
            **fields: autres champs (`GroupFields`).

        Returns:
            Le groupe créé.

        Raises:
            TypeError: champ inconnu ou icône booléenne.
        """
        element = new_group_element(name)
        group = type(self)(self._root, element, self._pool)
        group.update(**fields)
        self._element.append(element)
        return group

    def _scan(self, *, recursive: bool) -> Iterator[ET.Element]:
        """Sous-groupes à parcourir, corbeille exclue (sauf si la recherche en part)."""
        bin_uuid = self._root.findtext("Meta/RecycleBinUUID")
        return _subgroups(self._element, bin_uuid, deep=recursive)

    def find_entries(
        self, *, recursive: bool = True, **criteria: Unpack[EntryCriteria]
    ) -> list[Entry]:
        """Cherche des entrées (historique et corbeille exclus).

        La corbeille n'est parcourue que si la recherche part d'elle.

        Args:
            recursive: parcourt aussi les sous-groupes.
            **criteria: critères (`EntryCriteria`), tous satisfaits.

        Returns:
            Les entrées trouvées, dans l'ordre du document.

        Raises:
            TypeError: critère inconnu.
        """
        check_fields(criteria, _ENTRY_TESTS)
        _refuse_str(criteria.get("tags"), "tags")
        scope = [self._element, *(self._scan(recursive=True) if recursive else ())]
        return [
            entry
            for element in scope
            for entry in Group(self._root, element, self._pool).entries
            if all(_ENTRY_TESTS[k](entry, v) for k, v in criteria.items())
        ]

    def find_groups(
        self, *, recursive: bool = True, **criteria: Unpack[GroupCriteria]
    ) -> list[Self]:
        """Cherche des sous-groupes (corbeille exclue, sauf si la recherche en part).

        Args:
            recursive: parcourt aussi les descendants (sinon : sous-groupes directs).
            **criteria: critères (`GroupCriteria`), tous satisfaits.

        Returns:
            Les groupes trouvés, dans l'ordre du document.

        Raises:
            TypeError: critère inconnu.
        """
        check_fields(criteria, _GROUP_TESTS)
        groups = (
            type(self)(self._root, e, self._pool)
            for e in self._scan(recursive=recursive)
        )
        return [
            g for g in groups if all(_GROUP_TESTS[k](g, v) for k, v in criteria.items())
        ]

    def group_at(self, path: Sequence[str]) -> Self | None:
        """Retrouve un sous-groupe par ses noms successifs.

        Args:
            path: noms des groupes, depuis ce groupe.

        Returns:
            Le groupe, ou `None` s'il n'existe pas.

        Raises:
            ValueError: deux sous-groupes de même nom sur le chemin.
        """
        _refuse_str(path, "path")
        group = self
        for name in path:
            matches = [g for g in group.subgroups if g.name == name]
            if len(matches) > 1:
                msg = "plusieurs sous-groupes portent le même nom"
                raise ValueError(msg)
            if not matches:
                return None
            group = matches[0]
        return group

    @property
    def entries(self) -> list[Entry]:
        """Entrées directes du groupe."""
        return [
            Entry(self._root, e, self._pool) for e in self._element.findall("Entry")
        ]

    @property
    def subgroups(self) -> list[Self]:
        """Sous-groupes directs."""
        return [
            type(self)(self._root, g, self._pool)
            for g in self._element.findall("Group")
        ]
