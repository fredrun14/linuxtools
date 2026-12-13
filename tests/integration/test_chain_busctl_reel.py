"""L'argv de notification bureau de la chaîne face au vrai ``busctl``.

Le défaut de la recette A-06 (``-1`` lu comme une option) avait traversé les
tests unitaires, qui ne contrôlent que l'argv. Ici l'argv de succès est passé
au vrai ``busctl --user``, vers une destination inexistante : l'analyse des
options précède l'appel D-Bus, et aucune notification réelle ne part.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from linuxtools.chain.runtime import BUSCTL, _desktop_argv

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not Path(BUSCTL).exists() or not os.environ.get("XDG_RUNTIME_DIR"),
        reason="busctl ou XDG_RUNTIME_DIR absent",
    ),
]

DESTINATION_REELLE = "org.freedesktop.Notifications"
DESTINATION_INEXISTANTE = "org.freedesktop.NoSuchService"


def test_busctl_accepte_l_argv_succes() -> None:
    argv = _desktop_argv("test", "test", "success")
    # Destination factice : aucune notification réelle ne peut partir.
    argv[argv.index(DESTINATION_REELLE)] = DESTINATION_INEXISTANTE

    result = subprocess.run(  # noqa: S603 - argv construit, sans shell
        argv,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )

    assert "unrecognized option" not in result.stderr
