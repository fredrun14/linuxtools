"""Helpers de test partagés des tests de `linuxtools.webapi`."""

from collections.abc import Callable
from unittest.mock import Mock

import pytest
import requests

ResponseFactory = Callable[..., Mock]


class FalsySession(requests.Session):
    """Session `requests` réelle mais faussement falsy (finding F44).

    Un vrai `requests.Session` n'est jamais falsy (pas de
    `__bool__`/`__len__` définis) — cette classe simule le seul cas
    où `session or requests.Session()` diffère de `session is not
    None` : une session injectée par l'appelant, mais évaluée
    fausse par Python.
    """

    def __bool__(self) -> bool:
        """Force l'évaluation booléenne à False malgré une session valide."""
        return False


def assert_aucun_secret(caplog: pytest.LogCaptureFixture, *interdits: str) -> None:
    """Vérifie qu'aucune valeur sensible n'apparaît dans les logs capturés.

    Args:
        caplog: Fixture pytest de capture des logs.
        *interdits: Valeurs qui ne doivent apparaître dans aucun
            message journalisé (mot de passe, token, MAC...).

    Raises:
        AssertionError: Si aucun log n'a été capturé (le test n'aurait
            alors plus rien à verrouiller) ou si une valeur interdite
            apparaît.
    """
    assert caplog.records, "aucun log capturé : le test ne verrouille rien"
    texte = "\n".join(record.getMessage() for record in caplog.records)
    for valeur in interdits:
        assert valeur not in texte
