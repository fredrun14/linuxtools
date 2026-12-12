"""Tests du déclencheur du runtime de chaîne : pas de double exécution (T2, F-14)."""

import subprocess
from collections.abc import Sequence
from dataclasses import replace

import pytest

from linuxtools.chain.runtime import SYSTEMCTL, trigger
from tests.unit.chain.runtime_support import FakeSystemd, StartEffect, make_ctx

RUN_UNIT = "sauvegarde-chain-run.service"


@pytest.mark.parametrize("state", ["active", "activating", "deactivating", "reloading"])
def test_trigger_saute_et_notifie_si_run_actif(state: str) -> None:
    systemd = FakeSystemd().add(RUN_UNIT, ActiveState=state)
    sent: list[str] = []

    code = trigger(make_ctx(systemd), "sauvegarde", sent.append, user=False)

    assert code == 0
    assert sent == ["déclenchement sauté : chaîne encore en cours"]
    assert systemd.started() == []


def test_trigger_demarre_si_run_inactif() -> None:
    systemd = FakeSystemd().add(RUN_UNIT, ActiveState="inactive")
    sent: list[str] = []

    code = trigger(make_ctx(systemd), "sauvegarde", sent.append, user=True)

    assert (code, sent) == (0, [])
    assert systemd.calls[-1] == (
        SYSTEMCTL,
        "--user",
        "start",
        "--no-block",
        "--",
        RUN_UNIT,
    )


def test_trigger_echec_ferme_si_etat_illisible() -> None:
    """Etat inconnu : on ne démarre rien (risque de double exécution) et on alerte."""
    systemd = FakeSystemd().add(RUN_UNIT)
    systemd.raw_show[(RUN_UNIT, "ActiveState")] = "$(boom)"
    sent: list[str] = []

    code = trigger(make_ctx(systemd), "sauvegarde", sent.append, user=False)

    assert code == 1
    assert systemd.started() == []
    assert len(sent) == 1


def test_trigger_systemctl_introuvable_rend_2() -> None:
    def absent(_argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError

    sent: list[str] = []

    code = trigger(
        replace(make_ctx(), run=absent), "sauvegarde", sent.append, user=False
    )

    assert code == 2
    assert len(sent) == 1


def test_trigger_echec_si_start_no_block_echoue() -> None:
    systemd = FakeSystemd().add(RUN_UNIT, StartEffect(returncode=1))
    sent: list[str] = []

    code = trigger(make_ctx(systemd), "sauvegarde", sent.append, user=False)

    assert code == 1
    assert len(sent) == 1
