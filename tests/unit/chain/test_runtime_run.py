"""Tests du runtime de chaîne : classification des étapes et enchaînement (T1)."""

import subprocess
from collections.abc import Sequence
from dataclasses import replace

import pytest

from linuxtools.chain.runtime import StepOutcome, classify_step, run_chain
from tests.unit.chain.runtime_support import FakeSystemd, StartEffect, make_ctx


def test_classify_step_rien_a_faire_si_code_declare() -> None:
    systemd = FakeSystemd().add("verifier.service")
    systemd.effects["verifier.service"].props.update({"ExecMainStatus": "75"})

    outcome, _ = classify_step(make_ctx(systemd), "verifier.service", 75, user=False)

    assert outcome is StepOutcome.NOTHING


def test_classify_step_succes_si_horodatage_inchange() -> None:
    """Un statut périmé (condition sautée) n'est jamais lu comme « rien à faire »."""
    systemd = FakeSystemd().add(
        "verifier.service", ExecMainStatus="75", effect=StartEffect()
    )

    outcome, _ = classify_step(make_ctx(systemd), "verifier.service", 75, user=False)

    assert outcome is StepOutcome.SUCCESS


def test_classify_step_succes_si_code_different_ou_non_declare() -> None:
    systemd = FakeSystemd().add("appliquer.service")

    declare, _ = classify_step(make_ctx(systemd), "appliquer.service", 75, user=False)
    libre, _ = classify_step(make_ctx(systemd), "appliquer.service", None, user=False)

    assert (declare, libre) == (StepOutcome.SUCCESS, StepOutcome.SUCCESS)


def test_classify_step_echec_si_start_echoue_et_relit_result() -> None:
    systemd = FakeSystemd().add(
        "appliquer.service",
        effect=StartEffect(returncode=1, props={"Result": "exit-code"}),
    )

    outcome, message = classify_step(
        make_ctx(systemd), "appliquer.service", None, user=True
    )

    assert (outcome, message) == (StepOutcome.FAILURE, "exit-code")
    assert all(c[1] == "--user" for c in systemd.calls)


def test_classify_step_result_inattendu_devient_unknown() -> None:
    systemd = FakeSystemd().add(
        "appliquer.service", effect=StartEffect(returncode=1), Result="PWNED $(x)"
    )

    _, message = classify_step(make_ctx(systemd), "appliquer.service", None, user=False)

    assert message == "unknown"


def test_classify_step_echec_si_type_non_oneshot() -> None:
    systemd = FakeSystemd().add("daemon.service", Type="simple")

    outcome, message = classify_step(
        make_ctx(systemd), "daemon.service", None, user=False
    )

    assert (outcome, message) == (StepOutcome.FAILURE, "étape non chaînable")
    assert systemd.started() == []


def test_classify_step_echec_si_remainafterexit() -> None:
    systemd = FakeSystemd().add("persist.service", RemainAfterExit="yes")

    outcome, _ = classify_step(make_ctx(systemd), "persist.service", None, user=False)

    assert outcome is StepOutcome.FAILURE
    assert systemd.started() == []


@pytest.mark.parametrize(
    "prop", ["Type", "RemainAfterExit", "ExecMainExitTimestampMonotonic"]
)
def test_classify_step_echec_si_sortie_show_inattendue(prop: str) -> None:
    systemd = FakeSystemd().add("etape.service")
    systemd.raw_show[("etape.service", prop)] = "<vide ou hors motif>"

    outcome, message = classify_step(
        make_ctx(systemd), "etape.service", None, user=False
    )

    assert (outcome, message) == (StepOutcome.FAILURE, "sortie systemctl inattendue")
    assert systemd.started() == []


def test_classify_step_echec_si_show_apres_start_inattendu() -> None:
    systemd = FakeSystemd().add("etape.service")
    systemd.raw_show[("etape.service", "ExecMainStatus")] = ""

    outcome, _ = classify_step(make_ctx(systemd), "etape.service", None, user=False)

    assert outcome is StepOutcome.FAILURE


def _fail(returncode: int = 1) -> StartEffect:
    return StartEffect(returncode=returncode, props={"Result": "exit-code"})


def _chain(
    systemd: FakeSystemd, policy: str, steps: list[tuple[str, int | None]]
) -> tuple[int, list[str]]:
    sent: list[str] = []
    code = run_chain(
        make_ctx(systemd), "sauvegarde", policy, steps, sent.append, user=False
    )
    return code, sent


def test_run_chain_execute_les_etapes_dans_l_ordre() -> None:
    systemd = FakeSystemd()
    for unit in ("c.service", "a.service", "b.service"):
        systemd.add(unit)

    code, sent = _chain(
        systemd, "stop", [("c.service", None), ("a.service", None), ("b.service", None)]
    )

    assert (code, sent) == (0, [])
    assert systemd.started() == ["c.service", "a.service", "b.service"]


def test_run_chain_policy_continue_poursuit_apres_echec() -> None:
    systemd = FakeSystemd().add("a.service", _fail()).add("b.service")

    code, sent = _chain(systemd, "continue", [("a.service", None), ("b.service", None)])

    assert code == 1
    assert systemd.started() == ["a.service", "b.service"]
    assert len(sent) == 1


def test_run_chain_policy_stop_arrete_apres_echec() -> None:
    systemd = FakeSystemd().add("a.service", _fail()).add("b.service")

    code, sent = _chain(systemd, "stop", [("a.service", None), ("b.service", None)])

    assert code == 1
    assert systemd.started() == ["a.service"]
    assert len(sent) == 1


def test_run_chain_rien_a_faire_saute_la_suite_sans_alerte() -> None:
    systemd = (
        FakeSystemd()
        .add(
            "verifier.service",
            StartEffect(
                props={"ExecMainStatus": "75", "ExecMainExitTimestampMonotonic": "9"}
            ),
        )
        .add("appliquer.service")
    )

    code, sent = _chain(
        systemd, "stop", [("verifier.service", 75), ("appliquer.service", None)]
    )

    assert (code, sent) == (0, [])
    assert systemd.started() == ["verifier.service"]


def test_run_chain_ecrit_une_ligne_stderr_par_etape(
    capsys: pytest.CaptureFixture[str],
) -> None:
    systemd = FakeSystemd().add("a.service")

    _chain(systemd, "stop", [("a.service", None)])

    assert (
        capsys.readouterr().err
        == "chain=sauvegarde step=a.service issue=success success\n"
    )


def test_run_chain_codes_de_sortie_0_1_2() -> None:
    ok = FakeSystemd().add("a.service")
    ko = FakeSystemd().add("a.service", _fail())

    def absent(_argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError

    sent: list[str] = []
    interne = run_chain(
        replace(make_ctx(), run=absent),
        "n",
        "stop",
        [("a.service", None)],
        sent.append,
        user=False,
    )

    assert _chain(ok, "stop", [("a.service", None)])[0] == 0
    assert _chain(ko, "stop", [("a.service", None)])[0] == 1
    assert interne == 2
    assert len(sent) == 1


def test_classify_step_place_les_unites_apres_le_double_tiret() -> None:
    """F01 : une unité ne peut jamais être lue comme une option de systemctl."""
    systemd = FakeSystemd().add("etape.service")

    classify_step(make_ctx(systemd), "etape.service", None, user=False)

    assert systemd.calls
    assert all(call[-2:] == ("--", "etape.service") for call in systemd.calls)
