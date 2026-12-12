"""Un vrai service systemd lit son secret via la chaîne de credentials (A-01)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# Secret factice : jamais de secret réel dans un test
_SECRET = "secret-factice-de-test"
_SRC = Path(__file__).resolve().parents[2] / "src"

# Exécuté dans le service : valeur lue, puis nom de la source
_SNIPPET = (
    "from linuxtools.credentials import CredentialChain\n"
    "chain = CredentialChain.default()\n"
    "print(chain.get('x', 'BORG_PASSPHRASE'))\n"
    "print(chain.get_with_source('x', 'BORG_PASSPHRASE').source)\n"
)


def _manager_utilisable() -> bool:
    """Vrai si ``systemd-run --user`` peut lancer un service transitoire.

    Dans un conteneur de CI sans session systemd, le bus utilisateur est
    absent et la commande échoue avant de lancer quoi que ce soit.
    """
    systemd_run = shutil.which("systemd-run")
    if systemd_run is None:
        return False
    completed = subprocess.run(  # noqa: S603 - argv fixe
        [
            systemd_run,
            "--user",
            "--wait",
            "--pipe",
            "--collect",
            "/usr/bin/true",
        ],
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    return completed.returncode == 0


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not _manager_utilisable(),
        reason="systemd-run absent ou sans gestionnaire systemd --user utilisable",
    ),
]


def test_service_systemd_lit_le_secret_via_la_chaine(tmp_path: Path) -> None:
    # Arrange : secret factice déposé en 0600, livré par LoadCredential=
    secret_file = tmp_path / "borg_passphrase"
    secret_file.write_text(_SECRET, encoding="utf-8")
    secret_file.chmod(0o600)
    systemd_run = shutil.which("systemd-run")
    assert systemd_run is not None

    # Act : le service reçoit $CREDENTIALS_DIRECTORY de systemd
    completed = subprocess.run(  # noqa: S603 - argv fixe, secret factice, sans shell
        [
            systemd_run,
            "--user",
            "--wait",
            "--pipe",
            "--collect",
            "-p",
            f"LoadCredential=borg_passphrase:{secret_file}",
            "-E",
            f"PYTHONPATH={_SRC}",
            sys.executable,
            "-c",
            _SNIPPET,
        ],
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )

    # Assert : valeur lue par la chaîne, source = systemd-creds
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == [_SECRET, "systemd-creds"]
