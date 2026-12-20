"""Bases jetables et journal espion du client `linuxtools.keepassxc`."""

import base64
import io
import secrets
import subprocess
import sysconfig
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from linuxtools.keepass import Database, KdfAlgorithm, KdfSettings
from linuxtools.keepassxc import client as client_module
from linuxtools.keepassxc.client import (
    SCRIPTS_DB_MARKER,
    SSH_KEY_ATTRIBUTE,
    SSH_KEY_KIND,
    KeePassXC,
)
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.models import EntryQuery, NewEntry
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
# Fausses clés privées SSH (en-tête réel, corps factice), sans saut final
CLE_OPENSSH = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "b3BlbnNzaC1rZXktdjEAAAAA-cle-openssh-sentinelle\n"
    "AAAAC3NzaC1lZDI1NTE5AAAA\n"
    "-----END OPENSSH PRIVATE KEY-----"
)
CLE_PEM = (
    "-----BEGIN RSA PRIVATE KEY-----\n"
    "MIIEowIBAAKCAQEA-cle-pem-sentinelle\n"
    "-----END RSA PRIVATE KEY-----"
)
MARQUEUR_SSH = {SSH_KEY_ATTRIBUTE: SSH_KEY_KIND}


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


def ajouter_cle_ssh(
    config: KeePassXCConfig,
    secret: str = CLE_OPENSSH,
    attributs: dict[str, str] = MARQUEUR_SSH,
    pieces: Mapping[str, bytes] | None = None,
) -> None:
    """Ajoute à la base l'entrée « deploy » portant `secret`, `attributs`, `pieces`."""

    def ajouter(base: Database) -> None:
        base.root.add_entry(
            "deploy", password=secret, custom=attributs, attachments=pieces or {}
        )

    modifier_base(config, ajouter)


def faux_askpass(dossier: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pose une aide askpass exécutable dans `dossier/bin`, vu comme `scripts`."""
    scripts = dossier / "bin"
    scripts.mkdir()
    aide = scripts / "linuxtools-keepassxc-askpass"
    aide.touch(mode=0o700)
    monkeypatch.setattr(sysconfig, "get_path", lambda _nom: str(scripts))
    return aide


def fichiers(dossier: Path) -> set[str]:
    """Noms des fichiers de `dossier` (détecte un temporaire oublié)."""
    return {p.name for p in dossier.iterdir()}


class EspionSpawn:
    """Faux `spawn` : garde argv et options ; `wl-paste` rend le secret copié.

    `code` est le code de retour des commandes ; `echecs` associe à une commande
    (`argv[0]`, ou « wl-copy --clear ») l'exception qu'elle doit lever.
    """

    def __init__(
        self, code: int = 0, echecs: dict[str, Exception] | None = None
    ) -> None:
        self.code = code
        self.echecs = echecs or {}
        self.appels: list[tuple[list[str], dict[str, Any]]] = []
        self.copie = b""

    def __call__(
        self, argv: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[Any]:
        self.appels.append((argv, kwargs))
        cle = " ".join(argv[:2]) if "--clear" in argv else argv[0]
        if cle in self.echecs:
            raise self.echecs[cle]
        if argv[0] == "wl-copy" and "--clear" not in argv:
            self.copie = kwargs["input"]
        if argv[0] == "wl-paste":
            return subprocess.CompletedProcess(argv, 0, stdout=self.copie)
        return subprocess.CompletedProcess(argv, self.code)


class FauxStdin:
    """Entrée standard de remplacement (octets UTF-8, terminal ou non)."""

    def __init__(self, contenu: bytes = b"", *, terminal: bool = False) -> None:
        self.buffer = io.BytesIO(contenu)
        self._terminal = terminal

    def isatty(self) -> bool:
        return self._terminal


def ecrire_toml(
    racine: Path, monkeypatch: pytest.MonkeyPatch, config: KeePassXCConfig
) -> None:
    """Pose le TOML de `config` sous un XDG_CONFIG_HOME jetable."""
    lignes = [f'database = "{config.database}"']
    if config.key_file is not None:
        lignes.append(f'key_file = "{config.key_file}"')
    if config.password_file is not None:
        lignes.append(f'password_file = "{config.password_file}"')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(racine / "cfg"))
    fichier = racine / "cfg" / "keepassxc-tools" / "keepassxc.toml"
    fichier.parent.mkdir(parents=True)
    fichier.write_text("\n".join(lignes) + "\n", encoding="utf-8")


@pytest.fixture
def secrets_generes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Espionne la génération : formes (brut, hex, base64) de chaque valeur tirée."""
    valeurs: list[str] = []
    token_reel = secrets.token_bytes
    mot_de_passe_reel = client_module._generate_password

    def token_espion(nbytes: int | None = None) -> bytes:
        octets = token_reel(nbytes)
        valeurs.extend(
            [octets.decode("latin-1"), octets.hex(), base64.b64encode(octets).decode()]
        )
        return octets

    def mot_de_passe_espion(length: int) -> str:
        valeur = mot_de_passe_reel(length)
        valeurs.append(valeur)
        return valeur

    monkeypatch.setattr(secrets, "token_bytes", token_espion)
    monkeypatch.setattr(client_module, "_generate_password", mot_de_passe_espion)
    return valeurs


def ouvrir_par_api_publique(config: KeePassXCConfig) -> str:
    """Ouvre la base par `mkdir`, `add` puis `get_secret` ; rend le secret relu."""
    client = KeePassXC(config)
    client.mkdir(("Scripts",))
    entree = NewEntry(
        folder=("Scripts",), label="sonde", username="u", secret="secret-de-sonde"
    )
    client.add(entree)
    return client.get_secret(EntryQuery(word="sonde"))
