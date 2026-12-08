"""Fixtures partagées pour les tests de `linuxtools.webapi`."""

from typing import Any
from unittest.mock import Mock

import pytest

from tests.unit.webapi.helpers import ResponseFactory


@pytest.fixture
def make_response() -> ResponseFactory:
    """Fournit une fabrique de fausses réponses requests.

    Returns:
        Fonction (status_code, json_data, headers) -> Mock imitant
        requests.Response.
    """

    # json_data imite le corps JSON d'une réponse HTTP mockée : sa forme
    # n'est pas fixée (dict, liste, None...), même famille que les `Any`
    # de src/linuxtools/webapi/core/client.py.
    def _make(
        status_code: int = 200,
        json_data: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Mock:
        response = Mock()
        response.status_code = status_code
        response.headers = headers or {}
        response.content = b"" if json_data is None else b"{}"
        response.json.return_value = json_data
        return response

    return _make
