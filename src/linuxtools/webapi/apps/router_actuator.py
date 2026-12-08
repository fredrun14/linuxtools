"""Actuation d'un routeur LAN, indépendante du fabricant.

Backend ASUS (réservations DHCP + liste blanche MAC) qui wrappe
``AsusRouterClient``.
"""

import contextlib
import json
import os
import re
import stat
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from linuxtools.logging.base import Logger
from linuxtools.network import (
    DhcpIntent,
    DriftReport,
    compare_reservations,
)
from linuxtools.network.models import NetworkDevice
from linuxtools.network.validators import validate_ipv4, validate_mac
from linuxtools.webapi.apps.asus_router import AsusRouterClient
from linuxtools.webapi.core.exceptions import ApiError

# Index du champ « nom » dans une entrée dhcp_staticlist (mac>ip>dns>nom).
_NAME_FIELD_INDEX = 3

# Relecture après écriture : le routeur relance des services (httpd,
# dnsmasq) après un commit, la relecture immédiate peut échouer alors
# que l'écriture a réussi. Reprise bornée, attente croissante plafonnée
# (2 + 4 + 8 + 15 + 15 = 44 s au pire, hors durée des requêtes).
_READ_ATTEMPTS = 6
_READ_BACKOFF_START = 2.0
_READ_BACKOFF_MAX = 15.0

_APPLY_NVRAM_KEYS = (
    "dhcp_staticlist",
    "dhcp_hostnames",
    "dhcp_enable_x",
    "dhcp_start",
    "dhcp_end",
    "dhcp_lease",
    "dhcp_static_x",
)


def _decode_nvram(raw: str) -> str:
    """Décode les entités ``&#60`` / ``&#62`` du firmware ASUS.

    Substitution littérale (pas de ``html.unescape``, trop gourmand sur
    les références numériques sans point-virgule).

    Args:
        raw: Valeur NVRAM brute.

    Returns:
        La valeur avec ``<`` et ``>`` rétablis.
    """
    return raw.replace("&#60", "<").replace("&#62", ">")


def _parse_hostnames(raw: str) -> dict[str, str]:
    """Extrait ``{mac_minuscules: nom}`` de ``dhcp_hostnames``.

    Args:
        raw: Valeur NVRAM ``dhcp_hostnames`` (format ``<MAC>nom``).

    Returns:
        Le dictionnaire des noms ; une entrée illisible est sans effet
        (le nom n'est qu'informatif).
    """
    return {
        m.group(1).lower(): m.group(2).split(">")[0]
        for m in re.finditer(r"<([^>]+)>([^<]*)", _decode_nvram(raw))
    }


def _parse_static_entry(
    chunk: str, hostnames: dict[str, str], index: int
) -> NetworkDevice:
    """Parse une entrée ``MAC>IP[>DNS>HOSTNAME]`` de façon stricte.

    Args:
        chunk: Entrée décodée, sans le ``<`` initial.
        hostnames: Noms issus de ``dhcp_hostnames`` (repli).
        index: Rang de l'entrée (1-based), seul repère cité en cas
            d'erreur : le contenu (MAC, IP) n'est jamais recopié.

    Returns:
        La réservation, MAC en minuscules.

    Raises:
        ApiError: Si la MAC ou l'IPv4 est absente ou illisible.
    """
    fields = chunk.split(">")
    message = f"dhcp_staticlist : entrée n°{index} non reconnue (MAC ou IPv4 invalide)"
    try:
        mac = validate_mac(fields[0])
        ip = validate_ipv4(fields[1].strip()) if len(fields) > 1 else ""
    except ValueError as exc:
        raise ApiError(message) from exc
    if not ip:
        raise ApiError(message)
    name = fields[_NAME_FIELD_INDEX].strip() if len(fields) > _NAME_FIELD_INDEX else ""
    return NetworkDevice(
        ip=ip,
        mac=mac,
        hostname=name or hostnames.get(mac, ""),
        fixed_ip=ip,
    )


def _parse_static_list(static_list: str, hostnames_raw: str) -> list[NetworkDevice]:
    """Parse ``dhcp_staticlist`` : toute entrée non reconnue est une erreur.

    Contrairement au parseur lenient de ``linuxtools``, rien n'est
    ignoré en silence : une lecture partielle conduirait à écraser des
    réservations par une écriture en bloc.

    Args:
        static_list: Valeur NVRAM ``dhcp_staticlist``.
        hostnames_raw: Valeur NVRAM ``dhcp_hostnames``.

    Returns:
        Les réservations lues, MAC en minuscules.

    Raises:
        ApiError: Si du texte précède la première entrée ou si une
            entrée n'est pas reconnue.
    """
    decoded = _decode_nvram(static_list).strip()
    if not decoded:
        return []
    chunks = decoded.split("<")
    if chunks[0]:
        raise ApiError("dhcp_staticlist : texte inattendu avant la première entrée")
    hostnames = _parse_hostnames(hostnames_raw)
    return [
        _parse_static_entry(chunk, hostnames, index)
        for index, chunk in enumerate(chunks[1:], start=1)
    ]


def _parse_nvram_reservations(nvram: dict[str, str]) -> list[NetworkDevice]:
    """Parse (strict) les réservations d'une réponse ``get_nvram``.

    Args:
        nvram: Réponse du routeur.

    Returns:
        Les réservations lues, MAC en minuscules.

    Raises:
        ApiError: Si ``dhcp_staticlist`` est absente de la réponse (une
            liste vide implicite conduirait à effacer les réservations)
            ou si le contenu n'est pas reconnu.
    """
    if "dhcp_staticlist" not in nvram:
        raise ApiError("dhcp_staticlist absente de la réponse du routeur")
    return _parse_static_list(nvram["dhcp_staticlist"], nvram.get("dhcp_hostnames", ""))


class DhcpWriteUnconfirmedError(ApiError):
    """Erreur à partir de l'écriture : l'état du routeur est incertain.

    Attributes:
        backup: Sauvegarde brute de l'état d'origine.
    """

    def __init__(self, backup: Path, cause: BaseException | None = None) -> None:
        """Initialise l'erreur.

        Args:
            backup: Sauvegarde NVRAM faite avant l'écriture.
            cause: Dernière exception rencontrée (optionnelle). Seul son
                nom de classe est cité, jamais son texte (qui pourrait
                contenir des données du LAN). Le message ne porte donc
                ni MAC ni nom.
        """
        detail = f" (dernière erreur : {type(cause).__name__})" if cause else ""
        super().__init__(
            "écriture envoyée, relecture impossible — "
            f"état d'origine dans {backup}{detail}"
        )
        self.backup = backup


@dataclass(frozen=True)
class DhcpApplyResult:
    """Résultat d'une application des réservations DHCP.

    Attributes:
        before: Écarts constatés avant l'écriture.
        after: Écarts constatés à la relecture, avec le même
            comparateur que ``before``.
        backup: Fichier de sauvegarde brute de la NVRAM lue avant
            l'écriture.
        lost: Nombre de réservations de la cible (actives ET conservées)
            absentes de la relecture, ou relues sur une autre IP.
    """

    before: DriftReport
    after: DriftReport
    backup: Path
    lost: int = 0

    @property
    def confirmed(self) -> bool:
        """Retourne True si la relecture confirme toute la cible.

        Aucun écart à agir ET aucune réservation de la cible perdue :
        le comparateur ignore l'absence d'une non-déclarée conservée,
        d'où le contrôle explicite de ``lost``.
        """
        return not self.after.actionable and self.lost == 0


_BACKUP_KEEP = 20
_BACKUP_NAME_RE = re.compile(r"nvram-\d{8}-\d{6}\.json")


def default_backup_dir() -> Path:
    """Retourne le répertoire par défaut des sauvegardes NVRAM.

    Hors dépôt : ``${XDG_STATE_HOME:-~/.local/state}/webapitools/
    nvram-backups``. ``XDG_STATE_HOME`` n'est retenu que s'il est
    absolu (la spécification XDG impose d'ignorer une valeur relative,
    qui dépendrait du répertoire courant).

    Returns:
        Le chemin du répertoire (non créé).
    """
    state = os.environ.get("XDG_STATE_HOME")
    if state and Path(state).is_absolute():
        base = Path(state)
    else:
        base = Path.home() / ".local" / "state"
    return base / "webapitools" / "nvram-backups"


def _utc_now() -> datetime:
    """Retourne l'instant courant en UTC (horloge par défaut).

    Returns:
        Un horodatage conscient du fuseau, indépendant du fuseau local
        (noms de sauvegarde triables d'une machine à l'autre).
    """
    return datetime.now(UTC)


def _prune_backups(backup_dir: Path, keep: Path) -> None:
    """Ne garde que les ``_BACKUP_KEEP`` sauvegardes les plus récentes.

    Seuls les fichiers réguliers nommés ``nvram-AAAAMMJJ-HHMMSS.json``
    sont concernés. Un échec de suppression est sans conséquence. Le
    fichier ``keep`` (la sauvegarde qu'on vient d'écrire) n'est jamais
    supprimé, même si une horloge reculée le classe parmi les plus
    anciens.

    Args:
        backup_dir: Répertoire des sauvegardes.
        keep: Sauvegarde courante, à épargner.
    """
    backups = sorted(
        p.name
        for p in backup_dir.iterdir()
        if _BACKUP_NAME_RE.fullmatch(p.name) and p.is_file() and not p.is_symlink()
    )
    for name in backups[:-_BACKUP_KEEP]:
        if name == keep.name:
            continue
        with contextlib.suppress(OSError):
            (backup_dir / name).unlink()


def _check_private_dir(backup_dir: Path) -> None:
    """Refuse un dossier de sauvegarde non privé (avant toute écriture).

    ``mkdir(exist_ok=True)`` accepte un dossier préexistant sans en
    vérifier ni le mode ni le propriétaire, et suit un lien symbolique.

    Args:
        backup_dir: Dossier de sauvegarde, déjà créé ou préexistant.

    Raises:
        OSError: Si c'est un lien symbolique, s'il appartient à un autre
            utilisateur ou s'il est accessible au groupe ou aux autres.
    """
    info = backup_dir.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise OSError(f"{backup_dir} : lien symbolique refusé")
    if info.st_uid != os.geteuid():
        raise OSError(f"{backup_dir} : propriétaire différent, refusé")
    if info.st_mode & 0o077:
        raise OSError(
            f"{backup_dir} : dossier non privé (mode "
            f"{stat.S_IMODE(info.st_mode):04o}), attendu 0700"
        )


def _write_backup(backup_dir: Path, nvram: dict[str, str], now: datetime) -> Path:
    """Sauvegarde la NVRAM brute avant toute écriture.

    Le répertoire est créé en 0700 (un dossier préexistant doit déjà
    être privé, à nous, et non un lien symbolique) et le fichier en 0600
    (la NVRAM est une carte du LAN). ``O_EXCL`` et ``O_NOFOLLOW``
    refusent d'écraser un fichier existant ou de suivre un lien
    symbolique. Le fichier est synchronisé sur disque avant le retour.

    Args:
        backup_dir: Répertoire des sauvegardes.
        nvram: Valeurs NVRAM lues, telles que reçues.
        now: Horodatage du nom de fichier.

    Returns:
        Le chemin du fichier créé.

    Raises:
        OSError: Si le répertoire ou le fichier ne peut être créé, ou si
            le répertoire n'est pas privé.
    """
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_private_dir(backup_dir)
    path = backup_dir / f"nvram-{now:%Y%m%d-%H%M%S}.json"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(nvram, handle, indent=2)
        # sur disque avant l'écriture routeur : un crash ne perd pas
        # le seul moyen de revenir en arrière
        handle.flush()
        os.fsync(handle.fileno())
    _prune_backups(backup_dir, keep=path)
    return path


@contextlib.contextmanager
def _masking_router_names(
    devices: Sequence[NetworkDevice],
) -> Iterator[None]:
    """Masque les noms lus sur le routeur dans les ``ValueError``.

    Les messages du comparateur de ``linuxtools`` citent les noms des
    réservations en cause (données du LAN, qui finissent dans les
    journaux). Les chemins et le reste du message sont conservés.

    Args:
        devices: Réservations lues sur le routeur (source des noms).

    Yields:
        Rien ; le bloc protégé s'exécute normalement.

    Raises:
        ValueError: L'erreur d'origine, noms remplacés par ``<nom>``.
    """
    try:
        yield
    except ValueError as exc:
        message = str(exc)
        names = {d.hostname for d in devices if d.hostname}
        for name in sorted(names, key=len, reverse=True):
            message = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "<nom>", message)
        raise ValueError(message) from None


def _count_lost(target: Sequence[NetworkDevice], relu: Sequence[NetworkDevice]) -> int:
    """Compte les réservations de la cible absentes de la relecture.

    Args:
        target: Liste écrite en bloc (actives et conservées).
        relu: Réservations relues après l'écriture.

    Returns:
        Le nombre de couples (MAC, IP) écrits mais non relus.
    """
    present = {(d.mac.lower(), d.fixed_ip) for d in relu}
    return sum(
        1 for d in target if d.fixed_ip and (d.mac.lower(), d.fixed_ip) not in present
    )


def _check_no_undeclared_loss(
    intent: DhcpIntent,
    actual: Sequence[NetworkDevice],
    target: Sequence[NetworkDevice],
) -> None:
    """Garde-fou : seules les réservations désactivées peuvent disparaître.

    Args:
        intent: Intention déclarée.
        actual: Réservations lues sur le routeur.
        target: Liste qui sera écrite en bloc.

    Raises:
        ValueError: Si une réservation non désactivée disparaîtrait
            (message sans MAC).
    """
    lost = {d.mac.lower() for d in actual} - {d.mac.lower() for d in target}
    allowed = {c.mac.lower() for c in intent.disabled}
    if not lost <= allowed:
        raise ValueError(
            f"{len(lost - allowed)} réservation(s) non déclarée(s) "
            "menacée(s) par l'écriture — aucune écriture"
        )


class AsusRouterActuator:
    """Backend ASUS : réservations DHCP et liste blanche MAC."""

    def __init__(
        self,
        client: AsusRouterClient,
        *,
        bands: Sequence[int] = (0, 1),
        logger: Logger | None = None,
        clock: Callable[[], datetime] = _utc_now,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Initialise l'actuateur.

        Args:
            client: Client routeur ASUS (injecté).
            bands: Bandes Wi-Fi ciblées par la liste blanche.
            logger: Logger linuxtools optionnel (non transmis au
                client, dont le logger est d'un autre type).
            clock: Horloge des noms de sauvegarde (injectable ; UTC par
                défaut).
            sleep: Attente entre deux tentatives de relecture
                (injectable ; ``time.sleep`` par défaut).
        """
        self._sleep = sleep
        self._clock = clock
        self._client = client
        self._bands = tuple(bands)
        self._logger = logger

    def apply_dhcp_reservations(
        self, intent: DhcpIntent, *, backup_dir: Path
    ) -> DhcpApplyResult:
        """Aligne les réservations DHCP du routeur sur l'intention.

        Une seule session. Séquence : lecture NVRAM, sauvegarde brute,
        parse strict, comparaison, calcul de la cible, écriture en
        bloc, relecture et comparaison avec le même comparateur.

        Args:
            intent: Intention DHCP déclarée.
            backup_dir: Répertoire des sauvegardes NVRAM.

        Returns:
            Le résultat (écarts avant/après, chemin de sauvegarde).

        Raises:
            ApiError: Si une lecture avant écriture échoue ou est
                illisible (rien n'a été écrit).
            ValueError: Si l'intention et l'état lu sont incohérents,
                ou si le client refuse d'écrire avant tout envoi
                (rien n'a été écrit).
            OSError: Si la sauvegarde est impossible (rien n'a été
                écrit).
            DhcpWriteUnconfirmedError: Si une erreur survient à partir
                de l'écriture (état du routeur incertain, sauvegarde
                citée).
        """
        self._client.login()
        try:
            nvram = self._client.get_nvram(*_APPLY_NVRAM_KEYS)
            backup = _write_backup(backup_dir, nvram, self._clock())
            actual = _parse_nvram_reservations(nvram)
            with _masking_router_names(actual):
                before = compare_reservations(intent, actual)
                target = intent.target(actual)
            _check_no_undeclared_loss(intent, actual, target)
            result = self._write_and_confirm(intent, target, nvram, before, backup)
        finally:
            self._client.logout()
        return result

    def _write_and_confirm(
        self,
        intent: DhcpIntent,
        target: Sequence[NetworkDevice],
        nvram: dict[str, str],
        before: DriftReport,
        backup: Path,
    ) -> DhcpApplyResult:
        """Écrit la cible en bloc, relit et compare (session ouverte).

        Args:
            intent: Intention DHCP déclarée.
            target: Liste complète à écrire.
            nvram: NVRAM lue avant l'écriture.
            before: Écarts constatés avant l'écriture.
            backup: Sauvegarde de cet état d'origine.

        Returns:
            Le résultat de l'application.

        Raises:
            ValueError: Si le client refuse d'écrire avant tout envoi
                (dhcp_cfg incomplet) : rien n'a été écrit.
            DhcpWriteUnconfirmedError: Si quoi que ce soit échoue de
                l'envoi de l'écriture à la comparaison finale : l'état
                du routeur est alors incertain.
        """
        static_list = "".join(
            f"<{d.mac.upper()}>{d.fixed_ip}" for d in target if d.fixed_ip
        )
        hostnames = "".join(
            f"<{d.mac.upper()}>{d.hostname or d.dns_name}"
            for d in target
            if d.fixed_ip and (d.hostname or d.dns_name)
        )
        try:
            self._client.set_static_reservations(static_list, hostnames, nvram)
        except ValueError:
            # Contrat du client : refus avant tout POST (dhcp_cfg
            # incomplet), rien n'a été envoyé -> pas d'état incertain.
            raise
        except Exception as exc:
            raise DhcpWriteUnconfirmedError(backup, exc) from exc
        try:
            self._log_info(f"{len(target)} réservation(s) DHCP écrite(s)")
            relu = _parse_nvram_reservations(self._reread_nvram())
            with _masking_router_names(relu):
                after = compare_reservations(intent, relu)
            lost = _count_lost(target, relu)
        except Exception as exc:
            raise DhcpWriteUnconfirmedError(backup, exc) from exc
        return DhcpApplyResult(before, after, backup, lost)

    def _read_nvram(self) -> dict[str, str]:
        """Lit les clés de réservations, session déjà ouverte."""
        return self._client.get_nvram("dhcp_staticlist", "dhcp_hostnames")

    def _read_reservations(self) -> list[NetworkDevice]:
        """Lit et parse (strict) les réservations, session déjà ouverte."""
        return _parse_nvram_reservations(self._read_nvram())

    def _reread_nvram(self) -> dict[str, str]:
        """Relit la NVRAM après écriture, avec reprise bornée.

        Ne reprend que sur erreur de transport/session (``ApiError``,
        dont ``AuthError``, levée par la lecture ou le login). Le parse
        strict n'est PAS dans la boucle : une donnée lue mais invalide
        ne s'améliore pas en attendant. L'écriture n'est jamais rejouée.
        Chaque reprise purge la session puis refait un login frais (le
        jeton a pu être invalidé par le redémarrage des services).

        Returns:
            La NVRAM lue (clés de réservations).

        Raises:
            ApiError: La dernière erreur, après ``_READ_ATTEMPTS``
                tentatives.
        """
        delay = _READ_BACKOFF_START
        for attempt in range(1, _READ_ATTEMPTS + 1):
            try:
                if attempt > 1:
                    self._client.logout()
                    self._client.login()
                return self._read_nvram()
            except ApiError as exc:
                if attempt == _READ_ATTEMPTS:
                    raise
                self._log_info(
                    f"relecture {attempt}/{_READ_ATTEMPTS} impossible "
                    f"({type(exc).__name__}), nouvelle tentative dans "
                    f"{delay:g} s"
                )
                self._sleep(delay)
                delay = min(delay * 2, _READ_BACKOFF_MAX)
        raise AssertionError("inatteignable")  # pragma: no cover

    def read_dhcp_reservations(self) -> list[NetworkDevice]:
        """Lit les réservations DHCP statiques du routeur.

        Returns:
            Les réservations, MAC en minuscules.
        """
        self._client.login()
        try:
            return self._read_reservations()
        finally:
            self._client.logout()

    def apply_mac_whitelist(self, macs: Sequence[str]) -> None:
        """Applique une liste blanche MAC Wi-Fi (mode ``allow``).

        Args:
            macs: Adresses MAC autorisées (validées par le client, qui
                refuse aussi une liste vide en mode ``allow``).
        """
        self._client.login()
        try:
            self._client.set_mac_filter("allow", list(macs), list(self._bands))
            self._log_info(f"{len(macs)} MAC en liste blanche appliquée(s)")
        finally:
            self._client.logout()

    def _log_info(self, message: str) -> None:
        """Journalise un message d'information si un logger est fourni."""
        if self._logger is not None:
            self._logger.log_info(message)
