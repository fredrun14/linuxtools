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
    message = str(info.value)
    assert "extra « keepass »" in message
    assert "pip install 'linuxtools[keepass]'" in message
    assert (
        'uv tool install --force "linuxtools[keepass] @ '
        'git+https://git.ricfasohel.fr/fred/linuxtools.git@vX.Y.Z"'
    ) in message
    assert info.value.name == "Cryptodome"


@pytest.mark.parametrize("absent", ["argon2", "Cryptodome"])
def test_import_garde_dependance_externe_absente(
    monkeypatch: pytest.MonkeyPatch, absent: str
) -> None:
    monkeypatch.setitem(sys.modules, absent, None)
    monkeypatch.delitem(sys.modules, "linuxtools.keepass", raising=False)

    with pytest.raises(ModuleNotFoundError, match="pip install"):
        importlib.import_module("linuxtools.keepass")


def test_import_module_interne_absent_pas_masque_par_la_garde(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un import interne en échec garde son erreur : pas de message d'installation."""
    # Arrange : le module interne est introuvable, les dépendances sont présentes
    monkeypatch.setitem(sys.modules, "linuxtools.keepass.database", None)
    monkeypatch.delitem(sys.modules, "linuxtools.keepass", raising=False)

    # Act
    with pytest.raises(ModuleNotFoundError) as info:
        importlib.import_module("linuxtools.keepass")

    # Assert
    assert "pip install" not in str(info.value)
    assert info.value.name == "linuxtools.keepass.database"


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
