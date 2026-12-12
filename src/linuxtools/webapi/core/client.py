"""Client HTTP de base pour les API du homelab.

Fournit la classe abstraite BaseApiClient qui factorise
l'authentification, le retry, la gestion du rate-limit (429),
la pagination et l'export JSON. Chaque application dérive cette
classe et ne code que son URL de base et ses endpoints.
"""

import contextlib
import json
import logging
import time
from abc import ABC
from http import HTTPStatus
from logging import Logger
from pathlib import Path
from typing import Any

import requests

from linuxtools.webapi.core.auth import AuthStrategy
from linuxtools.webapi.core.exceptions import (
    ApiError,
    AuthError,
    NotFoundError,
    RateLimitError,
)

# Codes HTTP serveur qui déclenchent une nouvelle tentative.
_RETRYABLE_STATUS = frozenset({500, 502, 503, 504})


class BaseApiClient(ABC):  # noqa: B024 — base commune, aucune méthode abstraite à imposer aux sous-classes
    """Client HTTP de base pour une API du homelab.

    Le transport (authentification, retry, rate-limit, pagination,
    export JSON) est mutualisé ici ; les sous-classes n'ajoutent
    que l'URL de base et les endpoints propres à l'application.

    Note sur les `# noqa: ANN401` de ce fichier : les méthodes qui
    retournent ou reçoivent `Any` manipulent le corps JSON brut d'une
    réponse HTTP (ou les données à sérialiser en JSON via
    `export_json`) — un client HTTP générique ne connaît pas à
    l'avance la forme de ce JSON, qui dépend de l'API distante
    appelée. Même famille que la sentinelle `_RETRY: Any = object()`
    en fin de fichier.
    """

    def __init__(  # noqa: PLR0913 — API publique : BaseApiClient, base de ForgejoClient et AsusRouterClient
        self,
        base_url: str,
        auth: AuthStrategy,
        *,
        session: requests.Session | None = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        logger: Logger | None = None,
    ) -> None:
        """Initialise le client.

        Args:
            base_url: URL racine de l'API (le slash final est retiré).
            auth: Stratégie d'authentification injectée.
            session: Session requests réutilisable, injectable pour
                les tests. Une nouvelle session est créée si None.
            timeout: Délai maximal par requête, en secondes.
            max_retries: Nombre de tentatives sur 429/5xx/réseau.
            logger: Logger optionnel. Si None, un logger nommé
                ``webapitools.<NomDeLaClasse>`` est utilisé par défaut
                (au lieu de rester silencieux) — reste injectable pour
                les tests.

        Raises:
            ValueError: Si base_url est vide ou max_retries < 1.
        """
        if not base_url or not base_url.strip():
            raise ValueError("base_url requis")
        if max_retries < 1:
            raise ValueError("max_retries doit être >= 1")
        self._base_url = base_url.rstrip("/")
        self._auth = auth
        self._timeout = timeout
        self._max_retries = max_retries
        self._logger = logger or logging.getLogger(f"webapitools.{type(self).__name__}")
        self._session = session if session is not None else requests.Session()

    def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> Any:  # noqa: ANN401
        """Exécute une requête GET et retourne le JSON décodé.

        Args:
            path: Chemin relatif à l'URL de base.
            params: Paramètres de query string éventuels.

        Returns:
            Le corps JSON décodé, ou None si la réponse est vide.
        """
        return self._request("GET", path, params=params)

    def post(
        self,
        path: str,
        json_body: dict[str, Any] | None = None,
    ) -> Any:  # noqa: ANN401
        """Exécute une requête POST et retourne le JSON décodé.

        Args:
            path: Chemin relatif à l'URL de base.
            json_body: Corps JSON à envoyer.

        Returns:
            Le corps JSON décodé, ou None si la réponse est vide.
        """
        return self._request("POST", path, json_body=json_body)

    def put(
        self,
        path: str,
        json_body: dict[str, Any] | None = None,
    ) -> Any:  # noqa: ANN401
        """Exécute une requête PUT et retourne le JSON décodé.

        Args:
            path: Chemin relatif à l'URL de base.
            json_body: Corps JSON à envoyer.

        Returns:
            Le corps JSON décodé, ou None si la réponse est vide.
        """
        return self._request("PUT", path, json_body=json_body)

    def patch(
        self,
        path: str,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:  # noqa: ANN401
        """Exécute une requête PATCH et retourne le JSON décodé.

        Args:
            path: Chemin relatif à l'URL de base.
            json_body: Corps JSON à envoyer.
            params: Paramètres de query string éventuels (ex. Pi-hole
                ``restart=false`` pour éviter un redémarrage du service).

        Returns:
            Le corps JSON décodé, ou None si la réponse est vide.
        """
        return self._request("PATCH", path, params=params, json_body=json_body)

    def delete(self, path: str) -> Any:  # noqa: ANN401
        """Exécute une requête DELETE et retourne le JSON décodé.

        Args:
            path: Chemin relatif à l'URL de base.

        Returns:
            Le corps JSON décodé, ou None si la réponse est vide.
        """
        return self._request("DELETE", path)

    @staticmethod
    def export_json(data: Any, destination: Path) -> Path:  # noqa: ANN401
        """Sérialise data en JSON UTF-8 indenté dans destination.

        Args:
            data: Données sérialisables en JSON.
            destination: Chemin du fichier de sortie.

        Returns:
            Le chemin du fichier écrit.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        return destination

    def _log(self, level: str, message: str) -> None:
        """Journalise message via le logger (injecté, ou nommé par défaut).

        Args:
            level: Nom de la méthode du logger (``info``, ``warning``).
            message: Message à journaliser, sans secret ni PII.
        """
        getattr(self._logger, level)(message)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:  # noqa: ANN401
        """Exécute une requête avec retry, rate-limit et mapping d'erreurs.

        Args:
            method: Verbe HTTP (GET, POST...).
            path: Chemin relatif à l'URL de base.
            params: Paramètres de query string.
            json_body: Corps JSON pour les requêtes POST.

        Returns:
            Le corps JSON décodé, ou None si la réponse est vide.

        Raises:
            AuthError: Sur 401/403.
            NotFoundError: Sur 404.
            RateLimitError: Sur 429 après épuisement des tentatives.
            ApiError: Sur autre 4xx, 5xx persistant ou erreur réseau. Contrat :
                un échec réseau est une `ApiError` sans `status_code`, chaînée
                (`__cause__`) à la `requests.RequestException` d'origine.
        """
        url = f"{self._base_url}/{path.lstrip('/')}"
        headers = self._auth.headers()
        last_exc: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            try:
                response = self._session.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                    timeout=self._timeout,
                )
            except requests.RequestException as exc:
                last_exc = exc
                self._log(
                    "warning",
                    f"{method} {path} : erreur réseau "
                    f"(tentative {attempt}/{self._max_retries})",
                )
                self._sleep_before_retry(attempt)
                continue

            retry = self._retry_or_result(response, method, path, attempt)
            if retry is _RETRY:
                continue
            return retry

        # Toutes les tentatives réseau ont échoué.
        raise ApiError(
            f"{method} {path} : échec réseau après {self._max_retries} tentatives"
        ) from last_exc

    def _retry_or_result(
        self,
        response: requests.Response,
        method: str,
        path: str,
        attempt: int,
    ) -> Any:  # noqa: ANN401
        """Décide entre nouvelle tentative et résultat/exception.

        Args:
            response: Réponse HTTP reçue.
            method: Verbe HTTP, pour la journalisation.
            path: Chemin appelé, pour la journalisation.
            attempt: Numéro de la tentative en cours (à partir de 1).

        Returns:
            La sentinelle _RETRY pour retenter, sinon le JSON décodé.

        Raises:
            RateLimitError: Sur 429 à la dernière tentative.
            ApiError: Sur 5xx à la dernière tentative ou autre 4xx.
            AuthError: Sur 401/403.
            NotFoundError: Sur 404.
        """
        status = response.status_code
        if status == HTTPStatus.TOO_MANY_REQUESTS:
            self._log(
                "warning",
                f"{method} {path} : 429 rate-limit "
                f"(tentative {attempt}/{self._max_retries})",
            )
            if attempt == self._max_retries:
                raise RateLimitError("Quota dépassé (429)", status_code=status)
            self._sleep_before_retry(
                attempt,
                retry_after=response.headers.get("Retry-After"),
            )
            return _RETRY
        if status in _RETRYABLE_STATUS:
            self._log(
                "warning",
                f"{method} {path} : {status} serveur "
                f"(tentative {attempt}/{self._max_retries})",
            )
            if attempt == self._max_retries:
                raise ApiError(f"Erreur serveur {status}", status_code=status)
            self._sleep_before_retry(attempt)
            return _RETRY
        return self._handle_response(response, method, path)

    def _handle_response(
        self,
        response: requests.Response,
        method: str,
        path: str,
    ) -> Any:  # noqa: ANN401
        """Mappe une réponse définitive vers un résultat ou une erreur.

        Args:
            response: Réponse HTTP non susceptible d'un retry.
            method: Verbe HTTP, pour la journalisation.
            path: Chemin appelé, pour la journalisation.

        Returns:
            Le corps JSON décodé, ou None si la réponse est vide.

        Raises:
            AuthError: Sur 401/403.
            NotFoundError: Sur 404.
            ApiError: Sur tout autre code >= 400, ou si le corps
                d'une réponse par ailleurs valide est illisible
                (corps non JSON).
        """
        status = response.status_code
        if status in (401, 403):
            raise AuthError("Authentification refusée", status_code=status)
        if status == HTTPStatus.NOT_FOUND:
            raise NotFoundError("Ressource introuvable", status_code=status)
        if status >= HTTPStatus.BAD_REQUEST:
            raise ApiError(f"Erreur HTTP {status}", status_code=status)
        self._log("info", f"{method} {path} : {status}")
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise ApiError(
                "Réponse illisible (corps non JSON)",
                status_code=response.status_code,
            ) from exc

    def _sleep_before_retry(
        self,
        attempt: int,
        retry_after: str | None = None,
    ) -> None:
        """Attend avant une nouvelle tentative.

        Args:
            attempt: Numéro de la tentative écoulée (backoff = 2**attempt).
            retry_after: Valeur de l'en-tête Retry-After, si présente.
        """
        delay = 2.0**attempt
        if retry_after is not None:
            with contextlib.suppress(ValueError):
                delay = float(retry_after)
        time.sleep(delay)


# Sentinelle interne signalant qu'une requête doit être retentée.
_RETRY: Any = object()
