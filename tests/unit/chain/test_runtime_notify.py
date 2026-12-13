"""Tests des canaux de notification du runtime de chaîne (T2, F-05, [SEC])."""

from __future__ import annotations

import json
import subprocess
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import replace
from types import TracebackType
from typing import Any, Self

import pytest

from linuxtools.chain.runtime import (
    BUSCTL,
    Ctx,
    notify_desktop,
    notify_gotify,
    run_chain,
)
from linuxtools.notification import GotifyNotifier, Notification
from linuxtools.notification.models import Urgency
from tests.unit.chain.runtime_support import FakeSystemd, StartEffect, make_ctx

TOKEN = "JETON-SENTINELLE-0123"
URL = "http://gotify.lan:8080"


class FakeResponse:
    """Réponse HTTP minimale utilisable comme gestionnaire de contexte."""

    def __init__(self, status: int = 200) -> None:
        self.status = status

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None


class FakeHttp:
    """Enregistre les requêtes ; rend une réponse ou lève l'erreur donnée."""

    def __init__(self, status: int = 200, error: Exception | None = None) -> None:
        self.status = status
        self.error = error
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> Any:
        self.requests.append(request)
        self.timeouts.append(timeout)
        if self.error is not None:
            raise self.error
        return FakeResponse(self.status)


def _ctx(http: FakeHttp, environ: dict[str, str] | None = None) -> Ctx:
    env = {"TOKEN_VAR": TOKEN} if environ is None else environ
    return replace(make_ctx(environ=env), urlopen=http)


def test_notify_gotify_charge_utile_identique_a_gotifynotifier() -> None:
    reference = FakeHttp()
    GotifyNotifier(URL, TOKEN, opener=reference).send(
        Notification(title="titre", message="corps é", urgency=Urgency.CRITICAL)
    )
    http = FakeHttp()

    notify_gotify(_ctx(http), URL, "TOKEN_VAR", "titre", "corps é", "failure")

    mine, ref = http.requests[0], reference.requests[0]
    assert mine.data == ref.data
    assert mine.full_url == ref.full_url
    assert mine.get_method() == ref.get_method() == "POST"
    assert dict(mine.header_items()) == dict(ref.header_items())
    assert http.timeouts == [10]


def test_notify_gotify_jeton_absent_des_messages_et_de_l_argv(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Le jeton ne sort que dans l'en-tête HTTP, jamais en stderr ni en argv."""
    for http in (FakeHttp(error=OSError(TOKEN)), FakeHttp(status=500), FakeHttp()):
        notify_gotify(_ctx(http), URL, "TOKEN_VAR", "titre", f"corps {URL}", "failure")
        request = http.requests[0]
        assert isinstance(request.data, bytes)
        assert TOKEN not in request.data.decode()
        assert TOKEN not in request.full_url

    assert TOKEN not in capsys.readouterr().err


def test_notify_gotify_erreur_a_texte_fixe(
    capsys: pytest.CaptureFixture[str],
) -> None:
    erreurs = [
        urllib.error.URLError("detail-secret-reseau"),
        urllib.error.HTTPError(URL, 401, "detail-secret-http", None, None),  # type: ignore[arg-type]
        OSError("detail-secret-os"),
    ]
    for erreur in erreurs:
        notify_gotify(
            _ctx(FakeHttp(error=erreur)), URL, "TOKEN_VAR", "t", "m", "failure"
        )
    notify_gotify(_ctx(FakeHttp(status=500)), URL, "TOKEN_VAR", "t", "m", "failure")

    lignes = capsys.readouterr().err.splitlines()
    assert len(lignes) == 4
    assert "detail-secret" not in "".join(lignes)
    assert set(lignes) == {"notification Gotify échouée (réseau ou réponse refusée)"}


def test_notify_gotify_jeton_manquant_ne_fait_aucune_requete(
    capsys: pytest.CaptureFixture[str],
) -> None:
    http = FakeHttp()

    notify_gotify(_ctx(http, environ={}), URL, "TOKEN_VAR", "t", "m", "failure")

    assert http.requests == []
    assert capsys.readouterr().err == (
        "notification Gotify impossible : variable TOKEN_VAR absente\n"
    )


def test_notify_gotify_refuse_un_schema_non_http(
    capsys: pytest.CaptureFixture[str],
) -> None:
    http = FakeHttp()

    notify_gotify(_ctx(http), "file:///etc/passwd", "TOKEN_VAR", "t", "m", "failure")

    assert http.requests == []
    assert "URL Gotify invalide" in capsys.readouterr().err


def test_notify_desktop_argv_busctl() -> None:
    appels: list[Sequence[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        appels.append(argv)
        return subprocess.CompletedProcess(argv, 0, "u 7\n", "")

    notify_desktop(replace(make_ctx(), run=run), "Titre", "Corps $(x)", "failure")

    assert appels == [
        [
            BUSCTL,
            "--user",
            "--",
            "call",
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "Notify",
            "susssasa{sv}i",
            "linuxtools-chain",
            "0",
            "dialog-error",
            "Titre",
            "Corps $(x)",
            "0",
            "1",
            "urgency",
            "y",
            "2",
            "0",
        ]
    ]


@pytest.mark.parametrize("raised", [True, False])
def test_notify_desktop_echec_a_texte_fixe(
    raised: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if raised:
            raise FileNotFoundError("detail-secret")
        return subprocess.CompletedProcess(argv, 1, "", "detail-secret")

    notify_desktop(replace(make_ctx(), run=run), "t", "m", "failure")

    assert capsys.readouterr().err == (
        "notification bureau impossible (busctl ou bus de session indisponible)\n"
    )


def test_desktop_argv_succes_icone_urgence_expiration() -> None:
    appels: list[Sequence[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        appels.append(argv)
        return subprocess.CompletedProcess(argv, 0, "u 7\n", "")

    notify_desktop(replace(make_ctx(), run=run), "Titre", "Corps", "success")

    argv = appels[0]
    assert argv[11] == "dialog-information"
    assert argv[18] == "1"
    assert argv[19] == "-1"


def test_desktop_argv_termine_les_options_avant_la_commande() -> None:
    appels: list[Sequence[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        appels.append(argv)
        return subprocess.CompletedProcess(argv, 0, "u 7\n", "")

    notify_desktop(replace(make_ctx(), run=run), "Titre", "Corps", "success")

    assert list(appels[0][:4]) == [BUSCTL, "--user", "--", "call"]


def test_desktop_argv_echec_inchange() -> None:
    appels: list[Sequence[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        appels.append(argv)
        return subprocess.CompletedProcess(argv, 0, "u 7\n", "")

    notify_desktop(replace(make_ctx(), run=run), "Titre", "Corps", "failure")

    argv = appels[0]
    assert (argv[11], argv[18], argv[19]) == ("dialog-error", "2", "0")


@pytest.mark.parametrize(("level", "priorite"), [("success", 5), ("failure", 8)])
def test_gotify_priorite_succes_5_echec_8(level: str, priorite: int) -> None:
    http = FakeHttp()

    notify_gotify(_ctx(http), URL, "TOKEN_VAR", "t", "m", level)

    assert isinstance(http.requests[0].data, bytes)
    assert json.loads(http.requests[0].data)["priority"] == priorite


def test_texte_succes_sans_extrait_de_journal() -> None:
    """[SEC] Succès : nom, nombre d'étapes, hôte filtré et commande journalctl."""
    systemd = FakeSystemd().add(
        "a.service",
        StartEffect(
            stdout="LIGNE-DE-JOURNAL-SECRETE", stderr="LIGNE-DE-JOURNAL-SECRETE"
        ),
    )
    sent: list[str] = []

    run_chain(
        make_ctx(systemd, hostname="a;b$c"),
        "sauvegarde",
        "stop",
        [("a.service", False)],
        lambda _text: None,
        user=True,
        notify_success=sent.append,
    )

    assert sent == [
        (
            "chaîne sauvegarde : 1 étape terminée ; hôte abc ; "
            "journal : journalctl --user -u sauvegarde-chain-run.service"
        )
    ]


def _failed_chain(policy: str, *, user: bool, hostname: str = "hote-test") -> str:
    """Rejoue une chaîne dont la 1re étape échoue ; rend l'unique notification."""
    systemd = (
        FakeSystemd()
        .add(
            "a.service",
            StartEffect(
                returncode=1,
                props={"Result": "exit-code"},
                stdout="LIGNE-DE-JOURNAL-SECRETE",
                stderr="LIGNE-DE-JOURNAL-SECRETE",
            ),
        )
        .add("b.service")
    )
    sent: list[str] = []
    run_chain(
        make_ctx(systemd, hostname=hostname),
        "sauvegarde",
        policy,
        [("a.service", False), ("b.service", False)],
        sent.append,
        user=user,
    )
    assert len(sent) == 1
    return sent[0]


def test_notification_ne_contient_aucun_extrait_de_journal() -> None:
    """Q-10 : noms validés et commande journalctl, jamais de sortie d'étape."""
    texte = _failed_chain("stop", user=False)

    assert "LIGNE-DE-JOURNAL-SECRETE" not in texte
    assert texte == (
        "chaîne sauvegarde : échec de a.service ; suite sautée ; hôte hote-test ; "
        "journal : journalctl -u sauvegarde-chain-run.service"
    )


def test_notification_suite_executee_et_journal_utilisateur() -> None:
    texte = _failed_chain("continue", user=True)

    assert "suite exécutée" in texte
    assert "journalctl --user -u sauvegarde-chain-run.service" in texte


def test_notification_filtre_le_nom_d_hote() -> None:
    texte = _failed_chain("stop", user=False, hostname="h$(x);o.lan\n")

    assert "hôte hxo.lan ;" in texte
