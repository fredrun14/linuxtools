"""Tests de la classification par le journal : « rien à faire » (T19, [SEC])."""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Sequence
from dataclasses import replace

import pytest

from linuxtools.chain.runtime import (
    StepOutcome,
    _step_arg,
    classify_step,
    journal_cursor,
    run_chain,
    skipped_by_condition,
)
from tests.unit.chain.runtime_support import (
    CURSOR,
    INVOCATION,
    JOB_DONE_ID,
    JOURNALCTL_PATH,
    OTHER_INVOCATION,
    SKIPPED_ID,
    FakeSystemd,
    StartEffect,
    finished_lines,
    journal_line,
    make_ctx,
    skipped_lines,
)

UNIT = "verifier.service"


def _marked(
    effect: StartEffect, *, user: bool = False
) -> tuple[FakeSystemd, StepOutcome, str]:
    systemd = FakeSystemd().add(UNIT, effect)
    outcome, message = classify_step(make_ctx(systemd), UNIT, True, user=user)
    return systemd, outcome, message


def test_classify_step_saut_de_la_meme_invocation_est_rien_a_faire() -> None:
    _, outcome, message = _marked(StartEffect(journal=skipped_lines()))

    assert (outcome, message) == (StepOutcome.NOTHING, "rien à faire")


def test_classify_step_saut_user_est_rien_a_faire() -> None:
    _, outcome, _ = _marked(StartEffect(journal=skipped_lines(user=True)), user=True)

    assert outcome is StepOutcome.NOTHING


def test_classify_step_succes_franc_n_est_pas_rien_a_faire() -> None:
    _, outcome, message = _marked(StartEffect(journal=finished_lines()))

    assert (outcome, message) == (StepOutcome.SUCCESS, "success")


def test_classify_step_saut_d_une_autre_invocation_est_un_succes() -> None:
    """Un « Skipped » ancien ou forgé d'une autre invocation ne fait rien taire."""
    lines = (
        *skipped_lines(OTHER_INVOCATION)[:2],
        journal_line(JOB_DONE_ID, INVOCATION, JOB_RESULT="done"),
    )

    _, outcome, _ = _marked(StartEffect(journal=lines))

    assert outcome is StepOutcome.SUCCESS


def test_classify_step_condition_classique_invocation_vide_est_un_succes() -> None:
    """``Condition*=`` : fin de job seule, invocation vide, comptée en succès."""
    lines = (journal_line(JOB_DONE_ID, "", JOB_RESULT="done"),)

    _, outcome, _ = _marked(StartEffect(journal=lines))

    assert outcome is StepOutcome.SUCCESS


def test_classify_step_saut_sans_unit_result_exec_condition_est_un_succes() -> None:
    lines = (
        journal_line(SKIPPED_ID, INVOCATION, UNIT_RESULT="success"),
        journal_line(JOB_DONE_ID, INVOCATION, JOB_RESULT="done"),
    )

    _, outcome, _ = _marked(StartEffect(journal=lines))

    assert outcome is StepOutcome.SUCCESS


def test_classify_step_saut_d_invocation_vide_ne_fait_rien_taire() -> None:
    lines = (
        journal_line(SKIPPED_ID, "", UNIT_RESULT="exec-condition"),
        journal_line(JOB_DONE_ID, "", JOB_RESULT="done"),
    )

    _, outcome, _ = _marked(StartEffect(journal=lines))

    assert outcome is StepOutcome.SUCCESS


def _multi_valued(message_id: str, **fields: object) -> str:
    """Ligne du journal dont le champ d'invocation est un tableau (multi-valué)."""
    entry = {"MESSAGE_ID": message_id, "USER_INVOCATION_ID": ["a", "b"], **fields}
    return json.dumps(entry)


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            (
                _multi_valued(SKIPPED_ID, UNIT_RESULT="exec-condition"),
                journal_line(JOB_DONE_ID, INVOCATION, user=True, JOB_RESULT="done"),
            ),
            id="saut",
        ),
        pytest.param(
            (_multi_valued(JOB_DONE_ID, JOB_RESULT="done"),),
            id="fin-de-job",
        ),
    ],
)
def test_classify_step_invocation_multivaluee_est_une_issue_illisible(
    lines: tuple[str, ...],
) -> None:
    """F18 : un tableau JSON ne plante pas le runtime, c'est un échec notifié."""
    _, outcome, message = _marked(StartEffect(journal=lines), user=True)

    assert (outcome, message) == (StepOutcome.FAILURE, "issue illisible")


def test_classify_step_echec_si_start_echoue_sans_lire_le_journal() -> None:
    effect = StartEffect(returncode=1, props={"Result": "exit-code"})

    systemd, outcome, message = _marked(effect)

    assert (outcome, message) == (StepOutcome.FAILURE, "exit-code")
    assert len(systemd.journalctl_calls()) == 1  # le curseur seulement


def test_classify_step_curseur_illisible_echoue_sans_demarrer() -> None:
    systemd = FakeSystemd().add(UNIT)
    systemd.cursor_result = (1, "")

    outcome, message = classify_step(make_ctx(systemd), UNIT, True, user=False)

    assert (outcome, message) == (StepOutcome.FAILURE, "journal illisible")
    assert systemd.started() == []


def test_classify_step_json_invalide_est_un_echec() -> None:
    systemd = FakeSystemd().add(UNIT)
    systemd.journal_raw = "pas du json\n"

    outcome, message = classify_step(make_ctx(systemd), UNIT, True, user=False)

    assert (outcome, message) == (StepOutcome.FAILURE, "issue illisible")


def test_classify_step_ligne_json_non_objet_est_un_echec() -> None:
    systemd = FakeSystemd().add(UNIT)
    systemd.journal_raw = "[1, 2]\n"

    outcome, _ = classify_step(make_ctx(systemd), UNIT, True, user=False)

    assert outcome is StepOutcome.FAILURE


def test_classify_step_journalctl_en_echec_apres_start_est_un_echec() -> None:
    systemd = FakeSystemd().add(UNIT, StartEffect(journal=skipped_lines()))
    systemd.journal_returncode = 1

    outcome, message = classify_step(make_ctx(systemd), UNIT, True, user=False)

    assert (outcome, message) == (StepOutcome.FAILURE, "issue illisible")


def test_classify_step_retard_du_journal_sous_5_s_est_classe() -> None:
    systemd, outcome, _ = _marked(StartEffect(journal=skipped_lines(), delay=3))

    assert outcome is StepOutcome.NOTHING
    assert systemd.sleeps == [0.5, 0.5, 0.5]


def test_classify_step_delai_depasse_est_un_echec() -> None:
    systemd, outcome, message = _marked(StartEffect(journal=skipped_lines(), delay=99))

    assert (outcome, message) == (StepOutcome.FAILURE, "issue illisible")
    assert sum(systemd.sleeps) == pytest.approx(5.0, abs=0.5)
    assert len(systemd.journalctl_calls()) == 1 + 10


def test_classify_step_journal_sans_fin_de_job_est_un_echec() -> None:
    lines = skipped_lines()[:2]  # pas de « 39f5… » : fin de job absente

    _, outcome, _ = _marked(StartEffect(journal=lines))

    assert outcome is StepOutcome.FAILURE


def test_classify_step_journalctl_introuvable_est_un_echec() -> None:
    systemd = FakeSystemd().add(UNIT)

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if argv[0] == JOURNALCTL_PATH:
            raise FileNotFoundError
        return systemd(argv)

    ctx = replace(make_ctx(systemd), run=run)

    outcome, message = classify_step(ctx, UNIT, True, user=False)

    assert (outcome, message) == (StepOutcome.FAILURE, "journal illisible")
    assert systemd.started() == []


def test_classify_step_argv_journal_systeme_exact() -> None:
    systemd, _, _ = _marked(StartEffect(journal=skipped_lines()))

    cursor_call, read_call = systemd.journalctl_calls()
    assert cursor_call == (JOURNALCTL_PATH, "-n", "0", "--show-cursor")
    assert read_call == (
        JOURNALCTL_PATH,
        f"--after-cursor={CURSOR}",
        "-o",
        "json",
        "--output-fields=MESSAGE_ID,INVOCATION_ID,UNIT_RESULT,JOB_RESULT",
        f"UNIT={UNIT}",
        "_PID=1",
    )


def test_classify_step_argv_journal_user_exact() -> None:
    systemd, _, _ = _marked(StartEffect(journal=skipped_lines(user=True)), user=True)

    cursor_call, read_call = systemd.journalctl_calls()
    assert cursor_call == (JOURNALCTL_PATH, "--user", "-n", "0", "--show-cursor")
    assert read_call == (
        JOURNALCTL_PATH,
        "--user",
        f"--after-cursor={CURSOR}",
        "-o",
        "json",
        "--output-fields=MESSAGE_ID,USER_INVOCATION_ID,UNIT_RESULT,JOB_RESULT",
        f"USER_UNIT={UNIT}",
        "_UID=1051",
    )


def test_journal_cursor_rend_le_curseur() -> None:
    assert journal_cursor(make_ctx(), user=False) == CURSOR


@pytest.mark.parametrize(
    "sortie",
    [
        "",
        "-- No entries --\n",
        "-- cursor: s=1;i=2\n",
        "-- cursor: s=8cb9;i=1;b=1;m=1;t=1;x=1; rm -rf\n",
        "-- cursor: S=8CB9;i=1;b=1;m=1;t=1;x=1\n",
    ],
)
def test_journal_cursor_refuse_une_sortie_hors_motif(sortie: str) -> None:
    systemd = FakeSystemd()
    systemd.cursor_result = (0, sortie)

    assert journal_cursor(make_ctx(systemd), user=False) is None


def test_skipped_by_condition_refuse_un_curseur_hors_motif() -> None:
    systemd = FakeSystemd()

    result = skipped_by_condition(make_ctx(systemd), UNIT, "x; --evil", user=False)

    assert result is None
    assert systemd.calls == []


def test_skipped_by_condition_rend_none_si_illisible_et_bool_sinon() -> None:
    saut = FakeSystemd().add(UNIT, StartEffect(journal=skipped_lines()))
    fini = FakeSystemd().add(UNIT, StartEffect(journal=finished_lines()))
    for systemd in (saut, fini):
        systemd(["/usr/bin/systemctl", "start", "--", UNIT])

    assert skipped_by_condition(make_ctx(saut), UNIT, CURSOR, user=False) is True
    assert skipped_by_condition(make_ctx(fini), UNIT, CURSOR, user=False) is False


@pytest.mark.parametrize(
    ("valeur", "attendu"),
    [
        ("a.service", ("a.service", False)),
        ("a.service=nothing", ("a.service", True)),
    ],
)
def test_step_arg_accepte_la_marque_nothing(
    valeur: str, attendu: tuple[str, bool]
) -> None:
    assert _step_arg(valeur) == attendu


@pytest.mark.parametrize(
    "valeur",
    [
        "a.service=3",
        "a.service=",
        "a.service=NOTHING",
        "a.service=nothing=nothing",
        "a.service+b.service",
        "-a.service=nothing",
        "../a=nothing",
    ],
)
def test_step_arg_refuse_toute_autre_marque_ou_unite(valeur: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        _step_arg(valeur)


SENTINEL = "SENTINELLE-F19-ne-doit-jamais-sortir"


def _sentinel_line(message_id: str, **fields: object) -> str:
    """Ligne du journal dont chaque champ porte la sentinelle."""
    entry = {
        "MESSAGE_ID": message_id,
        "INVOCATION_ID": SENTINEL,
        "MESSAGE": SENTINEL,
        "UNIT_RESULT": SENTINEL,
        "JOB_RESULT": SENTINEL,
        **fields,
    }
    return json.dumps(entry)


@pytest.mark.parametrize(
    ("effect", "raw", "notified"),
    [
        pytest.param(
            StartEffect(
                journal=(
                    _sentinel_line(SKIPPED_ID, UNIT_RESULT="exec-condition"),
                    _sentinel_line(JOB_DONE_ID),
                )
            ),
            None,
            False,
            id="saut",
        ),
        pytest.param(
            StartEffect(journal=(_sentinel_line(JOB_DONE_ID, JOB_RESULT="failed"),)),
            None,
            False,
            id="fin-de-job-sentinelle",
        ),
        pytest.param(
            StartEffect(journal=(_sentinel_line(JOB_DONE_ID),), delay=99),
            None,
            True,
            id="delai-depasse",
        ),
        pytest.param(
            StartEffect(),
            f"{SENTINEL} pas du json\n",
            True,
            id="json-invalide",
        ),
        pytest.param(
            StartEffect(
                journal=(_sentinel_line(JOB_DONE_ID, INVOCATION_ID=[SENTINEL]),)
            ),
            None,
            True,
            id="champ-multivalue",
        ),
    ],
)
def test_run_chain_ne_journalise_ni_ne_notifie_rien_du_journal(
    effect: StartEffect,
    raw: str | None,
    notified: bool,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """F19 : aucun contenu du journal (sentinelle) dans stderr ni la notification."""
    systemd = FakeSystemd().add(UNIT, effect)
    systemd.journal_raw = raw
    sent: list[str] = []

    run_chain(
        make_ctx(systemd), "sauvegarde", "stop", [(UNIT, True)], sent.append, user=False
    )

    captured = capsys.readouterr()
    assert SENTINEL not in captured.err + captured.out
    assert all(SENTINEL not in text for text in sent)
    assert bool(sent) is notified
