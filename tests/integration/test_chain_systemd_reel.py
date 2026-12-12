"""Le runtime de chaîne face à un vrai gestionnaire systemd (scope user).

Le simulateur des tests unitaires avait masqué le défaut de la recette T8 :
ici, de vraies unités jetables (``ExecCondition=``) tournent sous le
gestionnaire utilisateur, et ``run_chain`` lit le vrai journal (A-12 à A-14).
Aucune notification réelle ne part : ``notify`` est un collecteur local.
"""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from linuxtools.chain.runtime import (
    SYSTEMCTL,
    Ctx,
    default_ctx,
    journal_cursor,
    run_chain,
)


def _manager_utilisable() -> bool:
    """Vrai si le gestionnaire user répond et si son journal est lisible."""
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime_dir or not Path(SYSTEMCTL).exists():
        return False
    try:
        probe = subprocess.run(  # noqa: S603 - argv fixe, sans shell
            [SYSTEMCTL, "--user", "show", "-p", "Version", "--value"],
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        if probe.returncode != 0:
            return False
        return journal_cursor(default_ctx(), user=True) is not None
    except (OSError, subprocess.TimeoutExpired):
        return False


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not _manager_utilisable(),
        reason="pas de gestionnaire systemd user ou journal user illisible",
    ),
]

TOUCH = "/usr/bin/touch"
SH = "/usr/bin/sh"


def _systemctl_user(*args: str) -> None:
    """Commande ``systemctl --user`` de ménage (résultat ignoré)."""
    subprocess.run(  # noqa: S603 - argv fixe, sans shell
        [SYSTEMCTL, "--user", *args],
        capture_output=True,
        timeout=60,
        check=False,
    )


class Bench:
    """Unités jetables d'un test, préfixées par un uuid, et leur témoin."""

    def __init__(self, unit_dir: Path, witness_dir: Path) -> None:
        self.prefix = f"lt-chain-{uuid.uuid4().hex[:12]}"
        self.unit_dir = unit_dir
        self.witness = witness_dir / "applied"
        self.verify = f"{self.prefix}-verify.service"
        self.apply = f"{self.prefix}-apply.service"

    def write_units(self, condition_exit: int) -> None:
        """Crée la vérification (``ExecCondition=``) et l'étape « appliquer »."""
        self.unit_dir.mkdir(parents=True, exist_ok=True)
        (self.unit_dir / self.verify).write_text(
            "[Unit]\nDescription=linuxtools test chain verify\n"
            f"[Service]\nType=oneshot\nExecCondition={SH} -c 'exit {condition_exit}'\n"
            f"ExecStart={SH} -c 'exit 0'\n",
            encoding="utf-8",
        )
        (self.unit_dir / self.apply).write_text(
            "[Unit]\nDescription=linuxtools test chain apply\n"
            f"[Service]\nType=oneshot\nExecStart={TOUCH} {self.witness}\n",
            encoding="utf-8",
        )
        _systemctl_user("daemon-reload")

    def cleanup(self) -> None:
        """Arrête, nettoie et supprime uniquement les unités de ce banc."""
        for name in (self.verify, self.apply):
            _systemctl_user("stop", "--", name)
            _systemctl_user("reset-failed", "--", name)
            (self.unit_dir / name).unlink(missing_ok=True)
        _systemctl_user("daemon-reload")


@pytest.fixture
def bench(tmp_path: Path) -> Iterator[Bench]:
    """Banc d'unités jetables sous ``$XDG_RUNTIME_DIR/systemd/user``."""
    unit_dir = Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd" / "user"
    bench = Bench(unit_dir, tmp_path)
    try:
        yield bench
    finally:
        bench.cleanup()


def _run(bench: Bench, policy: str) -> tuple[int, list[str]]:
    """Joue la chaîne vérification (marquée) puis « appliquer » ; rend (rc, alertes)."""
    alerts: list[str] = []
    ctx: Ctx = default_ctx()
    code = run_chain(
        ctx,
        "reel",
        policy,
        [(bench.verify, True), (bench.apply, False)],
        alerts.append,
        user=True,
    )
    return code, alerts


def test_condition_a_1_rien_a_faire_sans_alerte(bench: Bench) -> None:
    bench.write_units(condition_exit=1)

    code, alerts = _run(bench, "stop")

    assert code == 0
    assert alerts == []
    assert not bench.witness.exists()


def test_condition_a_255_echec_notifie_et_suite_sautee(bench: Bench) -> None:
    bench.write_units(condition_exit=255)

    code, alerts = _run(bench, "stop")

    assert code == 1
    assert len(alerts) == 1
    assert bench.verify in alerts[0]
    assert "sautée" in alerts[0]
    assert not bench.witness.exists()


def test_condition_a_0_lance_appliquer(bench: Bench) -> None:
    bench.write_units(condition_exit=0)

    code, alerts = _run(bench, "stop")

    assert code == 0
    assert alerts == []
    assert bench.witness.exists()


def test_chaine_verif_0_puis_appliquer_notifie_un_succes(bench: Bench) -> None:
    bench.write_units(condition_exit=0)
    alerts: list[str] = []
    successes: list[str] = []

    code = run_chain(
        default_ctx(),
        "reel",
        "stop",
        [(bench.verify, True), (bench.apply, False)],
        alerts.append,
        user=True,
        notify_success=successes.append,
    )

    assert code == 0
    assert alerts == []
    assert len(successes) == 1
    assert "2 étapes terminées" in successes[0]
    assert bench.witness.exists()
