"""Bases jetables et journal espion du client `linuxtools.keepassxc`."""

from collections.abc import Callable
from pathlib import Path

from linuxtools.keepass import Database, KdfAlgorithm, KdfSettings
from linuxtools.keepassxc.client import SCRIPTS_DB_MARKER, KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.logging.base import Logger

# KDF minimale : les tests ne vérifient pas la robustesse de la dérivation
_RAPIDE = KdfSettings(
    algorithm=KdfAlgorithm.ARGON2ID, iterations=1, memory_kib=64, parallelism=1
)
MOT_DE_PASSE = "mdp-sentinelle"
CLE = b"cle-sentinelle"
SECRET_FORGEJO = "secret-forgejo-sentinelle"
SECRET_GITHUB = "secret-github-sentinelle"
SECRET_VIDE = "sans secret"


class JournalEspion(Logger):
    """Journal qui garde tous les messages pour les inspecter."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def log_info(self, message: str) -> None:
        self.messages.append(message)

    def log_warning(self, message: str) -> None:
        self.messages.append(message)

    def log_error(self, message: str) -> None:
        self.messages.append(message)


def _prive(path: Path, contenu: bytes) -> Path:
    """Écrit `contenu` dans `path` en 0600."""
    path.write_bytes(contenu)
    path.chmod(0o600)
    return path


def creer_base(
    dossier: Path,
    *,
    marqueur: bool = True,
    mot_de_passe: bool = True,
    cle: bool = True,
) -> KeePassXCConfig:
    """Crée une base jetable peuplée et rend la configuration qui la désigne.

    La base contient, sous `Scripts`, l'entrée « forgejo token » (tag `forge`) et,
    dans `Scripts/CI`, « github token » (tag `gh`), une entrée « sans secret »
    au mot de passe vide, et une entrée « vieux secret » à la corbeille.

    Args:
        dossier: dossier de test (`tmp_path`).
        marqueur: pose le marqueur dans la description.
        mot_de_passe: la base exige un mot de passe (fichier `password_file`).
        cle: la base exige un fichier-clé.

    Returns:
        La configuration (fichiers 0600 créés dans `dossier`).
    """
    base = Database.create(
        password=MOT_DE_PASSE if mot_de_passe else None,
        keyfile=CLE if cle else None,
        kdf=_RAPIDE,
        logger=JournalEspion(),
    )
    if marqueur:
        base.description = f"base des scripts {SCRIPTS_DB_MARKER}"
    scripts = base.root.add_group("Scripts")
    scripts.add_entry(
        "forgejo token",
        username="fred",
        password=SECRET_FORGEJO,
        custom={"tag": "forge", "service": "ci"},
    )
    scripts.add_group("CI").add_entry(
        "github token", username="fred", password=SECRET_GITHUB, custom={"tag": "gh"}
    )
    scripts.add_entry("sans secret", username="fred", custom={"tag": "vide"})
    scripts.add_entry("vieux secret", password="x", custom={"tag": "archive"}).trash()
    return KeePassXCConfig(
        database=_prive(dossier / "scripts.kdbx", base.to_bytes()),
        key_file=_prive(dossier / "cle.key", CLE) if cle else None,
        password_file=(
            _prive(dossier / "mdp.txt", f"{MOT_DE_PASSE}\n".encode())
            if mot_de_passe
            else None
        ),
    )


def modifier_base(
    config: KeePassXCConfig, modification: Callable[[Database], None]
) -> None:
    """Applique `modification` à la base de `config` puis la réécrit (préparation)."""
    base, _, chemin = KeePassXC(config)._open()
    modification(base)
    chemin.write_bytes(base.to_bytes())


def fichiers(dossier: Path) -> set[str]:
    """Noms des fichiers de `dossier` (détecte un temporaire oublié)."""
    return {p.name for p in dossier.iterdir()}
