"""Tests de l'actuateur routeur ASUS (client mocké au seam)."""

import json
import os
import stat
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from ipaddress import IPv4Network
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from linuxtools.network import DhcpIntent, LanClient
from linuxtools.network.models import NetworkDevice
from linuxtools.webapi.apps.asus_router import AsusRouterClient
from linuxtools.webapi.apps.router_actuator import (
    _READ_ATTEMPTS,
    AsusRouterActuator,
    DhcpWriteUnconfirmedError,
    _check_no_undeclared_loss,
    default_backup_dir,
)
from linuxtools.webapi.core.exceptions import ApiError, AuthError


def _client() -> MagicMock:
    """Client ASUS factice."""
    return MagicMock()


def test_apply_mac_whitelist_mode_allow_bandes_par_defaut() -> None:
    """La liste blanche est envoyée en mode allow sur les bandes 0 et 1."""
    client = _client()

    AsusRouterActuator(client).apply_mac_whitelist(
        ["AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"]
    )

    client.set_mac_filter.assert_called_once_with(
        "allow", ["AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"], [0, 1]
    )
    client.login.assert_called_once_with()
    client.logout.assert_called_once_with()


def test_apply_mac_whitelist_logout_si_exception() -> None:
    """logout() est appelé et l'erreur propagée si le filtre échoue."""
    client = _client()
    client.set_mac_filter.side_effect = ValueError("liste vide")

    with pytest.raises(ValueError, match="liste vide"):
        AsusRouterActuator(client).apply_mac_whitelist([])

    client.logout.assert_called_once_with()


def test_apply_mac_whitelist_journalise_sans_fuite_mdp() -> None:
    """Le logger reçoit un message d'info (nombre de MAC)."""
    client = _client()
    logger = MagicMock()

    AsusRouterActuator(client, logger=logger).apply_mac_whitelist(["AA:BB:CC:DD:EE:01"])

    logger.log_info.assert_called_once()
    assert "1" in logger.log_info.call_args.args[0]


def _nvram_client(static: str, hostnames: str = "") -> MagicMock:
    """Client ASUS factice dont la NVRAM porte les chaînes données."""
    client = _client()
    client.get_nvram.return_value = {
        "dhcp_staticlist": static,
        "dhcp_hostnames": hostnames,
    }
    return client


def test_read_dhcp_reservations_decode_nouveau_format_entites() -> None:
    """Format 386+ avec entités &#60/&#62 : MAC minuscules, IP, nom."""
    client = _nvram_client(
        "&#60AA:BB:CC:DD:EE:01&#62192.168.50.10&#62&#62"
        "&#60AA:BB:CC:DD:EE:02&#62192.168.50.11&#62&#62",
        "&#60AA:BB:CC:DD:EE:01&#62tv&#60AA:BB:CC:DD:EE:02&#62pc",
    )

    devices = AsusRouterActuator(client).read_dhcp_reservations()

    assert [(d.mac, d.fixed_ip, d.hostname) for d in devices] == [
        ("aa:bb:cc:dd:ee:01", "192.168.50.10", "tv"),
        ("aa:bb:cc:dd:ee:02", "192.168.50.11", "pc"),
    ]


@pytest.mark.parametrize(
    "static",
    [
        "<ZZ:BB:CC:DD:EE:01>192.168.50.10",  # MAC invalide
        "<AA:BB:CC:DD:EE:01>",  # IP absente
        "<AA:BB:CC:DD:EE:01",  # séparateur `>` absent
        "<AA:BB:CC:DD:EE:01>pas-une-ip",  # IP illisible
        "<AA:BB:CC:DD:EE:01>fd00::10",  # IPv6 : non portée par le modèle
        "AA:BB:CC:DD:EE:01>192.168.50.10",  # préfixe `<` manquant
        "bruit<AA:BB:CC:DD:EE:01>192.168.50.10",  # texte avant l'entrée
        "<AA:BB:CC:DD:EE:01>192.168.50.10<>192.168.50.11",  # MAC vide
    ],
)
def test_read_dhcp_reservations_leve_apierror_si_entree_non_reconnue(
    static: str,
) -> None:
    """[SEC] Une entrée illisible n'est jamais ignorée en silence."""
    client = _nvram_client(static)

    with pytest.raises(ApiError, match="dhcp_staticlist"):
        AsusRouterActuator(client).read_dhcp_reservations()


def test_read_dhcp_reservations_decode_ancien_format_sans_entites() -> None:
    """Format ancien `<MAC>IP<MAC>IP` : MAC minuscules, nom de repli."""
    client = _nvram_client(
        "<aa:bb:cc:dd:ee:01>192.168.50.10<AA:BB:CC:DD:EE:02>192.168.50.11",
        "<AA:BB:CC:DD:EE:02>pc",
    )

    devices = AsusRouterActuator(client).read_dhcp_reservations()

    assert [(d.mac, d.fixed_ip, d.hostname) for d in devices] == [
        ("aa:bb:cc:dd:ee:01", "192.168.50.10", ""),
        ("aa:bb:cc:dd:ee:02", "192.168.50.11", "pc"),
    ]


def test_read_dhcp_reservations_liste_vide_donne_liste_vide() -> None:
    """Un routeur sans réservation donne une liste vide, pas une erreur."""
    assert AsusRouterActuator(_nvram_client("")).read_dhcp_reservations() == []


def test_read_dhcp_reservations_logout_si_lecture_echoue() -> None:
    """La session est fermée même si la lecture NVRAM échoue."""
    client = _client()
    client.get_nvram.side_effect = ApiError("réseau")

    with pytest.raises(ApiError):
        AsusRouterActuator(client).read_dhcp_reservations()

    client.logout.assert_called_once_with()


# --- apply_dhcp_reservations : sauvegarde, garde-fou, relecture --------

_SUBNET = IPv4Network("192.168.50.0/24")
_FULL_NVRAM = {
    "dhcp_enable_x": "1",
    "dhcp_start": "192.168.50.100",
    "dhcp_end": "192.168.50.254",
    "dhcp_lease": "86400",
    "dhcp_static_x": "1",
}
_NVRAM_KEYS = (
    "dhcp_staticlist",
    "dhcp_hostnames",
    "dhcp_enable_x",
    "dhcp_start",
    "dhcp_end",
    "dhcp_lease",
    "dhcp_static_x",
)
_FIXED_NOW = datetime(2026, 10, 13, 17, 50, 0)
_BACKUP_NAME = "nvram-20261013-175000.json"


def _intent() -> DhcpIntent:
    """Intention : tv active en .10, pc désactivé (.11), inconnu ignoré."""
    return DhcpIntent.from_clients(
        [
            LanClient("AA:BB:CC:DD:EE:01", "tv", "192.168.50.10"),
            LanClient("AA:BB:CC:DD:EE:02", "pc", "192.168.50.11", enabled=False),
        ],
        _SUBNET,
    )


def _router_state(static: str, hostnames: str = "") -> dict[str, str]:
    """État NVRAM complet (clés lues avant écriture)."""
    return {
        "dhcp_staticlist": static,
        "dhcp_hostnames": hostnames,
        **_FULL_NVRAM,
    }


def _apply_client(*reads: dict[str, str] | Exception) -> MagicMock:
    """Client ASUS factice rejouant les lectures NVRAM (ou erreurs)."""
    client = _client()
    client.get_nvram.side_effect = list(reads)
    return client


def _actuator(
    client: MagicMock, sleep: Callable[[float], None] | None = None
) -> AsusRouterActuator:
    """Actuateur à horloge figée et attente factice (aucun vrai délai)."""
    return AsusRouterActuator(
        client,
        clock=lambda: _FIXED_NOW,
        sleep=sleep if sleep is not None else (lambda _s: None),
    )


_DRIFTED = _router_state(
    "<AA:BB:CC:DD:EE:01>192.168.50.99"
    "<AA:BB:CC:DD:EE:02>192.168.50.11"
    "<AA:BB:CC:DD:EE:03>192.168.50.12",
    "<AA:BB:CC:DD:EE:03>cam",
)
_CONVERGED = {
    "dhcp_staticlist": (
        "<AA:BB:CC:DD:EE:01>192.168.50.10<AA:BB:CC:DD:EE:03>192.168.50.12"
    ),
    "dhcp_hostnames": "<AA:BB:CC:DD:EE:01>tv<AA:BB:CC:DD:EE:03>cam",
}


def test_apply_dhcp_reservations_ecrit_la_cible_et_confirme(
    tmp_path: Path,
) -> None:
    """Écriture en bloc : actifs + non déclarées, désactivées purgées."""
    client = _apply_client(_DRIFTED, _CONVERGED)

    result = _actuator(client).apply_dhcp_reservations(
        _intent(), backup_dir=tmp_path / "bk"
    )

    assert client.get_nvram.call_args_list[0].args == _NVRAM_KEYS
    client.set_static_reservations.assert_called_once_with(
        "<AA:BB:CC:DD:EE:01>192.168.50.10<AA:BB:CC:DD:EE:03>192.168.50.12",
        "<AA:BB:CC:DD:EE:01>tv<AA:BB:CC:DD:EE:03>cam",
        _DRIFTED,
    )
    assert result.before.actionable is True
    assert result.after.actionable is False
    assert result.confirmed is True
    client.login.assert_called_once_with()
    client.logout.assert_called_once_with()


@pytest.fixture
def umask_permissif() -> Iterator[None]:
    """Umask 0 : les permissions viennent du code, pas de l'environnement."""
    ancien = os.umask(0)
    yield
    os.umask(ancien)


@pytest.mark.usefixtures("umask_permissif")
def test_apply_dhcp_reservations_sauvegarde_brute_en_0700_0600(
    tmp_path: Path,
) -> None:
    """[SEC] La sauvegarde (carte du LAN) est privée et brute."""
    client = _apply_client(_DRIFTED, _CONVERGED)
    backup_dir = tmp_path / "bk"

    result = _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    assert result.backup == backup_dir / _BACKUP_NAME
    assert stat.S_IMODE(backup_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(result.backup.stat().st_mode) == 0o600
    assert json.loads(result.backup.read_text(encoding="utf-8")) == _DRIFTED


def test_apply_dhcp_reservations_refuse_lien_symbolique_sans_ecriture(
    tmp_path: Path,
) -> None:
    """[SEC] Un lien symbolique à l'emplacement de la sauvegarde est refusé."""
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir(mode=0o700)
    victime = tmp_path / "victime.txt"
    victime.write_text("intact", encoding="utf-8")
    (backup_dir / _BACKUP_NAME).symlink_to(victime)
    client = _apply_client(_DRIFTED, _CONVERGED)

    with pytest.raises(OSError, match="File exists"):
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    assert victime.read_text(encoding="utf-8") == "intact"
    client.set_static_reservations.assert_not_called()
    client.logout.assert_called_once_with()


def test_apply_dhcp_reservations_refuse_ecraser_une_sauvegarde_existante(
    tmp_path: Path,
) -> None:
    """[SEC] O_EXCL : un fichier régulier au nom attendu n'est pas écrasé."""
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir(mode=0o700)
    existante = backup_dir / _BACKUP_NAME
    existante.write_text("sauvegarde-precieuse-et-longue" * 50)
    contenu = existante.read_text()
    client = _apply_client(_DRIFTED, _CONVERGED)

    with pytest.raises(FileExistsError):
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    assert existante.read_text() == contenu
    client.set_static_reservations.assert_not_called()


def test_apply_dhcp_reservations_ouvre_la_sauvegarde_sans_suivre_les_liens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[SEC] O_NOFOLLOW + O_EXCL + 0600 sont demandés à l'ouverture.

    Avec O_EXCL, un lien symbolique est déjà refusé : O_NOFOLLOW est une
    défense en profondeur que seul un espion sur ``os.open`` discrimine.
    """
    ouvertures: list[tuple[int, int]] = []
    open_reel = os.open

    def open_espion(path: str | os.PathLike[str], flags: int, mode: int = 0o777) -> int:
        if Path(path).name == _BACKUP_NAME:
            ouvertures.append((flags, mode))
        return open_reel(path, flags, mode)

    monkeypatch.setattr(os, "open", open_espion)
    client = _apply_client(_DRIFTED, _CONVERGED)

    _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    ((flags, mode),) = ouvertures
    assert flags & os.O_NOFOLLOW
    assert flags & os.O_EXCL
    assert mode == 0o600


def test_apply_dhcp_reservations_sauvegarde_impossible_aucune_ecriture(
    tmp_path: Path,
) -> None:
    """[SEC] Sauvegarde impossible : OSError, routeur non modifié.

    Le parent du dossier est un fichier régulier : échec identique pour
    root et pour un utilisateur ordinaire (les permissions, elles, sont
    ignorées par root).
    """
    parent_fichier = tmp_path / "pas-un-dossier"
    parent_fichier.write_text("fichier", encoding="utf-8")
    backup_dir = parent_fichier / "bk"
    client = _apply_client(_DRIFTED, _CONVERGED)

    with pytest.raises(OSError, match="Not a directory"):
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    client.set_static_reservations.assert_not_called()


def test_apply_dhcp_reservations_sauvegarde_synchronisee_avant_ecriture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[SEC] La sauvegarde est fsync-ée avant l'écriture routeur."""
    evenements: list[str] = []
    fsync_reel = os.fsync

    def fsync_espion(fd: int) -> None:
        evenements.append("fsync")
        fsync_reel(fd)

    monkeypatch.setattr(os, "fsync", fsync_espion)
    client = _apply_client(_DRIFTED, _CONVERGED)
    client.set_static_reservations.side_effect = lambda *_args: evenements.append(
        "écriture routeur"
    )

    _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    assert evenements == ["fsync", "écriture routeur"]


def test_apply_dhcp_reservations_refuse_dossier_lisible_par_d_autres(
    tmp_path: Path,
) -> None:
    """[SEC] Dossier existant en 0755 : refusé avant toute écriture."""
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir()
    backup_dir.chmod(0o755)
    client = _apply_client(_DRIFTED, _CONVERGED)

    with pytest.raises(OSError, match="privé"):
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    assert list(backup_dir.iterdir()) == []
    client.set_static_reservations.assert_not_called()
    client.logout.assert_called_once_with()


def test_apply_dhcp_reservations_refuse_dossier_lien_symbolique(
    tmp_path: Path,
) -> None:
    """[SEC] Dossier de sauvegarde = lien symbolique : refusé."""
    cible = tmp_path / "ailleurs"
    cible.mkdir(mode=0o700)
    backup_dir = tmp_path / "bk"
    backup_dir.symlink_to(cible, target_is_directory=True)
    client = _apply_client(_DRIFTED, _CONVERGED)

    with pytest.raises(OSError, match="lien symbolique"):
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    assert list(cible.iterdir()) == []
    client.set_static_reservations.assert_not_called()


def test_apply_dhcp_reservations_refuse_dossier_d_un_autre_proprietaire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[SEC] Dossier appartenant à un autre utilisateur : refusé."""
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir(mode=0o700)
    monkeypatch.setattr(os, "geteuid", lambda: backup_dir.stat().st_uid + 1)
    client = _apply_client(_DRIFTED, _CONVERGED)

    with pytest.raises(OSError, match="propriétaire"):
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    assert list(backup_dir.iterdir()) == []
    client.set_static_reservations.assert_not_called()


def test_apply_dhcp_reservations_garde_les_20_sauvegardes_recentes(
    tmp_path: Path,
) -> None:
    """La rétention ne conserve que les 20 sauvegardes les plus récentes."""
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir(mode=0o700)
    for jour in range(1, 26):
        (backup_dir / f"nvram-202610{jour:02d}-000000.json").write_text("{}")
    (backup_dir / "autre.txt").write_text("à ne pas toucher")
    client = _apply_client(_DRIFTED, _CONVERGED)
    # horloge postérieure à toutes les sauvegardes existantes
    actuator = AsusRouterActuator(client, clock=lambda: datetime(2026, 11, 1))

    actuator.apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    noms = sorted(p.name for p in backup_dir.glob("nvram-*.json"))
    assert len(noms) == 20
    assert noms[0] == "nvram-20261007-000000.json"
    assert noms[-1] == "nvram-20261101-000000.json"
    assert (backup_dir / "autre.txt").exists()


def test_apply_dhcp_reservations_retention_epargne_la_sauvegarde_courante(
    tmp_path: Path,
) -> None:
    """[SEC] Horloge antérieure à 20 sauvegardes : la courante survit."""
    backup_dir = tmp_path / "bk"
    backup_dir.mkdir(mode=0o700)
    for jour in range(1, 26):
        (backup_dir / f"nvram-202610{jour:02d}-000000.json").write_text("{}")
    client = _apply_client(_DRIFTED, _CONVERGED)
    # horloge reculée : le nom courant trie AVANT les 25 existants
    actuator = AsusRouterActuator(client, clock=lambda: datetime(2026, 9, 1))

    result = actuator.apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    assert result.backup.name == "nvram-20260901-000000.json"
    assert result.backup.exists()
    assert json.loads(result.backup.read_text(encoding="utf-8")) == _DRIFTED


def test_apply_dhcp_reservations_horodatage_par_defaut_en_utc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Horloge par défaut : le nom de sauvegarde est en UTC, pas local."""
    monkeypatch.setenv("TZ", "Pacific/Auckland")  # UTC+12/13
    time.tzset()
    try:
        client = _apply_client(_DRIFTED, _CONVERGED)
        avant = datetime.now(UTC).replace(tzinfo=None)

        result = AsusRouterActuator(client).apply_dhcp_reservations(
            _intent(), backup_dir=tmp_path / "bk"
        )
    finally:
        monkeypatch.undo()
        time.tzset()

    horodatage = datetime.strptime(  # noqa: DTZ007 — heure murale locale, comme le code testé
        result.backup.name, "nvram-%Y%m%d-%H%M%S.json"
    )
    assert abs((horodatage - avant).total_seconds()) < 60


def test_apply_dhcp_reservations_garde_fou_refuse_perte_non_declaree(
    tmp_path: Path,
) -> None:
    """[SEC] Une cible qui perdrait une réservation non désactivée : refus."""
    client = _apply_client(_DRIFTED, _CONVERGED)
    intent = _intent()
    # cible dégradée : la non-déclarée (…:03) disparaîtrait
    cible_tronquee = intent.active

    with (
        patch.object(DhcpIntent, "target", return_value=cible_tronquee),
        pytest.raises(ValueError, match="non déclarée"),
    ):
        _actuator(client).apply_dhcp_reservations(intent, backup_dir=tmp_path / "bk")

    client.set_static_reservations.assert_not_called()
    client.logout.assert_called_once_with()


def test_apply_dhcp_reservations_nvram_corrompue_aucune_ecriture(
    tmp_path: Path,
) -> None:
    """[SEC] Entrée illisible : ApiError, sauvegarde faite, rien écrit."""
    corrompue = _router_state("<AA:BB:CC:DD:EE:01>pas-une-ip")
    client = _apply_client(corrompue)

    with pytest.raises(ApiError, match="dhcp_staticlist"):
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    client.set_static_reservations.assert_not_called()
    assert (tmp_path / "bk" / _BACKUP_NAME).exists()
    client.logout.assert_called_once_with()


def test_apply_dhcp_reservations_cle_staticlist_absente_aucune_ecriture(
    tmp_path: Path,
) -> None:
    """[SEC] Clé absente de la réponse : ApiError, jamais une liste vide."""
    sans_cle = {"dhcp_hostnames": "", **_FULL_NVRAM}
    client = _apply_client(sans_cle)

    with pytest.raises(ApiError, match="dhcp_staticlist"):
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    client.set_static_reservations.assert_not_called()
    client.logout.assert_called_once_with()


def test_apply_dhcp_reservations_relecture_divergente_non_confirmee(
    tmp_path: Path,
) -> None:
    """Relecture qui montre encore un écart : confirmed est False."""
    client = _apply_client(_DRIFTED, _DRIFTED)

    result = _actuator(client).apply_dhcp_reservations(
        _intent(), backup_dir=tmp_path / "bk"
    )

    assert result.confirmed is False
    assert result.after.actionable is True


def test_apply_dhcp_reservations_non_declaree_perdue_non_confirmee(
    tmp_path: Path,
) -> None:
    """[SEC] Le firmware écarte une non-déclarée : confirmed est False."""
    relu_sans_cam = {
        "dhcp_staticlist": "<AA:BB:CC:DD:EE:01>192.168.50.10",
        "dhcp_hostnames": "<AA:BB:CC:DD:EE:01>tv",
    }
    client = _apply_client(_DRIFTED, relu_sans_cam)

    result = _actuator(client).apply_dhcp_reservations(
        _intent(), backup_dir=tmp_path / "bk"
    )

    assert result.after.actionable is False
    assert result.confirmed is False


def test_apply_dhcp_reservations_active_a_autre_ip_non_confirmee(
    tmp_path: Path,
) -> None:
    """[SEC] Une réservation conservée relue sur une autre IP : refus."""
    relu_ip_changee = {
        "dhcp_staticlist": (
            "<AA:BB:CC:DD:EE:01>192.168.50.10<AA:BB:CC:DD:EE:03>192.168.50.77"
        ),
        "dhcp_hostnames": "",
    }
    client = _apply_client(_DRIFTED, relu_ip_changee)

    result = _actuator(client).apply_dhcp_reservations(
        _intent(), backup_dir=tmp_path / "bk"
    )

    assert result.confirmed is False


_RELECTURES_IMPOSSIBLES = {
    "api_error": ApiError("réseau coupé"),
    "auth_error": AuthError("session expirée"),
    "entree_illisible": _router_state("<AA:BB:CC:DD:EE:01>pas-une-ip"),
    "mac_en_double": _router_state(
        "<AA:BB:CC:DD:EE:03>192.168.50.12<aa:bb:cc:dd:ee:03>192.168.50.13"
    ),
}


@pytest.mark.parametrize(
    "relecture",
    list(_RELECTURES_IMPOSSIBLES.values()),
    ids=list(_RELECTURES_IMPOSSIBLES),
)
def test_apply_dhcp_reservations_relecture_impossible_cite_la_sauvegarde(
    tmp_path: Path, relecture: dict[str, str] | Exception
) -> None:
    """[SEC] Échec de la relecture : erreur dédiée portant la sauvegarde."""
    # Répété : une erreur de transport est retentée (bornée), le parse
    # strict ne l'est pas ; les doublons sont sans effet pour ce dernier.
    client = _apply_client(_DRIFTED, *([relecture] * _READ_ATTEMPTS))
    backup_dir = tmp_path / "bk"

    with pytest.raises(DhcpWriteUnconfirmedError) as info:
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=backup_dir)

    assert isinstance(info.value, ApiError)
    assert info.value.backup == backup_dir / _BACKUP_NAME
    assert "écriture envoyée, relecture impossible" in str(info.value)
    assert f"état d'origine dans {info.value.backup}" in str(info.value)
    client.set_static_reservations.assert_called_once()
    # logout() de chaque reprise + celui de fin de session.
    assert client.logout.call_count >= 1
    assert client.logout.call_args_list[-1].args == ()


def test_apply_dhcp_reservations_echec_de_l_ecriture_cite_la_sauvegarde(
    tmp_path: Path,
) -> None:
    """[SEC] set_static_reservations échoue : sauvegarde citée aussi."""
    client = _apply_client(_DRIFTED)
    client.set_static_reservations.side_effect = ApiError("POST refusé")

    with pytest.raises(DhcpWriteUnconfirmedError) as info:
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    assert info.value.backup == tmp_path / "bk" / _BACKUP_NAME
    client.logout.assert_called_once_with()


def test_apply_dhcp_reservations_erreur_de_parseur_ne_dit_pas_aucune_ecriture(
    tmp_path: Path,
) -> None:
    """Le message du parseur strict est neutre (vrai aussi après écriture)."""
    client = _apply_client(_router_state("<AA:BB:CC:DD:EE:01>pas-une-ip"))

    with pytest.raises(ApiError) as info:
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    assert "aucune écriture" not in str(info.value)


def test_apply_dhcp_reservations_mac_en_double_sur_routeur_aucune_ecriture(
    tmp_path: Path,
) -> None:
    """[SEC] MAC en double sur le routeur : ValueError sans MAC, rien écrit."""
    doublon = _router_state(
        "<AA:BB:CC:DD:EE:03>192.168.50.12<aa:bb:cc:dd:ee:03>192.168.50.13"
    )
    client = _apply_client(doublon)

    with pytest.raises(ValueError, match="MAC en double") as info:
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    assert "ee:03" not in str(info.value).lower()
    client.set_static_reservations.assert_not_called()


def test_apply_dhcp_reservations_dhcp_cfg_incomplet_aucune_requete(
    tmp_path: Path,
) -> None:
    """[SEC] dhcp_cfg incomplet : ValueError brute, aucun POST (client réel).

    Rien n'a été envoyé : l'erreur ne doit pas être relevée en
    ``DhcpWriteUnconfirmedError`` (« écriture envoyée » serait faux).
    """
    client = AsusRouterClient("http://192.168.50.1", "admin", "pw", session=MagicMock())
    incomplet = {
        "dhcp_staticlist": "",
        "dhcp_hostnames": "",
        "dhcp_start": "192.168.50.100",
        "dhcp_end": "192.168.50.254",
    }
    with (
        patch.object(client, "login"),
        patch.object(client, "logout") as logout,
        patch.object(client, "get_nvram", return_value=incomplet),
        patch.object(client, "_post_form") as post_form,
        pytest.raises(ValueError, match="dhcp_cfg") as info,
    ):
        AsusRouterActuator(client).apply_dhcp_reservations(
            _intent(), backup_dir=tmp_path / "bk"
        )

    assert not isinstance(info.value, DhcpWriteUnconfirmedError)
    post_form.assert_not_called()
    logout.assert_called_once_with()


def test_apply_dhcp_reservations_relecture_masque_les_noms_du_routeur(
    tmp_path: Path,
) -> None:
    """[SEC] Le hostname lu à la relecture n'atteint pas la cause."""
    relu_doublon = _router_state(
        "<AA:BB:CC:DD:EE:03>192.168.50.12<aa:bb:cc:dd:ee:03>192.168.50.13",
        "<AA:BB:CC:DD:EE:03>camsecrete",
    )
    client = _apply_client(_DRIFTED, relu_doublon)

    with pytest.raises(DhcpWriteUnconfirmedError) as info:
        _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    assert isinstance(info.value.__cause__, ValueError)
    assert "MAC en double" in str(info.value.__cause__)
    assert "camsecrete" not in str(info.value.__cause__)


def test_apply_dhcp_reservations_journalise_le_nombre_sans_mac(
    tmp_path: Path,
) -> None:
    """Le logger reçoit le nombre de réservations, jamais de MAC."""
    client = _apply_client(_DRIFTED, _CONVERGED)
    logger = MagicMock()
    actuator = AsusRouterActuator(client, logger=logger, clock=lambda: _FIXED_NOW)

    actuator.apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    logger.log_info.assert_called_once_with("2 réservation(s) DHCP écrite(s)")


def test_default_backup_dir_suit_xdg_state_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Le chemin par défaut suit XDG_STATE_HOME, sinon ~/.local/state."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert default_backup_dir() == tmp_path / "webapitools" / "nvram-backups"

    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert default_backup_dir() == (
        tmp_path / ".local" / "state" / "webapitools" / "nvram-backups"
    )


def test_default_backup_dir_ignore_un_xdg_state_home_relatif(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """[SEC] XDG_STATE_HOME relatif (dépendant du cwd) : repli sur ~."""
    monkeypatch.setenv("XDG_STATE_HOME", "relatif/state")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert default_backup_dir() == (
        tmp_path / ".local" / "state" / "webapitools" / "nvram-backups"
    )


def _reservation(mac: str, ip: str) -> NetworkDevice:
    """Réservation du routeur."""
    return NetworkDevice(ip=ip, mac=mac, hostname="", fixed_ip=ip)


def test_check_no_undeclared_loss_refuse_la_perte_d_une_non_declaree() -> None:
    """[SEC] Une réservation non désactivée absente de la cible : refus."""
    tv = _reservation("aa:bb:cc:dd:ee:01", "192.168.50.10")
    cam = _reservation("aa:bb:cc:dd:ee:03", "192.168.50.12")

    with pytest.raises(ValueError, match="1 réservation") as info:
        _check_no_undeclared_loss(_intent(), [tv, cam], [tv])

    assert "ee:03" not in str(info.value).lower()


def test_check_no_undeclared_loss_tolere_la_perte_d_une_desactivee() -> None:
    """Seule une réservation désactivée (pc) peut disparaître."""
    tv = _reservation("aa:bb:cc:dd:ee:01", "192.168.50.10")
    pc = _reservation("AA:BB:CC:DD:EE:02", "192.168.50.11")

    _check_no_undeclared_loss(_intent(), [tv, pc], [tv])


# --- relecture après écriture : reprise bornée --------------------------


def _relecture_ko() -> ApiError:
    """Erreur de transport typique d'un routeur qui redémarre httpd."""
    return ApiError("connexion refusée 192.168.50.1 secret-xyz")


def test_relecture_echoue_puis_reussit_confirme_sans_exception(
    tmp_path: Path,
) -> None:
    """(a) N-1 échecs puis succès : résultat normal, attentes croissantes."""
    erreurs: list[dict[str, str] | Exception] = [
        _relecture_ko() for _ in range(_READ_ATTEMPTS - 1)
    ]
    client = _apply_client(_DRIFTED, *erreurs, _CONVERGED)
    attentes: list[float] = []

    result = _actuator(client, attentes.append).apply_dhcp_reservations(
        _intent(), backup_dir=tmp_path / "bk"
    )

    assert result.confirmed is True
    assert attentes == [2.0, 4.0, 8.0, 15.0, 15.0]
    assert sum(attentes) < 60
    client.set_static_reservations.assert_called_once()


def test_relecture_toujours_ko_leve_apres_nombre_borne_de_tentatives(
    tmp_path: Path,
) -> None:
    """(b)(f) Échec à chaque tentative : erreur citant sauvegarde et type."""
    client = _apply_client(_DRIFTED, *[_relecture_ko() for _ in range(_READ_ATTEMPTS)])
    attentes: list[float] = []

    with pytest.raises(DhcpWriteUnconfirmedError) as info:
        _actuator(client, attentes.append).apply_dhcp_reservations(
            _intent(), backup_dir=tmp_path / "bk"
        )

    message = str(info.value)
    assert info.value.backup == tmp_path / "bk" / _BACKUP_NAME
    assert f"état d'origine dans {info.value.backup}" in message
    assert "ApiError" in message
    assert "secret-xyz" not in message
    assert "192.168.50.1" not in message
    assert "EE:0" not in message.upper().replace(str(info.value.backup), "")
    # 1 lecture avant écriture + _READ_ATTEMPTS relectures, jamais plus.
    assert client.get_nvram.call_count == 1 + _READ_ATTEMPTS
    assert len(attentes) == _READ_ATTEMPTS - 1
    client.set_static_reservations.assert_called_once()
    client.logout.assert_called()


def test_relecture_refait_un_login_frais_a_chaque_reprise(
    tmp_path: Path,
) -> None:
    """(c) Chaque reprise purge puis ré-authentifie ; logout en fin."""
    client = _apply_client(_DRIFTED, _relecture_ko(), _relecture_ko(), _CONVERGED)
    appels: list[str] = []
    client.login.side_effect = lambda: appels.append("login")
    client.logout.side_effect = lambda: appels.append("logout")

    _actuator(client).apply_dhcp_reservations(_intent(), backup_dir=tmp_path / "bk")

    assert appels == [
        "login",  # session initiale
        "logout",
        "login",  # reprise 1
        "logout",
        "login",  # reprise 2
        "logout",  # fin
    ]


def test_relecture_echec_de_login_frais_est_retente(tmp_path: Path) -> None:
    """Un login qui échoue pendant le redémarrage compte comme tentative."""
    client = _apply_client(_DRIFTED, _relecture_ko(), _CONVERGED)
    client.login.side_effect = [None, AuthError("refus"), None]

    result = _actuator(client).apply_dhcp_reservations(
        _intent(), backup_dir=tmp_path / "bk"
    )

    assert result.confirmed is True


def test_relecture_donnee_invalide_n_est_pas_retentee(tmp_path: Path) -> None:
    """(d) Parse strict en échec : une seule relecture, pas de boucle."""
    client = _apply_client(
        _DRIFTED, _router_state("<AA:BB:CC:DD:EE:01>pas-une-ip"), _CONVERGED
    )
    attentes: list[float] = []

    with pytest.raises(DhcpWriteUnconfirmedError) as info:
        _actuator(client, attentes.append).apply_dhcp_reservations(
            _intent(), backup_dir=tmp_path / "bk"
        )

    assert client.get_nvram.call_count == 2
    assert attentes == []
    assert "ApiError" in str(info.value)


def test_relecture_ecart_residuel_reste_signale(tmp_path: Path) -> None:
    """(e) Après reprise, la comparaison finale est inchangée."""
    relu_sans_cam = {
        "dhcp_staticlist": "<AA:BB:CC:DD:EE:01>192.168.50.10",
        "dhcp_hostnames": "<AA:BB:CC:DD:EE:01>tv",
    }
    client = _apply_client(_DRIFTED, _relecture_ko(), relu_sans_cam)

    result = _actuator(client).apply_dhcp_reservations(
        _intent(), backup_dir=tmp_path / "bk"
    )

    assert result.after.actionable is False
    assert result.confirmed is False
