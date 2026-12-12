"""Tests de `check_and_notify_update` : vérification anonyme et notifiée."""

from importlib.metadata import version
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock, patch

import pytest
import requests

from linuxtools.logging.base import Logger
from linuxtools.notification import (
    DesktopNotifier,
    Notification,
    NotificationSendError,
    Urgency,
)
from linuxtools.notification.base import Notifier
from linuxtools.updates.checker import UpdateCheckResult, check_and_notify_update
from linuxtools.webapi.apps.forgejo import ForgejoClient
from tests.unit.scripted_executor import ScriptedExecutor


def _reponse(status_code: int = 200, json_data: Any = None) -> Mock:
    """Fabrique une fausse réponse requests."""
    reponse = Mock()
    reponse.status_code = status_code
    reponse.headers = {}
    reponse.content = b"" if json_data is None else b"{}"
    reponse.json.return_value = json_data
    return reponse


def _client(*reponses: Mock) -> ForgejoClient:
    """Fabrique un client anonyme dont la session rend ces réponses."""
    session = Mock()
    session.request.side_effect = list(reponses)
    return ForgejoClient.anonymous("https://git.test", session=session)


def _client_tag(tag: str) -> ForgejoClient:
    """Fabrique un client anonyme dont le dernier tag est `tag`."""
    return _client(_reponse(200, [{"name": tag}]))


def _verifier(
    client: ForgejoClient, package: str = "linuxtools"
) -> tuple[UpdateCheckResult, MagicMock, MagicMock]:
    """Appelle la fonction testée avec un notifier et un logger factices."""
    notifier = MagicMock(spec=Notifier)
    logger = MagicMock(spec=Logger)
    resultat = check_and_notify_update(
        package,
        "fred",
        "linuxtools",
        client=client,
        notifier=notifier,
        logger=logger,
    )
    return resultat, notifier, logger


@pytest.mark.parametrize("package", ["", "-x", "a b"])
def test_check_and_notify_update_package_invalide_leve_valueerror(
    package: str,
) -> None:
    """Un nom de paquet hors PEP 508 est une erreur de programmation."""
    client = MagicMock(spec=ForgejoClient)

    with pytest.raises(ValueError, match="nom de paquet invalide"):
        check_and_notify_update(
            package,
            "fred",
            "outil",
            client=client,
            notifier=MagicMock(spec=Notifier),
            logger=MagicMock(spec=Logger),
        )

    client.get_latest_tag.assert_not_called()


def test_check_and_notify_update_tag_plus_recent_donne_nouvelle_version() -> None:
    """Un tag plus récent que la version installée est signalé."""
    resultat, _, _ = _verifier(_client_tag("v999.0.0"))

    assert resultat.checked is True
    assert resultat.update_available is True
    assert resultat.latest_version == "v999.0.0"
    assert resultat.current_version == version("linuxtools")
    assert resultat.detail.endswith("-> v999.0.0 disponible")


def test_check_and_notify_update_tag_egal_donne_a_jour() -> None:
    """Un tag égal à la version installée donne « déjà à jour »."""
    installee = version("linuxtools")

    resultat, _, _ = _verifier(_client_tag(f"v{installee}"))

    assert resultat.checked is True
    assert resultat.update_available is False
    assert resultat.detail.endswith("déjà à jour")


def test_check_and_notify_update_tag_plus_ancien_donne_a_jour() -> None:
    """Un tag plus ancien que la version installée donne « déjà à jour »."""
    resultat, _, _ = _verifier(_client_tag("v0.0.1"))

    assert resultat.checked is True
    assert resultat.update_available is False


@pytest.mark.parametrize(
    ("reponses", "detail"),
    [
        ([_reponse(401, {})], "accès refusé (HTTP 401)"),
        ([_reponse(403, {})], "accès refusé (HTTP 403)"),
        ([_reponse(404, {})], "dépôt introuvable (HTTP 404)"),
        ([_reponse(503, {})], "Forgejo injoignable (HTTP 503)"),
        ([_reponse(200, {"x": 1})], "réponse inattendue de Forgejo"),
        ([_reponse(200, [])], "aucun tag publié"),
    ],
    ids=["401", "403", "404", "503", "forme-inattendue", "aucun-tag"],
)
def test_check_and_notify_update_impossible_sur_401_403_404_503_forme_inattendue_aucun_tag(  # noqa: E501
    reponses: list[Mock], detail: str
) -> None:
    """Chaque cause d'échec donne « impossible » avec un texte fixe."""
    with patch("linuxtools.webapi.core.client.time.sleep"):
        resultat, _, _ = _verifier(_client(*reponses))

    assert resultat.checked is False
    assert resultat.update_available is False
    assert resultat.detail == detail


def test_check_and_notify_update_json_invalide_donne_reponse_inattendue() -> None:
    """Un corps 200 non JSON (vraie erreur de décodage) : réponse inattendue."""
    reponse = _reponse(200, None)
    reponse.content = b"<html>pas du json</html>"
    reponse.json.side_effect = ValueError("corps-sensible")

    resultat, _, _ = _verifier(_client(reponse))

    assert resultat.checked is False
    assert resultat.detail == "réponse inattendue de Forgejo"
    assert "corps-sensible" not in resultat.detail


def test_check_and_notify_update_impossible_sur_erreur_reseau() -> None:
    """Une erreur de transport donne « impossible » sans code HTTP."""
    session = Mock()
    session.request.side_effect = requests.ConnectionError("secret-interne")
    client = ForgejoClient.anonymous("https://git.test", session=session)

    with patch("linuxtools.webapi.core.client.time.sleep"):
        resultat, _, _ = _verifier(client)

    assert resultat.checked is False
    assert resultat.detail == "Forgejo injoignable (réseau)"
    assert "secret-interne" not in resultat.detail


@pytest.mark.parametrize(
    "tag",
    ["v1.2.3<b>", "v1.2.3\n", "v\u0661.\u0662.\u0663", "latest", "v1.2"],
)
def test_check_and_notify_update_tag_html_donne_impossible_sans_donnee_brute(
    tag: str,
) -> None:
    """Un tag hors format est rejeté sans qu'aucune sortie ne le reprenne."""
    resultat, notifier, logger = _verifier(_client_tag(tag))

    assert resultat.checked is False
    assert resultat.latest_version is None
    assert resultat.detail == "version distante non reconnue"
    sorties = [resultat.detail]
    sorties += [str(appel.args) for appel in logger.mock_calls]
    notification = _notification_envoyee(notifier)
    sorties += [notification.title, notification.message]
    assert not any("<" in sortie for sortie in sorties)


def test_check_and_notify_update_paquet_non_installe_donne_impossible() -> None:
    """Un paquet non installé donne « impossible » avec version neutre."""
    client = _client_tag("v1.0.0")

    resultat, _, _ = _verifier(client, "paquet-qui-n-existe-pas-xyz")

    assert resultat.checked is False
    assert resultat.current_version == "0.0.0+unknown"
    assert resultat.detail == "paquet non installé"


def test_check_and_notify_update_absorbe_une_exception_quelconque() -> None:
    """Une exception inattendue du client ne remonte jamais."""
    client = MagicMock(spec=ForgejoClient)
    client.get_latest_tag.side_effect = RuntimeError("détail-sensible")

    resultat, _, _ = _verifier(client)

    assert resultat.checked is False
    assert resultat.detail == "erreur inattendue (RuntimeError)"
    assert "détail-sensible" not in resultat.detail


def test_check_and_notify_update_metadonnees_sans_version_donne_impossible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Des métadonnées corrompues (version() à None) ne font pas lever."""
    monkeypatch.setattr("linuxtools.updates.checker.version", lambda _p: None)

    resultat, _, _ = _verifier(_client_tag("v1.0.0"))

    assert resultat.checked is False
    assert resultat.detail == "version installée non reconnue"


def test_check_and_notify_update_version_keyerror_donne_impossible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`version()` qui lève KeyError (Python 3.14+) ne fait pas lever.

    Déterministe : indépendant de la version de Python qui exécute la CI
    (3.12 et 3.13 ne lèvent pas KeyError sur un dist-info sans Version).
    """

    def _leve(_paquet: str) -> str:
        raise KeyError("Version")

    monkeypatch.setattr("linuxtools.updates.checker.version", _leve)

    resultat, _, _ = _verifier(_client_tag("v1.0.0"))

    assert resultat.checked is False
    assert resultat.detail == "version installée non reconnue"


def test_check_and_notify_update_dist_info_sans_version_donne_impossible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un vrai dist-info sans champ Version (KeyError en 3.14+) ne fait pas lever."""
    dist_info = tmp_path / "paquet_sans_version-0.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: paquet-sans-version\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    resultat, _, _ = _verifier(_client_tag("v1.0.0"), package="paquet-sans-version")

    assert resultat.checked is False
    assert resultat.detail == "version installée non reconnue"


def test_check_and_notify_update_version_installee_non_reconnue_donne_impossible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Une version installée illisible donne « impossible » (tag conservé)."""
    monkeypatch.setattr("linuxtools.updates.checker.version", lambda _p: "n'importe")

    resultat, _, _ = _verifier(_client_tag("v1.0.0"))

    assert resultat.checked is False
    assert resultat.latest_version == "v1.0.0"
    assert resultat.detail == "version installée non reconnue"


def _notification_envoyee(notifier: MagicMock) -> Notification:
    """Rend l'unique notification reçue par le notifier factice."""
    notifier.send.assert_called_once()
    notification: Notification = notifier.send.call_args.args[0]
    return notification


def test_notification_nouvelle_version_gabarit() -> None:
    """Nouvelle version : urgence normale, icône de mise à jour."""
    resultat, notifier, _ = _verifier(_client_tag("v999.0.0"))

    notification = _notification_envoyee(notifier)
    assert notification.title == "linuxtools : nouvelle version"
    assert notification.message == (
        f"Version v999.0.0 disponible (installée : {resultat.current_version})."
    )
    assert notification.urgency is Urgency.NORMAL
    assert notification.icon == "software-update-available"


def test_notification_a_jour_gabarit() -> None:
    """À jour : urgence basse, aucune icône."""
    resultat, notifier, _ = _verifier(_client_tag("v0.0.1"))

    notification = _notification_envoyee(notifier)
    assert notification.title == "linuxtools à jour"
    assert notification.message == (
        f"Version {resultat.current_version} : aucune version plus récente."
    )
    assert notification.urgency is Urgency.LOW
    assert notification.icon == ""


def test_notification_impossible_gabarit() -> None:
    """Vérification impossible : urgence normale, icône d'avertissement."""
    _, notifier, _ = _verifier(_client_tag("v1.2.3<b>"))

    notification = _notification_envoyee(notifier)
    assert notification.title == "linuxtools : vérification impossible"
    assert notification.message == (
        "Forgejo injoignable, aucun tag ou réponse inattendue (voir le journal)."
    )
    assert notification.urgency is Urgency.NORMAL
    assert notification.icon == "dialog-warning"


def test_une_ligne_de_journal_par_issue() -> None:
    """Une seule ligne par appel : info, info, warning."""
    _, _, nouvelle = _verifier(_client_tag("v999.0.0"))
    _, _, a_jour = _verifier(_client_tag("v0.0.1"))
    _, _, impossible = _verifier(_client_tag("latest"))

    nouvelle.log_info.assert_called_once()
    nouvelle.log_warning.assert_not_called()
    a_jour.log_info.assert_called_once()
    a_jour.log_warning.assert_not_called()
    impossible.log_warning.assert_called_once_with("version distante non reconnue")
    impossible.log_info.assert_not_called()


def test_notification_en_echec_journalise_un_warning_et_rend_le_resultat() -> None:
    """Un canal en échec n'empêche ni le résultat ni le journal."""
    notifier = MagicMock(spec=Notifier)
    notifier.send.side_effect = NotificationSendError("détail-sensible")
    logger = MagicMock(spec=Logger)

    resultat = check_and_notify_update(
        "linuxtools",
        "fred",
        "linuxtools",
        client=_client_tag("v999.0.0"),
        notifier=notifier,
        logger=logger,
    )

    assert resultat.checked is True
    assert resultat.update_available is True
    logger.log_warning.assert_called_once_with(
        "notification non envoyée (NotificationSendError)"
    )


def test_notification_via_desktopnotifier_sur_executeur_en_echec() -> None:
    """Avec un vrai DesktopNotifier en échec : warning, pas d'exception."""
    executeur = ScriptedExecutor().on("notify-send", rc=1, stderr="pas de bureau")
    notifier = DesktopNotifier("linuxtools", executor=executeur)
    logger = MagicMock(spec=Logger)

    resultat = check_and_notify_update(
        "linuxtools",
        "fred",
        "linuxtools",
        client=_client_tag("v999.0.0"),
        notifier=notifier,
        logger=logger,
    )

    assert resultat.update_available is True
    assert executeur.argvs()[0][0] == "notify-send"
    logger.log_warning.assert_called_once_with(
        "notification non envoyée (NotificationSendError)"
    )


def test_journal_et_notification_sans_donnee_brute_ni_exception() -> None:
    """Une cause inattendue ne laisse fuir aucun texte d'exception."""
    client = MagicMock(spec=ForgejoClient)
    client.get_latest_tag.side_effect = RuntimeError("jeton-abc123")

    _, notifier, logger = _verifier(client)

    sorties = [str(appel) for appel in logger.mock_calls + notifier.mock_calls]
    assert not any("jeton-abc123" in sortie for sortie in sorties)
    logger.log_warning.assert_called_once_with("erreur inattendue (RuntimeError)")


def test_notifier_qui_leve_oserror_ne_fait_pas_remonter_l_exception() -> None:
    """Toute exception du notifier est absorbée, le résultat est inchangé."""
    notifier = MagicMock(spec=Notifier)
    notifier.send.side_effect = OSError("détail-sensible")
    logger = MagicMock(spec=Logger)

    resultat = check_and_notify_update(
        "linuxtools",
        "fred",
        "linuxtools",
        client=_client_tag("v999.0.0"),
        notifier=notifier,
        logger=logger,
    )

    assert resultat.checked is True
    assert resultat.update_available is True
    logger.log_warning.assert_called_once_with("notification non envoyée (OSError)")
