"""Tests de la hiérarchie d'exceptions partagée par tous les clients."""

import pytest

from linuxtools.webapi.core.exceptions import (
    ApiError,
    AuthError,
    NotFoundError,
    RateLimitError,
)


def test_apierror_message_et_status_code_par_defaut() -> None:
    """ApiError conserve le message et status_code=None par défaut."""
    exc = ApiError("échec")

    assert str(exc) == "échec"
    assert exc.status_code is None


def test_apierror_conserve_le_status_code_explicite() -> None:
    """ApiError conserve le status_code passé explicitement."""
    exc = ApiError("échec", status_code=503)

    assert exc.status_code == 503


@pytest.mark.parametrize("exception_cls", [AuthError, NotFoundError, RateLimitError])
def test_sous_classe_est_une_apierror(
    exception_cls: type[ApiError],
) -> None:
    """Chaque sous-classe reste attrapable via `except ApiError`."""
    with pytest.raises(ApiError):
        raise exception_cls("échec")


@pytest.mark.parametrize("exception_cls", [AuthError, NotFoundError, RateLimitError])
def test_sous_classe_conserve_message_et_status_code(
    exception_cls: type[ApiError],
) -> None:
    """Chaque sous-classe hérite du contrat message/status_code."""
    exc = exception_cls("échec", status_code=429)

    assert str(exc) == "échec"
    assert exc.status_code == 429


def test_autherror_notfounderror_ratelimiterror_sont_distinctes() -> None:
    """Les 3 sous-classes ne se confondent pas entre elles."""
    assert not issubclass(AuthError, NotFoundError)
    assert not issubclass(AuthError, RateLimitError)
    assert not issubclass(NotFoundError, RateLimitError)
