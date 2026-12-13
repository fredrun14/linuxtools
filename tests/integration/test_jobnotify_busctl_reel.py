"""L'argv de notification de jobnotify face au vrai ``busctl``.

Un résumé commençant par ``-`` pouvait être lu par busctl comme une option. Ici
l'argv réel de ``_notify_command`` est passé au vrai ``busctl --user``, vers une
destination inexistante et dans un environnement sans bus de session :
l'analyse des options précède la connexion, et aucune notification réelle ne
peut partir.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from linuxtools.jobnotify.runtime import BUSCTL, _notify_command
from tests.unit.jobnotify.runtime_support import FakeRunner, Recorder, make_ctx

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not Path(BUSCTL).exists(),
        reason="busctl absent",
    ),
]

DESTINATION_REELLE = "org.freedesktop.Notifications"
DESTINATION_INEXISTANTE = "org.freedesktop.NoSuchService"


def test_busctl_accepte_un_resume_commencant_par_un_tiret(tmp_path: Path) -> None:
    ctx = make_ctx(FakeRunner(lambda argv: (0, "")), tmp_path, Recorder())
    argv = _notify_command(ctx, 0, "-1 résumé", "corps", "1")
    # Destination factice : aucune notification réelle ne peut partir.
    argv[argv.index(DESTINATION_REELLE)] = DESTINATION_INEXISTANTE

    # Environnement vide (hors langue) : pas de bus de session, erreur stable.
    result = subprocess.run(  # noqa: S603 - argv construit, sans shell
        argv,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
        env={"LC_ALL": "C"},
    )

    assert "unrecognized option" not in result.stderr
    # Contrôle positif : l'argv a passé l'analyse, l'échec vient du bus.
    assert any(
        marque in result.stderr
        for marque in ("Failed to set bus address", "not activatable", "Call failed")
    )
