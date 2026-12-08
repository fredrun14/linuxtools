"""Tests de la garde d'import de `linuxtools.webapi` (extra `http`)."""

import importlib
import subprocess
import sys

import pytest


def test_import_webapi_sans_requests_leve_avec_commande_installation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sans `requests`, l'import indique la commande d'installation de l'extra."""
    # Arrange : `None` dans sys.modules fait échouer l'import de `requests`
    monkeypatch.setitem(sys.modules, "requests", None)
    monkeypatch.delitem(sys.modules, "linuxtools.webapi", raising=False)

    # Act
    with pytest.raises(ModuleNotFoundError) as info:
        importlib.import_module("linuxtools.webapi")

    # Assert
    assert "linuxtools[http]" in str(info.value)
    assert info.value.name == "requests"


def test_import_webapi_avec_requests_reussit() -> None:
    """Avec `requests` présent, l'import du paquet réussit (sous-processus)."""
    # Act
    resultat = subprocess.run(
        [sys.executable, "-c", "import linuxtools.webapi"],
        capture_output=True,
        text=True,
        check=False,
    )

    # Assert
    assert resultat.returncode == 0, resultat.stderr
