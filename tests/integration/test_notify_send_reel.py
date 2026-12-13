"""L'argv de DesktopNotifier face au vrai ``notify-send``.

Un titre commençant par ``-`` pouvait être lu par notify-send comme une option.
Ici l'argv réel est passé au vrai ``notify-send`` avec un bus de session
factice : l'analyse des options précède la connexion, et aucune notification
réelle ne peut partir.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from linuxtools.notification import DesktopNotifier, Notification
from tests.unit.test_notification_notifiers import FakeExecutor, _result

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        shutil.which("notify-send") is None,
        reason="notify-send absent",
    ),
]


def test_notify_send_accepte_un_titre_commencant_par_un_tiret() -> None:
    executor = FakeExecutor([_result()])
    DesktopNotifier(app_name="linuxtools", executor=executor).send(
        Notification(title="-zz titre", message="corps")
    )
    argv = executor.calls[0]

    result = subprocess.run(  # noqa: S603 - argv construit, sans shell
        argv,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
        env={
            "LC_ALL": "C",
            "PATH": "/usr/bin:/bin",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent",
        },
    )

    assert "Option inconnue" not in result.stderr
    assert "Unknown option" not in result.stderr
    # Contrôle positif : l'argv a passé l'analyse, l'échec vient du bus.
    assert result.returncode != 0
    assert result.stderr.strip() != ""
