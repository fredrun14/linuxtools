"""Module ``pki`` face aux vraies autorités publiques de la machine."""

import warnings

import pytest

from linuxtools.pki import Authority
from linuxtools.pki.certificate import PUBLIC_BUNDLES

pytestmark = pytest.mark.integration


def test_public_charge_les_autorites_de_la_machine() -> None:
    # Arrange
    assert any(path.is_file() for path in PUBLIC_BUNDLES)

    # Act : toute alerte devient une erreur
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        autorite = Authority.public()

    # Assert
    assert len(autorite.roots) > 10
