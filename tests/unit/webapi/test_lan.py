"""Tests pour linuxtools.webapi.core.lan."""

import http.server
import ipaddress
import socket
import threading
from collections.abc import Iterator
from typing import cast
from unittest.mock import Mock

import pytest
import requests

from linuxtools.webapi.core import lan
from linuxtools.webapi.core.lan import (
    _PinnedIpAdapter,
    lan_session,
    require_lan_url,
)


@pytest.fixture
def session() -> Iterator[requests.Session]:
    """Session requests fermée automatiquement en fin de test."""
    sess = requests.Session()
    try:
        yield sess
    finally:
        sess.close()


def test_pinned_ip_adapter_pool_key_utilise_lip_epinglee() -> None:
    """build_connection_pool_key_attributes substitue l'IP, garde le
    hostname en SNI pour https."""
    adapter = _PinnedIpAdapter("routeur.maison.local", "192.168.50.1", 8443)
    request = requests.Request("GET", "https://routeur.maison.local:8443/x").prepare()

    host_params, pool_kwargs = adapter.build_connection_pool_key_attributes(
        request, verify=False
    )

    assert host_params["host"] == "192.168.50.1"
    assert pool_kwargs["server_hostname"] == "routeur.maison.local"


def test_pinned_ip_adapter_pas_de_server_hostname_en_http() -> None:
    """Aucun server_hostname (SNI) n'est ajouté pour un pool http://."""
    adapter = _PinnedIpAdapter("routeur.maison.local", "192.168.50.1", None)
    request = requests.Request("GET", "http://routeur.maison.local/x").prepare()

    _host_params, pool_kwargs = adapter.build_connection_pool_key_attributes(
        request, verify=False
    )

    assert "server_hostname" not in pool_kwargs


def test_pinned_ip_adapter_add_headers_pose_le_host_avec_port() -> None:
    """add_headers pose Host: sur le hostname d'origine, port inclus."""
    adapter = _PinnedIpAdapter("routeur.maison.local", "192.168.50.1", 8443)
    request = requests.Request("GET", "https://routeur.maison.local:8443/x").prepare()

    adapter.add_headers(request)

    assert request.headers["Host"] == "routeur.maison.local:8443"


def test_pinned_ip_adapter_connecte_reellement_a_lip_epinglee(
    session: requests.Session,
) -> None:
    """Preuve de bout en bout (stdlib uniquement, aucune sortie
    réseau) : une requête vers un hostname non résolvable atteint bien
    un serveur HTTP local via l'IP épinglée, avec le Host: d'origine."""
    received_host = {}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            received_host["value"] = self.headers.get("Host")
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args: object) -> None:  # silence stdout
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        session.trust_env = False
        session.mount(
            f"http://routeur.introuvable:{port}",
            _PinnedIpAdapter("routeur.introuvable", "127.0.0.1", port),
        )

        response = session.get(f"http://routeur.introuvable:{port}/", timeout=5)

        assert response.status_code == 200
        assert received_host["value"] == f"routeur.introuvable:{port}"
    finally:
        server.shutdown()
        thread.join()


def test_require_lan_url_ne_monte_aucun_adaptateur_sur_ip_litterale(
    session: requests.Session,
) -> None:
    """Une IP littérale ne déclenche ni résolution ni montage
    d'adaptateur (aucun TOCTOU possible dans ce cas)."""
    require_lan_url("https://192.168.50.1:8443/x", session)

    adapter = session.get_adapter("https://192.168.50.1:8443/x")
    assert not isinstance(adapter, _PinnedIpAdapter)


def test_require_lan_url_epingle_sur_la_session_injectee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Le pin est monté sur la session passée en paramètre, celle que
    l'appelant utilisera réellement — pas une session tierce."""
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("192.168.50.1", 0))],
    )
    injected = requests.Session()

    require_lan_url("https://routeur.maison.local", injected)

    adapter = injected.get_adapter("https://routeur.maison.local")
    assert isinstance(adapter, _PinnedIpAdapter)
    assert adapter.pinned_ip == "192.168.50.1"


def test_require_lan_url_epingle_contre_rebinding_reel(
    monkeypatch: pytest.MonkeyPatch,
    session: requests.Session,
) -> None:
    """Preuve de bout en bout : une fois l'IP épinglée par
    require_lan_url(), une requête réelle atteint toujours cette IP
    même si une résolution DNS ultérieure (rebinding) pointerait
    ailleurs — une seule résolution du hostname doit se produire, à la
    construction."""
    monkeypatch.setattr(
        "linuxtools.webapi.core.lan._LAN_NETWORKS",
        (*lan._LAN_NETWORKS, ipaddress.ip_network("127.0.0.0/8")),
    )
    received_host = {}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            received_host["value"] = self.headers.get("Host")
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    calls = {"n": 0}
    # Ce compteur ne porte que sur la résolution du hostname d'origine
    # ("routeur.introuvable"), faite une seule fois par require_lan_url
    # à la construction. La requête réelle peut ensuite provoquer une
    # résolution supplémentaire, mais uniquement sur l'IP déjà
    # épinglée ("127.0.0.1", littérale) — jamais sur le hostname —
    # d'où la délégation à la résolution système réelle ci-dessous.
    _reelle_getaddrinfo = socket.getaddrinfo

    def _fake_getaddrinfo(
        host: str, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        calls["n"] += 1
        return [(2, 1, 6, "", ("127.0.0.1", 0))]

    try:
        monkeypatch.setattr("socket.getaddrinfo", _fake_getaddrinfo)
        session.trust_env = False

        require_lan_url(f"http://routeur.introuvable:{port}", session)

        # Rebinding simulé : une résolution ultérieure du hostname
        # d'origine renverrait désormais une IP totalement différente
        # — seule cette résolution-là est piégée, pas celle de l'IP
        # littérale déjà épinglée.
        def _fake_getaddrinfo_rebind(
            host: str, port: int | str | None, *args: int, **kwargs: int
        ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
            if host == "routeur.introuvable":
                return [(2, 1, 6, "", ("203.0.113.1", 0))]
            # cast() : atteint à chaque run pour l'IP littérale déjà
            # épinglée ("127.0.0.1", cf. commentaire plus haut sur le
            # 2e appel urllib3) — jamais pour le hostname d'origine.
            # La délégation à la résolution système réelle renvoie un
            # type plus large (AddressFamily/SocketKind, sockaddr IPv6
            # possible) que le fake ne promet ; narrowing sûr car
            # cette résolution-là est toujours IPv4 dans ce test.
            return cast(
                "list[tuple[int, int, int, str, tuple[str, int]]]",
                _reelle_getaddrinfo(host, port, *args, **kwargs),
            )

        monkeypatch.setattr("socket.getaddrinfo", _fake_getaddrinfo_rebind)

        response = session.get(f"http://routeur.introuvable:{port}/", timeout=5)

        assert response.status_code == 200
        assert received_host["value"] == f"routeur.introuvable:{port}"
        assert calls["n"] == 1
    finally:
        server.shutdown()
        thread.join()


def test_lan_session_epingle_et_durcit_une_session_creee_en_interne(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Session interne : trust_env désactivé (F105), verify appliqué
    selon verify_when_owned, épinglage LAN effectif."""
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("192.168.50.1", 0))],
    )

    with lan_session(
        None, "https://routeur.maison.local", verify_when_owned=False
    ) as sess:
        assert sess.trust_env is False
        assert sess.verify is False
        adapter = sess.get_adapter("https://routeur.maison.local")
        assert isinstance(adapter, _PinnedIpAdapter)


def test_lan_session_respecte_integralement_une_session_injectee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Session injectée : trust_env/verify jamais touchés par le
    helper, même avec verify_when_owned explicite."""
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("192.168.50.1", 0))],
    )
    injected = requests.Session()
    injected.verify = "/etc/pki/tls/certs/ca-bundle.crt"

    with lan_session(
        injected, "https://routeur.maison.local", verify_when_owned=False
    ) as sess:
        assert sess is injected
        assert sess.trust_env is True
        assert sess.verify == "/etc/pki/tls/certs/ca-bundle.crt"


def test_lan_session_ferme_la_session_interne_si_exception_dans_le_bloc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Une exception levée n'importe où dans le bloc `with` (pas
    seulement par require_lan_url) ferme la session interne avant de
    se propager — couvre F103 (portée trop étroite de l'ancien
    try/except)."""
    session_mock = Mock()
    monkeypatch.setattr(
        "linuxtools.webapi.core.lan.requests.Session",
        lambda: session_mock,
    )
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("192.168.50.1", 0))],
    )

    with (
        pytest.raises(ValueError, match="identifiants vides"),
        lan_session(None, "https://routeur.maison.local") as _sess,
    ):
        raise ValueError("identifiants vides")

    session_mock.close.assert_called_once()


def test_lan_session_ferme_la_session_interne_meme_sur_keyboardinterrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un KeyboardInterrupt levé dans le bloc `with` ferme quand même
    la session interne — `except BaseException` couvre un cas que
    `except Exception` laisserait échapper sans fermer la session
    (finding F110)."""
    session_mock = Mock()
    monkeypatch.setattr(
        "linuxtools.webapi.core.lan.requests.Session",
        lambda: session_mock,
    )
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("192.168.50.1", 0))],
    )

    with (
        pytest.raises(KeyboardInterrupt),
        lan_session(None, "https://routeur.maison.local") as _sess,
    ):
        raise KeyboardInterrupt

    session_mock.close.assert_called_once()


def test_lan_session_ne_ferme_pas_une_session_injectee_si_exception() -> None:
    """Une session injectée n'est jamais fermée par lan_session, même
    si le bloc with lève — elle appartient à l'appelant."""
    session_mock = Mock()

    with (
        pytest.raises(ValueError, match="boom"),
        lan_session(session_mock, "https://192.168.50.1") as _sess,
    ):
        raise ValueError("boom")

    session_mock.close.assert_not_called()


def test_lan_session_ne_ferme_pas_la_session_interne_en_cas_de_succes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Garde anti-régression sur un close() trop zélé (F109) : une
    session interne dont la construction réussit n'est pas fermée."""
    session_mock = Mock()
    monkeypatch.setattr(
        "linuxtools.webapi.core.lan.requests.Session",
        lambda: session_mock,
    )

    with lan_session(None, "https://192.168.50.1") as _sess:
        pass

    session_mock.close.assert_not_called()


def test_pinned_ip_adapter_add_headers_pose_le_host_sans_port() -> None:
    """Sans port épinglé, Host: porte le hostname seul."""
    adapter = _PinnedIpAdapter("routeur.maison.local", "192.168.50.1", None)
    request = requests.Request("GET", "https://routeur.maison.local/x").prepare()

    adapter.add_headers(request)

    assert request.headers["Host"] == "routeur.maison.local"


def test_require_lan_url_epingle_la_premiere_ip_quand_plusieurs_sont_lan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hostname résolu en deux IP LAN : toutes validées, la première épinglée."""
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [
            (2, 1, 6, "", ("192.168.50.1", 0)),
            (2, 1, 6, "", ("192.168.50.2", 0)),
        ],
    )
    injected = requests.Session()

    require_lan_url("https://routeur.maison.local", injected)

    adapter = injected.get_adapter("https://routeur.maison.local")
    assert isinstance(adapter, _PinnedIpAdapter)
    assert adapter.pinned_ip == "192.168.50.1"


def test_resolve_lan_ip_non_lan_masque_le_contexte(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """L'erreur « non-LAN » ne chaîne aucun contexte dans le traceback."""
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("8.8.8.8", 0))],
    )

    with pytest.raises(ValueError, match="résolu en adresse non-LAN") as excinfo:
        lan._resolve_lan_ip("hote.example.com")

    assert excinfo.value.__suppress_context__ is True
