"""Scanner reseau via l'API locale du routeur ASUS."""

from typing import Any

from linuxtools.logging.base import Logger
from linuxtools.network.base import NetworkScanner
from linuxtools.network.config import NetworkConfig
from linuxtools.network.models import NetworkDevice
from linuxtools.network.router._nvram import (
    _parse_custom_clientlist,
    _parse_nvram_reservations,
)
from linuxtools.network.router.client import (
    RouterAuthError,
    RouterConfig,
)
from linuxtools.network.vendors import (
    _infer_type_from_vendor,
)
from linuxtools.webapi.apps.asus_router import AsusRouterClient
from linuxtools.webapi.core.exceptions import AuthError

# Longueur d'une adresse MAC textuelle (aa:bb:cc:dd:ee:ff).
_LONGUEUR_MAC = 17


def _resolve_ip(
    client: dict[str, Any],
    mac: str,
    leases: dict[str, str],
    reservations: dict[str, tuple[str, str]],
) -> str:
    """Resout l'IP d'un client depuis les baux et reservations.

    Args:
        client: Dict client brut du routeur.
        mac: Adresse MAC normalisee.
        leases: Dict {mac: ip} des baux DHCP.
        reservations: Dict {mac: (fixed_ip, dns_name)}.

    Returns:
        Adresse IP ou chaine vide.
    """
    ip: str = client.get("ip", "")
    # comparaison de valeur, aucun bind
    if not ip or ip == "0.0.0.0":  # noqa: S104  # nosec B104
        ip = leases.get(mac, "")
    if not ip:
        fixed_ip_fallback, _ = reservations.get(mac, (None, None))
        ip = fixed_ip_fallback or ""
    return ip


def _resolve_hostname(client: dict[str, Any]) -> str:
    """Resout le hostname depuis nickName ou name DHCP.

    nickName = nom personnalise dans l'UI routeur ;
    name = hostname DHCP envoye par l'appareil.

    Args:
        client: Dict client brut du routeur.

    Returns:
        Hostname ou chaine vide.
    """
    nickname: str = client.get("nickName", "").strip()
    return nickname or str(client.get("name", "")).strip()


def _resolve_device_type(client: dict[str, Any], vendor: str) -> str:
    """Resout le type de peripherique depuis dpiDevice ou vendor.

    Args:
        client: Dict client brut du routeur.
        vendor: Chaine vendeur OUI.

    Returns:
        Type de peripherique.
    """
    return client.get("dpiDevice", "").strip() or _infer_type_from_vendor(vendor)


class AsusRouterScanner(NetworkScanner):
    """Scanner reseau via l'API locale du routeur ASUS.

    Ne necessite pas de privileges root.
    Les credentials sont passes via RouterConfig.

    Attributes:
        _router_config: Configuration routeur.
        _logger: Logger optionnel.
        _client: Client HTTP.
        _online_only: Ecarte les clients dits hors ligne.
        offline_skipped: Nombre de clients ecartes au dernier scan.
    """

    def __init__(
        self,
        router_config: RouterConfig,
        logger: Logger | None = None,
        client: AsusRouterClient | None = None,
        *,
        online_only: bool = False,
    ) -> None:
        """Initialise le scanner routeur.

        Args:
            router_config: Configuration de connexion.
            logger: Logger optionnel.
            client: Client HTTP optionnel (injection).
            online_only: Ecarte les clients que le routeur dit hors ligne.
        """
        self._online_only = online_only
        self._router_config = router_config
        self._logger = logger
        # logger non transmis au client `linuxtools.webapi` : son parametre
        # `logger` attend un logging.Logger (stdlib), incompatible
        # avec l'ABC linuxtools.logging.base.Logger (log_info/
        # log_warning/log_error vs info/warning). Le logging propre a
        # cet adaptateur (self._logger) reste inchange ci-dessous.
        self._client = client or AsusRouterClient(
            router_config.url,
            router_config.username,
            router_config.password,
            verify_tls=router_config.verify_tls,
            timeout=router_config.timeout,
        )

    def scan(self, config: NetworkConfig) -> list[NetworkDevice]:
        """Scanne le reseau via l'API du routeur.

        Args:
            config: Configuration reseau (parametre ABC,
                non utilise pour la requete HTTP).

        Returns:
            Liste des peripheriques connus du routeur, hors ligne compris ;
            avec online_only, sans ceux qu'il dit hors ligne.

        Raises:
            RouterAuthError: Si l'authentification echoue.
            RuntimeError: Si la requete echoue.
        """
        del config  # contrat de l'ABC, non utilisé ici
        # Remis à zéro d'emblée : un scan en échec ne garde pas l'ancien compte.
        self.offline_skipped = 0
        try:
            self._client.login()
        except AuthError as exc:
            raise RouterAuthError(str(exc)) from exc
        try:
            raw_clients = self._client.get_clients()
            leases = self._client.get_dhcp_leases()
            nvram = self._client.get_nvram(
                "dhcp_staticlist",
                "dhcp_hostnames",
                "custom_clientlist",
            )
            reservations = _parse_nvram_reservations(
                nvram.get("dhcp_staticlist", ""),
                nvram.get("dhcp_hostnames", ""),
            )
            custom_clients = _parse_custom_clientlist(
                nvram.get("custom_clientlist", "")
            )
            raw_clients = self._merge_offline_clients(
                raw_clients,
                custom_clients,
                leases,
                reservations,
            )
            if self._online_only:
                # Seul "0" écarte : dit par le routeur, ou posé par
                # _merge_offline_clients sur une entrée de custom_clientlist
                # absente de get_clientlist, même avec un bail.
                online = [c for c in raw_clients if c.get("isOnline") != "0"]
                self.offline_skipped = len(raw_clients) - len(online)
                raw_clients = online
            devices = self._parse_clients(raw_clients, leases, reservations)
        finally:
            self._client.logout()
        if self._logger:
            self._logger.log_info(
                f"Routeur : {len(devices)} peripherique(s) decouvert(s)"
            )
        return devices

    def _merge_offline_clients(
        self,
        raw_clients: list[dict[str, Any]],
        custom_clients: dict[str, str],
        leases: dict[str, str],
        reservations: dict[str, tuple[str, str]],
    ) -> list[dict[str, Any]]:
        """Ajoute les clients offline depuis custom_clientlist.

        Les clients deja presents dans raw_clients (online)
        sont conserves tels quels. Les clients memorises
        dans custom_clientlist mais absents de raw_clients
        sont ajoutes comme entrees offline si leur IP est
        connue (bail DHCP ou reservation statique).

        Args:
            raw_clients: Clients online retournes par
                get_clientlist.
            custom_clients: Dict {mac: nickname} depuis
                custom_clientlist NVRAM.
            leases: Dict {mac: ip} des baux DHCP actifs.
            reservations: Dict {mac: (fixed_ip, dns_name)}
                des reservations statiques.

        Returns:
            Liste etendue incluant les clients offline.
        """
        online_macs: set[str] = {c.get("mac", "").lower() for c in raw_clients}
        result = list(raw_clients)
        for mac, nickname in custom_clients.items():
            if mac in online_macs:
                continue
            ip = leases.get(mac, "")
            if not ip:
                fixed, _ = reservations.get(mac, (None, None))
                ip = fixed or ""
            result.append(
                {
                    "mac": mac,
                    "ip": ip,
                    "isOnline": "0",
                    "nickName": nickname,
                    "vendor": "",
                    "dpiDevice": "",
                    "ipMethod": ("Manual" if mac in reservations else ""),
                }
            )
        return result

    def _parse_clients(
        self,
        raw: list[dict[str, Any]],
        leases: dict[str, str],
        reservations: dict[str, tuple[str, str]],
    ) -> list[NetworkDevice]:
        """Parse les clients bruts en NetworkDevice.

        Utilise nickName > name pour le hostname,
        dpiDevice pour le type, et les reservations DHCP
        statiques pour fixed_ip et dns_name.

        Args:
            raw: Liste de dicts clients du routeur.
            leases: Dict {mac_lowercase: ip} des baux DHCP.
            reservations: Dict {mac: (fixed_ip, dns_name)}
                des reservations statiques du routeur.

        Returns:
            Liste de NetworkDevice valides.
        """
        devices: list[NetworkDevice] = []
        for client in raw:
            mac = client.get("mac", "").lower()
            if len(mac) != _LONGUEUR_MAC:
                continue
            ip = _resolve_ip(client, mac, leases, reservations)
            hostname = _resolve_hostname(client)
            vendor = client.get("vendor", "")
            device_type = _resolve_device_type(client, vendor)
            fixed_ip, dns_name = reservations.get(mac, (None, None))
            if not fixed_ip and (client.get("ipMethod", "") == "Manual"):
                fixed_ip = ip
            try:
                devices.append(
                    NetworkDevice(
                        ip=ip,
                        mac=mac,
                        hostname=hostname,
                        vendor=vendor,
                        device_type=device_type,
                        fixed_ip=fixed_ip,
                        dns_name=dns_name,
                    )
                )
            except ValueError:
                continue
        return devices
