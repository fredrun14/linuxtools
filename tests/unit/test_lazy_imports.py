"""Tests de l'import paresseux des noms dépendant de l'extra `http`.

Le blocage de `requests` se fait dans un sous-processus : ainsi
`sys.modules` du processus de test n'est jamais pollué.
"""

import subprocess
import sys

import pytest

# Bloque `requests` : `import requests` lève `ImportError`.
_BLOCAGE = "import sys; sys.modules['requests'] = None\n"


def _executer_sans_requests(
    code: str,
) -> subprocess.CompletedProcess[str]:
    """Exécute `code` dans un sous-processus où `requests` est bloqué."""
    return subprocess.run(  # noqa: S603 - args fixes, sans entrée externe
        [sys.executable, "-c", _BLOCAGE + code],
        capture_output=True,
        text=True,
        check=False,
    )


def test_import_linuxtools_sans_requests_reussit() -> None:
    """`import linuxtools` n'exige pas l'extra `http` (requests)."""
    # Act
    resultat = _executer_sans_requests("import linuxtools")

    # Assert
    assert resultat.returncode == 0, resultat.stderr


@pytest.mark.parametrize(
    "module",
    ["linuxtools.cli", "linuxtools.config", "linuxtools.network"],
)
def test_import_sous_modules_non_reseau_sans_requests_reussit(
    module: str,
) -> None:
    """Les sous-modules sans lien avec le routeur s'importent sans l'extra."""
    # Act
    resultat = _executer_sans_requests(f"import {module}")

    # Assert
    assert resultat.returncode == 0, resultat.stderr


@pytest.mark.parametrize(
    "code",
    [
        "import linuxtools; linuxtools.AsusRouterClient",
        "import linuxtools.network as n; n.AsusRouterScanner",
    ],
)
def test_acces_nom_routeur_sans_requests_leve_import_error(
    code: str,
) -> None:
    """Accéder à un nom routeur sans l'extra lève `ImportError` (Q-02)."""
    # Act
    resultat = _executer_sans_requests(code)

    # Assert
    assert resultat.returncode != 0
    assert "ModuleNotFoundError" in resultat.stderr  # sous-classe d'ImportError
    assert "linuxtools[http]" in resultat.stderr


def test_acces_nom_updates_sans_requests_leve_import_error() -> None:
    """Accéder à `check_for_update` sans l'extra lève `ImportError`."""
    # Act
    resultat = _executer_sans_requests("import linuxtools; linuxtools.check_for_update")

    # Assert
    assert resultat.returncode != 0
    assert "ModuleNotFoundError" in resultat.stderr  # sous-classe d'ImportError
    assert "linuxtools[http]" in resultat.stderr


def test_acces_nom_check_and_notify_update_sans_requests_leve_import_error() -> None:
    """Accéder à `check_and_notify_update` sans l'extra lève `ImportError`."""
    # Act
    resultat = _executer_sans_requests(
        "import linuxtools; linuxtools.check_and_notify_update"
    )

    # Assert
    assert resultat.returncode != 0
    assert "ModuleNotFoundError" in resultat.stderr  # sous-classe d'ImportError
    assert "linuxtools[http]" in resultat.stderr


def test_check_and_notify_update_reexportee_a_la_racine() -> None:
    """`linuxtools.check_and_notify_update` est la fonction de `updates`."""
    # Arrange
    pytest.importorskip("requests")
    import linuxtools
    import linuxtools.updates

    # Act / Assert
    assert (
        linuxtools.check_and_notify_update is linuxtools.updates.check_and_notify_update
    )


@pytest.mark.parametrize("module", ["linuxtools.network.router", "linuxtools.updates"])
def test_import_direct_router_et_updates_sans_requests_leve_import_error(
    module: str,
) -> None:
    """L'import direct de ces modules échoue toujours sans l'extra (Q-02)."""
    # Act
    resultat = _executer_sans_requests(f"import {module}")

    # Assert
    assert resultat.returncode != 0
    assert "ModuleNotFoundError" in resultat.stderr  # sous-classe d'ImportError
    assert "linuxtools[http]" in resultat.stderr


def test_attribut_inconnu_leve_attribute_error() -> None:
    """Un attribut inexistant lève `AttributeError` ; `hasattr` -> False."""
    # Arrange
    import linuxtools

    # Act / Assert
    with pytest.raises(AttributeError, match="n_existe_pas"):
        # l'accès seul doit lever AttributeError, sa valeur est sans objet
        linuxtools.n_existe_pas  # noqa: B018
    assert not hasattr(linuxtools, "n_existe_pas")


def test_tous_les_noms_de_all_resolvent_avec_l_extra() -> None:
    """Avec l'extra, tout nom de `__all__` se résout."""
    # Arrange
    pytest.importorskip("requests")
    import linuxtools

    # Act / Assert
    for nom in linuxtools.__all__:
        assert getattr(linuxtools, nom) is not None, nom


def test_asusrouterclient_reexporte_est_celui_de_webapi() -> None:
    """`linuxtools.AsusRouterClient` est la classe de `linuxtools.webapi`."""
    # Arrange
    pytest.importorskip("requests")
    import linuxtools
    from linuxtools.webapi.apps.asus_router import AsusRouterClient

    # Act / Assert
    assert linuxtools.AsusRouterClient is AsusRouterClient


def test_noms_routeur_declares_dans_all_racine() -> None:
    """Les 6 noms routeur (extra `http`) figurent dans `__all__`."""
    # Arrange
    import linuxtools

    attendus = {
        "AsusRouterClient",
        "AsusRouterDhcpManager",
        "AsusRouterMacFilterManager",
        "AsusRouterScanner",
        "RouterAuthError",
        "RouterConfig",
    }

    # Act / Assert
    assert attendus <= set(linuxtools.__all__)
