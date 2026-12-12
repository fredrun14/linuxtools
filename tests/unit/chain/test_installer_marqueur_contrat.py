"""Contrat des motifs de marqueur de ``ChainInstaller`` (F17).

Les tests d'installation et de désinstallation simulent ``grep`` sans jamais
l'exécuter : ce test applique les motifs réels (sémantique ligne à ligne de
``grep``) aux contenus réellement rendus, et vérifie que les motifs recopiés
dans les exécuteurs simulés sont ceux du module.
"""

from __future__ import annotations

import re

from linuxtools.chain import installer
from linuxtools.chain.installer import _runtime_source
from tests.unit.chain import test_installer_uninstall as uninstall_tests
from tests.unit.chain.installer_support import make_chain

RUNTIME = "/usr/local/libexec/linuxtools-chain/sauvegarde.py"


def _grep(pattern: str, content: str) -> bool:
    """Vrai si une ligne de ``content`` correspond à ``pattern`` (``grep -q``)."""
    return any(re.search(pattern, line) for line in content.splitlines())


def test_motif_unite_reconnait_chaque_unite_rendue() -> None:
    units = make_chain().units(RUNTIME)

    assert len(units) == 3
    for name, content in units.items():
        assert _grep(installer._UNIT_MARKER_PATTERN, content), name


def test_motif_runtime_reconnait_le_runtime_rendu() -> None:
    assert _grep(installer._RUNTIME_MARKER_PATTERN, _runtime_source())


def test_motifs_ne_reconnaissent_pas_un_marqueur_cite_en_milieu_de_ligne() -> None:
    cite = (
        "Description=autre unité (Description=linuxtools.chain cité)\n"
        "code # linuxtools.chain cité\n"
    )

    assert not _grep(installer._UNIT_MARKER_PATTERN, cite)
    assert not _grep(installer._RUNTIME_MARKER_PATTERN, cite)


def test_motifs_recopies_dans_les_tests_sont_ceux_du_module() -> None:
    assert uninstall_tests.UNIT_MARKER == installer._UNIT_MARKER_PATTERN
    assert uninstall_tests.RUNTIME_MARKER == installer._RUNTIME_MARKER_PATTERN
