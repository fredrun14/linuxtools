"""Modèle d'une base KeePass : `Entry` et `Group`, vues sur l'arbre XML.

Un nœud ne porte que le document (`KeePassFile`) et son élément : pas de
`Logger`, pas de copie des données. Ni titre, ni nom, ni valeur de champ
n'apparaissent dans un `repr`.
"""

import base64
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Self
from uuid import UUID

# Attribut de `Entry` -> clé du `String` KeePass correspondant.
_STRING_KEYS = {
    "title": "Title",
    "username": "UserName",
    "password": "Password",
    "url": "URL",
    "notes": "Notes",
}
_TAG_SEPARATORS = re.compile(r"[;,]")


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

    def __init__(self, root: ET.Element, element: ET.Element) -> None:
        """Crée la vue.

        Args:
            root: élément racine du document (`KeePassFile`).
            element: élément `Entry` ou `Group` du nœud.
        """
        self._root = root
        self._element = element

    @property
    def uuid(self) -> UUID:
        """Identifiant du nœud."""
        return UUID(bytes=base64.b64decode(self._element.findtext("UUID", "")))

    @property
    def parent(self) -> "Group | None":
        """Groupe contenant le nœud, `None` pour le groupe racine."""
        parent = self._parent_element()
        return Group(self._root, parent) if parent.tag == "Group" else None

    def _parent_element(self) -> ET.Element:
        """Élément parent, retrouvé depuis la racine du document."""
        return next(p for p in self._root.iter() if self._element in list(p))

    def __eq__(self, other: object) -> bool:
        """Deux nœuds sont égaux s'ils ont le même document et le même UUID."""
        return (
            isinstance(other, _Node)
            and other._root is self._root
            and other.uuid == self.uuid
        )

    def __hash__(self) -> int:
        return hash((id(self._root), self.uuid))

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

    @property
    def path(self) -> list[str]:
        """Noms des groupes depuis la racine (exclue), puis titre de l'entrée."""
        return [*Group(self._root, self._parent_element()).path, self.title]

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
        reserved = set(_STRING_KEYS.values())
        return {k: v for k, v in self._strings() if k not in reserved}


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

    @property
    def entries(self) -> list[Entry]:
        """Entrées directes du groupe."""
        return [Entry(self._root, e) for e in self._element.findall("Entry")]

    @property
    def subgroups(self) -> list[Self]:
        """Sous-groupes directs."""
        return [type(self)(self._root, g) for g in self._element.findall("Group")]
