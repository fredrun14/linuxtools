"""Client HTTP pour l'API locale du routeur ASUS RT-AX88U."""

import re
from http import HTTPStatus
from logging import Logger
from typing import Any, ClassVar, cast

import requests

from linuxtools.network.validators import validate_mac
from linuxtools.webapi.core.auth import ASUS_USER_AGENT, AsusSessionAuth
from linuxtools.webapi.core.client import BaseApiClient
from linuxtools.webapi.core.exceptions import ApiError, AuthError, NotFoundError
from linuxtools.webapi.core.lan import lan_session

_MAC_FILTER_MODES = frozenset({"allow", "deny", "disabled"})
_MAC_FILTER_BANDS = frozenset({0, 1})
# Les 4 clés que set_static_reservations exige dans dhcp_cfg — source
# unique pour le garde et le message d'erreur (les 2 seuls endroits
# exécutés, finding F65). La docstring de la méthode les répète en
# prose par choix assumé (cf. plan du cluster C6) : une docstring
# publique ne peut pas dériver mécaniquement d'une constante privée.
_DHCP_CFG_REQUIRED_KEYS = (
    "dhcp_start",
    "dhcp_end",
    "dhcp_enable_x",
    "dhcp_lease",
)
_DHCP_CFG_REQUIRED_KEYS_TEXTE = (
    ", ".join(_DHCP_CFG_REQUIRED_KEYS[:-1]) + " et " + _DHCP_CFG_REQUIRED_KEYS[-1]
)
# Dupliquée depuis linuxtools.network.router._nvram : détail interne
# de 30 caractères, pas une dépendance supplémentaire à linuxtools.
# Longueur d'une adresse MAC au format aa:bb:cc:dd:ee:ff.
_MAC_LENGTH = 17
# Champs minimum d'une ligne de bail dnsmasq : timestamp mac ip.
_LEASE_MIN_FIELDS = 3
_NVRAM_KEY_RE = re.compile(r"^[a-zA-Z0-9_]{1,64}$")
# Corps mesuré sur RT-AX88U le 2026-09-05 (cf. note vault
# "ASUS Router (client) – Fonctionnement") : le firmware sert cette
# page de login en HTTP 200 quand la session est absente/expirée,
# y compris sur les endpoints d'écriture (/start_apply.htm).
_SESSION_EXPIREE_MARQUEUR = b"Main_Login.asp"


class AsusRouterClient(BaseApiClient):
    """Client HTTP pour l'API locale du routeur ASUS RT-AX88U.

    Une instance = un routeur. Sans session injectée, le contexte TLS
    est permissif par défaut (``verify_tls=None`` ⇒ ``verify=False``
    sur la session créée en interne) : les interfaces d'admin des
    routeurs grand public (ASUS/Merlin inclus) utilisent un certificat
    auto-signé, jamais renouvelé par une CA publique. L'URL reste
    restreinte aux plages LAN privées par ``require_lan_url()``,
    ce qui limite le risque d'une vérification désactivée à une
    usurpation déjà possible sur le réseau local lui-même.
    La connexion réelle est épinglée à l'IP validée lorsque ``base_url``
    porte un hostname (anti DNS-rebinding, cf. ``require_lan_url``).
    Une session injectée conserve sa propre configuration ``verify`` tant que
    ``verify_tls`` n'est pas fourni explicitement (cf. docstring de
    ``__init__``). Si une session injectée n'a elle-même aucun
    ``verify`` positionné, elle hérite du défaut ``requests``
    (``True``) et lèvera une ``SSLError`` sur le certificat auto-signé
    du routeur : fournir ``verify_tls`` explicitement, ou positionner
    ``session.verify`` avant l'injection, pour l'éviter.

    ``login.cgi`` (dans ``AsusSessionAuth``) est déjà appelé en
    ``data=`` form-encodé. ``/appGet.cgi`` (``_hook``) et
    ``/start_apply.htm`` (``_post_form``) n'acceptent pas non plus de
    JSON : ces trois endpoints contournent donc ``.get()``/``.post()``
    hérités de ``BaseApiClient`` (qui sérialisent toujours en JSON) et
    appellent ``self._session`` directement — cf. CHANGELOG.
    ``AsusSessionAuth.close()`` n'appelle plus aucun endpoint : le
    firmware ne propose aucun moyen connu de révoquer un
    ``asus_token`` (finding F77).
    """

    # Référence la constante de core.auth : le User-Agent est une
    # exigence du firmware, pas une préférence du client. La dupliquer
    # laisserait les deux copies diverger.
    _HEADERS: ClassVar[dict[str, str]] = {"User-Agent": ASUS_USER_AGENT}

    def __init__(  # noqa: PLR0913 — API publique : linuxtools, scanNetHome
        self,
        base_url: str,
        username: str,
        password: str,
        *,
        session: requests.Session | None = None,
        verify_tls: bool | None = None,
        timeout: float = 30.0,
        logger: Logger | None = None,
    ) -> None:
        """Initialise le client routeur ASUS.

        Args:
            base_url: URL racine du routeur (ex.
                ``https://192.168.50.1:8443``).
            username: Nom d'utilisateur admin.
            password: Mot de passe admin.
            session: Session requests injectable, partagée entre le
                transport et AsusSessionAuth — même connexion, même
                pattern que PiholeClient. Une nouvelle session est
                créée si None, avec ``trust_env=False`` (ignore aussi
                ``REQUESTS_CA_BUNDLE``/``.netrc`` : cf. ``lan_session``
                dans ``core/lan.py``) — injecter sa propre session
                est le seul moyen de passer par un proxy pour joindre
                le LAN. Si ``verify_tls`` n'est pas fourni
                explicitement, la configuration ``verify`` d'une
                session injectée est respectée telle quelle (cf.
                ``verify_tls``).
            verify_tls: Vérifier le certificat TLS. ``None`` (défaut) :
                ``False`` sur la session créée automatiquement (sans
                injection), inchangé sur une session injectée — sa
                configuration ``verify`` existante est respectée, pas
                écrasée. ``True``/``False`` explicite : appliqué dans
                tous les cas, y compris sur une session injectée.
            timeout: Délai maximal par requête, en secondes.
            logger: Logger optionnel.

        Raises:
            ValueError: Si base_url n'est pas une URL LAN valide (cf.
                ``require_lan_url``).
        """
        with lan_session(session, base_url, verify_when_owned=False) as active_session:
            if verify_tls is not None:
                # Choix explicite de l'appelant, appliqué tel quel —
                # y compris sur une session injectée (cf. F34).
                active_session.verify = verify_tls
            # timeout/logger transmis deux fois volontairement : le client et
            # sa stratégie d'authentification sont deux porteurs de politique
            # distincts qui reçoivent la même valeur (F69/F71) — ne pas
            # "factoriser" en ne le passant qu'à l'un des deux.
            auth = AsusSessionAuth(
                base_url,
                username,
                password,
                session=active_session,
                timeout=timeout,
                logger=logger,
            )
            super().__init__(
                base_url,
                auth,
                session=active_session,
                timeout=timeout,
                logger=logger,
            )
            # Référence typée : évite un cast() répété dans login()/
            # logout(), qui appellent des méthodes propres à cette
            # stratégie concrète (headers()/close()), absentes de
            # l'ABC AuthStrategy.
            self._auth_strategy = auth

    def login(self) -> None:
        """Force l'authentification immédiate auprès du routeur.

        Sans appel explicite, l'authentification est de toute façon
        déclenchée paresseusement au premier appel nécessitant le
        cookie de session (cf. ``AsusSessionAuth.headers``). Cette
        méthode reste publique pour ne pas changer le contrat déjà
        utilisé par les adaptateurs appelants (temps 2/3 du chantier).

        Raises:
            AuthError: Si l'authentification échoue (identifiants
                refusés, réponse HTML/illisible, token absent, ou
                échec réseau sur ``POST /login.cgi``).
        """
        self._auth_strategy.headers()

    def logout(self) -> None:
        """Purge la session en cache.

        Le routeur ne propose aucun moyen connu de révoquer
        réellement le token, cf. ``AsusSessionAuth.close``.
        """
        self._auth_strategy.close()

    # Factorise le bloc réseau + mapping d'erreurs dupliqué
    # entre _hook/_post_form (findings F07/F22).
    def _post_form_request(
        self,
        url_path: str,
        payload: dict[str, str],
        *,
        resource_label: str,
    ) -> requests.Response:
        """POST form-urlencoded avec headers ASUS, erreurs communes mappées.

        Factorise l'appel réseau et le mapping des erreurs
        protocolaires (réseau, 401/403, 404) partagé par
        ``_hook``/``_post_form``. L'appelant reste responsable du
        garde de statut « succès » (diffère entre JSON et
        HTML/redirect) et du décodage du corps.

        Args:
            url_path: Chemin relatif à l'URL de base (ex.
                ``/appGet.cgi``).
            payload: Champs form-encodés à envoyer.
            resource_label: Groupe nominal qualifié, article inclus,
                décrivant la ressource visée dans les messages
                d'erreur réseau/404 (ex. ``f"le hook {hook!r}"``,
                ``f"le chemin {path!r}"``).

        Returns:
            La réponse HTTP brute (statuts réseau/401/403/404 déjà
            exclus).

        Raises:
            ApiError: Si la requête échoue au niveau réseau.
            AuthError: Si le routeur renvoie 401 ou 403, ou si
                l'authentification paresseuse échoue (identifiants
                refusés, réponse illisible, échec réseau sur le
                login).
            NotFoundError: Si le routeur renvoie 404.
        """
        try:
            response = self._session.request(
                "POST",
                f"{self._base_url}{url_path}",
                data=payload,
                headers={**self._HEADERS, **self._auth.headers()},
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            self._log("warning", f"Échec de l'appel HTTP sur {resource_label}")
            raise ApiError(f"Échec de l'appel HTTP sur {resource_label}") from exc
        if response.status_code in (401, 403):
            # Volontairement pas d'invalidate() ici : un 401/403
            # signale un refus d'identifiants, pas une session
            # expirée. Vider le cache pousserait le prochain appel
            # à retenter /login.cgi avec les mêmes identifiants
            # déjà rejetés (échec garanti), au risque d'un
            # verrouillage du compte admin côté firmware
            # (finding F20/F26).
            raise AuthError(
                "Authentification refusée par le routeur",
                status_code=response.status_code,
            )
        if response.status_code == HTTPStatus.NOT_FOUND:
            raise NotFoundError(
                f"Introuvable : {resource_label}",
                status_code=response.status_code,
            )
        self._log("info", f"POST {url_path} : {response.status_code}")
        return response

    def _hook(self, hook: str) -> dict[str, Any]:
        """Envoie une requête hook vers ``/appGet.cgi``.

        L'API ASUS attend un corps ``application/x-www-form-urlencoded``
        (``hook=<expr>``), jamais du JSON : ``.post()`` hérité de
        ``BaseApiClient`` ne convient donc pas ici (il sérialise
        toujours son argument en JSON via ``requests``) : passe par
        ``_post_form_request``, comme ``_post_form``.

        Args:
            hook: Expression hook ASUS (ex.
                ``get_clientlist(appobj)``).

        Returns:
            Réponse JSON décodée.

        Raises:
            ApiError: Si la requête échoue au niveau réseau, renvoie
                un statut d'erreur HTTP autre que 401/403/404, un corps
                non-JSON malgré un statut de succès (session routeur
                probablement expirée), ou un JSON valide qui n'est pas
                un objet (forme de réponse inattendue).
            AuthError: Si le routeur renvoie 401 ou 403, ou si
                l'authentification paresseuse échoue (identifiants
                refusés, réponse illisible, échec réseau sur le
                login).
            NotFoundError: Si le routeur renvoie 404.
        """
        response = self._post_form_request(
            "/appGet.cgi",
            {"hook": hook},
            resource_label=f"le hook {hook!r}",
        )
        if response.status_code >= HTTPStatus.BAD_REQUEST:
            raise ApiError(
                f"Échec requête hook {hook!r}",
                status_code=response.status_code,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            self._auth_strategy.invalidate()
            raise ApiError(
                f"Réponse illisible pour le hook {hook!r} (corps non "
                "JSON — session routeur probablement expirée)",
                status_code=response.status_code,
            ) from exc
        if not isinstance(payload, dict):
            raise ApiError(
                f"Réponse JSON inattendue pour le hook {hook!r} : "
                f"{type(payload).__name__!r} reçu au lieu d'un objet",
                status_code=response.status_code,
            )
        # isinstance() ne prouve que la nature conteneur (un dict) ;
        # rien ne garantit le type des clés/valeurs. get_nvram()
        # applique un garde plus strict un cran au-dessus, sur les
        # valeurs (str attendu).
        return cast("dict[str, Any]", payload)

    def get_clients(self) -> list[dict[str, Any]]:
        """Retourne tous les clients connus du routeur.

        Inclut les appareils actuellement connectés (``isOnline==1``)
        et les appareils connus mais hors ligne (``isOnline==0``).

        Returns:
            Liste de dicts avec ``mac``, ``ip``, ``name``, ``vendor``,
            ``isOnline``.

        Raises:
            ApiError: Si la requête échoue au niveau réseau, ou si le
                corps de la réponse n'est pas du JSON valide.
            AuthError: Si le routeur renvoie 401 ou 403, ou si
                l'authentification paresseuse échoue (identifiants
                refusés, réponse illisible, échec réseau sur le
                login).
            NotFoundError: Si le routeur renvoie 404.
        """
        data = self._hook("get_clientlist(appobj)")
        clients_raw = data.get("get_clientlist", data)
        if not isinstance(clients_raw, dict):
            return []
        return [
            {"mac": mac, **info}
            for mac, info in clients_raw.items()
            if len(mac) == _MAC_LENGTH and isinstance(info, dict)
        ]

    def get_dhcp_leases(self) -> dict[str, str]:
        """Retourne les baux DHCP actifs sous forme mac -> ip.

        Returns:
            Dictionnaire ``{mac_lowercase: ip}``.

        Raises:
            ApiError: Si la requête échoue au niveau réseau, ou si le
                corps de la réponse n'est pas du JSON valide.
            AuthError: Si le routeur renvoie 401 ou 403, ou si
                l'authentification paresseuse échoue (identifiants
                refusés, réponse illisible, échec réseau sur le
                login).
            NotFoundError: Si le routeur renvoie 404.
        """
        data = self._hook("dhcpLeaseMacList()")
        raw = data.get("dhcpLeaseMacList", "")
        leases: dict[str, str] = {}
        ignorees = 0
        for line in str(raw).strip().split("\n"):
            stripped = line.strip()
            if not stripped:
                continue
            parts = stripped.split()
            # Format dnsmasq : timestamp mac ip hostname cid
            if len(parts) >= _LEASE_MIN_FIELDS:
                mac = parts[1].lower()
                ip = parts[2]
                if len(mac) == _MAC_LENGTH and ip != "*":
                    leases[mac] = ip
                    continue
            # Fall-through : toute ligne qui n'a pas déclenché le
            # `continue` ci-dessus (moins de 3 champs, MAC invalide,
            # ou ip == "*") est comptée comme ignorée.
            ignorees += 1
        if ignorees:
            self._log("debug", f"dhcpLeaseMacList : {ignorees} ligne(s) ignorée(s)")
        return leases

    def get_nvram(self, *keys: str) -> dict[str, str]:
        """Lit des variables NVRAM du routeur.

        Args:
            *keys: Noms de variables NVRAM. Seuls les caractères
                alphanumériques et ``_`` sont acceptés (longueur
                1-64).

        Returns:
            Dictionnaire ``{cle: valeur}``. Dictionnaire vide si
            aucune clé n'est fournie, sans requête réseau.

        Raises:
            ValueError: Si une clé contient des caractères non
                autorisés.
            ApiError: Si la requête échoue au niveau réseau, si le
                corps de la réponse n'est pas du JSON valide, si le
                JSON décodé n'est pas un objet, ou si une valeur
                NVRAM retournée par le routeur n'est pas une chaîne
                (forme de réponse inattendue — dans ce dernier cas,
                ``status_code`` n'est pas renseigné : la requête HTTP
                a réussi, seul le contenu est invalide).
            AuthError: Si le routeur renvoie 401 ou 403, ou si
                l'authentification paresseuse échoue (identifiants
                refusés, réponse illisible, échec réseau sur le
                login).
            NotFoundError: Si le routeur renvoie 404.
        """
        if not keys:
            return {}
        for key in keys:
            if not _NVRAM_KEY_RE.match(key):
                raise ValueError(f"Clé NVRAM invalide : {key!r}")
        hook = ";".join(f"nvram_get({k})" for k in keys)
        raw = self._hook(hook)
        for key, value in raw.items():
            if not isinstance(value, str):
                raise ApiError(
                    f"Valeur NVRAM inattendue pour la clé {key!r} : "
                    f"{type(value).__name__!r} reçu au lieu d'une "
                    "chaîne"
                )
        return cast("dict[str, str]", raw)

    def _post_form(self, path: str, payload: dict[str, str]) -> None:
        """Poste un formulaire HTML au routeur (endpoints hors JSON).

        Factorise l'appel direct à ``self._session`` commun à
        ``set_static_reservations`` et ``set_mac_filter`` : ces deux
        endpoints (``/start_apply.htm``) répondent en HTML/redirect,
        jamais décodés.

        Args:
            path: Chemin relatif à l'URL de base (ex.
                ``/start_apply.htm``).
            payload: Champs du formulaire à envoyer, form-encodés.

        Raises:
            ApiError: Si la requête échoue au niveau réseau, ou si la
                réponse a un statut hors ``(200, 302)`` autre que
                401/403/404, ou si le corps renvoyé est la page de
                login ASUS (session routeur probablement expirée —
                l'écriture n'a pas eu lieu malgré un statut de succès
                apparent).
            AuthError: Si le routeur renvoie 401 ou 403, ou si
                l'authentification paresseuse échoue (identifiants
                refusés, réponse illisible, échec réseau sur le
                login).
            NotFoundError: Si le routeur renvoie 404.
        """
        response = self._post_form_request(
            path,
            payload,
            resource_label=f"le chemin {path!r}",
        )
        if response.status_code not in (200, 302):
            raise ApiError(
                f"Réponse inattendue : HTTP {response.status_code}",
                status_code=response.status_code,
            )
        if _SESSION_EXPIREE_MARQUEUR in response.content:
            self._auth_strategy.invalidate()
            raise ApiError(
                f"Écriture refusée sur {path!r} : le routeur a renvoyé "
                "sa page de connexion au lieu de traiter le formulaire "
                "(session routeur probablement expirée) — rien n'a été "
                "appliqué.",
                status_code=response.status_code,
            )

    def set_static_reservations(
        self,
        static_list: str,
        hostnames: str,
        dhcp_cfg: dict[str, str],
    ) -> None:
        """Envoie les réservations DHCP statiques au routeur.

        Args:
            static_list: Format NVRAM ``<MAC>IP<MAC>IP...``.
            hostnames: Format NVRAM ``<MAC>hostname...``.
            dhcp_cfg: Valeurs DHCP actuelles du routeur, lues via
                ``get_nvram``. Doit inclure ``dhcp_start``, ``dhcp_end``,
                ``dhcp_enable_x`` et ``dhcp_lease`` non vides — les envoyer
                vides écraserait la configuration DHCP existante sur le
                routeur (``dhcp_enable_x``/``dhcp_lease`` repartiraient sur
                une valeur arbitraire au lieu de refléter l'état réel).

        Raises:
            ValueError: Si dhcp_cfg ne fournit pas dhcp_start, dhcp_end,
                dhcp_enable_x et dhcp_lease (non vides).
            ApiError: Si l'envoi échoue, ou si la session routeur est
                expirée (page de connexion renvoyée au lieu d'un
                succès).
            AuthError: Si le routeur renvoie 401 ou 403, ou si
                l'authentification paresseuse échoue (identifiants
                refusés, réponse illisible, échec réseau sur le
                login).
            NotFoundError: Si le routeur renvoie 404.
        """
        if any(not dhcp_cfg.get(cle) for cle in _DHCP_CFG_REQUIRED_KEYS):
            raise ValueError(
                "dhcp_cfg doit contenir "
                f"{_DHCP_CFG_REQUIRED_KEYS_TEXTE} (valeurs actuelles du "
                "routeur, lues via get_nvram) : les envoyer vides "
                "écraserait la configuration DHCP existante"
            )
        payload = {
            "current_page": "Advanced_DHCP_Content.asp",
            "next_page": "",
            "action_mode": "apply",
            "action_script": "restart_dnsmasq",
            "action_wait": "5",
            **{cle: dhcp_cfg[cle] for cle in _DHCP_CFG_REQUIRED_KEYS},
            "dhcp_static_x": "1",
            "dhcp_staticlist": static_list,
            "dhcp_hostnames": hostnames,
        }
        self._post_form("/start_apply.htm", payload)
        self._log("info", "Réservations DHCP appliquées sur le routeur")

    def set_mac_filter(
        self,
        mode: str,
        mac_list: list[str],
        bands: list[int],
    ) -> None:
        """Configure le filtre MAC Wi-Fi du routeur.

        Envoie ``wl{band}_macmode`` et ``wl{band}_maclist_x`` pour
        chaque bande spécifiée.

        Args:
            mode: Mode du filtre — ``allow``, ``deny`` ou
                ``disabled``.
            mac_list: Adresses MAC (validées et normalisées via
                ``validate_mac`` avant envoi).
            bands: Indices des bandes à configurer (0 ou 1).

        Raises:
            ValueError: Si mode, bands ou une adresse MAC sont
                invalides, ou si mode='allow' est demandé avec une
                mac_list vide (couperait tout le Wi-Fi).
            ApiError: Si l'envoi échoue, ou si la session routeur est
                expirée (page de connexion renvoyée au lieu d'un
                succès).
            AuthError: Si le routeur renvoie 401 ou 403, ou si
                l'authentification paresseuse échoue (identifiants
                refusés, réponse illisible, échec réseau sur le
                login).
            NotFoundError: Si le routeur renvoie 404.
        """
        if mode not in _MAC_FILTER_MODES:
            raise ValueError(f"Mode de filtre invalide : {mode!r}")
        if not bands or not all(b in _MAC_FILTER_BANDS for b in bands):
            raise ValueError(f"Bandes Wi-Fi invalides : {bands!r}")
        if mode == "allow" and not mac_list:
            raise ValueError(
                "mac_list vide incompatible avec mode='allow' : "
                f"couperait le Wi-Fi de tous les appareils sur les bandes "
                f"{bands!r}"
            )
        macs = [validate_mac(mac) for mac in mac_list]
        payload: dict[str, str] = {
            "current_page": "Advanced_WAdvanced_Content.asp",
            "next_page": "",
            "action_mode": "apply",
            "action_script": "restart_wireless",
            "action_wait": "10",
        }
        maclist_str = " ".join(mac.upper() for mac in macs)
        for band in bands:
            payload[f"wl{band}_macmode"] = mode
            payload[f"wl{band}_maclist_x"] = maclist_str
        self._post_form("/start_apply.htm", payload)
        self._log(
            "info",
            f"Filtre MAC configuré : mode={mode}, "
            f"{len(macs)} adresse(s), bandes={bands}",
        )
