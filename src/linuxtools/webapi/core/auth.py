"""Stratégies d'authentification pour les clients d'API.

Chaque stratégie produit les en-têtes HTTP à injecter dans les
requêtes, selon le schéma d'authentification de l'application cible.
"""

import base64
import logging
import time
import urllib.parse
from abc import ABC, abstractmethod
from collections.abc import Callable
from http import HTTPStatus
from logging import Logger

import requests

from linuxtools.webapi.core.exceptions import AuthError
from linuxtools.webapi.core.json_payload import JsonPayload

# Endpoint d'échange/rafraîchissement de jetons Spotify.
_SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"  # noqa: S105 — URL publique, pas un secret
# Marge de sécurité avant expiration réelle, en secondes.
_EXPIRY_MARGIN = 30.0
# User-Agent exigé par le firmware ASUS sur /login.cgi. Sans lui, le
# routeur renvoie la page de login HTML (Main_Login.asp) en HTTP 200
# au lieu du JSON portant asus_token — mesuré le 2026-09-05 sur
# RT-AX88U. Défini ici, où vit le login ; AsusRouterClient._HEADERS le
# référence plutôt que de le redéclarer.
ASUS_USER_AGENT = "asusrouter-Android-DUTUtil-1.0.0.245"


class AuthStrategy(ABC):
    """Stratégie d'authentification produisant les en-têtes HTTP."""

    @abstractmethod
    def headers(self) -> dict[str, str]:
        """Retourne les en-têtes d'authentification à injecter.

        Returns:
            Dictionnaire d'en-têtes HTTP.
        """

    @staticmethod
    def _require_secret(value: str | None, message: str) -> str:
        """Garantit qu'un secret mis en cache est présent avant émission.

        Filet de sécurité pour les stratégies à authentification
        paresseuse : après un appel de (ré)authentification qui vient de
        s'exécuter sans lever, le secret mis en cache doit être un `str`
        non-None — jamais le littéral `None` interpolé dans un en-tête
        HTTP envoyé au réseau (finding F178, récidive du méta-défaut
        F164 : le garde F172 n'avait fermé qu'une instance du motif, pas
        la classe `AuthStrategy` qui les partage toutes).

        Args:
            value: Secret mis en cache (`str | None`).
            message: Message de l'`AuthError` si `value` est toujours
                `None` — chemin structurellement inatteignable si la
                (ré)authentification est correcte : filet de sécurité,
                pas un cas d'usage normal.

        Raises:
            AuthError: Si `value` est `None`.
        """
        if value is None:  # pragma: no cover
            raise AuthError(message)
        return value


class ApiKeyAuth(AuthStrategy):
    """Authentification par clé d'API dans un en-tête.

    Exemple : Immich attend la clé dans l'en-tête ``x-api-key``.
    """

    def __init__(
        self,
        api_key: str,
        header_name: str = "x-api-key",
    ) -> None:
        """Initialise la stratégie.

        Args:
            api_key: Clé d'API secrète.
            header_name: Nom de l'en-tête portant la clé.

        Raises:
            ValueError: Si api_key ou header_name est vide.
        """
        if not api_key or not api_key.strip():
            raise ValueError("api_key requis")
        if not header_name or not header_name.strip():
            raise ValueError("header_name requis")
        self._api_key = api_key
        self._header_name = header_name

    def headers(self) -> dict[str, str]:
        """Retourne l'en-tête portant la clé d'API."""
        return {self._header_name: self._api_key}


class BearerAuth(AuthStrategy):
    """Authentification par jeton Bearer (en-tête Authorization)."""

    def __init__(self, token: str) -> None:
        """Initialise la stratégie.

        Args:
            token: Jeton d'accès.

        Raises:
            ValueError: Si token est vide.
        """
        if not token or not token.strip():
            raise ValueError("token requis")
        self._token = token

    def headers(self) -> dict[str, str]:
        """Retourne l'en-tête Authorization Bearer."""
        return {"Authorization": f"Bearer {self._token}"}


class BasicAuth(AuthStrategy):
    """Authentification HTTP Basic (RFC 7617).

    Encode ``username:password`` en base64. Pour OpenCloud, le mot de
    passe est un App Token (jamais le mot de passe du compte).
    """

    def __init__(self, username: str, password: str) -> None:
        """Initialise la stratégie.

        Args:
            username: Identifiant du compte.
            password: Mot de passe ou App Token.

        Raises:
            ValueError: Si username ou password est vide.
        """
        if not username or not username.strip():
            raise ValueError("username requis")
        if not password or not password.strip():
            raise ValueError("password requis")
        self._username = username
        self._password = password

    def headers(self) -> dict[str, str]:
        """Retourne l'en-tête Authorization Basic (base64)."""
        raw = f"{self._username}:{self._password}".encode()
        token = base64.b64encode(raw).decode("ascii")
        return {"Authorization": f"Basic {token}"}


class TokenAuth(AuthStrategy):
    """Authentification par jeton dans l'en-tête Authorization.

    Produit ``Authorization: <scheme> <token>`` (ex. DRF : "Token").
    Réutilisable pour d'autres API à token (Paperless, Forgejo...).
    """

    def __init__(self, token: str, *, scheme: str = "Token") -> None:
        """Initialise la stratégie.

        Args:
            token: Jeton d'API secret.
            scheme: Préfixe du schéma (ex. "Token", "Bearer").

        Raises:
            ValueError: Si token ou scheme est vide.
        """
        if not token or not token.strip():
            raise ValueError("token requis")
        if not scheme or not scheme.strip():
            raise ValueError("scheme requis")
        self._token = token
        self._scheme = scheme

    def headers(self) -> dict[str, str]:
        """Retourne l'en-tête Authorization avec le schéma choisi."""
        return {"Authorization": f"{self._scheme} {self._token}"}


class OAuth2Auth(AuthStrategy):
    """Authentification OAuth2 par rafraîchissement de jeton.

    Rafraîchit l'access_token à partir d'un refresh_token, met en
    cache le jeton et ne le renouvelle qu'à l'approche de l'expiration.
    """

    def __init__(  # noqa: PLR0913 — API publique : OAuth2Auth exportée (aucun consommateur interne au homelab)
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        *,
        token_url: str = _SPOTIFY_TOKEN_URL,
        session: requests.Session | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        """Initialise la stratégie OAuth2.

        Args:
            client_id: Identifiant de l'application OAuth2.
            client_secret: Secret de l'application OAuth2.
            refresh_token: Jeton de rafraîchissement obtenu au bootstrap.
            token_url: Endpoint d'émission des jetons.
            session: Session requests injectable (tests).
            now: Fonction retournant l'heure courante (tests).

        Raises:
            ValueError: Si un identifiant ou jeton est vide.
        """
        if not client_id or not client_id.strip():
            raise ValueError("client_id requis")
        if not client_secret or not client_secret.strip():
            raise ValueError("client_secret requis")
        if not refresh_token or not refresh_token.strip():
            raise ValueError("refresh_token requis")
        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_token = refresh_token
        self._token_url = token_url
        self._session = session if session is not None else requests.Session()
        self._now = now
        self._access_token: str | None = None
        self._expiry: float = 0.0

    def headers(self) -> dict[str, str]:
        """Retourne l'en-tête Bearer, en rafraîchissant si nécessaire."""
        if self._access_token is None or self._is_expired():
            self._refresh()
        access_token = self._require_secret(
            self._access_token,
            "Rafraîchissement OAuth2 n'a pas produit d'access_token utilisable",
        )
        return {"Authorization": f"Bearer {access_token}"}

    def _is_expired(self) -> bool:
        """Indique si l'access_token en cache a expiré."""
        return self._now() >= self._expiry

    def _refresh(self) -> None:
        """Renouvelle l'access_token via le refresh_token.

        Raises:
            AuthError: Si l'appel échoue au niveau réseau, si le
                token endpoint ne répond pas 200, si la réponse est
                illisible ou mal formée (corps non JSON ou pas un
                objet), si l'access_token est absent ou invalide, si
                expires_in n'est pas un nombre fini et positif, ou si
                refresh_token est présent mais invalide (F169).
        """
        data = {
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
        }
        try:
            response = self._session.post(
                self._token_url,
                data=data,
                auth=(self._client_id, self._client_secret),
                timeout=30.0,
            )
        except requests.RequestException as exc:
            raise AuthError(
                "Échec de l'appel HTTP lors du rafraîchissement OAuth2"
            ) from exc
        if response.status_code != HTTPStatus.OK:
            # Corps volontairement non loggé (peut être sensible).
            raise AuthError(
                "Échec du rafraîchissement OAuth2",
                status_code=response.status_code,
            )
        payload = JsonPayload.from_response(response, label="OAuth2", error=AuthError)
        access_token = payload.require_str("access_token")
        expires_in = payload.require_positive_float("expires_in", default=3600.0)
        refresh_token = payload.optional_str("refresh_token")
        # Toutes les valeurs sont extraites et validées avant toute
        # assignation (F165) : un refresh_token invalide ne doit jamais
        # laisser un access_token/expiry partiellement mis à jour derrière
        # une AuthError — l'appelant qui retry doit revoir l'erreur, pas un
        # succès silencieux basé sur une réponse mal formée.
        self._access_token = access_token
        self._expiry = self._now() + expires_in - _EXPIRY_MARGIN
        if refresh_token is not None:
            self._refresh_token = refresh_token


class PiholeSidAuth(AuthStrategy):
    """Authentification Pi-hole v6 par app-password → session (sid).

    Échange le mot de passe applicatif contre un ``sid`` via
    ``POST /api/auth``, le met en cache et le renouvelle avant
    expiration (30 min par défaut côté FTL, prolongée par toute
    action authentifiée). Un secret par cible : chaque Pi-hole a son
    propre app-password.
    """

    def __init__(
        self,
        base_url: str,
        app_password: str,
        *,
        session: requests.Session | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        """Initialise la stratégie.

        Args:
            base_url: URL racine de l'instance Pi-hole ciblée (sert
                uniquement à joindre ``/api/auth`` — c'est la même URL
                que celle du client qui utilisera cette stratégie).
            app_password: Mot de passe applicatif Pi-hole
                (app-password, pas le mot de passe web).
            session: Session requests injectable (tests).
            now: Fonction retournant l'heure courante (tests).

        Raises:
            ValueError: Si base_url ou app_password est vide.
        """
        if not base_url or not base_url.strip():
            raise ValueError("base_url requis")
        if not app_password or not app_password.strip():
            raise ValueError("app_password requis")
        self._base_url = base_url.rstrip("/")
        self._app_password = app_password
        self._session = session if session is not None else requests.Session()
        self._now = now
        self._sid: str | None = None
        self._expiry: float = 0.0

    def headers(self) -> dict[str, str]:
        """Retourne l'en-tête X-FTL-SID, en (ré)authentifiant si besoin."""
        if self._sid is None or self._is_expired():
            self._authenticate()
        sid = self._require_secret(
            self._sid,
            "Authentification Pi-hole n'a pas produit de sid utilisable",
        )
        return {"X-FTL-SID": sid}

    def _is_expired(self) -> bool:
        """Indique si le sid en cache a expiré (avec marge)."""
        return self._now() >= self._expiry

    def _authenticate(self) -> None:
        """Échange l'app-password contre un sid via POST /api/auth.

        Raises:
            AuthError: Si l'appel échoue au niveau réseau, si la
                réponse n'est pas HTTP 200, si la réponse est
                illisible ou mal formée (corps non JSON ou pas un
                objet), si le champ 'session' est absent ou
                invalide, si la session retournée n'est pas valide
                (mauvais mot de passe, app-password absent côté
                serveur — ex. RPi3 tant que webserver.api.app_pwhash
                est vide), ou si le champ 'validity' est absent ou
                invalide.
        """
        try:
            response = self._session.post(
                f"{self._base_url}/api/auth",
                json={"password": self._app_password},
                timeout=30.0,
            )
        except requests.RequestException as exc:
            raise AuthError(
                "Échec de l'appel HTTP lors de l'authentification Pi-hole"
            ) from exc
        if response.status_code != HTTPStatus.OK:
            # Corps volontairement non loggé (peut être sensible).
            raise AuthError(
                "Échec d'authentification Pi-hole",
                status_code=response.status_code,
            )
        payload = JsonPayload.from_response(response, label="Pi-hole", error=AuthError)
        session = payload.require_object("session")
        sid = session.raw("sid")
        if (
            not session.require_bool("valid", default=False)
            or not isinstance(sid, str)
            or not sid
        ):
            # Deux politiques distinctes derrière le même AuthError : un
            # 'valid' non-bool est un payload malformé (message technique
            # générique via require_bool) ; un 'valid' == False est un
            # refus d'authentification légitime du serveur (message repris
            # de 'message' si présent, F166). raw()+isinstance reste ici
            # volontairement manuel : le repli sur 'message' exige une
            # lecture souple qu'un require_str/require_bool ne permet pas.
            message = session.raw("message")
            raise AuthError(
                message
                if isinstance(message, str) and message
                else "Session Pi-hole invalide"
            )
        validity = session.require_positive_float("validity")
        # self._sid n'est assigné qu'après validation complète (F171), même
        # principe que F165 sur OAuth2Auth : une AuthError ne doit jamais
        # laisser un état partiellement mis à jour derrière elle.
        self._sid = sid
        self._expiry = self._now() + validity - _EXPIRY_MARGIN

    def close(self) -> None:
        """Ferme la session Pi-hole côté serveur (best-effort).

        Appelle ``DELETE /api/auth`` avec le ``sid`` courant. N'échoue
        jamais : une session déjà expirée ou un réseau indisponible ne
        doit pas empêcher l'appelant de terminer proprement. Sans
        effet si aucune authentification n'a encore eu lieu.
        """
        if self._sid is None:
            return
        try:
            self._session.delete(
                f"{self._base_url}/api/auth",
                headers={"X-FTL-SID": self._sid},
                timeout=30.0,
            )
        except requests.RequestException:
            pass
        finally:
            self._sid = None


class AsusSessionAuth(AuthStrategy):
    """Authentification routeur ASUS par cookie de session (asus_token).

    Échange les identifiants admin contre un token via
    ``POST /login.cgi``, le met en cache jusqu'à expiration ou
    ``close()`` explicite. Le firmware ASUS ne propose aucun moyen
    connu de révoquer un ``asus_token`` : ``close()`` purge
    uniquement le cache local (token + cookie jar), sans notifier
    le routeur (finding F77 — la session admin reste ouverte côté
    serveur jusqu'à son expiration naturelle).
    """

    def __init__(  # noqa: PLR0913 — API publique : AsusSessionAuth exportée, construite par AsusRouterClient
        self,
        base_url: str,
        username: str,
        password: str,
        *,
        session: requests.Session | None = None,
        timeout: float = 30.0,
        logger: Logger | None = None,
    ) -> None:
        """Initialise la stratégie.

        Args:
            base_url: URL racine du routeur (sert à joindre
                ``/login.cgi`` — la même URL que celle du client
                qui utilisera cette stratégie).
            username: Nom d'utilisateur admin. Ne doit pas contenir
                ``:`` (format Basic Auth utilisé pour l'encodage).
            password: Mot de passe admin.
            session: Session requests injectable (tests, et partagée
                avec le client pour hériter du contexte TLS —
                cf. AsusRouterClient).
            timeout: Délai maximal par requête, en secondes — même
                valeur que celle transmise par AsusRouterClient.
            logger: Logger optionnel. Si None, un logger nommé
                ``webapitools.AsusSessionAuth`` est utilisé par défaut
                (même hiérarchie que le client, filtrable ensemble).

        Raises:
            ValueError: Si base_url/username/password est vide, ou si
                username contient ':'.
        """
        if not base_url or not base_url.strip():
            raise ValueError("base_url requis")
        if not username or not username.strip():
            raise ValueError("username requis")
        if not password or not password.strip():
            raise ValueError("password requis")
        if ":" in username:
            raise ValueError("username ne doit pas contenir ':'")
        self._base_url = base_url.rstrip("/")
        self._username = username
        self._password = password
        self._session = session if session is not None else requests.Session()
        self._timeout = timeout
        self._logger = logger or logging.getLogger(f"webapitools.{type(self).__name__}")
        self._token: str | None = None

    def headers(self) -> dict[str, str]:
        """Retourne le cookie asus_token, en authentifiant si besoin."""
        if self._token is None:
            self._authenticate()
        token = self._require_secret(
            self._token,
            "Authentification ASUS n'a pas produit de token utilisable",
        )
        return {"Cookie": f"asus_token={token}"}

    def _hostname(self) -> str:
        """Retourne le hostname de base_url, sans userinfo ni secret.

        Repli sur un littéral neutre (jamais base_url) si l'URL n'a
        pas de hostname extractible — évite de réintroduire par ce
        chemin le userinfo que cette méthode existe pour masquer
        (finding F126).
        """
        return urllib.parse.urlparse(self._base_url).hostname or "<hôte inconnu>"

    def _authenticate(self) -> None:
        """Échange les identifiants contre un token via POST /login.cgi.

        Le User-Agent ``ASUS_USER_AGENT`` est requis par le firmware :
        sans lui, le routeur sert sa page de login HTML en HTTP 200 au
        lieu du JSON portant ``asus_token`` (cf. constante).

        Raises:
            AuthError: Si l'appel échoue au niveau réseau, si le
                routeur répond en HTML au lieu de JSON, si le corps
                est illisible, ou si le token est absent ou invalide
                dans la réponse.
        """
        credentials = base64.b64encode(
            f"{self._username}:{self._password}".encode("ascii")
        ).decode("ascii")
        try:
            response = self._session.post(
                f"{self._base_url}/login.cgi",
                data={"login_authorization": credentials},
                headers={"User-Agent": ASUS_USER_AGENT},
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            self._logger.warning(
                "Échec de l'appel HTTP lors de l'authentification ASUS sur %s : %s",
                self._hostname(),
                type(exc).__name__,
            )
            raise AuthError(
                "Échec de l'appel HTTP lors de l'authentification ASUS "
                f"sur {self._hostname()}"
            ) from exc
        if response.status_code != HTTPStatus.OK:
            self._logger.warning(
                "Authentification ASUS refusée sur %s (HTTP %s)",
                self._hostname(),
                response.status_code,
            )
            raise AuthError(
                "Échec d'authentification routeur ASUS",
                status_code=response.status_code,
            )
        content_type = response.headers.get("Content-Type", "")
        if content_type and "application/json" not in content_type:
            raise AuthError(
                "Le routeur a répondu en "
                f"{content_type!r} au lieu de JSON : authentification "
                "refusée. Le firmware ASUS sert sa page de login en "
                "HTTP 200, ce qui ne se distingue d'un succès que par "
                "le type de contenu.",
                status_code=response.status_code,
            )
        payload = JsonPayload.from_response(
            response, label="login ASUS", error=AuthError
        )
        self._token = payload.require_str("asus_token")
        self._logger.info("Authentification ASUS réussie sur %s", self._hostname())

    def close(self) -> None:
        """Termine la stratégie : purge le token en cache (fin de vie).

        Aucun appel réseau n'est effectué : le routeur ASUS ne
        propose aucun moyen connu de révoquer un ``asus_token`` —
        ``GET /Logout.asp`` ne ferme que la session distincte du
        flux navigateur, jamais celle du flux « app » utilisée ici
        (mesuré par test A/B réel sur RT-AX88U le 2026-09-22,
        finding F77). La session admin reste donc ouverte côté
        routeur jusqu'à son expiration naturelle par le firmware,
        quel que soit l'appel à ``close()``/``logout()``.
        """
        self.invalidate()

    def invalidate(self) -> None:
        """Purge le token en cache et le cookie jar, sans appel réseau.

        Deux intentions d'appel distinctes déclenchent cette purge :
        une fin de vie explicite de la stratégie (``close()``) ou
        une reprise après qu'un appelant a détecté que le token en
        cache est probablement déjà refusé par le routeur (401/403).
        Dans les deux cas, le prochain ``headers()`` ré-authentifiera
        automatiquement (cache paresseux existant) — ce firmware n'a
        aucune notion de session « fermée » côté serveur (cf.
        ``close()``).

        Purge aussi ``asus_token`` du cookie jar de la session
        (défensif : le routeur pourrait renvoyer ce cookie via
        ``Set-Cookie`` en plus du corps JSON de ``/login.cgi`` — non
        observé, jamais vérifié — le jar d'une session partagée et
        de durée de vie supérieure au token ne doit pas le retenir
        après une purge).
        """
        requests.cookies.remove_cookie_by_name(self._session.cookies, "asus_token")
        self._token = None
