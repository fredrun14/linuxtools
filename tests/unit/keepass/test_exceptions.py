"""Hiérarchie des exceptions du module keepass."""

import pytest

from linuxtools.errors.exceptions import ApplicationError
from linuxtools.keepass.exceptions import (
    CorruptedDatabaseError,
    CredentialsError,
    KeePassError,
    UnsupportedFormatError,
)


@pytest.mark.parametrize(
    "erreur", [CredentialsError, CorruptedDatabaseError, UnsupportedFormatError]
)
def test_hierarchie_exceptions(erreur: type[KeePassError]) -> None:
    """Chaque erreur dérive de KeePassError, elle-même une ApplicationError."""
    # Arrange / Act / Assert
    assert issubclass(erreur, KeePassError)
    assert issubclass(KeePassError, ApplicationError)
