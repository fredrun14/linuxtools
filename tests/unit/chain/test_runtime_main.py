"""Tests du point d'entrée du runtime de chaîne : argparse et canaux (T2, [SEC])."""

from __future__ import annotations

import argparse
import subprocess
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import replace

import pytest

from linuxtools.chain import runtime
from linuxtools.chain.runtime import BUSCTL, SYSTEMCTL, main
from tests.unit.chain.runtime_support import FakeSystemd, StartEffect, make_ctx
from tests.unit.chain.test_runtime_notify import TOKEN, FakeHttp

RUN = ["run", "sauvegarde", "--policy", "stop", "--desktop"]


@pytest.mark.parametrize(
    "unit",
    [
        "a%b.service",
        "a$b.service",
        "a\\b.service",
        "a@b.service",
        "a b.service",
        "a\nb.service",
        "a.timer",
        "../x.service",
        "-Hx.service",
        "--version.service",
    ],
)
def test_main_rejette_unite_avec_pourcent_ou_dollar(unit: str) -> None:
    with pytest.raises(SystemExit) as exc:
        main([*RUN, f"--step={unit}"], make_ctx())

    assert exc.value.code == 2


@pytest.mark.parametrize(
    "args",
    [
        ["run", "Mauvais_Nom", "--policy", "stop", "--desktop"],
        ["run", "-x", "--policy", "stop", "--desktop"],
        ["run", "n", "--policy", "inconnue", "--desktop"],
        ["run", "n", "--policy", "stop", "--desktop", "--step", "a.service=0"],
        ["run", "n", "--policy", "stop", "--desktop", "--step", "a.service=256"],
        ["run", "n", "--policy", "stop", "--desktop", "--step", "a.service=x"],
        ["run", "n", "--policy", "stop", "--desktop", "--step", "a.service=75"],
        ["run", "n", "--policy", "stop"],
        ["run", "n", "--policy", "stop", "--desktop", "--gotify", "http://h"],
        ["run", "n", "--policy", "stop", "--gotify", "http://h"],
        ["run", "n", "--policy", "stop", "--gotify", "ftp://h", "--token-env", "T"],
        ["run", "n", "--policy", "stop", "--gotify", "http://h", "--token-env", "t"],
        ["run", "n", "--policy", "stop", "--desktop", "--token-env", "T"],
        ["trigger", "n"],
        ["inconnue"],
        [],
    ],
)
def test_main_rejette_arguments_invalides(args: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(args, make_ctx())

    assert exc.value.code == 2


def test_main_run_enchaine_et_notifie_par_le_bureau() -> None:
    systemd = FakeSystemd().add(
        "a.service", StartEffect(returncode=1, props={"Result": "exit-code"})
    )
    appels: list[Sequence[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        appels.append(argv)
        return systemd(argv)

    code = main(
        [*RUN, "--step", "a.service=nothing", "--user"], replace(make_ctx(), run=run)
    )

    assert code == 1
    assert all(a[1] == "--user" for a in appels if a[0] == SYSTEMCTL)
    notifs = [a for a in appels if a[0] == BUSCTL]
    assert len(notifs) == 1
    assert notifs[0][11] == "chaîne sauvegarde"


def _busctl_notifs(argv: list[str]) -> list[Sequence[str]]:
    """Lance ``main`` sur une chaîne dont l'unique étape réussit ; rend les busctl."""
    systemd = FakeSystemd().add("a.service")
    appels: list[Sequence[str]] = []

    def run(cmd: Sequence[str]) -> subprocess.CompletedProcess[str]:
        appels.append(cmd)
        return systemd(cmd)

    assert main(argv, replace(make_ctx(), run=run)) == 0
    return [a for a in appels if a[0] == BUSCTL]


def test_main_notify_success_construit_le_notifieur_de_succes() -> None:
    notifs = _busctl_notifs([*RUN, "--step", "a.service", "--notify-success"])

    assert len(notifs) == 1
    assert notifs[0][10] == "dialog-information"


def test_main_sans_option_pas_de_notifieur_de_succes() -> None:
    assert _busctl_notifs([*RUN, "--step", "a.service"]) == []


def test_main_notifieur_de_succes_qui_leve_rend_0(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def canal(
        _ctx: runtime.Ctx, _args: argparse.Namespace, level: str
    ) -> Callable[[str], None]:
        def notify(_text: str) -> None:
            msg = f"notifieur {level} en panne"
            raise RuntimeError(msg)

        return notify

    monkeypatch.setitem(runtime.CHANNELS, "desktop", canal)

    code = main(
        [*RUN, "--step", "a.service", "--notify-success"],
        make_ctx(FakeSystemd().add("a.service")),
    )

    assert code == 0
    assert "notification abandonnée" in capsys.readouterr().err


def test_main_run_notifie_gotify_sans_jeton_en_argv() -> None:
    systemd = FakeSystemd().add("a.service", StartEffect(returncode=1))
    http = FakeHttp()
    ctx = replace(make_ctx(systemd, environ={"TOKEN_VAR": TOKEN}), urlopen=http)
    argv = [
        "run", "n", "--policy", "continue", "--step", "a.service",
        "--gotify", "http://gotify.lan", "--token-env", "TOKEN_VAR",
    ]  # fmt: skip

    code = main(argv, ctx)

    assert code == 1
    assert TOKEN not in " ".join(argv)
    assert all(TOKEN not in " ".join(c) for c in systemd.calls)
    assert http.requests[0].get_header("X-gotify-key") == TOKEN


def test_main_trigger_demarre_le_run() -> None:
    systemd = FakeSystemd().add("n-chain-run.service")

    code = main(["trigger", "n", "--desktop"], make_ctx(systemd))

    assert code == 0
    assert systemd.started() == ["n-chain-run.service"]


def test_main_notifieur_qui_leve_ne_change_pas_le_code(
    capsys: pytest.CaptureFixture[str],
) -> None:
    systemd = FakeSystemd().add("a.service", StartEffect(returncode=1))

    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("detail-secret")

    ctx = replace(make_ctx(systemd, environ={"T": TOKEN}), urlopen=boom)

    code = main(
        ["run", "n", "--policy", "stop", "--step", "a.service",
         "--gotify", "http://h", "--token-env", "T"],
        ctx,
    )  # fmt: skip

    err = capsys.readouterr().err
    assert code == 1
    assert "notification abandonnée (erreur interne du notifieur)" in err
    assert "detail-secret" not in err


def test_default_ctx_branche_les_dependances_reelles() -> None:
    ctx = runtime.default_ctx()

    assert ctx.run is runtime.default_run
    assert ctx.urlopen is urllib.request.urlopen
    assert ctx.hostname


def test_main_sans_contexte_utilise_le_contexte_reel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    systemd = FakeSystemd().add("n-chain-run.service")
    monkeypatch.setattr(runtime, "default_ctx", lambda: make_ctx(systemd))

    code = main(["trigger", "n", "--desktop"])

    assert code == 0
    assert systemd.started() == ["n-chain-run.service"]


@pytest.mark.parametrize(
    "canal",
    [["--gotify", "http://h"], ["--desktop", "--token-env", "T"]],
)
def test_main_gotify_et_token_env_vont_ensemble(canal: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(
            ["run", "n", "--policy", "stop", "--step", "a.service", *canal], make_ctx()
        )

    assert exc.value.code == 2


def _main_invalide(
    argv: list[str], ctx: runtime.Ctx
) -> tuple[int, list[Sequence[str]]]:
    """Lance ``main`` sur un argv invalide ; rend (code de SystemExit, appels)."""
    appels: list[Sequence[str]] = []

    def run(cmd: Sequence[str]) -> subprocess.CompletedProcess[str]:
        appels.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with pytest.raises(SystemExit) as exc:
        main(argv, replace(ctx, run=run))
    return int(str(exc.value.code)), appels


def test_main_argv_invalide_notifie_par_le_bureau_et_rend_2() -> None:
    code, appels = _main_invalide(
        ["run", "sauvegarde", "--policy", "inconnue", "--desktop"],
        make_ctx(),
    )

    assert code == 2
    notifs = [a for a in appels if a[0] == BUSCTL]
    assert len(notifs) == 1
    assert notifs[0][11] == "chaîne sauvegarde"


def test_main_trigger_refuse_notify_success_et_notifie_l_argv_invalide() -> None:
    code, appels = _main_invalide(
        ["trigger", "sauvegarde", "--desktop", "--notify-success"], make_ctx()
    )

    assert code == 2
    notifs = [a for a in appels if a[0] == BUSCTL]
    assert len(notifs) == 1
    assert notifs[0][11] == "chaîne sauvegarde"


def test_main_argv_invalide_notifie_par_gotify_sans_fuite_du_jeton(
    capsys: pytest.CaptureFixture[str],
) -> None:
    http = FakeHttp()
    ctx = replace(make_ctx(environ={"TOKEN_VAR": TOKEN}), urlopen=http)
    argv = ["run", "n", "--policy", "x", "--gotify=http://gotify.lan",
            "--token-env", "TOKEN_VAR"]  # fmt: skip

    code, _ = _main_invalide(argv, ctx)

    assert code == 2
    assert len(http.requests) == 1
    assert http.requests[0].get_header("X-gotify-key") == TOKEN
    assert TOKEN not in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "n", "--policy", "stop", "--step", "a.service"],
        ["run", "n", "--desktop", "--gotify", "http://h", "--token-env", "T", "-q"],
        ["run", "n", "--gotify", "ftp://h", "--token-env", "T", "--policy", "x"],
        ["run", "n", "--gotify", "http://h", "--token-env", "t", "--policy", "x"],
        ["run", "n", "--gotify", "http://h", "--policy", "x"],
        ["run", "n", "--gotify"],
        [],
    ],
)
def test_main_argv_invalide_sans_canal_lisible_ne_notifie_pas(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    http = FakeHttp()
    ctx = replace(make_ctx(environ={"T": TOKEN}), urlopen=http)

    code, appels = _main_invalide(argv, ctx)

    assert code == 2
    assert appels == []
    assert http.requests == []
    assert "usage" in capsys.readouterr().err


def test_main_argv_invalide_avec_nom_illisible_notifie_sous_un_titre_neutre() -> None:
    _, appels = _main_invalide(["run", "Mauvais_Nom", "--desktop"], make_ctx())

    assert [a[11] for a in appels if a[0] == BUSCTL] == ["chaîne inconnue"]


def test_main_aide_ne_notifie_pas() -> None:
    code, appels = _main_invalide(["run", "--help", "--desktop"], make_ctx())

    assert code == 0
    assert appels == []
