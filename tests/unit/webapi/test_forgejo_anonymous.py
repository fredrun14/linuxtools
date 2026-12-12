"""Tests de la lecture anonyme de ForgejoClient (`anonymous`, `get_latest_tag`)."""

import io
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest
import requests
from requests.adapters import HTTPAdapter

from linuxtools.webapi.apps.forgejo import ForgejoClient
from linuxtools.webapi.core.exceptions import ApiError, NotFoundError
from tests.unit.webapi.helpers import ResponseFactory


def test_anonymous_n_envoie_aucun_en_tete_authorization(
    make_response: ResponseFactory,
) -> None:
    """Le client anonyme n'envoie aucun en-tête Authorization."""
    session = Mock()
    session.request.return_value = make_response(200, {"version": "14.0.5"})
    client = ForgejoClient.anonymous("https://git.test", session=session)

    client.get_version()

    _, kwargs = session.request.call_args
    assert "Authorization" not in kwargs["headers"]
    assert kwargs["headers"] == {}


def test_anonymous_transmet_timeout_10_a_la_session(
    make_response: ResponseFactory,
) -> None:
    """Le délai par défaut de 10 s est transmis à la session."""
    session = Mock()
    session.request.return_value = make_response(200, {"version": "14.0.5"})
    client = ForgejoClient.anonymous("https://git.test", session=session)

    client.get_version()

    _, kwargs = session.request.call_args
    assert kwargs["timeout"] == 10.0


def test_anonymous_une_seule_requete_sur_erreur_reseau() -> None:
    """Une erreur réseau n'est pas relancée : un seul appel à la session."""
    session = Mock()
    session.request.side_effect = requests.ConnectionError("boom")
    client = ForgejoClient.anonymous("https://git.test", session=session)

    with (
        patch("linuxtools.webapi.core.client.time.sleep"),
        pytest.raises(ApiError),
    ):
        client.get_version()

    assert session.request.call_count == 1


def test_anonymous_url_vide_leve_valueerror() -> None:
    """Une URL vide est refusée, comme pour BaseApiClient."""
    with pytest.raises(ValueError, match="base_url"):
        ForgejoClient.anonymous("  ")


def test_forgejo_client_jeton_vide_leve_toujours_valueerror() -> None:
    """Le constructeur authentifié est inchangé : un jeton vide est refusé."""
    with pytest.raises(ValueError, match="token"):
        ForgejoClient("https://git.test", "")


def test_anonymous_rend_une_instance_de_forgejo_client() -> None:
    """Le client anonyme est un vrai ForgejoClient (substituabilité)."""
    client = ForgejoClient.anonymous("https://git.test")

    assert isinstance(client, ForgejoClient)


@pytest.mark.parametrize(
    "payload",
    [{}, None, "texte", [1], [{}], [{"name": 3}]],
    ids=["dict", "none", "chaine", "entier", "sans_name", "name_non_str"],
)
def test_get_latest_tag_forme_inattendue_leve_apierror(
    make_response: ResponseFactory,
    payload: object,
) -> None:
    """Une réponse mal formée lève ApiError, sans donnée brute dans le message."""
    session = Mock()
    session.request.return_value = make_response(200, payload)
    client = ForgejoClient.anonymous("https://git.test", session=session)

    with pytest.raises(ApiError) as info:
        client.get_latest_tag("fred", "homelab")

    assert str(info.value) == "Réponse inattendue de Forgejo (tags)"


def test_get_latest_tag_interroge_tags_avec_limit_1(
    make_response: ResponseFactory,
) -> None:
    """get_latest_tag appelle /tags avec limit=1."""
    session = Mock()
    session.request.return_value = make_response(200, [{"name": "v0.3.0"}])
    client = ForgejoClient.anonymous("https://git.test", session=session)

    client.get_latest_tag("fred", "homelab")

    args, kwargs = session.request.call_args
    assert args == ("GET", "https://git.test/api/v1/repos/fred/homelab/tags")
    assert kwargs["params"] == {"limit": 1}


def test_get_latest_tag_rend_le_nom_du_dernier_tag(
    make_response: ResponseFactory,
) -> None:
    """get_latest_tag rend le nom du premier tag de la liste."""
    session = Mock()
    session.request.return_value = make_response(
        200, [{"name": "v0.3.0", "id": "a"}, {"name": "v0.2.0"}]
    )
    client = ForgejoClient.anonymous("https://git.test", session=session)

    assert client.get_latest_tag("fred", "homelab") == "v0.3.0"


def test_get_latest_tag_liste_vide_donne_none(
    make_response: ResponseFactory,
) -> None:
    """Un dépôt sans tag donne None."""
    session = Mock()
    session.request.return_value = make_response(200, [])
    client = ForgejoClient.anonymous("https://git.test", session=session)

    assert client.get_latest_tag("fred", "homelab") is None


def test_get_latest_tag_404_leve_notfounderror(
    make_response: ResponseFactory,
) -> None:
    """Un dépôt introuvable propage NotFoundError."""
    session = Mock()
    session.request.return_value = make_response(404)
    client = ForgejoClient.anonymous("https://git.test", session=session)

    with pytest.raises(NotFoundError):
        client.get_latest_tag("fred", "absent")


def test_get_latest_release_repli_sur_tag_inchange(
    make_response: ResponseFactory,
) -> None:
    """Sans release (404), get_latest_release retombe sur le dernier tag."""
    session = Mock()
    session.request.side_effect = [
        make_response(404),
        make_response(200, [{"name": "v0.3.0"}]),
    ]
    client = ForgejoClient.anonymous("https://git.test", session=session)

    assert client.get_latest_release("fred", "homelab") == {"tag_name": "v0.3.0"}


def test_anonymous_session_par_defaut_ignore_netrc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un ~/.netrc ne peut pas injecter d'Authorization (vraie Session)."""
    netrc = tmp_path / "netrc"
    netrc.write_text("machine git.test login fred password secret\n")
    netrc.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc))
    envoyees: list[requests.PreparedRequest] = []

    def _capture(
        _adapter: HTTPAdapter, request: requests.PreparedRequest, **_kw: Any
    ) -> requests.Response:
        envoyees.append(request)
        reponse = requests.Response()
        reponse.status_code = 200
        reponse.headers["Content-Type"] = "application/json"
        reponse.raw = io.BytesIO(b"[]")
        return reponse

    monkeypatch.setattr(HTTPAdapter, "send", _capture)
    client = ForgejoClient.anonymous("https://git.test")

    client.get_latest_tag("fred", "outil")

    assert len(envoyees) == 1
    assert "Authorization" not in envoyees[0].headers
