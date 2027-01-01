"""Modèles d'entrée de `linuxtools.keepassxc`, validés à la construction."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

# Un libellé, un composant de dossier ou un nom d'attribut ne contient ni
# guillemet, ni barre oblique, ni caractère de contrôle (F-19).
_FORBIDDEN = re.compile(r'["/\x00-\x1f\x7f-\x9f]')
_LENGTH_RANGE = range(16, 257)


def _check_names(kind: str, names: Iterable[str]) -> None:
    """Refuse un nom vide ou contenant un caractère interdit.

    Args:
        kind: Nature du nom, pour le message.
        names: Noms à contrôler.

    Raises:
        ValueError: Nom invalide (la valeur n'est jamais citée).
    """
    for name in names:
        if not name or _FORBIDDEN.search(name):
            msg = f'{kind} invalide : vide, ou contenant « " », « / » ou un contrôle'
            raise ValueError(msg)


@dataclass(frozen=True)
class NewEntry:
    """Entrée à inscrire dans la base.

    Attributes:
        folder: Chemin du dossier de destination.
        label: Libellé (titre) de l'entrée.
        username: Nom d'utilisateur.
        attributes: Attributs personnalisés (dont le tag).
        secret: Secret fourni ; ``None`` pour en générer un.
        length: Longueur du secret généré, dans [16, 256].
        attachments: Pièces jointes (nom → octets), hors ``repr``.
    """

    folder: tuple[str, ...]
    label: str
    username: str
    attributes: Mapping[str, str] = field(default_factory=dict)
    secret: str | None = field(default=None, repr=False)
    length: int = 32
    attachments: Mapping[str, bytes] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        """Valide les champs.

        Raises:
            ValueError: Nom invalide, secret fourni vide ou longueur hors borne.
        """
        _check_names("libellé", [self.label])
        _check_names("dossier", self.folder)
        _check_names("attribut", self.attributes)
        if self.secret == "":
            msg = "secret fourni vide"
            raise ValueError(msg)
        if self.length not in _LENGTH_RANGE:
            msg = "longueur du secret hors de [16, 256]"
            raise ValueError(msg)


@dataclass(frozen=True)
class EntryView:
    """Libellé et attributs personnalisés d'une entrée.

    Ni le mot de passe, ni les pièces jointes, ni les attributs protégés n'y
    figurent.

    Attributes:
        label: Libellé (titre) de l'entrée.
        attributes: Attributs personnalisés non protégés.
    """

    label: str
    attributes: Mapping[str, str]


@dataclass(frozen=True)
class EntryQuery:
    """Requête désignant une entrée.

    Attributes:
        word: Mot entier recherché dans le libellé.
        attributes: Attributs à égalité exacte.
    """

    word: str | None = None
    attributes: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Valide la requête.

        Raises:
            ValueError: Aucun critère, ou nom d'attribut invalide.
        """
        if self.word is None and not self.attributes:
            msg = "requête sans critère : un mot ou un attribut est requis"
            raise ValueError(msg)
        _check_names("attribut", self.attributes)
