"""Pièces jointes : pool de binaires porté par les vues, lecture et écriture."""

import xml.etree.ElementTree as ET
from typing import Any

import pytest

from linuxtools.keepass._nodes import Group


def test_vue_sans_pool_typeerror(arbre: ET.Element) -> None:
    # Appel non typé : c'est l'exécution, pas mypy, qui doit refuser l'oubli
    construire: Any = Group

    with pytest.raises(TypeError):
        construire(arbre, arbre.findall("Root/Group")[0])
