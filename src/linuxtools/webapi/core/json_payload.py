"""Lecteur de payload JSON partagé, avec accès typé champ par champ.

Point d'entrée unique pour décoder une réponse HTTP en JSON, garantir
que le résultat est un objet, et extraire chaque champ gardé par son
type réel — jamais un ``cast()`` non vérifié sur les payloads migrés
vers ce lecteur, jamais un garde recopié à la main site par site
(défaut récurrent : F149/F156/F157/F162/F163/F166, cf. plan
ADDENDUM 3).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import requests

    from linuxtools.webapi.core.exceptions import ApiError


class JsonPayload:
    """Corps JSON garanti objet, avec accès typé champ par champ.

    Point d'entrée unique pour décoder une réponse HTTP en JSON et
    en extraire des champs gardés par leur type réel — jamais un
    ``cast()`` non vérifié sur les payloads migrés vers ce lecteur
    (une quarantaine de ``cast()`` non gardés subsistent ailleurs
    dans le projet, hors périmètre de cette garantie). Toute erreur
    (décodage, forme, champ invalide) est levée comme une instance du
    type `error` passé à `from_response`, jamais une exception standard
    (`AttributeError`/`KeyError`/`ValueError`) qui échapperait au
    contrat `Raises:` de l'appelant.
    """

    def __init__(
        self,
        data: dict[str, Any],
        *,
        error: type[ApiError],
        label: str,
    ) -> None:
        """Initialise le payload déjà validé comme un objet.

        Args:
            data: Corps JSON décodé, déjà garanti être un dict.
            error: Sous-classe d'ApiError à lever pour tout champ
                invalide extrait de ce payload.
            label: Nom de la ressource/API, utilisé dans les messages.
        """
        self._data = data
        self._error = error
        self._label = label

    @classmethod
    def from_response(
        cls,
        response: requests.Response,
        *,
        label: str,
        error: type[ApiError],
        status_code: int | None = None,
    ) -> JsonPayload:
        """Décode une réponse HTTP en JsonPayload, ou lève `error`.

        Args:
            response: Réponse HTTP dont le corps doit être décodé.
            label: Nom de la ressource/API, utilisé dans les messages
                (ex. "Pi-hole", "OAuth2", "login ASUS").
            error: Sous-classe d'ApiError à lever si le décodage ou
                la forme échoue. Pas de valeur par défaut : chaque
                site déclare explicitement sa politique d'erreur.
            status_code: Code HTTP à joindre à l'exception, si
                pertinent.

        Raises:
            ApiError: (ou la sous-classe passée en `error`) si le
                corps n'est pas du JSON valide, ou si le JSON décodé
                n'est pas un objet.
        """
        try:
            payload = response.json()
        except ValueError as exc:
            raise error(
                f"Réponse {label} illisible (corps non JSON)",
                status_code=status_code,
            ) from exc
        if not isinstance(payload, dict):
            raise error(
                f"Réponse {label} mal formée (pas un objet)",
                status_code=status_code,
            )
        return cls(payload, error=error, label=label)

    def raw(self, key: str) -> object:
        """Valeur brute non typée pour `key` (None si absente).

        Échappatoire pour les cas où la validation de forme diffère
        des accesseurs ci-dessous (ex. un champ optionnel utilisé
        seulement comme message de repli, jamais comme condition
        d'échec) : ne jamais utiliser cette valeur sans un test
        `isinstance` explicite côté appelant.
        """
        return self._data.get(key)

    def require_str(self, key: str) -> str:
        """Valeur de `key` garantie `str` non vide, ou lève `error`."""
        value = self._data.get(key)
        if not isinstance(value, str) or not value:
            raise self._error(
                f"Champ {key!r} absent ou invalide dans la réponse {self._label}"
            )
        return value

    def optional_str(self, key: str) -> str | None:
        """`key` si présente et garantie `str` non vide, sinon None.

        Distingue « absent » (retourne None, laissé à l'appelant) de
        « présent mais invalide » (lève `error`) — jamais confondu,
        pour ne pas rouvrir F157 (une rotation refresh_token invalide
        ne doit ni planter silencieusement en conservant l'ancien, ni
        être traitée comme une simple absence).
        """
        if key not in self._data:
            return None
        value = self._data[key]
        if not isinstance(value, str) or not value:
            raise self._error(f"Champ {key!r} invalide dans la réponse {self._label}")
        return value

    def require_object(self, key: str) -> JsonPayload:
        """Sous-objet de `key`, ou lève `error` si absent/non-objet."""
        value = self._data.get(key)
        if not isinstance(value, dict):
            raise self._error(
                f"Champ {key!r} absent ou invalide dans la réponse {self._label}"
            )
        return JsonPayload(value, error=self._error, label=self._label)

    def require_bool(self, key: str, *, default: bool | None = None) -> bool:
        """Valeur de `key` garantie `bool`, ou lève `error`.

        `default` est une constante interne à l'appelant (jamais issue
        du payload) : si `key` est absente, elle est retournée sans
        revalidation. Si `key` est absente et `default` vaut None, ou
        si la valeur présente n'est pas un `bool`, lève `error`.
        """
        if key not in self._data:
            if default is not None:
                return default
            raise self._error(
                f"Champ {key!r} absent ou invalide dans la réponse {self._label}"
            )
        value = self._data[key]
        if not isinstance(value, bool):
            raise self._error(
                f"Champ {key!r} absent ou invalide dans la réponse {self._label}"
            )
        return value

    def require_positive_float(
        self, key: str, *, default: float | None = None
    ) -> float:
        """Valeur de `key` en float fini strictement positif.

        `default` est une constante interne à l'appelant (jamais
        issue du payload) : si `key` est absente, elle est retournée
        sans revalidation. Si `key` est absente et `default` vaut
        None, si la valeur présente est un `bool` (convertible en
        float mais jamais une durée valide), ou si elle n'est pas
        convertible en float fini strictement positif, lève `error`.
        """
        if key not in self._data:
            if default is not None:
                return default
            raise self._error(
                f"Champ {key!r} absent ou invalide dans la réponse {self._label}"
            )
        raw_value = self._data[key]
        if isinstance(raw_value, bool):
            raise self._error(
                f"Champ {key!r} absent ou invalide dans la réponse {self._label}"
            )
        try:
            value = float(raw_value)
        except (TypeError, ValueError) as exc:
            raise self._error(
                f"Champ {key!r} absent ou invalide dans la réponse {self._label}"
            ) from exc
        if not math.isfinite(value) or value <= 0:
            raise self._error(
                f"Champ {key!r} absent ou invalide dans la réponse {self._label}"
            )
        return value
