"""Restitution d'une clé SSH à l'agent par `ssh-add -` (T2, avenant 9 : A-22, A-23)."""

import errno
import os
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import KeePassXCError
from linuxtools.keepassxc.models import EntryQuery

from .conftest import (
    CLE_OPENSSH,
    MARQUEUR_SSH,
    EspionSpawn,
    ajouter_cle_ssh,
    creer_base,
    faux_askpass,
)

_DEPLOY = EntryQuery(word="deploy")


def _base(dossier: Path, **entree: Any) -> KeePassXCConfig:
    """Base jetable avec l'entrée « deploy » de `ajouter_cle_ssh(**entree)`."""
    config = creer_base(dossier)
    ajouter_cle_ssh(config, **entree)
    return config


@pytest.mark.parametrize("fin", ["", "\n", "\n\n", "\r\n"])
def test_ssh_add_envoie_cle_sur_stdin_avec_un_seul_saut_final(
    tmp_path: Path, fin: str
) -> None:
    spawn = EspionSpawn()
    client = KeePassXC(_base(tmp_path, secret=CLE_OPENSSH + fin), spawn=spawn)

    assert client.ssh_add(_DEPLOY) == 0

    ((argv, options),) = spawn.appels
    assert argv == ["ssh-add", "-"]  # sans -t par défaut
    assert options == {"input": CLE_OPENSSH.encode() + b"\n", "check": False}


def test_ssh_add_avec_t_si_lifetime(tmp_path: Path) -> None:
    spawn = EspionSpawn()

    KeePassXC(_base(tmp_path), spawn=spawn).ssh_add(_DEPLOY, lifetime=60)

    assert spawn.appels[0][0] == ["ssh-add", "-t", "60", "-"]


def test_ssh_add_rend_le_code_de_ssh_add(tmp_path: Path) -> None:
    client = KeePassXC(_base(tmp_path), spawn=EspionSpawn(code=2))

    assert client.ssh_add(_DEPLOY) == 2


def test_ssh_add_127_si_ssh_add_introuvable(tmp_path: Path) -> None:
    spawn = EspionSpawn(echecs={"ssh-add": FileNotFoundError(2, "ssh-add")})

    assert KeePassXC(_base(tmp_path), spawn=spawn).ssh_add(_DEPLOY) == 127


@pytest.mark.parametrize(
    ("secret", "attributs"),
    [
        (CLE_OPENSSH, {}),
        ("mot-de-passe-sentinelle", MARQUEUR_SSH),
        ("ssh-ed25519 AAAAC3Nza-sentinelle fred@poste", MARQUEUR_SSH),
        ("-----BEGIN CERTIFICATE-----\nMIIB-sentinelle\n", MARQUEUR_SSH),
        ("PuTTY-User-Key-File-3: ssh-ed25519\nsentinelle\n", MARQUEUR_SSH),
        ("", MARQUEUR_SSH),
    ],
    ids=["sans_marqueur", "mot_de_passe", "cle_publique", "certificat", "ppk", "vide"],
)
def test_ssh_add_refuse_sans_rien_lancer(
    tmp_path: Path, secret: str, attributs: dict[str, str]
) -> None:
    spawn = EspionSpawn()
    client = KeePassXC(_base(tmp_path, secret=secret, attributs=attributs), spawn=spawn)

    with pytest.raises(KeePassXCError, match="ssh-add refusé") as info:
        client.ssh_add(_DEPLOY)

    assert spawn.appels == []
    assert "sentinelle" not in str(info.value)


@pytest.mark.parametrize("lifetime", [True, 0, -1, "60"])
def test_ssh_add_lifetime_invalide(tmp_path: Path, lifetime: Any) -> None:
    # Base absente : un ValueError prouve le refus avant toute ouverture
    config = KeePassXCConfig(database=tmp_path / "absente.kdbx", key_file=tmp_path)
    spawn = EspionSpawn()

    with pytest.raises(ValueError, match="lifetime"):
        KeePassXC(config, spawn=spawn).ssh_add(_DEPLOY, lifetime=lifetime)

    assert spawn.appels == []


def test_ssh_add_aucun_fichier_temporaire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interdit(*_: object, **__: object) -> None:
        raise AssertionError("fichier temporaire interdit")

    config = _base(tmp_path)
    monkeypatch.setattr(tempfile, "mkstemp", interdit)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", interdit)

    assert KeePassXC(config, spawn=EspionSpawn()).ssh_add(_DEPLOY) == 0


# --- Mode pièce jointe (T9) : clé jointe, phrase = mot de passe, par askpass ---

_PHRASE = "phrase-sentinelle"
_PIECES = {"id_ed25519": CLE_OPENSSH.encode(), "KeeAgent.settings": b"<x/>"}


class LecteurTube(EspionSpawn):
    """Faux `spawn` qui lit, pendant l'appel, le tube hérité par `pass_fds`."""

    def __init__(self) -> None:
        super().__init__()
        self.lu = b""
        self.fin = b"non lu"

    def __call__(
        self, argv: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[Any]:
        fd = kwargs["pass_fds"][0]
        self.lu = os.read(fd, 4096)
        # Non bloquant : écriture encore ouverte → BlockingIOError, pas d'attente
        os.set_blocking(fd, False)
        self.fin = os.read(fd, 1)
        return super().__call__(argv, **kwargs)


def _jointe(
    dossier: Path, phrase: str = _PHRASE, pieces: dict[str, bytes] = _PIECES
) -> KeePassXCConfig:
    """Base jetable dont l'entrée « deploy » porte la clé en pièce jointe."""
    return _base(dossier, secret=phrase, pieces=pieces)


def test_ssh_add_mode_piece_jointe_phrase_dans_le_tube(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    aide = faux_askpass(tmp_path, monkeypatch)
    spawn = LecteurTube()

    assert KeePassXC(_jointe(tmp_path), spawn=spawn).ssh_add(_DEPLOY) == 0

    ((argv, options),) = spawn.appels
    assert argv == ["ssh-add", "-"]
    assert options["input"] == CLE_OPENSSH.encode() + b"\n"
    (fd,) = options["pass_fds"]
    assert options["env"]["LINUXTOOLS_ASKPASS_FD"] == str(fd)
    assert options["env"]["SSH_ASKPASS"] == str(aide)
    assert options["env"]["SSH_ASKPASS_REQUIRE"] == "force"
    assert spawn.lu == _PHRASE.encode()
    assert spawn.fin == b""  # fin de fichier : écriture fermée avant le lancement


def test_ssh_add_mode_piece_jointe_env_sans_phrase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    faux_askpass(tmp_path, monkeypatch)
    spawn = LecteurTube()

    KeePassXC(_jointe(tmp_path), spawn=spawn).ssh_add(_DEPLOY)

    ((argv, options),) = spawn.appels
    ajouts = {k: v for k, v in options["env"].items() if os.environ.get(k) != v}
    assert set(ajouts) == {
        "SSH_ASKPASS",
        "SSH_ASKPASS_REQUIRE",
        "LINUXTOOLS_ASKPASS_FD",
    }
    assert all("sentinelle" not in texte for texte in [*argv, *ajouts.values()])


def test_ssh_add_mode_piece_jointe_phrase_1024_octets_refus_sans_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    faux_askpass(tmp_path, monkeypatch)
    spawn = LecteurTube()
    # OpenSSH (readpass.c) lit au plus 1023 octets de l'aide : 1024 tronquerait
    client = KeePassXC(_jointe(tmp_path, phrase="é" * 512), spawn=spawn)

    with pytest.raises(KeePassXCError, match="1023 octets"):
        client.ssh_add(_DEPLOY)

    assert spawn.appels == []
    # 1023 octets exactement : acceptés
    (tmp_path / "b").mkdir()
    phrase = "é" * 511 + "x"
    KeePassXC(_jointe(tmp_path / "b", phrase=phrase), spawn=spawn).ssh_add(_DEPLOY)
    assert spawn.lu == phrase.encode()


def _sans_aide(aide: Path) -> None:
    aide.unlink()


def _aide_non_executable(aide: Path) -> None:
    aide.chmod(0o600)


def _aide_dossier(aide: Path) -> None:
    aide.unlink()
    aide.mkdir()


@pytest.mark.parametrize("abimer", [_sans_aide, _aide_non_executable, _aide_dossier])
def test_ssh_add_mode_piece_jointe_aide_absente_refus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, abimer: Callable[[Path], None]
) -> None:
    abimer(faux_askpass(tmp_path, monkeypatch))
    spawn = LecteurTube()

    with pytest.raises(KeePassXCError, match="aide askpass"):
        KeePassXC(_jointe(tmp_path), spawn=spawn).ssh_add(_DEPLOY)

    assert spawn.appels == []


def test_ssh_add_mode_piece_jointe_plus_d_une_piece_jointe_refus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    faux_askpass(tmp_path, monkeypatch)
    spawn = LecteurTube()
    pieces = {**_PIECES, "id_rsa": CLE_OPENSSH.encode()}

    with pytest.raises(KeePassXCError, match=r"hors KeeAgent\.settings") as info:
        KeePassXC(_jointe(tmp_path, pieces=pieces), spawn=spawn).ssh_add(_DEPLOY)

    assert spawn.appels == []
    assert "sentinelle" not in str(info.value)


def test_ssh_add_tube_ferme_apres_exception_de_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    faux_askpass(tmp_path, monkeypatch)
    descripteurs: list[int] = []

    def echoue(_argv: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        descripteurs.extend(options["pass_fds"])
        raise PermissionError(13, "ssh-add")

    with pytest.raises(PermissionError):
        KeePassXC(_jointe(tmp_path), spawn=echoue).ssh_add(_DEPLOY)

    with pytest.raises(OSError, match="Bad file descriptor") as info:
        os.fstat(descripteurs[0])
    assert info.value.errno == errno.EBADF


@pytest.mark.parametrize(
    ("piece", "attributs"),
    [
        (CLE_OPENSSH.encode(), {}),
        (b"ssh-ed25519 AAAAC3Nza-sentinelle fred@poste", MARQUEUR_SSH),
        (b"-----BEGIN CERTIFICATE-----\nMIIB-sentinelle\n", MARQUEUR_SSH),
        (b"PuTTY-User-Key-File-3: ssh-ed25519\nsentinelle\n", MARQUEUR_SSH),
        (b"", MARQUEUR_SSH),
    ],
    ids=["sans_marqueur", "cle_publique", "certificat", "ppk", "vide"],
)
def test_ssh_add_mode_piece_jointe_refuse_sans_rien_lancer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    piece: bytes,
    attributs: dict[str, str],
) -> None:
    faux_askpass(tmp_path, monkeypatch)
    spawn = LecteurTube()
    config = _base(
        tmp_path, secret=_PHRASE, attributs=attributs, pieces={"id_ed25519": piece}
    )

    with pytest.raises(KeePassXCError, match=r"hors KeeAgent\.settings") as info:
        KeePassXC(config, spawn=spawn).ssh_add(_DEPLOY)

    assert spawn.appels == []
    assert "sentinelle" not in str(info.value)
