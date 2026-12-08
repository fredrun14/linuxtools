"""Tests du client HTTP de base BaseApiClient."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from linuxtools.webapi.core.auth import ApiKeyAuth
from linuxtools.webapi.core.client import BaseApiClient
from linuxtools.webapi.core.exceptions import (
    ApiError,
    AuthError,
    NotFoundError,
    RateLimitError,
)
from tests.unit.webapi.helpers import FalsySession, ResponseFactory


class _Client(BaseApiClient):
    """Sous-classe concrète minimale pour tester le socle."""


@pytest.fixture
def auth() -> ApiKeyAuth:
    """Stratégie d'auth de test."""
    return ApiKeyAuth("k")


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralise les temporisations de retry pendant les tests."""
    monkeypatch.setattr("linuxtools.webapi.core.client.time.sleep", lambda _: None)


def test_get_retourne_json_cas_nominal(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un GET 200 retourne le JSON et passe toujours un timeout."""
    session = Mock()
    session.request.return_value = make_response(200, {"ok": True})
    client = _Client("https://api.test", auth, session=session)

    assert client.get("/ping") == {"ok": True}
    args, kwargs = session.request.call_args
    assert args == ("GET", "https://api.test/ping")
    assert kwargs["timeout"] == 30.0
    assert kwargs["headers"] == {"x-api-key": "k"}


def test_baseapiclient_conserve_une_session_injectee_falsy() -> None:
    """Une session injectée falsy n'est pas remplacée (finding F44)."""
    session = FalsySession()
    client = _Client("https://example.com", ApiKeyAuth("k"), session=session)

    assert client._session is session


def test_request_leve_autherror_si_401(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un 401 lève AuthError avec le status_code."""
    session = Mock()
    session.request.return_value = make_response(401)
    client = _Client("https://api.test", auth, session=session)

    with pytest.raises(AuthError) as exc:
        client.get("/x")
    assert exc.value.status_code == 401


def test_request_leve_apierror_si_corps_non_json(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un 200 avec un corps non-JSON lève ApiError, pas ValueError brut."""
    session = Mock()
    response = make_response(200)
    response.content = b"<html>pas du json</html>"
    response.json.side_effect = ValueError("Expecting value")
    session.request.return_value = response
    client = _Client("https://api.test", auth, session=session)

    with pytest.raises(ApiError) as exc_info:
        client.get("/x")
    assert exc_info.value.__cause__ is not None
    assert exc_info.value.status_code == 200
    assert not isinstance(exc_info.value, (AuthError, NotFoundError))


def test_request_leve_notfounderror_si_404(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un 404 lève NotFoundError."""
    session = Mock()
    session.request.return_value = make_response(404)
    client = _Client("https://api.test", auth, session=session)

    with pytest.raises(NotFoundError):
        client.get("/x")


def test_request_retry_puis_ratelimiterror_si_429(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un 429 persistant est retenté puis lève RateLimitError."""
    session = Mock()
    session.request.return_value = make_response(429, headers={"Retry-After": "0"})
    client = _Client("https://api.test", auth, session=session, max_retries=3)

    with pytest.raises(RateLimitError):
        client.get("/x")
    assert session.request.call_count == 3


def test_request_retry_sur_500_puis_apierror(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un 500 persistant est retenté puis lève ApiError."""
    session = Mock()
    session.request.return_value = make_response(500)
    client = _Client("https://api.test", auth, session=session, max_retries=2)

    with pytest.raises(ApiError):
        client.get("/x")
    assert session.request.call_count == 2


def test_request_retry_reseau_puis_apierror(
    auth: ApiKeyAuth,
) -> None:
    """Une erreur réseau persistante est retentée puis lève ApiError."""
    session = Mock()
    session.request.side_effect = requests.ConnectionError("boom")
    client = _Client("https://api.test", auth, session=session, max_retries=2)

    with pytest.raises(ApiError):
        client.get("/x")
    assert session.request.call_count == 2


def test_export_json_ecrit_utf8_indente(tmp_path: Path) -> None:
    """export_json écrit un fichier UTF-8 indenté et lisible."""
    destination = tmp_path / "sous-dossier" / "data.json"

    result = BaseApiClient.export_json({"nom": "éà"}, destination)

    assert result == destination
    contenu = destination.read_text(encoding="utf-8")
    assert json.loads(contenu) == {"nom": "éà"}
    assert "éà" in contenu  # ensure_ascii=False


def test_put_envoie_corps_json_cas_nominal(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un PUT transmet le corps JSON et retourne le JSON décodé."""
    session = Mock()
    session.request.return_value = make_response(200, {"ok": True})
    client = _Client("https://api.test", auth, session=session)

    assert client.put("/x", {"role": "editor"}) == {"ok": True}
    args, kwargs = session.request.call_args
    assert args == ("PUT", "https://api.test/x")
    assert kwargs["json"] == {"role": "editor"}


def test_patch_transmet_params_et_json_body(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un PATCH transmet à la fois params et json_body."""
    session = Mock()
    session.request.return_value = make_response(200, {"ok": True})
    client = _Client("https://api.test", auth, session=session)

    result = client.patch(
        "/api/config",
        json_body={"config": {"dns": {"hosts": ["1.2.3.4 x.lan"]}}},
        params={"restart": "false"},
    )

    assert result == {"ok": True}
    args, kwargs = session.request.call_args
    assert args == ("PATCH", "https://api.test/api/config")
    assert kwargs["json"] == {"config": {"dns": {"hosts": ["1.2.3.4 x.lan"]}}}
    assert kwargs["params"] == {"restart": "false"}


def test_delete_retourne_none_si_corps_vide(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un DELETE 200 sans corps retourne None."""
    session = Mock()
    session.request.return_value = make_response(200, None)
    client = _Client("https://api.test", auth, session=session)

    assert client.delete("/x/1") is None
    args, _ = session.request.call_args
    assert args == ("DELETE", "https://api.test/x/1")


def test_init_leve_valueerror_si_base_url_vide(auth: ApiKeyAuth) -> None:
    """Une URL de base vide est refusée à la construction."""
    with pytest.raises(ValueError, match="base_url requis"):
        _Client("", auth)


def test_init_leve_valueerror_si_max_retries_invalide(
    auth: ApiKeyAuth,
) -> None:
    """max_retries < 1 est refusé à la construction."""
    with pytest.raises(ValueError, match="max_retries"):
        _Client("https://api.test", auth, max_retries=0)


def test_get_journalise_via_le_logger_configure(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un logger injecté est bien appelé par `_log` après une requête."""
    session = Mock()
    session.request.return_value = make_response(200, {"ok": True})
    logger = Mock()
    client = _Client("https://api.test", auth, session=session, logger=logger)

    client.get("/ping")

    logger.info.assert_called_once()


def test_init_sans_logger_utilise_un_logger_nomme_par_defaut(
    auth: ApiKeyAuth,
) -> None:
    """Sans `logger=`, un logger nommé `webapitools.<Classe>` est utilisé."""
    session = Mock()
    client = _Client("https://api.test", auth, session=session)

    assert client._logger.name == "webapitools._Client"


def test_init_avec_logger_explicite_l_utilise_plutot_que_le_defaut(
    auth: ApiKeyAuth,
) -> None:
    """Un logger injecté explicitement prime sur le défaut."""
    session = Mock()
    logger = Mock()
    client = _Client("https://api.test", auth, session=session, logger=logger)

    assert client._logger is logger


def test_sleep_before_retry_retombe_sur_le_backoff_si_retry_after_invalide(
    auth: ApiKeyAuth,
) -> None:
    """Un Retry-After non numérique retombe sur le backoff exponentiel."""
    client = _Client("https://api.test", auth)

    client._sleep_before_retry(2, retry_after="invalid")  # ne doit pas lever


def test_post_envoie_le_corps_json_et_retourne_la_reponse(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un POST transmet le corps JSON et retourne le JSON décodé."""
    session = Mock()
    session.request.return_value = make_response(200, {"id": 7})
    client = _Client("https://api.test", auth, session=session)

    assert client.post("/items", {"nom": "x"}) == {"id": 7}
    args, kwargs = session.request.call_args
    assert args == ("POST", "https://api.test/items")
    assert kwargs["json"] == {"nom": "x"}


def test_request_leve_apierror_sur_4xx_autre_que_auth_et_404(
    auth: ApiKeyAuth,
    make_response: ResponseFactory,
) -> None:
    """Un 400 lève ApiError (ni AuthError ni NotFoundError) avec son code."""
    session = Mock()
    session.request.return_value = make_response(400)
    client = _Client("https://api.test", auth, session=session)

    with pytest.raises(ApiError) as exc_info:
        client.get("/x")
    assert exc_info.value.status_code == 400
    assert not isinstance(exc_info.value, (AuthError, NotFoundError))
