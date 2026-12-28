"""Tests pour le module deploy.venv_installer."""

import re
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Self
from unittest.mock import MagicMock, patch

import pytest

from linuxtools.commands.base import CommandExecutor, CommandResult
from linuxtools.deploy.exceptions import DeployError
from linuxtools.deploy.venv_installer import VenvInstaller
from linuxtools.logging.base import Logger


class _DatetimeFixe(datetime):
    """datetime dont l'heure courante est figée (nom de backup déterministe)."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        """Retourne toujours le 2026-07-19 16:55:00.123456."""
        return cls(2026, 7, 19, 16, 55, 0, 123456, tzinfo=tz)

    def astimezone(self, tz: tzinfo | None = None) -> Self:
        """Garde l'heure telle quelle (indépendant du fuseau de la machine)."""
        return self


def _result(success: bool = True, stdout: str = "", stderr: str = "") -> CommandResult:
    """Construit un CommandResult scripté pour les tests."""
    return CommandResult(
        command=(),
        return_code=0 if success else 1,
        stdout=stdout,
        stderr=stderr,
        success=success,
        duration=0.01,
    )


def _make_executor() -> MagicMock:
    """Crée un mock de CommandExecutor cible."""
    return MagicMock(spec=CommandExecutor)


class TestVenvInstallerBackupVenv:
    """Tests pour VenvInstaller.backup_venv()."""

    def test_refuse_si_venv_path_est_un_lien(self) -> None:
        """venv_path est un lien (mode atomic_swap) : DeployError
        avant tout test -d/cp, pour ne jamais corrompre la version
        active par une copie en place (SEC, T9)."""
        executor = _make_executor()
        executor.run.return_value = _result(success=True)  # test -L
        installer = VenvInstaller(executor)

        with pytest.raises(DeployError, match="atomic_swap"):
            installer.backup_venv(Path("/opt/app/venv"))

        executor.run.assert_called_once_with(["test", "-L", "/opt/app/venv"])

    def test_retourne_none_si_venv_absent(self) -> None:
        """Retourne None (rien à sauver) si le venv n'existe pas."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=False),  # test -L
            _result(success=False),  # test -d
        ]
        installer = VenvInstaller(executor)

        backup = installer.backup_venv(Path("/opt/app/venv"))

        assert backup is None
        calls = [c.args[0] for c in executor.run.call_args_list]
        assert calls == [
            ["test", "-L", "/opt/app/venv"],
            ["test", "-d", "/opt/app/venv"],
        ]

    def test_retourne_le_chemin_de_backup_si_succes(self) -> None:
        """Retourne un Path .bak-<timestamp> si cp réussit."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=False),  # test -L
            _result(success=True),  # test -d
            _result(success=True),  # cp -a
        ]
        logger = MagicMock(spec=Logger)
        installer = VenvInstaller(executor, logger=logger)

        with patch("linuxtools.deploy.venv_installer.datetime", _DatetimeFixe):
            backup = installer.backup_venv(Path("/opt/app/venv"))

        assert backup == Path("/opt/app/venv.bak-20260719-165500-123456")
        logger.log_info.assert_called_once()

    def test_leve_deploy_error_si_cp_echoue(self) -> None:
        """Lève DeployError si la copie de sauvegarde échoue.

        Cœur du besoin (plan §Points d'attention 3) : on n'installe
        jamais sans filet de rollback.
        """
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=False),  # test -L
            _result(success=True),  # test -d
            _result(success=False, stderr="cp: permission denied"),
        ]
        installer = VenvInstaller(executor)

        with pytest.raises(DeployError, match="Backup"):
            installer.backup_venv(Path("/opt/app/venv"))

    def test_logue_erreur_si_backup_echoue(self) -> None:
        """Le logger reçoit l'erreur avant la levée de DeployError."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=False),  # test -L
            _result(success=True),  # test -d
            _result(success=False, stderr="boom"),
        ]
        logger = MagicMock(spec=Logger)
        installer = VenvInstaller(executor, logger=logger)

        with pytest.raises(DeployError):
            installer.backup_venv(Path("/opt/app/venv"))

        logger.log_error.assert_called_once()

    def test_horodatage_contient_les_microsecondes(self) -> None:
        """Le suffixe de backup inclut les microsecondes (correctif
        #5) pour éviter une collision entre deux backups à la même
        seconde."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=False),  # test -L
            _result(success=True),  # test -d
            _result(success=True),  # cp -a
        ]
        installer = VenvInstaller(executor)

        backup = installer.backup_venv(Path("/opt/app/venv"))

        assert backup is not None
        suffix = backup.name.removeprefix("venv.bak-")
        assert re.fullmatch(r"\d{8}-\d{6}-\d{6}", suffix)


class TestVenvInstallerInstall:
    """Tests pour VenvInstaller.install()."""

    def test_utilise_toujours_le_pip_du_venv(self) -> None:
        """Verrou PEP 668 : jamais python3 -m pip système.

        Fedora 41+ lève externally-managed-environment si on invoque
        le pip système ; seul <venv>/bin/pip est protégé.
        """
        executor = _make_executor()
        executor.run.return_value = _result(success=True)
        installer = VenvInstaller(executor)

        installer.install(Path("/opt/app/venv"), Path("/opt/app/src"))

        command = executor.run.call_args.args[0]
        assert command[0] == "/opt/app/venv/bin/pip"
        assert "python3" not in command
        assert "-m" not in command

    def test_commande_pip_force_reinstall(self) -> None:
        """La commande pip utilise --force-reinstall (idempotence)."""
        executor = _make_executor()
        executor.run.return_value = _result(success=True)
        installer = VenvInstaller(executor)

        installer.install(Path("/opt/app/venv"), Path("/opt/app/src"))

        command = executor.run.call_args.args[0]
        assert command == [
            "/opt/app/venv/bin/pip",
            "install",
            "--force-reinstall",
            "/opt/app/src",
        ]

    def test_install_exigence_git_transmise_telle_quelle(self) -> None:
        """Une chaîne arrive à pip sans passer par Path (// conservé)."""
        spec = "app[cli] @ git+https://forge.example/fred/app.git@0123abc"
        executor = _make_executor()
        executor.run.return_value = _result(success=True)

        VenvInstaller(executor).install(Path("/opt/app/venv"), spec)

        assert executor.run.call_args.args[0] == [
            "/opt/app/venv/bin/pip",
            "install",
            "--force-reinstall",
            "app[cli] @ git+https://forge.example/fred/app.git@0123abc",
        ]

    def test_timeout_genereux(self) -> None:
        """Le timeout pip est généreux (deps git potentiellement longues)."""
        executor = _make_executor()
        executor.run.return_value = _result(success=True)
        installer = VenvInstaller(executor)

        installer.install(Path("/opt/app/venv"), Path("/opt/app/src"))

        assert executor.run.call_args.kwargs["timeout"] >= 300

    def test_retourne_le_resultat_pip(self) -> None:
        """install() retourne le CommandResult de pip."""
        executor = _make_executor()
        executor.run.return_value = _result(success=False, stderr="pip error")
        installer = VenvInstaller(executor)

        result = installer.install(Path("/opt/app/venv"), Path("/opt/app/src"))

        assert result.success is False
        assert result.stderr == "pip error"

    def test_recreate_supprime_puis_recree_le_venv(self) -> None:
        """recreate=True : rm -rf puis python3 -m venv avant pip."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=True, stdout="Python 3.11.9"),  # version
            _result(success=True),  # rm -rf
            _result(success=True),  # python3 -m venv
            _result(success=True),  # pip install
        ]
        installer = VenvInstaller(executor)

        installer.install(
            Path("/opt/app/venv"),
            Path("/opt/app/src"),
            recreate=True,
        )

        calls = [c.args[0] for c in executor.run.call_args_list]
        assert calls[0] == ["python3", "--version"]
        assert calls[1] == ["rm", "-rf", "/opt/app/venv"]
        assert calls[2] == ["python3", "-m", "venv", "/opt/app/venv"]
        assert calls[3][0] == "/opt/app/venv/bin/pip"

    def test_recreate_arrete_si_rm_echoue(self) -> None:
        """Si rm -rf échoue en mode recreate, pip n'est pas appelé."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=True, stdout="Python 3.11.9"),
            _result(success=False, stderr="rm error"),
        ]
        installer = VenvInstaller(executor)

        result = installer.install(
            Path("/opt/app/venv"),
            Path("/opt/app/src"),
            recreate=True,
        )

        assert result.success is False
        assert executor.run.call_count == 2

    def test_recreate_arrete_si_creation_venv_echoue(self) -> None:
        """Si python3 -m venv échoue, pip n'est pas appelé."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=True, stdout="Python 3.11.9"),
            _result(success=True),
            _result(success=False, stderr="venv error"),
        ]
        installer = VenvInstaller(executor)

        result = installer.install(
            Path("/opt/app/venv"),
            Path("/opt/app/src"),
            recreate=True,
        )

        assert result.success is False
        assert executor.run.call_count == 3


class TestVenvInstallerRestoreVenv:
    """Tests pour VenvInstaller.restore_venv() (correctif #2).

    La nouvelle séquence ne détruit jamais le venv avant d'avoir
    confirmé la restauration : test -d, puis mv vers un garde-fou,
    puis cp -a du backup, puis rm -rf du garde-fou en cas de succès.
    """

    def test_restaure_avec_succes(self) -> None:
        """test -d, mv garde-fou, cp -a puis rm -rf garde-fou :
        restore_venv retourne True."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=True),  # test -d
            _result(success=True),  # mv venv -> garde-fou
            _result(success=True),  # cp -a backup -> venv
            _result(success=True),  # rm -rf garde-fou
        ]
        installer = VenvInstaller(executor)

        ok = installer.restore_venv(
            Path("/opt/app/venv"),
            Path("/opt/app/venv.bak-20260719"),
        )

        assert ok is True
        calls = [c.args[0] for c in executor.run.call_args_list]
        assert calls[0] == ["test", "-d", "/opt/app/venv"]
        assert calls[1][0] == "mv"
        assert calls[1][1] == "/opt/app/venv"
        assert calls[2] == [
            "cp",
            "-a",
            "/opt/app/venv.bak-20260719",
            "/opt/app/venv",
        ]
        assert calls[3][0] == "rm"

    def test_retourne_false_si_mv_garde_fou_echoue(self) -> None:
        """Le venv existe mais le mv vers le garde-fou échoue :
        retourne False sans jamais toucher au venv (pas de cp)."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=True),  # test -d
            _result(success=False, stderr="mv error"),  # mv échoue
        ]
        installer = VenvInstaller(executor)

        ok = installer.restore_venv(
            Path("/opt/app/venv"),
            Path("/opt/app/venv.bak-20260719"),
        )

        assert ok is False
        assert executor.run.call_count == 2

    def test_cp_echoue_remet_le_garde_fou_et_retourne_false(self) -> None:
        """Le cp -a échoue : le garde-fou est remis à la place du
        venv (rien n'est perdu) et restore_venv retourne False."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=True),  # test -d
            _result(success=True),  # mv venv -> garde-fou
            _result(success=False, stderr="cp error"),  # cp -a
            _result(success=True),  # mv garde-fou -> venv (retour)
        ]
        installer = VenvInstaller(executor)

        ok = installer.restore_venv(
            Path("/opt/app/venv"),
            Path("/opt/app/venv.bak-20260719"),
        )

        assert ok is False
        calls = [c.args[0] for c in executor.run.call_args_list]
        assert len(calls) == 4
        # Le venv d'origine est remis en place (garde-fou -> venv).
        assert calls[3][0] == "mv"
        assert calls[3][2] == "/opt/app/venv"

    def test_cp_et_remise_du_garde_fou_echouent_toutes_deux(self) -> None:
        """cp -a échoue ET la remise en place du garde-fou échoue
        aussi : restore_venv retourne quand même False (double
        échec loggué, ne lève pas d'exception)."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=True),  # test -d
            _result(success=True),  # mv venv -> garde-fou
            _result(success=False, stderr="cp error"),  # cp -a
            _result(success=False, stderr="mv error"),  # remise garde-fou échoue aussi
        ]
        logger = MagicMock(spec=Logger)
        installer = VenvInstaller(executor, logger=logger)

        ok = installer.restore_venv(
            Path("/opt/app/venv"),
            Path("/opt/app/venv.bak-20260719"),
        )

        assert ok is False
        assert logger.log_error.call_count == 2

    def test_venv_absent_copie_directement_sans_garde_fou(self) -> None:
        """Si le venv n'existe pas déjà, aucune étape de garde-fou :
        seul un cp -a est tenté."""
        executor = _make_executor()
        executor.run.side_effect = [
            _result(success=False),  # test -d : absent
            _result(success=True),  # cp -a
        ]
        installer = VenvInstaller(executor)

        ok = installer.restore_venv(
            Path("/opt/app/venv"),
            Path("/opt/app/venv.bak-20260719"),
        )

        assert ok is True
        assert executor.run.call_count == 2


class TestVenvInstallerPruneBackup:
    """Tests pour VenvInstaller.prune_backup()."""

    def test_supprime_le_backup(self) -> None:
        """prune_backup exécute rm -rf sur le chemin du backup."""
        executor = _make_executor()
        executor.run.return_value = _result(success=True)
        installer = VenvInstaller(executor)

        installer.prune_backup(Path("/opt/app/venv.bak-20260719"))

        executor.run.assert_called_once_with(
            ["rm", "-rf", "/opt/app/venv.bak-20260719"]
        )

    def test_best_effort_ne_leve_pas_si_echec(self) -> None:
        """Un échec de suppression du backup ne lève pas d'exception."""
        executor = _make_executor()
        executor.run.return_value = _result(success=False, stderr="rm error")
        logger = MagicMock(spec=Logger)
        installer = VenvInstaller(executor, logger=logger)

        installer.prune_backup(Path("/opt/app/venv.bak-20260719"))

        logger.log_error.assert_called_once()
