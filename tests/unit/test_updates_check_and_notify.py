"""Tests de `check_and_notify_update` : vérification anonyme et notifiée."""

from importlib.metadata import version
from typing import Any
from unittest.mock import MagicMock, Mock, patch

import pytest
import requests

from linuxtools.logging.base import Logger
from linuxtools.notification.base import Notifier
from linuxtools.updates.checker import UpdateCheckResult, check_and_notify_update
from linuxtools.webapi.apps.forgejo import ForgejoClient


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
        ([_reponse(401, {})], "Forgejo injoignable (HTTP 401)"),
        ([_reponse(404, {})], "Forgejo injoignable (HTTP 404)"),
        ([_reponse(503, {})], "Forgejo injoignable (HTTP 503)"),
        ([_reponse(200, {"x": 1})], "Forgejo injoignable"),
        ([_reponse(200, [])], "aucun tag publié"),
    ],
    ids=["401", "404", "503", "json-invalide", "aucun-tag"],
)
def test_check_and_notify_update_impossible_sur_401_404_503_json_invalide_aucun_tag_exception(  # noqa: E501
    reponses: list[Mock], detail: str
) -> None:
    """Chaque cause d'échec donne « impossible » avec un texte fixe."""
    with patch("linuxtools.webapi.core.client.time.sleep"):
        resultat, _, _ = _verifier(_client(*reponses))

    assert resultat.checked is False
    assert resultat.update_available is False
    assert resultat.detail == detail


def test_check_and_notify_update_impossible_sur_erreur_reseau() -> None:
    """Une erreur de transport donne « impossible » sans code HTTP."""
    session = Mock()
    session.request.side_effect = requests.ConnectionError("secret-interne")
    client = ForgejoClient.anonymous("https://git.test", session=session)

    with patch("linuxtools.webapi.core.client.time.sleep"):
        resultat, _, _ = _verifier(client)

    assert resultat.checked is False
    assert resultat.detail == "Forgejo injoignable"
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
    sorties = [resultat.detail, *map(str, logger.mock_calls)]
    sorties += [str(appel) for appel in notifier.mock_calls]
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


def test_check_and_notify_update_version_installee_non_reconnue_donne_impossible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Une version installée illisible donne « impossible » (tag conservé)."""
    monkeypatch.setattr("linuxtools.updates.checker.version", lambda _p: "n'importe")

    resultat, _, _ = _verifier(_client_tag("v1.0.0"))

    assert resultat.checked is False
    assert resultat.latest_version == "v1.0.0"
    assert resultat.detail == "version installée non reconnue"
