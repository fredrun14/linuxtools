"""Tests des stratégies d'authentification."""

import base64
from typing import Any
from unittest.mock import Mock

import pytest
import requests

from linuxtools.webapi.core.auth import (
    ApiKeyAuth,
    AsusSessionAuth,
    AuthStrategy,
    BasicAuth,
    BearerAuth,
    OAuth2Auth,
    PiholeSidAuth,
    TokenAuth,
)
from linuxtools.webapi.core.exceptions import AuthError
from tests.unit.webapi.helpers import FalsySession, ResponseFactory

_TOKEN_URL = "https://auth.example.test/token"


def test_require_secret_leve_autherror_si_value_none() -> None:
    """_require_secret lève AuthError avec le message fourni si None (F178)."""
    with pytest.raises(AuthError, match="msg"):
        AuthStrategy._require_secret(None, "msg")


def test_require_secret_retourne_la_valeur_si_non_none() -> None:
    """_require_secret retourne value inchangée si ce n'est pas None."""
    assert AuthStrategy._require_secret("x", "msg") == "x"


def test_apikeyauth_headers_retourne_header_attendu() -> None:
    """ApiKeyAuth produit l'en-tête (nom, clé) demandé."""
    auth = ApiKeyAuth("secret", header_name="x-api-key")

    assert auth.headers() == {"x-api-key": "secret"}


def test_apikeyauth_leve_valueerror_si_cle_vide() -> None:
    """ApiKeyAuth refuse une clé vide."""
    with pytest.raises(ValueError, match="api_key requis"):
        ApiKeyAuth("")


def test_apikeyauth_leve_valueerror_si_header_vide() -> None:
    """ApiKeyAuth refuse un nom d'en-tête vide."""
    with pytest.raises(ValueError, match="header_name requis"):
        ApiKeyAuth("secret", header_name="  ")


def test_bearerauth_headers_prefixe_bearer() -> None:
    """BearerAuth préfixe le jeton par 'Bearer '."""
    assert BearerAuth("tok").headers() == {"Authorization": "Bearer tok"}


def test_bearerauth_leve_valueerror_si_token_vide() -> None:
    """BearerAuth refuse un jeton vide."""
    with pytest.raises(ValueError, match="token requis"):
        BearerAuth("   ")


def test_basicauth_encode_username_password() -> None:
    """BasicAuth encode 'user:token' en base64 dans l'en-tête."""
    auth = BasicAuth("alice", "app-token")
    attendu = base64.b64encode(b"alice:app-token").decode("ascii")

    assert auth.headers() == {"Authorization": f"Basic {attendu}"}


def test_basicauth_leve_valueerror_si_username_vide() -> None:
    """BasicAuth refuse un identifiant vide."""
    with pytest.raises(ValueError, match="username requis"):
        BasicAuth("  ", "token")


def test_basicauth_leve_valueerror_si_password_vide() -> None:
    """BasicAuth refuse un mot de passe/token vide."""
    with pytest.raises(ValueError, match="password requis"):
        BasicAuth("alice", "")


def test_tokenauth_headers_scheme_par_defaut() -> None:
    """TokenAuth préfixe le jeton par le schéma 'Token' par défaut."""
    assert TokenAuth("tok").headers() == {"Authorization": "Token tok"}


def test_tokenauth_scheme_personnalise() -> None:
    """TokenAuth accepte un schéma personnalisé."""
    auth = TokenAuth("tok", scheme="Bearer")

    assert auth.headers() == {"Authorization": "Bearer tok"}


def test_tokenauth_leve_valueerror_si_token_vide() -> None:
    """TokenAuth refuse un jeton vide."""
    with pytest.raises(ValueError, match="token requis"):
        TokenAuth("  ")


def test_tokenauth_leve_valueerror_si_scheme_vide() -> None:
    """TokenAuth refuse un schéma vide."""
    with pytest.raises(ValueError, match="scheme requis"):
        TokenAuth("tok", scheme="")


def _token_response(
    make_response: ResponseFactory,
    access_token: str = "at",  # noqa: S107 — faux jeton de test
    expires_in: object = 3600,
    refresh_token: object | None = None,
) -> Mock:
    """Construit une réponse du token endpoint."""
    payload: dict[str, Any] = {
        "access_token": access_token,
        "expires_in": expires_in,
    }
    if refresh_token is not None:
        payload["refresh_token"] = refresh_token
    return make_response(200, payload)


def test_oauth2auth_refresh_puis_header_bearer(
    make_response: ResponseFactory,
) -> None:
    """headers() rafraîchit puis renvoie le Bearer de l'access_token."""
    session = Mock()
    session.post.return_value = _token_response(make_response, "abc")
    auth = OAuth2Auth("id", "secret", "refresh", token_url=_TOKEN_URL, session=session)

    assert auth.headers() == {"Authorization": "Bearer abc"}
    session.post.assert_called_once()
    args, kwargs = session.post.call_args
    assert args == (_TOKEN_URL,)
    assert kwargs["timeout"] == 30.0
    assert kwargs["auth"] == ("id", "secret")


def test_oauth2auth_ne_rafraichit_pas_si_token_valide(
    make_response: ResponseFactory,
) -> None:
    """Un token encore valide n'est pas rafraîchi au second appel."""
    session = Mock()
    session.post.return_value = _token_response(make_response, expires_in=3600)
    clock = Mock(return_value=1000.0)
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL, session=session, now=clock)

    auth.headers()
    auth.headers()

    assert session.post.call_count == 1


def test_oauth2auth_rafraichit_si_expire(
    make_response: ResponseFactory,
) -> None:
    """Un token expiré déclenche un nouveau rafraîchissement."""
    session = Mock()
    session.post.return_value = _token_response(make_response, expires_in=100)
    # now() : #1 refresh initial (expiry=1070), #2 check expiré (5000>=1070),
    # #3 second refresh.
    times = iter([1000.0, 5000.0, 5000.0])
    auth = OAuth2Auth(
        "id", "s", "r", token_url=_TOKEN_URL, session=session, now=lambda: next(times)
    )

    auth.headers()  # premier refresh
    auth.headers()  # horloge avancée -> second refresh

    assert session.post.call_count == 2


def test_oauth2auth_leve_autherror_si_token_endpoint_ko(
    make_response: ResponseFactory,
) -> None:
    """Un token endpoint en erreur lève AuthError avec le status."""
    session = Mock()
    session.post.return_value = make_response(400)
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL, session=session)

    with pytest.raises(AuthError) as exc:
        auth.headers()
    assert exc.value.status_code == 400


def test_oauth2auth_met_a_jour_refresh_token_si_fourni(
    make_response: ResponseFactory,
) -> None:
    """Un nouveau refresh_token renvoyé remplace l'ancien."""
    session = Mock()
    session.post.return_value = _token_response(make_response, refresh_token="nouveau")
    auth = OAuth2Auth("id", "s", "ancien", token_url=_TOKEN_URL, session=session)

    auth.headers()

    assert auth._refresh_token == "nouveau"


def test_oauth2auth_leve_autherror_si_refresh_token_non_str(
    make_response: ResponseFactory,
) -> None:
    """Un refresh_token renvoyé non-str lève AuthError (F157)."""
    session = Mock()
    session.post.return_value = _token_response(make_response, refresh_token=9999)
    auth = OAuth2Auth("id", "s", "ancien", token_url=_TOKEN_URL, session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "refresh_token" in str(exc_info.value)
    assert auth._refresh_token == "ancien"


def test_oauth2auth_conserve_une_session_injectee_falsy() -> None:
    """Une session injectée falsy n'est pas remplacée (finding F44)."""
    session = FalsySession()
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL, session=session)

    assert auth._session is session


def test_oauth2auth_leve_autherror_si_echec_reseau() -> None:
    """Une RequestException sur le refresh est mappée en AuthError."""
    session = Mock()
    session.post.side_effect = requests.RequestException("boom")
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL, session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert exc_info.value.__cause__ is not None


def test_oauth2auth_leve_autherror_si_corps_non_json(
    make_response: ResponseFactory,
) -> None:
    """Un corps non-JSON sur le refresh est mappé en AuthError."""
    response = make_response(200)
    response.json.side_effect = ValueError("Expecting value")
    session = Mock()
    session.post.return_value = response
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL, session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert exc_info.value.__cause__ is not None


def test_oauth2auth_leve_autherror_si_access_token_absent(
    make_response: ResponseFactory,
) -> None:
    """Un JSON sans access_token sur le refresh est mappé en AuthError."""
    session = Mock()
    session.post.return_value = make_response(200, {"expires_in": 3600})
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL, session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "access_token" in str(exc_info.value)


def test_oauth2auth_leve_autherror_si_payload_non_objet(
    make_response: ResponseFactory,
) -> None:
    """Un JSON valide mais non-objet sur le refresh lève AuthError."""
    session = Mock()
    session.post.return_value = make_response(200, ["pas un objet"])
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL, session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "pas un objet" in str(exc_info.value).lower()


def test_oauth2auth_leve_autherror_si_expires_in_invalide(
    make_response: ResponseFactory,
) -> None:
    """Un expires_in non numérique lève AuthError."""
    session = Mock()
    session.post.return_value = make_response(
        200, {"access_token": "abc", "expires_in": "pas un nombre"}
    )
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL, session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert exc_info.value.__cause__ is not None


@pytest.mark.parametrize("expires_in", ["nan", "inf", "-inf", -100])
def test_oauth2auth_leve_autherror_si_expires_in_non_fini_ou_negatif(
    make_response: ResponseFactory, expires_in: object
) -> None:
    """Un expires_in nan/inf/négatif lève AuthError (F160)."""
    session = Mock()
    session.post.return_value = _token_response(make_response, expires_in=expires_in)
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL, session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "expires_in" in str(exc_info.value)


def test_oauth2auth_leve_autherror_si_access_token_toujours_none_apres_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """headers() lève AuthError plutôt que d'émettre 'Bearer None' si
    _access_token reste None après un _refresh() qui n'a pas levé
    (invariant cassé artificiellement, F178)."""
    auth = OAuth2Auth("id", "s", "r", token_url=_TOKEN_URL)
    monkeypatch.setattr(auth, "_refresh", lambda: None)

    with pytest.raises(AuthError):
        auth.headers()


def test_oauth2auth_leve_valueerror_si_parametre_vide() -> None:
    """OAuth2Auth refuse un identifiant ou jeton vide."""
    with pytest.raises(ValueError, match="client_id requis"):
        OAuth2Auth("", "s", "r", token_url=_TOKEN_URL)


def test_oauth2auth_leve_valueerror_si_client_secret_vide() -> None:
    """OAuth2Auth refuse un client_secret vide."""
    with pytest.raises(ValueError, match="client_secret"):
        OAuth2Auth("id", "", "r", token_url=_TOKEN_URL)


def test_oauth2auth_leve_valueerror_si_refresh_token_vide() -> None:
    """OAuth2Auth refuse un refresh_token vide."""
    with pytest.raises(ValueError, match="refresh_token"):
        OAuth2Auth("id", "s", "", token_url=_TOKEN_URL)


def test_oauth2auth_leve_valueerror_si_token_url_vide() -> None:
    """OAuth2Auth refuse un token_url vide ou blanc."""
    with pytest.raises(ValueError, match="token_url requis"):
        OAuth2Auth("id", "s", "r", token_url=" ")


def _session_response(
    make_response: ResponseFactory,
    *,
    valid: object = True,
    sid: object | None = "sid-abc",
    validity: object = 1800,
    message: str = "",
) -> Mock:
    """Construit une réponse de POST /api/auth Pi-hole."""
    payload: dict[str, Any] = {
        "session": {
            "valid": valid,
            "sid": sid,
            "validity": validity,
            "message": message,
        }
    }
    return make_response(200, payload)


def test_pihole_sid_auth_authentifie_au_premier_appel(
    make_response: ResponseFactory,
) -> None:
    """headers() authentifie puis renvoie l'en-tête X-FTL-SID."""
    session = Mock()
    session.post.return_value = _session_response(make_response)
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    assert auth.headers() == {"X-FTL-SID": "sid-abc"}
    session.post.assert_called_once()
    args, kwargs = session.post.call_args
    assert args == ("http://192.168.50.9/api/auth",)
    assert kwargs["json"] == {"password": "app-pass"}
    assert kwargs["timeout"] == 30.0


def test_pihole_sid_auth_reutilise_le_sid_en_cache(
    make_response: ResponseFactory,
) -> None:
    """Un sid encore valide n'est pas ré-authentifié au second appel."""
    session = Mock()
    session.post.return_value = _session_response(make_response)
    clock = Mock(return_value=1000.0)
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session, now=clock)

    auth.headers()
    auth.headers()

    assert session.post.call_count == 1


def test_pihole_sid_auth_renouvelle_avant_expiration(
    make_response: ResponseFactory,
) -> None:
    """Un sid expiré déclenche une nouvelle authentification."""
    session = Mock()
    session.post.return_value = _session_response(make_response, validity=100)
    # now() : #1 auth initiale (expiry=1070), #2 check expiré
    # (5000>=1070), #3 seconde auth.
    times = iter([1000.0, 5000.0, 5000.0])
    auth = PiholeSidAuth(
        "http://192.168.50.9",
        "app-pass",
        session=session,
        now=lambda: next(times),
    )

    auth.headers()
    auth.headers()

    assert session.post.call_count == 2


def test_pihole_sid_auth_conserve_une_session_injectee_falsy() -> None:
    """Une session injectée falsy n'est pas remplacée (finding F44)."""
    session = FalsySession()
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    assert auth._session is session


def test_pihole_sid_auth_leve_autherror_si_echec_reseau() -> None:
    """Une RequestException sur l'auth est mappée en AuthError."""
    session = Mock()
    session.post.side_effect = requests.RequestException("boom")
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert exc_info.value.__cause__ is not None
    assert "Échec de l'appel HTTP" in str(exc_info.value)


def test_pihole_sid_auth_leve_autherror_si_appel_http_echoue(
    make_response: ResponseFactory,
) -> None:
    """Un POST /api/auth en échec (non-200) lève AuthError."""
    session = Mock()
    session.post.return_value = make_response(500)
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc:
        auth.headers()
    assert exc.value.status_code == 500


def test_pihole_sid_auth_leve_autherror_si_session_invalide(
    make_response: ResponseFactory,
) -> None:
    """Une session invalide (mauvais mot de passe) lève AuthError."""
    session = Mock()
    session.post.return_value = _session_response(
        make_response, valid=False, sid=None, message="invalid password"
    )
    auth = PiholeSidAuth("http://192.168.50.9", "mauvais", session=session)

    with pytest.raises(AuthError) as exc:
        auth.headers()
    assert "invalid password" in str(exc.value)


def test_pihole_sid_auth_leve_autherror_si_corps_non_json(
    make_response: ResponseFactory,
) -> None:
    """Un corps non-JSON sur l'auth est mappé en AuthError."""
    response = make_response(200)
    response.json.side_effect = ValueError("Expecting value")
    session = Mock()
    session.post.return_value = response
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert exc_info.value.__cause__ is not None


def test_pihole_sid_auth_leve_autherror_si_champ_session_absent(
    make_response: ResponseFactory,
) -> None:
    """Un JSON sans champ 'session' sur l'auth est mappé en AuthError."""
    session = Mock()
    session.post.return_value = make_response(200, {})
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "session" in str(exc_info.value)


def test_pihole_sid_auth_leve_autherror_si_payload_non_objet(
    make_response: ResponseFactory,
) -> None:
    """Un JSON valide mais non-objet sur l'auth lève AuthError."""
    session = Mock()
    session.post.return_value = make_response(200, ["pas un objet"])
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "pas un objet" in str(exc_info.value).lower()


def test_pihole_sid_auth_leve_autherror_si_champ_session_non_dict(
    make_response: ResponseFactory,
) -> None:
    """Un champ 'session' présent mais non-dict lève AuthError."""
    session = Mock()
    session.post.return_value = make_response(200, {"session": "nope"})
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "session" in str(exc_info.value).lower()


def test_pihole_sid_auth_leve_autherror_si_sid_non_str(
    make_response: ResponseFactory,
) -> None:
    """Un sid non-str (ex. int) est rejeté comme un sid absent (F156)."""
    session = Mock()
    session.post.return_value = _session_response(make_response, sid=12345)
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "Session Pi-hole invalide" in str(exc_info.value)


def test_pihole_sid_auth_leve_autherror_si_validity_absente(
    make_response: ResponseFactory,
) -> None:
    """Une session valide sans champ 'validity' lève AuthError.

    Plus de `__cause__` attendu depuis la migration vers `JsonPayload`
    (F162-F169) : l'absence de la clé est désormais détectée par un
    test `not in` explicite, pas par un `KeyError` intercepté — le
    contrat observable (AuthError levée, message citant 'validity')
    est inchangé, seul le détail interne de chaînage disparaît.
    """
    session = Mock()
    session.post.return_value = make_response(
        200, {"session": {"valid": True, "sid": "x"}}
    )
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "validity" in str(exc_info.value)


@pytest.mark.parametrize("validity", ["nan", "inf", "-inf", -100])
def test_pihole_sid_auth_leve_autherror_si_validity_non_finie_ou_negative(
    make_response: ResponseFactory, validity: object
) -> None:
    """Une validity nan/inf/négative lève AuthError (F160)."""
    session = Mock()
    session.post.return_value = _session_response(make_response, validity=validity)
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()
    assert "validity" in str(exc_info.value)


def test_pihole_sid_auth_leve_autherror_si_valid_non_bool(
    make_response: ResponseFactory,
) -> None:
    """Un champ 'valid' non-bool (ex. la chaîne "false") lève AuthError
    au lieu d'être accepté par truthiness (F170) : ne doit produire
    aucun header X-FTL-SID."""
    session = Mock()
    session.post.return_value = _session_response(
        make_response, valid="false", sid="SID", validity=300
    )
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError):
        auth.headers()

    assert auth._sid is None


def test_pihole_sid_auth_sid_intact_si_validity_invalide_au_renouvellement(
    make_response: ResponseFactory,
) -> None:
    """Un renouvellement dont 'validity' est invalide ne doit pas
    laisser un _sid partiellement mis à jour derrière l'AuthError
    (F171), même principe que F165 sur OAuth2Auth."""
    session = Mock()
    session.post.side_effect = [
        _session_response(make_response, sid="sid-1", validity=100),
        make_response(200, {"session": {"valid": True, "sid": "sid-2"}}),
    ]
    # now() : #1 auth initiale (expiry=1070), #2 check expiré
    # (5000>=1070), #3 second renouvellement (échoue).
    times = iter([1000.0, 5000.0, 5000.0])
    auth = PiholeSidAuth(
        "http://192.168.50.9",
        "app-pass",
        session=session,
        now=lambda: next(times),
    )
    auth.headers()

    with pytest.raises(AuthError):
        auth.headers()

    assert auth._sid == "sid-1"


def test_pihole_sid_auth_leve_valueerror_si_champ_vide() -> None:
    """PiholeSidAuth refuse une base_url ou un app_password vide."""
    with pytest.raises(ValueError, match="base_url requis"):
        PiholeSidAuth("", "app-pass")
    with pytest.raises(ValueError, match="password requis"):
        PiholeSidAuth("http://192.168.50.9", "  ")


def test_piholesidauth_close_envoie_delete_avec_sid_et_reinitialise(
    make_response: ResponseFactory,
) -> None:
    """close() ferme la session serveur et réinitialise le sid."""
    session = Mock()
    session.post.return_value = _session_response(make_response)
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)
    auth.headers()

    auth.close()

    session.delete.assert_called_once_with(
        "http://192.168.50.9/api/auth",
        headers={"X-FTL-SID": "sid-abc"},
        timeout=30.0,
    )
    assert auth._sid is None

    auth.headers()

    assert session.post.call_count == 2


def test_piholesidauth_close_sans_authentification_prealable_ne_fait_rien() -> None:
    """close() sans authentification préalable ne fait aucun appel."""
    session = Mock()
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    auth.close()

    session.delete.assert_not_called()


def test_piholesidauth_close_avale_les_erreurs_reseau(
    make_response: ResponseFactory,
) -> None:
    """close() est best-effort : une erreur réseau ne se propage pas."""
    session = Mock()
    session.post.return_value = _session_response(make_response)
    session.delete.side_effect = requests.RequestException("boom")
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)
    auth.headers()

    auth.close()  # ne doit pas lever

    assert auth._sid is None


def test_oauth2auth_refresh_token_invalide_ne_commite_pas_access_token(
    make_response: ResponseFactory,
) -> None:
    """Un refresh_token invalide ne laisse pas d'access_token/expiry
    partiellement mis à jour derrière l'AuthError (F165) : un appelant
    qui retry doit revoir l'erreur, pas un succès silencieux basé sur
    une réponse mal formée."""
    session = Mock()
    session.post.return_value = _token_response(
        make_response,
        access_token="nouveau-at",
        expires_in=3600,
        refresh_token=9999,
    )
    auth = OAuth2Auth("id", "s", "ancien", token_url=_TOKEN_URL, session=session)

    with pytest.raises(AuthError):
        auth.headers()

    assert auth._access_token is None
    assert auth._expiry == 0.0
    assert auth._refresh_token == "ancien"


def test_pihole_sid_auth_message_non_str_ignore_au_profit_du_repli(
    make_response: ResponseFactory,
) -> None:
    """Un 'message' Pi-hole non-str n'est jamais recopié dans l'erreur
    (F166) : le message de repli générique est utilisé à la place,
    sans changer le comportement observable d'un payload par ailleurs
    invalide."""
    session = Mock()
    session.post.return_value = make_response(
        200,
        {"session": {"valid": False, "sid": None, "message": {"evil": 1}}},
    )
    auth = PiholeSidAuth("http://192.168.50.9", "app-pass", session=session)

    with pytest.raises(AuthError) as exc_info:
        auth.headers()

    assert "Session Pi-hole invalide" in str(exc_info.value)
    assert "evil" not in str(exc_info.value)


@pytest.mark.parametrize("payload", [["pas", "un", "objet"], None, "chaine"])
def test_asus_session_auth_leve_autherror_si_payload_non_objet(
    make_response: ResponseFactory,
    payload: object,
) -> None:
    """Un corps JSON valide mais non-objet lève AuthError, jamais un
    AttributeError sur .get() (F162)."""
    session = Mock()
    session.post.return_value = make_response(200, payload)
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    with pytest.raises(AuthError):
        auth.headers()


def test_asus_session_auth_leve_autherror_si_asus_token_non_str(
    make_response: ResponseFactory,
) -> None:
    """Un asus_token non-str lève AuthError et n'est jamais assigné
    à self._token, donc jamais interpolé dans l'en-tête Cookie
    (F163)."""
    session = Mock()
    session.post.return_value = make_response(200, {"asus_token": 12345})
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)

    with pytest.raises(AuthError):
        auth.headers()

    assert auth._token is None


def test_asus_session_auth_leve_autherror_si_token_toujours_none_apres_authentification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """headers() lève AuthError plutôt que d'émettre un Cookie
    'asus_token=None' si _token reste None après une _authenticate()
    qui n'a pas levé (invariant cassé artificiellement, F178)."""
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret")
    monkeypatch.setattr(auth, "_authenticate", lambda: None)

    with pytest.raises(AuthError):
        auth.headers()


def test_asus_session_auth_renouvellement_invalide_ne_pollue_pas_le_cookie(
    make_response: ResponseFactory,
) -> None:
    """Après une authentification réussie, un renouvellement dont le
    asus_token est invalide ne doit jamais produire un en-tête Cookie
    avec une valeur non-str (F163)."""
    session = Mock()
    session.post.side_effect = [
        make_response(200, {"asus_token": "tok-1"}),
        make_response(200, {"asus_token": 999}),
    ]
    auth = AsusSessionAuth("https://192.168.50.1", "admin", "secret", session=session)
    assert auth.headers() == {"Cookie": "asus_token=tok-1"}
    auth._token = None  # simule l'invalidation avant renouvellement

    with pytest.raises(AuthError):
        auth.headers()

    assert auth._token is None
