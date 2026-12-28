"""``VenvReleaser.release`` face à un exécuteur ou un ``verify`` qui lève."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from linuxtools.commands.base import CommandResult
from linuxtools.deploy.exceptions import DeployError
from linuxtools.deploy.models import CheckResult, DeployPhase
from linuxtools.deploy.venv_installer import VenvInstaller
from linuxtools.deploy.venv_release import ReleaseOutcome, VenvReleaser
from tests.unit.scripted_executor import Call, ScriptedExecutor

VerifyFn = Callable[[Path], tuple[CheckResult, ...]]

_VENV = Path("/opt/app/venv")
_OLD = Path("/opt/app/venvs/venv-20260101-000000-000000")
_NEW = Path("/opt/app/venvs/venv-20260201-000000-000000")
_RM = ("rm", "-rf", "--", str(_NEW))


def _leve(call: Call) -> CommandResult:
    raise ConnectionError("liaison perdue")


def _ok(version: Path) -> tuple[CheckResult, ...]:
    return (CheckResult("essai", ok=True),)


class _Hote:
    """Hôte scripté : un lien vers l'ancienne version, tout réussit."""

    def __init__(self, link: Path | None = _OLD) -> None:
        self.link = link
        self.executor = ScriptedExecutor()
        for verbe in ("python3", "rm", "mkdir", "ln", "mv", "find"):
            self.executor.on(verbe)
        self.executor.on(str(_NEW / "bin" / "pip"))
        self.executor.on(str(_NEW / "bin" / "python"))
        self.executor.on("test")
        self.executor.on("test", "-L", rc=1)
        self.executor.on("readlink", handler=self._readlink)

    def _readlink(self, call: Call) -> CommandResult:
        rc = 0 if self.link else 1
        return CommandResult(call.argv, rc, f"{self.link}\n", "", rc == 0, 0.0)

    def release(self, verify: VerifyFn = _ok) -> ReleaseOutcome:
        releaser = VenvReleaser(
            self.executor,
            VenvInstaller(self.executor),
            clock=lambda: datetime(2026, 2, 1, tzinfo=UTC),
        )
        return releaser.release(_VENV, "app @ git+https://x/app.git", verify)


def _supprimee_apres_construction(hote: _Hote) -> bool:
    """Vrai si la version est supprimée après son ``pip install``."""
    argvs = hote.executor.argvs()
    pip = next(i for i, a in enumerate(argvs) if a[0].endswith("/bin/pip"))
    return _RM in argvs[pip:]


def test_release_verify_qui_leve_supprime_la_version() -> None:
    hote = _Hote()

    def verify(version: Path) -> tuple[CheckResult, ...]:
        raise ValueError("contrôle cassé")

    outcome = hote.release(verify)

    assert (outcome.success, outcome.phase_reached) == (False, DeployPhase.VERIFY)
    assert outcome.messages == ("contrôle cassé",)
    assert _supprimee_apres_construction(hote)


def test_release_installation_qui_leve_supprime_la_version() -> None:
    hote = _Hote()
    hote.executor.on(str(_NEW / "bin" / "pip"), handler=_leve)

    outcome = hote.release()

    assert (outcome.success, outcome.phase_reached) == (False, DeployPhase.INSTALL)
    assert outcome.messages == ("liaison perdue",)
    assert _supprimee_apres_construction(hote)


def test_release_prerequis_qui_levent_rend_un_compte_rendu() -> None:
    hote = _Hote()
    hote.executor.on("mkdir", handler=_leve)

    outcome = hote.release()

    assert (outcome.success, outcome.phase_reached) == (False, DeployPhase.INSTALL)
    assert outcome.messages == ("liaison perdue",)


def test_release_bascule_qui_leve_sans_effet_supprime_la_version() -> None:
    hote = _Hote()
    hote.executor.on("mv", handler=_leve)

    outcome = hote.release()

    assert (outcome.success, outcome.phase_reached) == (False, DeployPhase.ACTIVATE)
    assert _supprimee_apres_construction(hote)


def test_release_bascule_faite_puis_coupee_garde_la_version() -> None:
    hote = _Hote()

    def mv(call: Call) -> CommandResult:
        hote.link = _NEW
        raise ConnectionError("liaison perdue")

    hote.executor.on("mv", handler=mv)

    outcome = hote.release()

    assert (outcome.success, outcome.phase_reached) == (False, DeployPhase.ACTIVATE)
    assert not _supprimee_apres_construction(hote)


@pytest.mark.parametrize("lecture", ["leve", "code_255"])
def test_release_bascule_coupee_et_lien_illisible_ne_supprime_rien(
    lecture: str,
) -> None:
    hote = _Hote()

    def mv(call: Call) -> CommandResult:
        if lecture == "leve":
            hote.executor.on("readlink", handler=_leve)
        else:
            hote.executor.on("readlink", rc=255)
        raise ConnectionError("liaison perdue")

    hote.executor.on("mv", handler=mv)

    outcome = hote.release()

    assert outcome.success is False
    assert not _supprimee_apres_construction(hote)


def test_release_migration_coupee_ne_supprime_rien() -> None:
    # pas un lien : la migration distante peut encore aboutir
    hote = _Hote(link=None)
    hote.executor.on(str(_NEW / "bin" / "python"), handler=_leve)

    outcome = hote.release()

    assert (outcome.success, outcome.phase_reached) == (False, DeployPhase.ACTIVATE)
    assert not _supprimee_apres_construction(hote)


def test_release_suppression_qui_leve_rend_un_compte_rendu() -> None:
    hote = _Hote()
    hote.executor.on("rm", "-rf", "--", handler=_leve)

    outcome = hote.release(lambda version: (CheckResult("essai", ok=False),))

    assert (outcome.success, outcome.phase_reached) == (False, DeployPhase.VERIFY)


def test_release_purge_qui_leve_reste_un_succes() -> None:
    hote = _Hote()

    def mv(call: Call) -> CommandResult:
        hote.link = _NEW
        return CommandResult(call.argv, 0, "", "", True, 0.0)

    hote.executor.on("mv", handler=mv)
    hote.executor.on("find", handler=_leve)

    outcome = hote.release()

    assert (outcome.success, outcome.active_version) == (True, _NEW)
    assert outcome.fallback_version == _OLD
    assert outcome.messages == ("Purge interrompue (non bloquant) : liaison perdue",)


def _code(rc: int, hote: _Hote, lien: Path | None) -> Callable[[Call], CommandResult]:
    """Commande qui rend rc après avoir laissé le lien sur ``lien``."""

    def handler(call: Call) -> CommandResult:
        hote.link = lien
        return CommandResult(call.argv, rc, "", "coupure", False, 0.0)

    return handler


@pytest.mark.parametrize("rc", [-1, -9, -15, 255])
def test_release_migration_sans_reponse_ne_supprime_rien(rc: int) -> None:
    hote = _Hote(link=None)
    hote.executor.on(str(_NEW / "bin" / "python"), handler=_code(rc, hote, None))

    outcome = hote.release()

    assert (outcome.success, outcome.phase_reached) == (False, DeployPhase.ACTIVATE)
    assert not _supprimee_apres_construction(hote)
    assert "coupure" in outcome.messages[0]
    assert "sans réponse, issue inconnue" in outcome.messages[0]
    assert "remis en place" not in outcome.messages[0]


@pytest.mark.parametrize("rc", [-1, -9, -15, 255])
def test_release_mv_sans_reponse_et_lien_absent_ne_supprime_rien(rc: int) -> None:
    hote = _Hote()
    hote.executor.on("mv", handler=_code(rc, hote, None))

    outcome = hote.release()

    assert not _supprimee_apres_construction(hote)
    assert str(_NEW) in outcome.messages[-1]


def test_release_mv_sans_reponse_mais_lien_reste_ailleurs_supprime() -> None:
    hote = _Hote()
    hote.executor.on("mv", handler=_code(255, hote, _OLD))

    hote.release()

    assert _supprimee_apres_construction(hote)


def test_release_migration_refusee_supprime_la_version() -> None:
    hote = _Hote(link=None)
    hote.executor.on(str(_NEW / "bin" / "python"), handler=_code(1, hote, None))

    outcome = hote.release()

    assert _supprimee_apres_construction(hote)
    assert "répertoire d'origine remis en place" in outcome.messages[0]


def _activate(hote: _Hote) -> None:
    VenvReleaser(hote.executor, VenvInstaller(hote.executor)).activate(_VENV, _NEW)


def _lien_temporaire_retire(hote: _Hote) -> bool:
    argvs = hote.executor.argvs()
    tmp = next(a[-1] for a in argvs if a[0] == "ln")
    return ("rm", "-f", "--", tmp) in argvs


@pytest.mark.parametrize(
    ("link", "commande"),
    [(_OLD, "ln"), (_OLD, "mv"), (None, str(_NEW / "bin" / "python"))],
    ids=["ln", "mv", "migration"],
)
@pytest.mark.parametrize("interruption", [ConnectionError, KeyboardInterrupt])
def test_activate_qui_leve_retire_le_lien_temporaire(
    link: Path | None, commande: str, interruption: type[BaseException]
) -> None:
    hote = _Hote(link=link)

    def leve(call: Call) -> CommandResult:
        raise interruption

    hote.executor.on(commande, handler=leve)

    with pytest.raises(interruption):
        _activate(hote)

    assert _lien_temporaire_retire(hote)


def test_activate_ln_en_echec_retire_le_lien_temporaire() -> None:
    hote = _Hote()
    hote.executor.on("ln", rc=255)

    with pytest.raises(DeployError, match="lien temporaire"):
        _activate(hote)

    assert _lien_temporaire_retire(hote)


def test_activate_retrait_qui_leve_garde_l_erreur_d_origine() -> None:
    hote = _Hote()
    hote.executor.on("mv", rc=1, stderr="refus")
    hote.executor.on("rm", "-f", "--", handler=_leve)

    with pytest.raises(DeployError, match="refus"):
        _activate(hote)


def _interrompt(call: Call) -> CommandResult:
    raise KeyboardInterrupt


@pytest.mark.parametrize("commande", [str(_NEW / "bin" / "pip"), "mv"])
def test_release_interrompu_avant_bascule_supprime_et_relance(commande: str) -> None:
    hote = _Hote()
    hote.executor.on(commande, handler=_interrompt)

    with pytest.raises(KeyboardInterrupt):
        hote.release()

    assert _supprimee_apres_construction(hote)


def test_release_interrompu_pendant_verify_supprime_et_relance() -> None:
    hote = _Hote()

    def verify(version: Path) -> tuple[CheckResult, ...]:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        hote.release(verify)

    assert _supprimee_apres_construction(hote)


def test_release_interrompu_apres_bascule_garde_la_version() -> None:
    hote = _Hote()

    def mv(call: Call) -> CommandResult:
        hote.link = _NEW
        raise KeyboardInterrupt

    hote.executor.on("mv", handler=mv)

    with pytest.raises(KeyboardInterrupt):
        hote.release()

    assert not _supprimee_apres_construction(hote)


def test_release_migration_interrompue_garde_la_version() -> None:
    hote = _Hote(link=None)
    hote.executor.on(str(_NEW / "bin" / "python"), handler=_interrompt)

    with pytest.raises(KeyboardInterrupt):
        hote.release()

    assert not _supprimee_apres_construction(hote)


def test_release_suppression_qui_leve_ne_masque_pas_l_interruption() -> None:
    hote = _Hote()
    hote.executor.on("rm", "-rf", "--", handler=_leve)
    hote.executor.on(str(_NEW / "bin" / "pip"), handler=_interrompt)

    with pytest.raises(KeyboardInterrupt):
        hote.release()
