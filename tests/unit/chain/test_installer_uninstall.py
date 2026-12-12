"""Tests de ``ChainInstaller.uninstall`` (T5, [SEC])."""

from __future__ import annotations

import pytest

from linuxtools.chain.installer import ChainInstaller
from linuxtools.deploy.models import DeployTarget
from tests.unit.chain.installer_support import (
    ADMIN,
    RUNTIME_DIR,
    NullLogger,
    make_chain,
    make_target,
    mutating,
)
from tests.unit.scripted_executor import ScriptedExecutor

RUNTIME = f"{RUNTIME_DIR}/sauvegarde.py"
TIMER = f"{ADMIN}/sauvegarde-chain.timer"
TRIGGER = f"{ADMIN}/sauvegarde-chain.service"
RUN = f"{ADMIN}/sauvegarde-chain-run.service"
FILES = (TIMER, TRIGGER, RUN, RUNTIME)
UNIT_MARKER = r"^Description=linuxtools\.chain"
RUNTIME_MARKER = r"^# linuxtools\.chain"


def _present(executor: ScriptedExecutor, *paths: str, marked: bool = True) -> None:
    """Déclare ``paths`` existants, avec ou sans le marqueur de chaîne."""
    for path in paths:
        executor.on("test", "-e", path, "-o", "-L", path)
        pattern = RUNTIME_MARKER if path == RUNTIME else UNIT_MARKER
        executor.on("grep", "-q", "--", pattern, path, rc=0 if marked else 1)


def _installer(executor: ScriptedExecutor) -> ChainInstaller:
    return ChainInstaller(make_chain(), DeployTarget(), NullLogger(), executor=executor)


@pytest.mark.parametrize("etranger", FILES)
def test_uninstall_refuse_sans_marqueur(etranger: str) -> None:
    executor = make_target(make_chain())
    _present(executor, *FILES)
    _present(executor, etranger, marked=False)

    outcome = _installer(executor).uninstall()

    assert outcome.success is False
    assert etranger in outcome.messages[0]
    assert "marqueur" in outcome.messages[0]
    assert mutating(executor) == []


def test_uninstall_retire_unites_et_runtime() -> None:
    executor = make_target(make_chain())
    _present(executor, *FILES)

    outcome = _installer(executor).uninstall()

    assert outcome.success is True
    assert [c.argv for c in mutating(executor)] == [
        ("systemctl", "disable", "--now", "--", "sauvegarde-chain.timer"),
        *(("rm", "-f", "--", path) for path in FILES),
        ("systemctl", "daemon-reload"),
    ]


def test_uninstall_ne_restaure_pas_les_timers_et_le_dit() -> None:
    executor = make_target(make_chain())
    _present(executor, *FILES)

    outcome = _installer(executor).uninstall()

    texte = " ".join(outcome.messages)
    assert "pas restaurés" in texte
    assert "exécution en cours n'est pas arrêtée" in texte


def test_uninstall_chaine_absente_ne_fait_rien() -> None:
    executor = make_target(make_chain())

    outcome = _installer(executor).uninstall()

    assert outcome == type(outcome)(True, ("rien à désinstaller",))
    assert mutating(executor) == []


def test_uninstall_sans_timer_ne_desactive_rien_et_retire_le_reste() -> None:
    executor = make_target(make_chain())
    _present(executor, TRIGGER, RUNTIME)

    outcome = _installer(executor).uninstall()

    assert outcome.success is True
    assert [c.argv for c in mutating(executor)] == [
        ("rm", "-f", "--", TRIGGER),
        ("rm", "-f", "--", RUNTIME),
        ("systemctl", "daemon-reload"),
    ]


def test_uninstall_echec_ferme_si_existence_ambigue() -> None:
    executor = make_target(make_chain())
    executor.on("test", "-e", rc=2)

    outcome = _installer(executor).uninstall()

    assert outcome.success is False
    assert mutating(executor) == []


def test_uninstall_echec_d_une_commande_arrete_la_phase() -> None:
    executor = make_target(make_chain())
    _present(executor, *FILES)
    executor.on("rm", rc=1)

    outcome = _installer(executor).uninstall()

    assert outcome.success is False
    assert ("systemctl", "daemon-reload") not in [c.argv for c in mutating(executor)]


def test_uninstall_ssh_scope_user_refuse() -> None:
    chain = make_chain(scope="user")
    executor = make_target(chain, root=False)
    installer = ChainInstaller(
        chain, DeployTarget(host="nas"), NullLogger(), executor=executor
    )

    with pytest.raises(ValueError, match="SSH"):
        installer.uninstall()


def test_uninstall_dry_run_n_ecrit_rien(capsys: pytest.CaptureFixture[str]) -> None:
    executor = make_target(make_chain())
    _present(executor, *FILES)

    outcome = _installer(executor).uninstall(dry_run=True)

    out = capsys.readouterr().out
    assert outcome.success is True
    assert mutating(executor) == []
    assert executor.calls  # les sondes ont bien été jouées
    for path in FILES:
        assert f"[DRY-RUN] Suppression de {path}" in out
    assert (
        "[DRY-RUN] Commande : systemctl disable --now -- sauvegarde-chain.timer" in out
    )
