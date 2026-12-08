"""Tests du client AsusRouterClient."""

import logging
import re
import socket
from typing import Any
from unittest.mock import Mock, patch

import pytest
import requests

from linuxtools.webapi.apps.asus_router import AsusRouterClient
from linuxtools.webapi.core.auth import ASUS_USER_AGENT, AsusSessionAuth
from linuxtools.webapi.core.exceptions import ApiError, AuthError, NotFoundError
from linuxtools.webapi.core.lan import _PinnedIpAdapter
from tests.unit.webapi.helpers import FalsySession, ResponseFactory, assert_aucun_secret


def _client_with_session(
    session: Mock,
    **kwargs: Any,
) -> AsusRouterClient:
    """Construit un AsusRouterClient dont le transport est mocké."""
    if isinstance(session.cookies, Mock):
        # invalidate()/close() itèrent sur un vrai cookie jar (F145) :
        # un Mock() nu n'est pas iterable, un jar réel (même vide) l'est.
        session.cookies = requests.cookies.RequestsCookieJar()
    return AsusRouterClient(
        "https://192.168.50.1:8443",
        "admin",
        "secret",
        session=session,
        **kwargs,
    )


def _authenticated_client(
    session: Mock,
    **kwargs: Any,
) -> AsusRouterClient:
    """Client avec un token déjà en cache (évite le POST login.cgi)."""
    client = _client_with_session(session, **kwargs)
    client._auth_strategy._token = "tok-1"
    return client


def test_asus_session_auth_conserve_une_session_injectee_falsy() -> None:
    """Une session injectée falsy n'est pas remplacée (finding F44)."""
    session = FalsySession()
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    assert auth._session is session


_DHCP_CFG_VALIDE = {
    "dhcp_start": "192.168.50.100",
    "dhcp_end": "192.168.50.200",
    "dhcp_enable_x": "1",
    "dhcp_lease": "86400",
}

_MSG_GARDE_DHCP_INCOMPLET = re.escape(
    "dhcp_cfg doit contenir dhcp_start, dhcp_end, dhcp_enable_x et "
    "dhcp_lease (valeurs actuelles du routeur, lues via get_nvram) : "
    "les envoyer vides écraserait la configuration DHCP existante"
)


def test_asusrouterclient_partage_la_session_entre_transport_et_auth(
    make_response: ResponseFactory,
) -> None:
    """Une session injectée est réutilisée par transport et
    AsusSessionAuth : login() (POST /login.cgi, ``session.post``) et
    get_nvram() (POST /appGet.cgi, ``session.request``) passent tous
    deux par le même mock, sans lire d'attribut privé (finding F36)."""
    session = Mock()
    session.post.return_value = make_response(
        200,
        {"asus_token": "tok-1"},
        {"Content-Type": "application/json"},
    )
    session.request.return_value = make_response(200, {"productid": "x"})

    # Cette cible patche l'attribut `Session` du module `requests`
    # partagé, pas seulement l'usage vu depuis asus_router : tout
    # appel à requests.Session(), y compris depuis core.auth ou
    # core.client, lève donc la même AssertionError - c'est ce qui
    # rend ce test hermétique face à une session recréée n'importe
    # où dans la chaîne d'authentification/transport.
    with patch(
        "linuxtools.webapi.apps.asus_router.requests.Session",
        side_effect=AssertionError(
            "aucune nouvelle session ne doit être créée : une session a été injectée"
        ),
    ):
        client = _client_with_session(session)
        client.login()
        client.get_nvram("productid")

    session.post.assert_called_once()
    session.request.assert_called_once()


def test_asusrouterclient_cree_une_session_unique_par_defaut(
    make_response: ResponseFactory,
) -> None:
    """Sans injection, transport et AsusSessionAuth partagent la même
    session interne : login() et get_nvram() passent tous deux par le
    même mock de ``requests.Session``, sans lire d'attribut privé ni
    laisser fuiter une vraie session ouverte (findings F36/F37)."""
    session = Mock()
    session.post.return_value = make_response(
        200,
        {"asus_token": "tok-1"},
        {"Content-Type": "application/json"},
    )
    session.request.return_value = make_response(200, {"productid": "x"})

    with patch(
        "linuxtools.webapi.apps.asus_router.requests.Session",
        return_value=session,
    ) as session_cls:
        client = AsusRouterClient("https://192.168.50.1:8443", "admin", "secret")
        client.login()
        client.get_nvram("productid")

    session_cls.assert_called_once()
    session.post.assert_called_once()
    session.request.assert_called_once()


def test_asusrouterclient_applique_verify_tls_meme_sur_session_injectee() -> None:
    """verify_tls s'applique aussi à une session injectée, pas
    seulement à celle créée par défaut."""
    session = Mock()

    AsusRouterClient(
        "https://192.168.50.1:8443",
        "admin",
        "secret",
        session=session,
        verify_tls=True,
    )

    assert session.verify is True


def test_asusrouterclient_respecte_verify_dune_session_injectee_sans_verify_tls_explicite() -> (  # noqa: E501
    None
):
    """Sans verify_tls explicite, la config verify d'une session
    injectée est respectée, pas écrasée (finding F34)."""
    session = Mock()
    session.verify = "/etc/pki/tls/certs/ca-bundle.crt"

    AsusRouterClient("https://192.168.50.1:8443", "admin", "secret", session=session)

    assert session.verify == "/etc/pki/tls/certs/ca-bundle.crt"


def test_asusrouterclient_applique_verify_false_par_defaut_sur_session_interne() -> (
    None
):
    """Sans session injectée ni verify_tls explicite, la session créée
    en interne reste permissive (finding F42)."""
    client = AsusRouterClient("https://192.168.50.1:8443", "admin", "secret")

    assert client._session.verify is False


def test_asusrouterclient_applique_verify_tls_explicite_meme_sur_session_interne() -> (
    None
):
    """verify_tls explicite s'applique aussi à une session créée en
    interne, pas seulement à une session injectée (dernière
    combinaison de la matrice session interne/injectée x
    verify_tls implicite/explicite, finding F47)."""
    session = Mock()

    with patch(
        "linuxtools.webapi.apps.asus_router.requests.Session",
        return_value=session,
    ):
        client = AsusRouterClient(
            "https://192.168.50.1:8443",
            "admin",
            "secret",
            verify_tls=True,
        )

    assert client._session.verify is True


def test_asusrouterclient_stocke_le_logger_injecte() -> None:
    """Un logger injecté est stocké tel quel, transmis par
    AsusRouterClient.__init__ à BaseApiClient.__init__ (F14)."""
    logger = Mock()

    client = AsusRouterClient(
        "https://192.168.50.1:8443", "admin", "secret", logger=logger
    )

    assert client._logger is logger


def test_asusrouterclient_logger_par_defaut_est_nomme_par_classe() -> None:
    """Sans logger injecté, le logger par défaut est nommé
    webapitools.AsusRouterClient (contrat BaseApiClient, F14)."""
    client = AsusRouterClient("https://192.168.50.1:8443", "admin", "secret")

    assert client._logger.name == "webapitools.AsusRouterClient"


# --- AsusSessionAuth ------------------------------------------------


def test_asus_session_auth_authenticate_success(
    make_response: ResponseFactory,
) -> None:
    """L'authentification réussie stocke le token, headers() le renvoie."""
    session = Mock()
    session.post.return_value = make_response(200, {"asus_token": "tok-1"})
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    assert auth.headers() == {"Cookie": "asus_token=tok-1"}
    session.post.assert_called_once()
    args, kwargs = session.post.call_args
    assert args == ("https://192.168.50.1/login.cgi",)
    assert kwargs["data"] == {"login_authorization": "YWRtaW46c2VjcmV0"}


def test_asus_session_auth_envoie_le_user_agent_asus(
    make_response: ResponseFactory,
) -> None:
    """Le POST /login.cgi porte le User-Agent exigé par le firmware."""
    session = Mock()
    session.post.return_value = make_response(200, {"asus_token": "tok-1"})
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    auth.headers()

    _, kwargs = session.post.call_args
    assert kwargs["headers"]["User-Agent"] == ASUS_USER_AGENT


def test_asus_session_auth_ne_reauthentifie_pas_si_token_present(
    make_response: ResponseFactory,
) -> None:
    """Un token déjà en cache n'est pas ré-échangé."""
    session = Mock()
    session.post.return_value = make_response(200, {"asus_token": "tok-1"})
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    auth.headers()
    auth.headers()

    assert session.post.call_count == 1


def test_asus_session_auth_authenticate_echec_statut_leve_autherror(
    make_response: ResponseFactory,
) -> None:
    """Un login refusé (statut != 200) lève AuthError."""
    session = Mock()
    session.post.return_value = make_response(403)
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    with pytest.raises(AuthError):
        auth.headers()


def test_asus_session_auth_token_absent_leve_autherror(
    make_response: ResponseFactory,
) -> None:
    """Une réponse 200 sans asus_token lève AuthError."""
    session = Mock()
    session.post.return_value = make_response(200, {})
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    with pytest.raises(AuthError):
        auth.headers()


def test_asus_session_auth_reponse_html_leve_autherror(
    make_response: ResponseFactory,
) -> None:
    """Un Content-Type non-JSON (page de login) lève AuthError."""
    session = Mock()
    session.post.return_value = make_response(
        200,
        None,
        headers={"Content-Type": "text/html"},
    )
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    with pytest.raises(AuthError, match="text/html"):
        auth.headers()


def test_asus_session_auth_corps_non_json_leve_autherror(
    make_response: ResponseFactory,
) -> None:
    """.json() qui lève ValueError est re-levée en AuthError chaînée."""
    session = Mock()
    response = make_response(200)
    response.json.side_effect = ValueError("Expecting value")
    session.post.return_value = response
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()

    assert exc_info.value.__cause__ is not None


def test_asus_session_auth_transmet_le_timeout_configure(
    make_response: ResponseFactory,
) -> None:
    """Le timeout injecté est transmis à /login.cgi, pas 30.0 fixe."""
    session = Mock()
    session.post.return_value = make_response(200, {"asus_token": "tok-1"})
    auth = AsusSessionAuth(
        "https://192.168.50.1",
        "admin",
        "secret",
        session=session,
        timeout=5.0,
    )

    auth.headers()

    _, kwargs = session.post.call_args
    assert kwargs["timeout"] == 5.0


def test_asus_session_auth_journalise_le_succes(
    make_response: ResponseFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Une authentification réussie est journalisée en info, sans secret."""
    session = Mock()
    session.post.return_value = make_response(200, {"asus_token": "tok-1"})
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    with caplog.at_level(logging.INFO):
        auth.headers()

    assert any(r.levelname == "INFO" for r in caplog.records)
    assert_aucun_secret(caplog, "secret", "tok-1")


def test_asus_session_auth_journalise_le_refus(
    make_response: ResponseFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Un refus d'authentification est journalisé en warning, sans secret."""
    session = Mock()
    session.post.return_value = make_response(403)
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    with caplog.at_level(logging.WARNING), pytest.raises(AuthError):
        auth.headers()

    assert any(r.levelname == "WARNING" for r in caplog.records)
    assert_aucun_secret(caplog, "secret")


def test_asus_session_auth_journalise_lechec_reseau_du_login(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Un échec réseau sur le login est journalisé en warning, sans secret."""
    session = Mock()
    session.post.side_effect = requests.RequestException("boom")
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    with caplog.at_level(logging.WARNING), pytest.raises(AuthError):
        auth.headers()

    assert any(r.levelname == "WARNING" for r in caplog.records)
    assert_aucun_secret(caplog, "secret")


def test_asus_session_auth_echec_reseau_du_login_ne_journalise_pas_le_userinfo(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Un mot de passe glissé dans l'URL (userinfo) n'apparaît jamais
    dans les logs, même si l'échec réseau du login expose un base_url
    qui en contient un (F126, étendu au chemin réseau par F140)."""
    session = Mock()
    # Message d'exception réaliste : une vraie erreur réseau (urllib3,
    # ConnectionError...) peut embarquer l'URL complète, y compris le
    # userinfo — le test doit prouver que ce cas précis ne fuite pas.
    session.post.side_effect = requests.RequestException(
        "Connection refused: https://admin:motdepasse@192.168.50.1:8443/login.cgi"
    )
    auth = AsusSessionAuth(
        "https://admin:motdepasse@192.168.50.1:8443",
        "admin",
        "secret",
        session=session,
    )

    with caplog.at_level(logging.WARNING), pytest.raises(AuthError):
        auth.headers()

    assert any(r.levelname == "WARNING" for r in caplog.records)
    assert_aucun_secret(caplog, "motdepasse", "admin:motdepasse")


def test_asus_session_auth_ne_journalise_pas_le_userinfo_de_base_url(
    make_response: ResponseFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Un mot de passe glissé dans l'URL (userinfo) n'apparaît jamais
    dans les logs, même si base_url en contient un (F126)."""
    session = Mock()
    session.post.return_value = make_response(403)
    auth = AsusSessionAuth(
        "https://admin:motdepasse@192.168.50.1:8443",
        "admin",
        "secret",
        session=session,
    )

    with caplog.at_level(logging.WARNING), pytest.raises(AuthError):
        auth.headers()

    assert any(r.levelname == "WARNING" for r in caplog.records)
    assert_aucun_secret(caplog, "motdepasse", "admin:motdepasse")


def test_asus_session_auth_close_ne_fait_aucun_appel_reseau(
    make_response: ResponseFactory,
) -> None:
    """close() ne fait plus aucun appel réseau (F77) : purge locale."""
    session = Mock()
    session.cookies = requests.cookies.RequestsCookieJar()
    session.post.return_value = make_response(200, {"asus_token": "tok-1"})
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)
    auth.headers()

    auth.close()

    session.get.assert_not_called()
    session.delete.assert_not_called()
    session.request.assert_not_called()
    session.post.assert_called_once()  # seul le login initial
    assert auth._token is None


def test_asus_session_auth_invalidate_purge_le_cookie_jar() -> None:
    """invalidate() purge asus_token d'un vrai cookie jar (F92/F145),
    sans toucher aux autres cookies du jar (session partagée)."""
    session = requests.Session()
    session.cookies.set("asus_token", "tok-1", domain="192.168.50.1")
    session.cookies.set("autre_cookie", "v", domain="192.168.50.1")
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)
    auth._token = "tok-1"

    auth.invalidate()

    assert "asus_token" not in session.cookies
    assert "autre_cookie" in session.cookies
    session.close()


def test_asus_session_auth_invalidate_purge_le_cookie_jar_multi_domaines() -> None:
    """invalidate() ne lève pas CookieConflictError sur une session
    partagée entre plusieurs domaines (F145)."""
    session = requests.Session()
    session.cookies.set("asus_token", "a", domain="192.168.50.1")
    session.cookies.set("asus_token", "b", domain="192.168.50.2")
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)
    auth._token = "a"

    auth.invalidate()  # ne doit pas lever CookieConflictError

    assert "asus_token" not in session.cookies
    session.close()


def test_asus_session_auth_close_sans_token_purge_le_jar_sans_erreur() -> None:
    """close() sans authentification préalable ne fait aucun appel
    réseau et ne lève pas, même sur un jar vide.
    """
    session = Mock()
    session.cookies = requests.cookies.RequestsCookieJar()
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    auth.close()

    session.get.assert_not_called()


def test_asus_session_auth_close_permet_une_reauthentification(
    make_response: ResponseFactory,
) -> None:
    """close() est idempotent ; le headers() suivant se ré-authentifie."""
    session = Mock()
    session.cookies = requests.cookies.RequestsCookieJar()
    session.post.return_value = make_response(200, {"asus_token": "tok-1"})
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)
    auth.headers()

    auth.close()
    auth.close()  # idempotent, ne doit pas lever

    auth.headers()

    assert session.post.call_count == 2


def test_asus_session_auth_invalidate_remet_le_token_a_none() -> None:
    """invalidate() remet le token à None sans appel réseau."""
    session = Mock()
    session.cookies = requests.cookies.RequestsCookieJar()
    auth = AsusSessionAuth(
        "https://192.168.50.1:8443", "admin", "secret", session=session
    )
    # Annotation explicite : sans elle, mypy --strict (warn_unreachable)
    # narrowe `_token` au littéral affecté et ne réévalue pas l'état
    # après l'appel de invalidate(), rendant l'assert suivant "toujours
    # faux" à ses yeux (faux positif "Statement is unreachable").
    token: str | None = "un-token-existant"
    auth._token = token

    auth.invalidate()

    assert auth._token is None
    session.get.assert_not_called()


def test_asus_session_auth_username_avec_deux_points_leve_valueerror() -> None:
    """Un username contenant ':' est rejeté (format Basic Auth)."""
    with pytest.raises(ValueError, match="username ne doit pas contenir"):
        AsusSessionAuth("https://192.168.50.1", "ad:min", "secret")


@pytest.mark.parametrize(
    ("base_url", "username", "password"),
    [
        ("", "admin", "secret"),
        ("https://192.168.50.1", "", "secret"),
        ("https://192.168.50.1", "admin", ""),
    ],
)
def test_asus_session_auth_champs_vides_leve_valueerror(
    base_url: str, username: str, password: str
) -> None:
    """base_url/username/password vide est rejeté."""
    with pytest.raises(ValueError, match="requis"):
        AsusSessionAuth(base_url, username, password)


# --- AsusRouterClient -------------------------------------------------


def test_asusrouterclient_transmet_timeout_a_asussessionauth() -> None:
    """Le timeout du client gouverne aussi le login (F69)."""
    client = AsusRouterClient(
        "https://192.168.50.1:8443", "admin", "secret", timeout=5.0
    )

    assert client._auth_strategy._timeout == 5.0


def test_asusrouterclient_transmet_logger_a_asussessionauth() -> None:
    """Le logger du client gouverne aussi le login/logout (F71)."""
    logger = Mock()
    client = AsusRouterClient(
        "https://192.168.50.1:8443", "admin", "secret", logger=logger
    )

    assert client._auth_strategy._logger is logger


def test_headers_client_reference_la_constante_dauth() -> None:
    """_HEADERS référence ASUS_USER_AGENT, jamais une copie littérale."""
    assert AsusRouterClient._HEADERS["User-Agent"] == ASUS_USER_AGENT


def test_constructeur_rejette_une_url_hors_lan() -> None:
    """Le constructeur applique la validation anti-SSRF de l'URL."""
    with pytest.raises(ValueError, match="Adresse non autorisée"):
        AsusRouterClient("https://8.8.8.8", "admin", "secret")


def test_constructeur_rejette_un_scheme_non_http() -> None:
    """Un scheme hors http/https est rejeté."""
    with pytest.raises(ValueError, match="Scheme non autorisé"):
        AsusRouterClient("ftp://192.168.50.1", "admin", "secret")


def test_constructeur_rejette_une_url_sans_hostname() -> None:
    """Une URL sans hostname est rejetée."""
    with pytest.raises(ValueError, match="URL sans hostname"):
        AsusRouterClient("http://", "admin", "secret")


def test_constructeur_accepte_un_hostname_resolu_en_lan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un hostname (non-IP) résolu en adresse LAN est accepté."""
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("192.168.50.1", 0))],
    )

    client = AsusRouterClient("https://routeur.maison.local", "admin", "secret")

    assert client._base_url == "https://routeur.maison.local"
    adapter = client._session.get_adapter("https://routeur.maison.local")
    assert isinstance(adapter, _PinnedIpAdapter)
    assert adapter.pinned_ip == "192.168.50.1"


def test_constructeur_rejette_un_hostname_resolu_hors_lan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un hostname résolu en adresse publique est rejeté."""
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("8.8.8.8", 0))],
    )

    with pytest.raises(ValueError, match="résolu en adresse non-LAN"):
        AsusRouterClient("https://routeur.example.com", "admin", "secret")


def test_constructeur_ignore_une_entree_getaddrinfo_non_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Une entrée `getaddrinfo` non-IP est ignorée, pas fatale."""
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [
            (2, 1, 6, "", ("not-an-ip", 0)),
            (2, 1, 6, "", ("192.168.50.1", 0)),
        ],
    )

    client = AsusRouterClient("https://routeur.maison.local", "admin", "secret")

    assert client._base_url == "https://routeur.maison.local"
    adapter = client._session.get_adapter("https://routeur.maison.local")
    assert isinstance(adapter, _PinnedIpAdapter)
    assert adapter.pinned_ip == "192.168.50.1"


def test_constructeur_rejette_un_hostname_non_resolvable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Une résolution DNS impossible est désormais un échec fermé
    (finding F10 : une validation qui ne s'exécute pas n'en est pas
    une)."""

    def _raise(*_a: object, **_kw: object) -> None:
        raise socket.gaierror("résolution impossible")

    monkeypatch.setattr("socket.getaddrinfo", _raise)

    with pytest.raises(ValueError, match="non résolvable"):
        AsusRouterClient("https://routeur.introuvable", "admin", "secret")


def test_constructeur_rejette_un_hostname_resolu_sans_adresse_utilisable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """getaddrinfo qui ne renvoie aucune entrée exploitable est rejeté,
    pas silencieusement accepté."""
    monkeypatch.setattr("socket.getaddrinfo", lambda *_a, **_kw: [])

    with pytest.raises(ValueError, match="aucune adresse utilisable"):
        AsusRouterClient("https://routeur.maison.local", "admin", "secret")


def test_constructeur_ferme_la_session_interne_si_url_invalide() -> None:
    """Une session créée en interne est fermée si require_lan_url
    rejette base_url — pas de session abandonnée ouverte."""
    session = Mock()

    with (
        patch(
            "linuxtools.webapi.apps.asus_router.requests.Session",
            return_value=session,
        ),
        pytest.raises(ValueError, match="Adresse non autorisée"),
    ):
        AsusRouterClient("https://8.8.8.8", "admin", "secret")

    session.close.assert_called_once()


def test_constructeur_ne_ferme_pas_une_session_injectee_si_url_invalide() -> None:
    """Une session injectée n'est jamais fermée par le constructeur,
    même rejetée par require_lan_url — elle appartient à l'appelant."""
    session = Mock()

    with pytest.raises(ValueError, match="Adresse non autorisée"):
        AsusRouterClient("https://8.8.8.8", "admin", "secret", session=session)

    session.close.assert_not_called()


def test_asusrouterclient_trust_env_desactive_sur_session_interne() -> None:
    """La session interne créée par le constructeur a trust_env=False
    (garanti par lan_session, F105) — verrouillé ici au niveau du
    client complet, pas seulement du helper `lan_session`
    (finding F112) : un futur constructeur qui cesserait de passer par
    `lan_session` serait détecté."""
    client = AsusRouterClient("https://192.168.50.1:8443", "admin", "secret")

    assert client._session.trust_env is False


def test_asusrouterclient_ferme_la_session_interne_si_lauth_echoue() -> None:
    """Si AsusSessionAuth.__init__ lève pendant la construction, la
    session interne (créée via lan_session) est fermée avant de
    propager — reproduit F103 au niveau du client complet, pas
    seulement du helper `lan_session` (finding F112)."""
    session = Mock()

    with (
        patch(
            "linuxtools.webapi.apps.asus_router.requests.Session",
            return_value=session,
        ),
        patch(
            "linuxtools.webapi.apps.asus_router.AsusSessionAuth.__init__",
            side_effect=RuntimeError("échec stratégie d'auth"),
        ),
        pytest.raises(RuntimeError, match="échec stratégie d'auth"),
    ):
        AsusRouterClient("https://192.168.50.1:8443", "admin", "secret")

    session.close.assert_called_once()


def test_login_delegue_a_lauth_strategy(
    make_response: ResponseFactory,
) -> None:
    """login() force l'authentification via la stratégie."""
    session = Mock()
    session.post.return_value = make_response(200, {"asus_token": "tok-1"})
    client = _client_with_session(session)

    client.login()

    session.post.assert_called_once()
    assert client._auth_strategy._token == "tok-1"


def test_logout_delegue_a_lauth_strategy_close(
    make_response: ResponseFactory,
) -> None:
    """logout() délègue effectivement à AsusSessionAuth.close()."""
    session = Mock()
    session.post.return_value = make_response(200, {"asus_token": "tok-1"})
    client = _client_with_session(session)
    client.login()

    with patch.object(client._auth_strategy, "close") as mock_close:
        client.logout()

    mock_close.assert_called_once()


def test_hook_poste_en_form_urlencoded_et_decode_le_json(
    make_response: ResponseFactory,
) -> None:
    """_hook poste hook= en form-urlencoded (pas en JSON)."""
    session = Mock()
    session.request.return_value = make_response(200, {"ok": True})
    client = _authenticated_client(session)

    result = client._hook("get_clientlist(appobj)")

    assert result == {"ok": True}
    args, kwargs = session.request.call_args
    assert args == ("POST", "https://192.168.50.1:8443/appGet.cgi")
    assert kwargs["data"] == {"hook": "get_clientlist(appobj)"}
    assert "json" not in kwargs
    assert kwargs["headers"]["Cookie"] == "asus_token=tok-1"


def test_hook_envoie_le_user_agent_asus(
    make_response: ResponseFactory,
) -> None:
    """_hook porte le User-Agent exigé par le firmware ASUS.

    Comparé à un littéral figé, pas à ASUS_USER_AGENT : une faute de
    frappe sur la valeur empirique du firmware doit faire échouer ce
    test, pas passer parce que la comparaison suit le même changement
    (F74).
    """
    session = Mock()
    session.request.return_value = make_response(200, {"ok": True})
    client = _authenticated_client(session)

    client._hook("get_clientlist(appobj)")

    _, kwargs = session.request.call_args
    assert kwargs["headers"]["User-Agent"] == "asusrouter-Android-DUTUtil-1.0.0.245"


def test_hook_transmet_le_timeout_configure(
    make_response: ResponseFactory,
) -> None:
    """_hook transmet le timeout configuré au constructeur, pas une
    valeur codée en dur (F14)."""
    session = Mock()
    session.request.return_value = make_response(200, {"ok": True})
    client = _authenticated_client(session, timeout=5.0)

    client._hook("get_clientlist(appobj)")

    _, kwargs = session.request.call_args
    assert kwargs["timeout"] == 5.0


def test_hook_statut_erreur_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """Un statut HTTP >= 400 sur /appGet.cgi lève ApiError."""
    session = Mock()
    session.request.return_value = make_response(500)
    client = _authenticated_client(session)

    with pytest.raises(ApiError):
        client._hook("get_clientlist(appobj)")


def test_hook_corps_non_json_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """Un statut 200 avec un corps non-JSON (login expiré) lève ApiError."""
    session = Mock()
    response = make_response(200)
    response.json.side_effect = ValueError("Expecting value")
    session.request.return_value = response
    client = _authenticated_client(session)

    with pytest.raises(ApiError) as exc_info:
        client._hook("get_clientlist(appobj)")

    assert "<html" not in str(exc_info.value).lower()
    assert exc_info.value.status_code == 200


def test_hook_session_expiree_invalide_le_token(
    make_response: ResponseFactory,
) -> None:
    """Après une session expirée détectée, le token est invalidé."""
    session = Mock()
    response_expiree = make_response(200)
    response_expiree.json.side_effect = ValueError("Expecting value")
    response_ok = make_response(200, {"get_clientlist": {}})
    session.request.side_effect = [response_expiree, response_ok]
    client = _authenticated_client(session)
    token_avant = client._auth_strategy._token

    with pytest.raises(ApiError):
        client._hook("get_clientlist(appobj)")

    assert client._auth_strategy._token is None
    assert token_avant is not None  # précondition : bien authentifié avant


def test_hook_reauthentifie_au_prochain_appel_apres_invalidation(
    make_response: ResponseFactory,
) -> None:
    """Après une session expirée, l'appel suivant ré-authentifie."""
    session = Mock()
    response_expiree = make_response(200)
    response_expiree.json.side_effect = ValueError("Expecting value")
    response_login = make_response(200, {"asus_token": "tok-2"})
    response_ok = make_response(200, {"get_clientlist": {}})
    session.request.side_effect = [response_expiree, response_ok]
    session.post.return_value = response_login
    client = _authenticated_client(session)

    with pytest.raises(ApiError):
        client._hook("get_clientlist(appobj)")

    resultat = client._hook("get_clientlist(appobj)")

    session.post.assert_called_once()
    assert client._auth_strategy._token == "tok-2"
    deuxieme_appel_headers = session.request.call_args_list[1].kwargs["headers"]
    assert deuxieme_appel_headers["Cookie"] == "asus_token=tok-2"
    assert resultat == {"get_clientlist": {}}


def test_hook_erreur_reseau_leve_apierror() -> None:
    """Une RequestException est mappée en ApiError, pas laissée fuiter."""
    session = Mock()
    erreur_reseau = requests.ConnectionError("boom")
    session.request.side_effect = erreur_reseau
    client = _authenticated_client(session)

    with pytest.raises(ApiError) as exc_info:
        client._hook("get_clientlist(appobj)")

    assert exc_info.value.__cause__ is erreur_reseau
    assert "le hook 'get_clientlist(appobj)'" in str(exc_info.value)


def test_hook_statut_401_leve_autherror(
    make_response: ResponseFactory,
) -> None:
    """Un 401 est mappé en AuthError, pas un ApiError générique."""
    session = Mock()
    session.request.return_value = make_response(401)
    client = _authenticated_client(session)

    with pytest.raises(AuthError) as exc_info:
        client._hook("get_clientlist(appobj)")

    assert exc_info.value.status_code == 401
    assert isinstance(exc_info.value, ApiError)


def test_hook_statut_403_leve_autherror(
    make_response: ResponseFactory,
) -> None:
    """Un 403 est mappé en AuthError sur _hook aussi (symétrie avec
    _post_form, cf. finding F23)."""
    session = Mock()
    session.request.return_value = make_response(403)
    client = _authenticated_client(session)

    with pytest.raises(AuthError) as exc_info:
        client._hook("get_clientlist(appobj)")

    assert exc_info.value.status_code == 403
    assert isinstance(exc_info.value, ApiError)


def test_hook_statut_404_leve_notfounderror(
    make_response: ResponseFactory,
) -> None:
    """Un 404 est mappé en NotFoundError, pas un ApiError générique
    (alignement avec BaseApiClient, F21)."""
    session = Mock()
    session.request.return_value = make_response(404)
    client = _authenticated_client(session)

    with pytest.raises(NotFoundError) as exc_info:
        client._hook("get_clientlist(appobj)")

    assert exc_info.value.status_code == 404
    assert isinstance(exc_info.value, ApiError)
    assert "le hook 'get_clientlist(appobj)'" in str(exc_info.value)


def test_hook_statut_401_n_invalide_pas_le_token(
    make_response: ResponseFactory,
) -> None:
    """Un 401/403 (vrai rejet HTTP) n'invalide pas le token, contrairement
    aux heuristiques de session expirée (F01/F02) — cf. finding F20."""
    session = Mock()
    session.request.return_value = make_response(401)
    client = _authenticated_client(session)

    with pytest.raises(AuthError):
        client._hook("get_clientlist(appobj)")

    assert client._auth_strategy._token == "tok-1"


def test_hook_json_non_objet_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """Un JSON valide mais non-objet (liste) est rejeté, pas cast en
    aveugle. Le token n'est pas invalidé (pas un symptôme de session
    expirée, cf. finding F31)."""
    session = Mock()
    response = make_response(200)
    response.json.return_value = ["pas", "un", "objet"]
    session.request.return_value = response
    client = _authenticated_client(session)

    with pytest.raises(ApiError, match=r"get_clientlist\(appobj\).*list") as exc_info:
        client._hook("get_clientlist(appobj)")

    assert exc_info.value.status_code == 200
    assert client._auth_strategy._token == "tok-1"


def test_hook_journalise_lechec_reseau(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Un échec réseau sur _post_form_request est journalisé en warning."""
    session = Mock()
    session.request.side_effect = requests.RequestException("boom")
    client = _authenticated_client(session)

    with caplog.at_level(logging.WARNING), pytest.raises(ApiError):
        client._hook("get_clientlist(appobj)")

    assert any(r.levelname == "WARNING" for r in caplog.records)


def test_hook_echec_reseau_sur_login_attribue_au_login() -> None:
    """Une panne réseau sur le login paresseux est attribuée au login
    (AuthError), pas au hook qui l'a déclenché (ApiError générique,
    F29).
    """
    session = Mock()
    erreur_reseau = requests.RequestException("boom")
    session.post.side_effect = erreur_reseau
    client = _client_with_session(session)

    with pytest.raises(AuthError) as exc_info:
        client._hook("get_clientlist(appobj)")

    assert exc_info.value.__cause__ is erreur_reseau
    assert "authentification" in str(exc_info.value).lower()
    assert "get_clientlist" not in str(exc_info.value)
    session.post.assert_called_once()
    session.request.assert_not_called()


def test_hook_journalise_le_statut_succes(
    make_response: ResponseFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Un appel réussi journalise le chemin et le statut en info."""
    session = Mock()
    session.request.return_value = make_response(200, {"ok": True})
    client = _authenticated_client(session)

    with caplog.at_level(logging.INFO):
        client._hook("get_clientlist(appobj)")

    assert any(
        "appGet.cgi" in r.getMessage() and "200" in r.getMessage()
        for r in caplog.records
    )


def test_get_clients_filtre_les_mac_valides(
    make_response: ResponseFactory,
) -> None:
    """get_clients ne garde que les entrées MAC valides (17 car.)."""
    session = Mock()
    session.request.return_value = make_response(
        200,
        {
            "get_clientlist": {
                "AA:BB:CC:00:00:01": {
                    "name": "pc-salon",
                    "isOnline": "1",
                },
                "invalide": {"name": "bruit"},
                "AA:BB:CC:00:00:02": "pas-un-dict",
            }
        },
    )
    client = _authenticated_client(session)

    clients = client.get_clients()

    assert clients == [
        {
            "mac": "AA:BB:CC:00:00:01",
            "name": "pc-salon",
            "isOnline": "1",
        }
    ]


def test_get_clients_retourne_liste_vide_si_forme_inattendue(
    make_response: ResponseFactory,
) -> None:
    """Une réponse dont get_clientlist n'est pas un dict -> liste vide."""
    session = Mock()
    session.request.return_value = make_response(200, {"get_clientlist": "inattendu"})
    client = _authenticated_client(session)

    assert client.get_clients() == []


def test_get_clients_json_non_objet_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """get_clients() propage l'ApiError de _hook() sur JSON non-objet,
    plutôt qu'un AttributeError non maîtrisé."""
    session = Mock()
    response = make_response(200)
    response.json.return_value = []
    session.request.return_value = response
    client = _authenticated_client(session)

    with pytest.raises(ApiError, match=r"get_clientlist\(appobj\).*list"):
        client.get_clients()


def test_get_dhcp_leases_parse_le_format_dnsmasq(
    make_response: ResponseFactory,
) -> None:
    """get_dhcp_leases parse le format dnsmasq et ignore les baux '*'."""
    session = Mock()
    session.request.return_value = make_response(
        200,
        {
            "dhcpLeaseMacList": (
                "1700000000 aa:bb:cc:00:00:01 192.168.50.10"
                " pc-salon *\n"
                "1700000001 aa:bb:cc:00:00:02 * tv-salon *\n"
            )
        },
    )
    client = _authenticated_client(session)

    leases = client.get_dhcp_leases()

    assert leases == {"aa:bb:cc:00:00:01": "192.168.50.10"}


def test_get_dhcp_leases_ignore_les_baux_malformes(
    make_response: ResponseFactory,
) -> None:
    """get_dhcp_leases ignore les lignes malformées (champs
    manquants ou MAC de longueur invalide) sans lever d'exception."""
    session = Mock()
    session.request.return_value = make_response(
        200,
        {
            "dhcpLeaseMacList": (
                "1700000000 aa:bb:cc:00:00:01 192.168.50.10"
                " pc-salon *\n"
                "ligne incomplete\n"
                "1700000002 mac-invalide 192.168.50.12 host *\n"
            )
        },
    )
    client = _authenticated_client(session)

    leases = client.get_dhcp_leases()

    assert leases == {"aa:bb:cc:00:00:01": "192.168.50.10"}


def test_get_dhcp_leases_aucun_bail_retourne_dict_vide(
    make_response: ResponseFactory,
) -> None:
    """get_dhcp_leases retourne un dict vide si dhcpLeaseMacList est
    absent de la réponse (aucun bail actif)."""
    session = Mock()
    session.request.return_value = make_response(200, {})
    client = _authenticated_client(session)

    leases = client.get_dhcp_leases()

    assert leases == {}


def test_get_dhcp_leases_json_non_objet_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """get_dhcp_leases() propage l'ApiError de _hook() sur JSON
    non-objet, plutôt qu'un AttributeError non maîtrisé."""
    session = Mock()
    response = make_response(200)
    response.json.return_value = "pas un objet"
    session.request.return_value = response
    client = _authenticated_client(session)

    with pytest.raises(ApiError, match=r"dhcpLeaseMacList\(\).*str"):
        client.get_dhcp_leases()


def test_get_dhcp_leases_journalise_les_lignes_ignorees(
    make_response: ResponseFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Une ligne dnsmasq malformée est comptée et journalisée en debug,
    jamais recopiée dans le message (PII)."""
    session = Mock()
    session.request.return_value = make_response(
        200,
        {
            "dhcpLeaseMacList": (
                "ligne-invalide\n1234 aa:bb:cc:00:00:01 192.168.50.10 host *"
            )
        },
    )
    client = _authenticated_client(session)

    with caplog.at_level(logging.DEBUG):
        client.get_dhcp_leases()

    messages = [r.getMessage() for r in caplog.records]
    assert any("1 ligne" in m for m in messages)
    assert not any("ligne-invalide" in m for m in messages)


def test_get_dhcp_leases_raw_vide_ne_journalise_rien(
    make_response: ResponseFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """raw == "" (aucun bail) ne compte pas comme une ligne ignorée
    (garde contre le faux positif du split('\\n'))."""
    session = Mock()
    session.request.return_value = make_response(200, {"dhcpLeaseMacList": ""})
    client = _authenticated_client(session)

    with caplog.at_level(logging.DEBUG):
        result = client.get_dhcp_leases()

    assert result == {}
    assert not any("ligne" in r.getMessage() for r in caplog.records)


def test_get_nvram_cle_invalide_leve_valueerror() -> None:
    """get_nvram rejette une clé NVRAM aux caractères interdits."""
    session = Mock()
    client = _authenticated_client(session)

    with pytest.raises(ValueError, match="Clé NVRAM invalide"):
        client.get_nvram("cle_valide", "cle;invalide")

    session.request.assert_not_called()


def test_get_nvram_sans_cle_ne_fait_aucun_appel_reseau() -> None:
    """get_nvram() sans clé retourne un dict vide sans requête
    réseau, plutôt qu'un POST inutile (F04)."""
    session = Mock()
    client = _authenticated_client(session)

    result = client.get_nvram()

    assert result == {}
    session.request.assert_not_called()


def test_get_nvram_construit_le_hook_multi_cles(
    make_response: ResponseFactory,
) -> None:
    """get_nvram enchaîne les nvram_get() séparés par ';'."""
    session = Mock()
    session.request.return_value = make_response(200, {"lan_ipaddr": "192.168.50.1"})
    client = _authenticated_client(session)

    result = client.get_nvram("lan_ipaddr")

    assert result == {"lan_ipaddr": "192.168.50.1"}
    _, kwargs = session.request.call_args
    assert kwargs["data"] == {"hook": "nvram_get(lan_ipaddr)"}


def test_get_nvram_json_non_objet_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """get_nvram() propage l'ApiError de _hook() sur JSON non-objet,
    plutôt qu'un AttributeError non maîtrisé lors du cast."""
    session = Mock()
    response = make_response(200)
    response.json.return_value = None
    session.request.return_value = response
    client = _authenticated_client(session)

    with pytest.raises(ApiError, match=r"nvram_get\(lan_ipaddr\).*NoneType"):
        client.get_nvram("lan_ipaddr")


def test_get_nvram_valeur_non_str_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """get_nvram() rejette une valeur NVRAM non-str (ex. int) plutôt
    que de la laisser passer via un cast non vérifié (finding F30)."""
    session = Mock()
    session.request.return_value = make_response(200, {"lan_ipaddr": 42})
    client = _authenticated_client(session)

    with pytest.raises(
        ApiError,
        match=r"Valeur NVRAM inattendue pour la clé 'lan_ipaddr'.*int",
    ) as exc_info:
        client.get_nvram("lan_ipaddr")

    assert exc_info.value.status_code is None


@pytest.mark.parametrize(
    "dhcp_cfg",
    [
        {"dhcp_end": "192.168.50.200"},
        {"dhcp_start": "192.168.50.100"},
        {},
    ],
    ids=["dhcp_start_absent", "dhcp_end_absent", "les_deux_absents"],
)
def test_set_static_reservations_dhcp_start_ou_end_manquant_leve_valueerror(
    dhcp_cfg: dict[str, str],
) -> None:
    """set_static_reservations refuse un dhcp_cfg sans
    dhcp_start/dhcp_end non vides (F12)."""
    session = Mock()
    client = _authenticated_client(session)

    with pytest.raises(ValueError, match=_MSG_GARDE_DHCP_INCOMPLET):
        client.set_static_reservations("", "", dhcp_cfg)

    session.request.assert_not_called()


@pytest.mark.parametrize(
    "dhcp_cfg",
    [
        {
            "dhcp_start": "192.168.50.100",
            "dhcp_end": "192.168.50.200",
            "dhcp_lease": "86400",
        },
        {
            "dhcp_start": "192.168.50.100",
            "dhcp_end": "192.168.50.200",
            "dhcp_enable_x": "1",
        },
    ],
    ids=["dhcp_enable_x_absent", "dhcp_lease_absent"],
)
def test_set_static_reservations_dhcp_enable_x_ou_lease_manquant_leve_valueerror(
    dhcp_cfg: dict[str, str],
) -> None:
    """set_static_reservations refuse un dhcp_cfg sans
    dhcp_enable_x/dhcp_lease non vides (F61) : ces clés ne doivent
    pas revenir à une valeur arbitraire à la place de l'état réel
    du routeur."""
    session = Mock()
    client = _authenticated_client(session)

    with pytest.raises(ValueError, match=_MSG_GARDE_DHCP_INCOMPLET):
        client.set_static_reservations("", "", dhcp_cfg)

    session.request.assert_not_called()


@pytest.mark.parametrize(
    "cle",
    ["dhcp_start", "dhcp_end", "dhcp_enable_x", "dhcp_lease"],
)
def test_set_static_reservations_dhcp_cfg_cle_vide_leve_valueerror(
    cle: str,
) -> None:
    """set_static_reservations refuse un dhcp_cfg où l'une des 4
    clés requises est présente mais vide, pas seulement absente
    (F63) : le garde (``not dhcp_cfg.get(cle)``) traite les deux cas
    de façon identique, ce test verrouille spécifiquement le cas
    « présente à vide », qu'une régression future pourrait traiter
    différemment du cas « absente »."""
    session = Mock()
    client = _authenticated_client(session)
    dhcp_cfg = dict(_DHCP_CFG_VALIDE)
    dhcp_cfg[cle] = ""

    with pytest.raises(ValueError, match="dhcp_cfg doit contenir"):
        client.set_static_reservations("", "", dhcp_cfg)

    session.request.assert_not_called()


def test_set_static_reservations_ne_journalise_aucune_donnee_sensible(
    make_response: ResponseFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Le log de set_static_reservations ne contient aucune valeur
    du dhcp_cfg transmis (F73)."""
    session = Mock()
    session.request.return_value = make_response(302)
    client = _authenticated_client(session)

    with caplog.at_level(logging.INFO):
        client.set_static_reservations(
            "<aa:bb:cc:00:00:01>192.168.50.10", "", _DHCP_CFG_VALIDE
        )

    assert_aucun_secret(caplog, *_DHCP_CFG_VALIDE.values())


def test_set_mac_filter_ne_journalise_aucune_mac(
    make_response: ResponseFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Le log de set_mac_filter ne contient aucune adresse MAC (F73)."""
    session = Mock()
    session.request.return_value = make_response(302)
    client = _authenticated_client(session)

    with caplog.at_level(logging.INFO):
        client.set_mac_filter("deny", ["aa:bb:cc:00:00:01"], [0])

    assert_aucun_secret(caplog, "aa:bb:cc:00:00:01", "AA:BB:CC:00:00:01")


def test_set_static_reservations_transmet_dhcp_enable_x_et_lease_sans_defaut(
    make_response: ResponseFactory,
) -> None:
    """set_static_reservations transmet dhcp_enable_x/dhcp_lease
    tels que fournis dans dhcp_cfg, sans jamais retomber sur les
    anciens défauts codés en dur "1"/"86400" (F60/F64)."""
    session = Mock()
    session.request.return_value = make_response(302)
    client = _authenticated_client(session)
    dhcp_cfg = {
        "dhcp_start": "192.168.50.100",
        "dhcp_end": "192.168.50.200",
        "dhcp_enable_x": "0",
        "dhcp_lease": "7200",
    }

    client.set_static_reservations("", "", dhcp_cfg)

    _, kwargs = session.request.call_args
    assert kwargs["data"]["dhcp_enable_x"] == "0"
    assert kwargs["data"]["dhcp_lease"] == "7200"


def test_set_static_reservations_transmet_le_timeout_configure(
    make_response: ResponseFactory,
) -> None:
    """set_static_reservations (_post_form) transmet le timeout
    configuré au constructeur, pas une valeur codée en dur (F14)."""
    session = Mock()
    session.request.return_value = make_response(302)
    client = _authenticated_client(session, timeout=5.0)

    client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    _, kwargs = session.request.call_args
    assert kwargs["timeout"] == 5.0


def test_set_static_reservations_journalise_via_le_logger_injecte(
    make_response: ResponseFactory,
) -> None:
    """set_static_reservations utilise réellement le logger
    injecté (pas seulement stocké, F70)."""
    session = Mock()
    session.request.return_value = make_response(302)
    logger = Mock()
    client = _authenticated_client(session, logger=logger)

    client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    # assert_any_call plutôt qu'assert_called_once : _post_form_request
    # (F24) journalise désormais aussi le statut, en plus du message
    # métier vérifié ici.
    logger.info.assert_any_call("Réservations DHCP appliquées sur le routeur")


@pytest.mark.parametrize("statut", [200, 302])
def test_set_static_reservations_statut_200_ou_302_ok(
    statut: int,
    make_response: ResponseFactory,
) -> None:
    """set_static_reservations accepte un statut 200 ou 302."""
    session = Mock()
    session.request.return_value = make_response(statut)
    client = _authenticated_client(session)

    client.set_static_reservations(
        "<aa:bb:cc:00:00:01>192.168.50.10",
        "<aa:bb:cc:00:00:01>pc-salon",
        _DHCP_CFG_VALIDE,
    )

    args, kwargs = session.request.call_args
    assert args == (
        "POST",
        "https://192.168.50.1:8443/start_apply.htm",
    )
    assert kwargs["data"]["dhcp_start"] == "192.168.50.100"
    assert kwargs["data"]["dhcp_end"] == "192.168.50.200"
    assert kwargs["data"]["dhcp_enable_x"] == "1"
    assert kwargs["data"]["dhcp_lease"] == "86400"


def test_set_static_reservations_envoie_le_user_agent_asus(
    make_response: ResponseFactory,
) -> None:
    """set_static_reservations porte le User-Agent exigé par le
    firmware ASUS.

    Comparé à un littéral figé, pas à ASUS_USER_AGENT (même raison que
    test_hook_envoie_le_user_agent_asus, F74).
    """
    session = Mock()
    session.request.return_value = make_response(200)
    client = _authenticated_client(session)

    client.set_static_reservations(
        "<aa:bb:cc:00:00:01>192.168.50.10",
        "<aa:bb:cc:00:00:01>pc-salon",
        _DHCP_CFG_VALIDE,
    )

    _, kwargs = session.request.call_args
    assert kwargs["headers"]["User-Agent"] == "asusrouter-Android-DUTUtil-1.0.0.245"


def test_set_static_reservations_statut_inattendu_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """Un statut hors (200, 302) lève ApiError."""
    session = Mock()
    session.request.return_value = make_response(500)
    client = _authenticated_client(session)

    with pytest.raises(ApiError):
        client.set_static_reservations("", "", _DHCP_CFG_VALIDE)


def test_set_static_reservations_statut_404_leve_notfounderror(
    make_response: ResponseFactory,
) -> None:
    """Un 404 sur _post_form est mappé en NotFoundError, pas un
    ApiError générique (alignement avec BaseApiClient, F21)."""
    session = Mock()
    session.request.return_value = make_response(404)
    client = _authenticated_client(session)

    with pytest.raises(NotFoundError) as exc_info:
        client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    assert exc_info.value.status_code == 404
    assert isinstance(exc_info.value, ApiError)
    assert "le chemin '/start_apply.htm'" in str(exc_info.value)


def test_set_static_reservations_session_expiree_statut_200_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """Un statut 200 avec le corps de la page de login lève ApiError."""
    session = Mock()
    response = make_response(200)
    response.content = b"window.top.location.href='/Main_Login.asp'"
    session.request.return_value = response
    client = _authenticated_client(session)

    with pytest.raises(ApiError) as exc_info:
        client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    assert exc_info.value.status_code == 200


def test_post_form_session_expiree_invalide_le_token(
    make_response: ResponseFactory,
) -> None:
    """Après une session expirée détectée sur écriture, token invalidé."""
    session = Mock()
    response = make_response(200)
    response.content = b"window.top.location.href='/Main_Login.asp'"
    session.request.return_value = response
    client = _authenticated_client(session)

    with pytest.raises(ApiError):
        client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    assert client._auth_strategy._token is None


def test_post_form_reauthentifie_au_prochain_appel_apres_invalidation(
    make_response: ResponseFactory,
) -> None:
    """Après une écriture refusée (session expirée), le prochain
    appel ré-authentifie avant de réécrire."""
    session = Mock()
    response_expiree = make_response(200)
    response_expiree.content = b"window.top.location.href='/Main_Login.asp'"
    response_login = make_response(200, {"asus_token": "tok-2"})
    response_ok = make_response(200)
    session.request.side_effect = [response_expiree, response_ok]
    session.post.return_value = response_login
    client = _authenticated_client(session)

    with pytest.raises(ApiError):
        client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    session.post.assert_called_once()
    assert client._auth_strategy._token == "tok-2"
    deuxieme_appel_headers = session.request.call_args_list[1].kwargs["headers"]
    assert deuxieme_appel_headers["Cookie"] == "asus_token=tok-2"


def test_post_form_erreur_reseau_leve_apierror() -> None:
    """Une RequestException est mappée en ApiError, pas laissée fuiter."""
    session = Mock()
    erreur_reseau = requests.Timeout("boom")
    session.request.side_effect = erreur_reseau
    client = _authenticated_client(session)

    with pytest.raises(ApiError) as exc_info:
        client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    assert exc_info.value.__cause__ is erreur_reseau
    assert "le chemin '/start_apply.htm'" in str(exc_info.value)


def test_post_form_statut_403_leve_autherror(
    make_response: ResponseFactory,
) -> None:
    """Un 403 est mappé en AuthError, pas un ApiError générique."""
    session = Mock()
    session.request.return_value = make_response(403)
    client = _authenticated_client(session)

    with pytest.raises(AuthError) as exc_info:
        client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    assert exc_info.value.status_code == 403
    assert isinstance(exc_info.value, ApiError)


def test_post_form_statut_401_leve_autherror(
    make_response: ResponseFactory,
) -> None:
    """Un 401 est mappé en AuthError sur _post_form aussi (symétrie
    avec _hook, cf. finding F23)."""
    session = Mock()
    session.request.return_value = make_response(401)
    client = _authenticated_client(session)

    with pytest.raises(AuthError) as exc_info:
        client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    assert exc_info.value.status_code == 401
    assert isinstance(exc_info.value, ApiError)


def test_post_form_statut_403_n_invalide_pas_le_token(
    make_response: ResponseFactory,
) -> None:
    """Un 401/403 (vrai rejet HTTP) n'invalide pas le token, contrairement
    aux heuristiques de session expirée (F01/F02) — cf. finding F20."""
    session = Mock()
    session.request.return_value = make_response(403)
    client = _authenticated_client(session)

    with pytest.raises(AuthError):
        client.set_static_reservations("", "", _DHCP_CFG_VALIDE)

    assert client._auth_strategy._token == "tok-1"


def test_set_mac_filter_session_expiree_statut_302_leve_apierror(
    make_response: ResponseFactory,
) -> None:
    """Un statut 302 avec le corps de la page de login lève ApiError."""
    session = Mock()
    response = make_response(302)
    response.content = b"window.top.location.href='/Main_Login.asp'"
    session.request.return_value = response
    client = _authenticated_client(session)

    with pytest.raises(ApiError):
        client.set_mac_filter("allow", ["aa:bb:cc:00:00:01"], [0])


def test_set_mac_filter_mode_invalide_leve_valueerror() -> None:
    """set_mac_filter rejette un mode hors {allow, deny, disabled}."""
    session = Mock()
    client = _authenticated_client(session)

    with pytest.raises(ValueError, match="Mode de filtre invalide"):
        client.set_mac_filter("bloquer", [], [0])

    session.request.assert_not_called()


def test_set_mac_filter_bandes_invalides_leve_valueerror() -> None:
    """set_mac_filter rejette des bandes vides ou hors {0, 1}."""
    session = Mock()
    client = _authenticated_client(session)

    with pytest.raises(ValueError, match="Bandes Wi-Fi invalides"):
        client.set_mac_filter("allow", [], [])
    with pytest.raises(ValueError, match="Bandes Wi-Fi invalides"):
        client.set_mac_filter("allow", [], [2])


def test_set_mac_filter_mode_allow_liste_vide_leve_valueerror() -> None:
    """set_mac_filter refuse mode='allow' avec mac_list vide (F11).

    Cette combinaison coupe le Wi-Fi de tous les appareils sur les
    bandes concernées : elle doit être rejetée avant tout appel réseau.
    """
    session = Mock()
    client = _authenticated_client(session)

    with pytest.raises(ValueError, match="incompatible avec mode"):
        client.set_mac_filter("allow", [], [0])

    session.request.assert_not_called()


def test_set_mac_filter_mode_deny_liste_vide_accepte(
    make_response: ResponseFactory,
) -> None:
    """mode='deny' avec mac_list vide reste accepté (non-régression)."""
    session = Mock()
    session.request.return_value = make_response(200)
    client = _authenticated_client(session)

    client.set_mac_filter("deny", [], [0])

    _, kwargs = session.request.call_args
    payload = kwargs["data"]
    assert payload["wl0_macmode"] == "deny"
    assert payload["wl0_maclist_x"] == ""


def test_set_mac_filter_mode_disabled_accepte(
    make_response: ResponseFactory,
) -> None:
    """mode='disabled' est accepté et désactive le filtrage MAC
    (F16) : jusqu'ici seul testé côté rejet (mode hors {allow, deny,
    disabled}), jamais appelé avec succès."""
    session = Mock()
    session.request.return_value = make_response(200)
    client = _authenticated_client(session)

    client.set_mac_filter("disabled", [], [0])

    _, kwargs = session.request.call_args
    payload = kwargs["data"]
    assert payload["wl0_macmode"] == "disabled"
    assert payload["wl0_maclist_x"] == ""


def test_set_mac_filter_mode_disabled_avec_mac_list_non_vide_accepte(
    make_response: ResponseFactory,
) -> None:
    """mode='disabled' avec une mac_list non vide reste accepté : la
    liste est transmise au routeur même si le mode désactive le
    filtrage (F16/F122)."""
    session = Mock()
    session.request.return_value = make_response(200)
    client = _authenticated_client(session)

    client.set_mac_filter("disabled", ["aa:bb:cc:00:00:01"], [0])

    _, kwargs = session.request.call_args
    payload = kwargs["data"]
    assert payload["wl0_macmode"] == "disabled"
    assert payload["wl0_maclist_x"] == "AA:BB:CC:00:00:01"


def test_set_mac_filter_mac_invalide_leve_valueerror() -> None:
    """set_mac_filter délègue la validation MAC à validate_mac."""
    session = Mock()
    client = _authenticated_client(session)

    with pytest.raises(ValueError, match="Adresse MAC invalide"):
        client.set_mac_filter("allow", ["pas-une-mac"], [0])


def test_set_mac_filter_construit_le_bon_payload_par_bande(
    make_response: ResponseFactory,
) -> None:
    """set_mac_filter envoie wl{band}_macmode/maclist_x par bande."""
    session = Mock()
    session.request.return_value = make_response(200)
    client = _authenticated_client(session)

    client.set_mac_filter("allow", ["aa:bb:cc:00:00:01", "AA:BB:CC:00:00:02"], [0, 1])

    _, kwargs = session.request.call_args
    payload = kwargs["data"]
    assert payload["wl0_macmode"] == "allow"
    assert payload["wl1_macmode"] == "allow"
    assert payload["wl0_maclist_x"] == ("AA:BB:CC:00:00:01 AA:BB:CC:00:00:02")
    assert payload["wl1_maclist_x"] == payload["wl0_maclist_x"]


def test_set_mac_filter_journalise_via_le_logger_injecte(
    make_response: ResponseFactory,
) -> None:
    """set_mac_filter utilise réellement le logger injecté (pas
    seulement stocké, F70)."""
    session = Mock()
    session.request.return_value = make_response(302)
    logger = Mock()
    client = _authenticated_client(session, logger=logger)

    client.set_mac_filter("deny", ["aa:bb:cc:00:00:01"], [0])

    # assert_any_call plutôt qu'assert_called_once : _post_form_request
    # (F24) journalise désormais aussi le statut, en plus du message
    # métier vérifié ici.
    logger.info.assert_any_call(
        "Filtre MAC configuré : mode=deny, 1 adresse(s), bandes=[0]"
    )
