"""Garde d'import du module keepass : extra `keepass` absent."""

import importlib
import subprocess
import sys

import pytest


def test_import_sans_extra_message_installation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sans pycryptodomex, l'import indique la commande d'installation."""
    # Arrange : `None` dans sys.modules fait échouer l'import de Cryptodome
    monkeypatch.setitem(sys.modules, "Cryptodome", None)
    monkeypatch.delitem(sys.modules, "linuxtools.keepass", raising=False)

    # Act
    with pytest.raises(ModuleNotFoundError) as info:
        importlib.import_module("linuxtools.keepass")

    # Assert
    assert "pip install 'linuxtools[keepass]'" in str(info.value)
    assert info.value.name == "Cryptodome"


def test_import_linuxtools_sans_extra() -> None:
    """`import linuxtools` ne charge pas keepass : seul `linuxtools.keepass` échoue."""
    # Arrange : sous-processus où Cryptodome est introuvable
    code = (
        "import sys; sys.modules['Cryptodome'] = None\n"
        "import linuxtools\n"
        "try:\n"
        "    import linuxtools.keepass\n"
        "except ModuleNotFoundError:\n"
        "    sys.exit(0)\n"
        "sys.exit(1)\n"
    )

    # Act
    resultat = subprocess.run(  # noqa: S603 - interpréteur courant, code constant
        [sys.executable, "-c", code], check=False, capture_output=True
    )

    # Assert
    assert resultat.returncode == 0, resultat.stderr.decode()
