"""Dépôt de ``pki`` face à de vrais processus : arrêt brutal, concurrence, compte."""

import os
import pwd
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from linuxtools.pki import Slot

pytestmark = pytest.mark.integration

MOI = pwd.getpwuid(os.geteuid()).pw_name
CLE = b"-----BEGIN PRIVATE KEY-----\nnouvelle\n-----END PRIVATE KEY-----\n"
CHAINE = b"-----BEGIN CERTIFICATE-----\nneuf\n-----END CERTIFICATE-----\n"
ANCIENNE = b"ancienne paire\n"
ARRET = 17
OCCUPE = 3
DELAI = 30

# Processus qui s'arrête net, sans aucun nettoyage, au n-ième appel d'une étape.
_TUE = f"""
import os, sys
from pathlib import Path
from linuxtools.pki import Slot, deposit

chemin, compte, nom_module, nom, rang, quand = sys.argv[1:]
module = {{"os": os, "Path": Path, "deposit": deposit}}[nom_module]
reel = getattr(module, nom)
vus = 0

def appel(*args, **kwargs):
    global vus
    vus += 1
    if vus != int(rang):
        return reel(*args, **kwargs)
    if quand == "apres":
        reel(*args, **kwargs)
    os._exit({ARRET})

setattr(module, nom, appel)
with Slot.open(Path(chemin), compte) as slot:
    slot.replace({CLE!r}, {CHAINE!r})
"""

# Processus qui tient l'emplacement jusqu'à ce qu'on lui dise de déposer.
_TIENT = f"""
import sys
from pathlib import Path
from linuxtools.pki import Slot, SlotBusyError

try:
    with Slot.open(Path(sys.argv[1]), sys.argv[2]) as slot:
        print("ouvert", flush=True)
        sys.stdin.readline()
        slot.replace(sys.argv[3].encode(), {CHAINE!r})
except SlotBusyError:
    sys.exit({OCCUPE})
"""


@pytest.fixture
def dossier(tmp_path: Path) -> Path:
    """Dossier protégé, avec une ancienne paire en place."""
    chemin = tmp_path / "composant"
    chemin.mkdir()
    chemin.chmod(0o755)
    (chemin / "paire.pem").write_bytes(ANCIENNE)
    return chemin


def _python(code: str, *args: str) -> list[str]:
    return [sys.executable, "-c", code, *args]


# Rangs : os.fsync 1 et 2 dans l'écriture, 3 sur le fichier, 4 sur le dossier ;
# Path.replace 1 dans l'écriture, 2 vers l'emplacement.
@pytest.mark.parametrize("quand", ["avant", "apres"])
@pytest.mark.parametrize(
    ("module", "nom", "rang"),
    [
        ("deposit", "write_bytes_atomic", 1),
        ("os", "fsync", 1),
        ("Path", "replace", 1),
        ("os", "fsync", 2),
        ("os", "fchown", 1),
        ("os", "fsync", 3),
        ("Path", "replace", 2),
        ("os", "fsync", 4),
    ],
)
def test_processus_tue_laisse_une_paire_entiere(
    dossier: Path, module: str, nom: str, rang: int, quand: str
) -> None:
    """Paire entière, verrou libre, et le dépôt suivant efface le reste (A-17)."""
    chemin = dossier / "paire.pem"
    # La nouvelle paire est en place à partir du remplacement vers l'emplacement.
    deja_pose = (nom, rang, quand) == ("replace", 2, "apres") or (nom, rang) == (
        "fsync",
        4,
    )

    mort = subprocess.run(  # noqa: S603 - interpréteur courant, code constant
        _python(_TUE, str(chemin), MOI, module, nom, str(rang), quand),
        check=False,
        capture_output=True,
        timeout=DELAI,
    )

    assert mort.returncode == ARRET, mort.stderr.decode()
    assert chemin.read_bytes() == (CLE + CHAINE if deja_pose else ANCIENNE)
    assert (dossier / ".paire.pem.work").is_dir()
    with Slot.open(chemin, MOI) as slot:
        slot.replace(b"suivante", CHAINE)
    assert chemin.read_bytes() == b"suivante\n" + CHAINE
    assert list(dossier.iterdir()) == [chemin]


def test_deux_processus_un_seul_agit(dossier: Path) -> None:
    """Le second est refusé tant que le premier tient l'emplacement (A-21)."""
    chemin = dossier / "paire.pem"
    premier = subprocess.Popen(  # noqa: S603 - interpréteur courant, code constant
        _python(_TIENT, str(chemin), MOI, "premier"),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert premier.stdout is not None
        assert premier.stdout.readline() == b"ouvert\n"

        second = subprocess.run(  # noqa: S603 - interpréteur courant, code constant
            _python(_TIENT, str(chemin), MOI, "second"),
            input=b"\n",
            check=False,
            capture_output=True,
            timeout=DELAI,
        )

        assert second.returncode == OCCUPE, second.stderr.decode()
        assert chemin.read_bytes() == ANCIENNE
        _, erreurs = premier.communicate(b"\n", timeout=DELAI)
        assert premier.returncode == 0, erreurs.decode()
        assert chemin.read_bytes() == b"premier\n" + CHAINE
    finally:
        if premier.poll() is None:
            premier.kill()
            premier.communicate()


@pytest.mark.skipif(os.geteuid() != 0, reason="seul root donne un fichier")
def test_replace_vers_un_autre_compte(dossier: Path) -> None:
    """Le fichier déposé par root appartient au compte du service (A-18)."""
    chemin = dossier / "paire.pem"
    service = pwd.getpwnam("nobody")

    with Slot.open(chemin, "nobody") as slot:
        slot.replace(CLE, CHAINE)

    info = chemin.stat()
    assert (info.st_uid, info.st_gid) == (service.pw_uid, service.pw_gid)
    assert stat.S_IMODE(info.st_mode) == 0o600
