"""Tests du point d'entrée du runtime de chaîne : argparse et canaux (T2, [SEC])."""

from __future__ import annotations

import subprocess
import urllib.request
from collections.abc import Sequence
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
        [*RUN, "--step", "a.service=75", "--user"], replace(make_ctx(), run=run)
    )

    assert code == 1
    assert all(a[1] == "--user" for a in appels if a[0] == SYSTEMCTL)
    notifs = [a for a in appels if a[0] == BUSCTL]
    assert len(notifs) == 1
    assert notifs[0][11] == "chaîne sauvegarde"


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
