"""L'argv de notification bureau de la chaîne face au vrai ``busctl``.

Le défaut de la recette A-06 (``-1`` lu comme une option) avait traversé les
tests unitaires, qui ne contrôlent que l'argv. Ici l'argv de succès est passé
au vrai ``busctl --user``, vers une destination inexistante et dans un
environnement sans bus de session : l'analyse des options précède la connexion,
et aucune notification réelle ne peut partir.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from linuxtools.chain.runtime import BUSCTL, _desktop_argv

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not Path(BUSCTL).exists(),
        reason="busctl absent",
    ),
]

DESTINATION_REELLE = "org.freedesktop.Notifications"
DESTINATION_INEXISTANTE = "org.freedesktop.NoSuchService"


def test_busctl_accepte_l_argv_succes() -> None:
    argv = _desktop_argv("test", "test", "success")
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
