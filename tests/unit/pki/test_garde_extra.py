"""Garde d'import du module pki : extra `pki` absent."""

import importlib
import subprocess
import sys

import pytest


def test_import_sans_extra_message_installation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sans cryptography, l'import indique la commande d'installation."""
    # Arrange : `None` dans sys.modules fait échouer l'import de cryptography
    monkeypatch.setitem(sys.modules, "cryptography", None)
    monkeypatch.delitem(sys.modules, "linuxtools.pki", raising=False)

    # Act
    with pytest.raises(ModuleNotFoundError) as info:
        importlib.import_module("linuxtools.pki")

    # Assert
    message = str(info.value)
    assert "extra « pki »" in message
    assert "pip install 'linuxtools[pki]'" in message
    assert (
        'uv tool install "linuxtools[pki] @ '
        'git+https://git.ricfasohel.fr/fred/linuxtools.git@vX.Y.Z"'
    ) in message
    assert info.value.name == "cryptography"


def test_import_module_interne_absent_pas_masque_par_la_garde(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un import interne en échec garde son erreur : pas de message d'installation."""
    # Arrange : le module interne est introuvable, la dépendance est présente
    monkeypatch.setitem(sys.modules, "linuxtools.pki.exceptions", None)
    monkeypatch.delitem(sys.modules, "linuxtools.pki", raising=False)

    # Act
    with pytest.raises(ModuleNotFoundError) as info:
        importlib.import_module("linuxtools.pki")

    # Assert
    assert "pip install" not in str(info.value)
    assert info.value.name == "linuxtools.pki.exceptions"


def test_import_linuxtools_sans_extra() -> None:
    """`import linuxtools` ne charge pas pki : seul `linuxtools.pki` échoue."""
    # Arrange : sous-processus où cryptography est introuvable
    code = (
        "import sys; sys.modules['cryptography'] = None\n"
        "import linuxtools\n"
        "try:\n"
        "    import linuxtools.pki\n"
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


def test_import_expose_l_api_publique() -> None:
    """`__all__` liste exactement l'API publique, écrite ici à la main."""
    # Arrange
    attendu = [
        "Authority",
        "AuthorityError",
        "Cause",
        "ConfigError",
        "Expected",
        "FetchError",
        "Outcome",
        "Pair",
        "PkiConfig",
        "PkiError",
        "Refusal",
        "Slot",
        "SlotBusyError",
        "SlotError",
        "Status",
        "StepCa",
        "StepError",
        "Token",
        "TokenError",
        "Usage",
        "Verdict",
        "check",
        "enroll",
        "fetch_presented",
        "load_config",
        "renew",
    ]

    # Act
    module = importlib.import_module("linuxtools.pki")

    # Assert
    assert sorted(module.__all__) == attendu
    assert all(hasattr(module, nom) for nom in attendu)
