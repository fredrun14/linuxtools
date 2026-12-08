"""Accès sécurisé aux équipements du réseau local (validation LAN).

Source unique de la validation d'URL LAN (`require_lan_url`) et de la session
HTTP épinglée anti DNS-rebinding (`lan_session`), partagées par les clients
de `linuxtools.webapi.apps` et par les consommateurs externes.
"""

from __future__ import annotations

import contextlib
import ipaddress
import socket
import urllib.parse
from typing import TYPE_CHECKING, Any

import requests

if TYPE_CHECKING:
    from collections.abc import Iterator

    from requests.models import PreparedRequest


# Reprises telles quelles de linuxtools.network.router.client (temps
# 1/3 du chantier cross-repo ASUS, cf. CHANGELOG) — même contrat
# qu'avant l'extraction de ce module (finding F09).
_LAN_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


class _PinnedIpAdapter(requests.adapters.HTTPAdapter):
    """Épingle un hostname LAN à l'IP déjà validée (anti DNS-rebinding).

    Montée par `require_lan_url` sur le préfixe
    ``<scheme>://<hostname>[:port]`` d'une session : la connexion
    réelle part toujours vers `ip` (jamais une résolution DNS
    ultérieure, potentiellement différente de celle validée), tout en
    conservant `hostname` pour l'en-tête ``Host:`` et le SNI TLS —
    équivalent à ``curl --resolve host:port:ip``.
    """

    def __init__(self, hostname: str, ip: str, port: int | None) -> None:
        """Mémorise l'épinglage à appliquer sur les requêtes montées.

        Args:
            hostname: Hostname d'origine, conservé pour Host:/SNI.
            ip: Adresse IP validée sur laquelle la connexion réelle
                doit partir.
            port: Port d'origine, ou None si absent de l'URL.
        """
        self.pinned_hostname = hostname
        self.pinned_ip = ip
        self.pinned_port = port
        super().__init__()

    def build_connection_pool_key_attributes(
        self,
        request: PreparedRequest,
        verify: bool | str,  # noqa: FBT001 — signature imposée par HTTPAdapter (requests)
        cert: str | tuple[str, str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Substitue l'IP épinglée dans la clé de pool de connexion.

        Conserve `hostname` comme `server_hostname` (SNI) pour les
        requêtes https : sans ce recalage, le certificat TLS du
        routeur (émis pour le hostname, pas pour l'IP) serait rejeté.

        Args:
            request: Requête préparée, dont dépend le scheme.
            verify: Transmis tel quel à l'implémentation parente.
            cert: Transmis tel quel à l'implémentation parente.

        Returns:
            Le couple (host_params, pool_kwargs) de la classe parente,
            avec `host` remplacé par l'IP épinglée.
        """
        host_params, pool_kwargs = super().build_connection_pool_key_attributes(
            request, verify, cert
        )
        host_params["host"] = self.pinned_ip
        if urllib.parse.urlparse(request.url).scheme == "https":
            pool_kwargs["server_hostname"] = self.pinned_hostname
        return host_params, pool_kwargs

    def add_headers(self, request: PreparedRequest, **kwargs: object) -> None:
        """Pose l'en-tête Host: sur le hostname d'origine, port inclus.

        Sans ce recalage, l'en-tête refléterait l'IP substituée par
        `build_connection_pool_key_attributes`, pas le hostname attendu
        par le serveur cible.

        Args:
            request: Requête préparée à laquelle ajouter les en-têtes.
            **kwargs: Transmis tel quel à l'implémentation parente.
        """
        super().add_headers(request, **kwargs)
        host_header = self.pinned_hostname
        if self.pinned_port is not None:
            host_header = f"{host_header}:{self.pinned_port}"
        request.headers["Host"] = host_header


def _resolve_lan_ip(hostname: str) -> str:
    """Résout `hostname` et renvoie la première IP LAN, après contrôle de toutes.

    Args:
        hostname: Nom d'hôte (non IP) à résoudre.

    Returns:
        La première adresse résolue, en forme canonique.

    Raises:
        ValueError: Hostname non résolvable (échec fermé), résolu en
            adresse non-LAN, ou résolu vers aucune adresse utilisable.
    """
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        raise ValueError(
            f"Hostname {hostname!r} non résolvable : impossible de "
            "vérifier qu'il appartient au réseau LAN privé "
            "(échec fermé)."
        ) from None
    pinned_ip: str | None = None
    for info in infos:
        raw_ip = info[4][0]
        try:
            resolved = ipaddress.ip_address(raw_ip)
        except ValueError:
            continue
        if not any(resolved in net for net in _LAN_NETWORKS):
            raise ValueError(
                f"Hostname {hostname!r} résolu en adresse non-LAN : {raw_ip!r}."
            ) from None
        if pinned_ip is None:
            # str(resolved) plutôt que raw_ip : getaddrinfo() peut
            # renvoyer un sockaddr dont le premier élément est
            # typé `str | int` par les stubs (variante AF_PACKET),
            # alors que `resolved` est déjà une IP validée -
            # forme canonique, sans `# type: ignore`.
            pinned_ip = str(resolved)
    if pinned_ip is None:
        raise ValueError(
            f"Hostname {hostname!r} résolu vers aucune adresse utilisable."
        )
    return pinned_ip


def require_lan_url(url: str, session: requests.Session) -> None:
    """Valide qu'une URL cible exclusivement le réseau LAN privé.

    Anti-SSRF : le scheme doit être http/https et l'adresse IP
    (littérale, ou résolue depuis un hostname) doit appartenir à une
    plage LAN privée (10/8, 172.16/12, 192.168/16).

    N'accepte que des adresses IPv4 : un hostname résolu uniquement en
    IPv6 est rejeté comme non-LAN (aucune plage privée IPv6 dans
    `_LAN_NETWORKS`) — limite connue, IPv6 non supporté par ce module.

    Si `url` porte un hostname (non-IP), il est résolu une seule fois
    ici ; toutes les adresses obtenues doivent être LAN, et la
    première est épinglée sur `session` via `_PinnedIpAdapter` — la
    connexion HTTP réelle ira à cette IP (jamais une résolution DNS
    ultérieure, potentiellement différente), `Host:`/SNI restant sur
    le hostname d'origine. Si `url` porte une IP littérale, rien n'est
    monté sur `session` (aucun TOCTOU possible dans ce cas).

    Effet de bord assumé : monte un adaptateur sur `session` pour le
    préfixe ``<scheme>://<hostname>[:port]``. À appeler **après**
    obtention de la session (créée ou injectée).

    Args:
        url: URL à valider.
        session: Session sur laquelle épingler la connexion si `url`
            porte un hostname résolu — jamais utilisée si `url` porte
            déjà une IP littérale.

    Raises:
        ValueError: Si le scheme n'est pas http/https, si l'hostname
            est absent, si l'adresse IP (littérale ou résolue)
            n'appartient pas aux plages LAN privées autorisées, ou si
            le hostname n'est pas résolvable (échec fermé — une
            validation qui ne s'exécute pas n'est pas une validation).
    """
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(
            f"Scheme non autorisé : {parsed.scheme!r} (http ou https requis)"
        )
    hostname = parsed.hostname or ""
    if not hostname:
        raise ValueError(f"URL sans hostname : {url!r}")
    try:
        addr = ipaddress.ip_address(hostname)
    except ValueError:
        # Hostname non-IP : résoudre, vérifier toutes les IP (anti-SSRF)
        # et épingler la première IP LAN valide pour que la connexion
        # réelle ne dépende plus d'une résolution ultérieure
        # (anti DNS-rebinding, finding F10).
        pinned_ip = _resolve_lan_ip(hostname)
        prefix = f"{parsed.scheme}://{parsed.netloc}"
        session.mount(prefix, _PinnedIpAdapter(hostname, pinned_ip, parsed.port))
        return
    if not any(addr in net for net in _LAN_NETWORKS):
        raise ValueError(
            f"Adresse non autorisée : {hostname!r}. "
            "Seules les adresses LAN privées "
            "(10/8, 172.16/12, 192.168/16) sont acceptées."
        )


@contextlib.contextmanager
def lan_session(
    session: requests.Session | None,
    base_url: str,
    *,
    verify_when_owned: bool = True,
) -> Iterator[requests.Session]:
    """Fournit une session validée LAN, fermée si créée ici et abandonnée.

    Point d'entrée unique pour les clients `apps/` qui ciblent
    exclusivement le LAN privé (ASUS, Pi-hole) : obtient la session
    (celle injectée, ou une nouvelle si `session` est None), la
    valide/épingle via `require_lan_url` (anti-SSRF/anti-rebinding,
    finding F10), puis la cède au bloc `with`.

    Une session créée ici (pas injectée) reçoit des défauts de
    transport durcis :
    - `trust_env = False` : sans cela, un `HTTP_PROXY`/`HTTPS_PROXY`
      d'environnement route la requête via un proxy qui refait sa
      propre résolution DNS, contournant entièrement l'épinglage —
      toute la garantie LAN-only devient inopérante (finding F105).
      Effet de bord assumé : `REQUESTS_CA_BUNDLE`/`.netrc` sont aussi
      ignorés sur cette session. Un appelant qui a besoin d'un proxy
      pour joindre le LAN (ex. VPN d'entreprise) doit injecter sa
      propre session — c'est le seul seam prévu, par choix explicite
      plutôt que par effet de bord d'une variable d'environnement.
    - `verify = verify_when_owned` si demandé par l'appelant.

    Une session **injectée** garde intégralement sa configuration
    existante (`trust_env`, `verify`, proxies) et son cycle de vie :
    jamais fermée par ce context manager, jamais durcie.

    Si une exception se propage pendant `require_lan_url` ou pendant
    le corps du `with` (ex. une stratégie d'auth qui rejette des
    identifiants vides), la session créée ici est fermée avant de
    ré-lever — pas de session abandonnée ouverte. `except
    BaseException` plutôt que `ValueError` : couvre aussi une erreur
    inattendue d'une stratégie d'auth et un `KeyboardInterrupt`
    pendant la résolution DNS.

    Limite volontaire : ce helper ne doit jamais gagner un 3ᵉ
    paramètre de politique (`*_when_owned`) — si un 3ᵉ cas apparaît,
    c'est le signal qu'il faut passer à un objet « politique de
    session » dédié ou à une classe de base commune, pas empiler les
    paramètres.

    Args:
        session: Session injectée par l'appelant, ou None pour en
            créer une nouvelle.
        base_url: URL à valider (cf. `require_lan_url`).
        verify_when_owned: Valeur de `session.verify` à appliquer si
            la session est créée ici. Ignoré si `session` est
            injecté.

    Yields:
        La session validée, prête à être partagée entre transport et
        stratégie d'auth par l'appelant.

    Raises:
        ValueError: Si `require_lan_url` rejette `base_url`.
    """
    owned = session is None
    session = session if session is not None else requests.Session()
    if owned:
        session.trust_env = False
        session.verify = verify_when_owned
    try:
        require_lan_url(base_url, session)
        yield session
    except BaseException:
        if owned:
            session.close()
        raise
