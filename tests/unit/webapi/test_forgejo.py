"""Tests du client ForgejoClient."""

from pathlib import Path
from unittest.mock import Mock

from linuxtools.webapi.apps.forgejo import ForgejoClient
from tests.unit.webapi.helpers import ResponseFactory


def test_from_credentials_lit_token_et_url() -> None:
    """La fabrique résout token et URL via manager.require."""
    manager = Mock()
    manager.require.side_effect = ["tok", "https://git.test"]

    client = ForgejoClient.from_credentials(manager)

    assert manager.require.call_args_list[0].args == ("FORGEJO_TOKEN",)
    assert manager.require.call_args_list[1].args == ("FORGEJO_URL",)
    assert isinstance(client, ForgejoClient)


def test_from_credentials_base_url_explicite_prioritaire() -> None:
    """Un base_url explicite prime sur FORGEJO_URL."""
    manager = Mock()
    manager.require.return_value = "tok"

    client = ForgejoClient.from_credentials(manager, "https://explicit.test")

    manager.require.assert_called_once_with("FORGEJO_TOKEN")
    assert isinstance(client, ForgejoClient)


def test_utilise_schema_token_minuscule() -> None:
    """L'auth Forgejo produit 'Authorization: token <token>'."""
    client = ForgejoClient("https://git.test", "tok")

    assert client._auth.headers() == {"Authorization": "token tok"}


def test_get_version_endpoint_public(make_response: ResponseFactory) -> None:
    """get_version interroge /api/v1/version et retourne le JSON."""
    session = Mock()
    session.request.return_value = make_response(200, {"version": "14.0.5"})
    client = ForgejoClient("https://git.test", "tok")
    client._session = session

    assert client.get_version() == {"version": "14.0.5"}
    args, _ = session.request.call_args
    assert args == ("GET", "https://git.test/api/v1/version")


def test_get_user_retourne_utilisateur_courant(
    make_response: ResponseFactory,
) -> None:
    """get_user interroge /api/v1/user et retourne le JSON."""
    session = Mock()
    session.request.return_value = make_response(200, {"login": "fred"})
    client = ForgejoClient("https://git.test", "tok")
    client._session = session

    assert client.get_user() == {"login": "fred"}
    args, _ = session.request.call_args
    assert args == ("GET", "https://git.test/api/v1/user")


def test_get_repos_pagine_et_appelle_bon_endpoint(
    make_response: ResponseFactory,
) -> None:
    """get_repos suit la pagination liste nue et cible /user/repos."""
    pleine = [{"id": i} for i in range(50)]  # page pleine (= _PAGE_SIZE)
    session = Mock()
    session.request.side_effect = [
        make_response(200, pleine),
        make_response(200, [{"id": 99}]),  # page courte = fin
    ]
    client = ForgejoClient("https://git.test", "tok")
    client._session = session

    repos = client.get_repos()

    assert len(repos) == 51
    assert repos[-1] == {"id": 99}
    first_args, first_kwargs = session.request.call_args_list[0]
    assert first_args == ("GET", "https://git.test/api/v1/user/repos")
    assert first_kwargs["params"] == {"page": 1, "limit": 50}


def test_get_issues_construit_le_chemin_owner_repo(
    make_response: ResponseFactory,
) -> None:
    """get_issues insère owner/repo dans le chemin de l'endpoint."""
    session = Mock()
    session.request.return_value = make_response(200, [{"number": 1}])
    client = ForgejoClient("https://git.test", "tok")
    client._session = session

    assert client.get_issues("fred", "homelab") == [{"number": 1}]
    args, _ = session.request.call_args
    assert args == (
        "GET",
        "https://git.test/api/v1/repos/fred/homelab/issues",
    )


def test_get_latest_release_retourne_json_si_release_existe(
    make_response: ResponseFactory,
) -> None:
    """get_latest_release interroge /releases/latest et retourne le JSON."""
    session = Mock()
    session.request.return_value = make_response(200, {"tag_name": "v1.2.3"})
    client = ForgejoClient("https://git.test", "tok")
    client._session = session

    assert client.get_latest_release("fred", "homelab") == {"tag_name": "v1.2.3"}
    args, _ = session.request.call_args
    assert args == (
        "GET",
        "https://git.test/api/v1/repos/fred/homelab/releases/latest",
    )


def test_get_latest_release_ignore_tags_si_release_existe(
    make_response: ResponseFactory,
) -> None:
    """get_latest_release ne repli pas sur /tags si une release existe."""
    session = Mock()
    session.request.return_value = make_response(200, {"tag_name": "v1.2.3"})
    client = ForgejoClient("https://git.test", "tok")
    client._session = session

    assert client.get_latest_release("fred", "homelab") == {"tag_name": "v1.2.3"}
    # Le repli sur /tags n'est jamais appelé (court-circuit).
    assert session.request.call_count == 1


def test_get_latest_release_retourne_none_si_404(
    make_response: ResponseFactory,
) -> None:
    """get_latest_release retourne None si le dépôt n'a ni release ni tag."""
    session = Mock()
    session.request.return_value = make_response(404)
    client = ForgejoClient("https://git.test", "tok")
    client._session = session

    assert client.get_latest_release("fred", "homelab") is None


def test_get_latest_release_repli_sur_tag_si_aucune_release(
    make_response: ResponseFactory,
) -> None:
    """get_latest_release retombe sur le dernier tag si 404 sur /releases."""
    session = Mock()
    session.request.side_effect = [
        make_response(404),
        make_response(200, [{"name": "v1.2.3", "id": "abc"}]),
    ]
    client = ForgejoClient("https://git.test", "tok")
    client._session = session

    assert client.get_latest_release("fred", "homelab") == {"tag_name": "v1.2.3"}
    args, kwargs = session.request.call_args_list[1]
    assert args == (
        "GET",
        "https://git.test/api/v1/repos/fred/homelab/tags",
    )
    assert kwargs["params"] == {"limit": 1}


def test_get_latest_release_retourne_none_si_aucune_release_et_aucun_tag(
    make_response: ResponseFactory,
) -> None:
    """get_latest_release retourne None si ni release ni tag n'existent."""
    session = Mock()
    session.request.side_effect = [
        make_response(404),
        make_response(200, []),
    ]
    client = ForgejoClient("https://git.test", "tok")
    client._session = session

    assert client.get_latest_release("fred", "homelab") is None


def test_export_repos_ecrit_fichier(
    make_response: ResponseFactory, tmp_path: Path
) -> None:
    """export_repos écrit les métadonnées dans le fichier cible."""
    session = Mock()
    session.request.return_value = make_response(200, [{"id": 1}])
    client = ForgejoClient("https://git.test", "tok")
    client._session = session
    destination = tmp_path / "repos.json"

    result = client.export_repos(destination)

    assert result == destination
    assert destination.exists()
