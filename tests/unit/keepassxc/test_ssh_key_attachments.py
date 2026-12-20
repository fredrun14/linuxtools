"""Clé SSH en pièce jointe, format de l'agent KeePassXC (T8, avenant 9 : F-33)."""

import os
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

import pytest

from linuxtools.keepassxc.cli import main
from linuxtools.keepassxc.client import KeePassXC, ssh_key_attachments
from linuxtools.keepassxc.exceptions import KeePassXCError
from linuxtools.logging.stderr_logger import StderrLogger

from .conftest import CLE_OPENSSH, MARQUEUR_SSH, FauxStdin, _prive, creer_base

# Pièce jointe lue par l'agent SSH de KeePassXC (KeeAgentSettings.cpp, C8)
_REGLAGES = "KeeAgent.settings"


def _cle(dossier: Path, nom: str = "id_ed25519") -> Path:
    """Fichier de clé privée 0600 dans `dossier`."""
    return _prive(dossier / nom, CLE_OPENSSH.encode() + b"\n")


def _elements(element: ET.Element) -> list[tuple[str, str | None]]:
    """Enfants (balise, texte) de `element`, dans l'ordre."""
    return [(enfant.tag, enfant.text) for enfant in element]


def test_ssh_key_attachments_xml_c8(tmp_path: Path) -> None:
    pieces = ssh_key_attachments(_cle(tmp_path))

    assert list(pieces) == ["id_ed25519", _REGLAGES]
    assert pieces["id_ed25519"] == CLE_OPENSSH.encode() + b"\n"
    xml = pieces[_REGLAGES]
    assert b'xmlns:xsd="http://www.w3.org/2001/XMLSchema"' in xml
    assert b'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"' in xml
    racine = ET.fromstring(xml)  # noqa: S314 - XML produit par le code testé
    assert racine.tag == "EntrySettings"
    assert _elements(racine) == [
        ("AllowUseOfSshKey", "true"),
        ("AddAtDatabaseOpen", "false"),
        ("RemoveAtDatabaseClose", "true"),
        ("UseConfirmConstraintWhenAdding", "false"),
        ("UseLifetimeConstraintWhenAdding", "false"),
        ("LifetimeConstraintDuration", "600"),
        ("Location", None),
    ]
    location = racine.find("Location")
    assert location is not None
    assert _elements(location) == [
        ("SelectedType", "attachment"),
        ("AttachmentName", "id_ed25519"),
        ("SaveAttachmentToTempFile", "false"),
        ("FileName", None),
    ]


def test_ssh_key_attachments_nom_avec_caracteres_xml(tmp_path: Path) -> None:
    nom = 'id<&"cle>'

    xml = ssh_key_attachments(_cle(tmp_path, nom))[_REGLAGES]

    racine = ET.fromstring(xml)  # noqa: S314 - XML produit par le code testé
    assert racine.findtext("Location/AttachmentName") == nom


def test_ssh_key_attachments_refuse_nom_des_reglages(tmp_path: Path) -> None:
    # La clé écraserait les réglages de l'agent dans le dictionnaire rendu
    with pytest.raises(KeePassXCError, match=r"nom réservé"):
        ssh_key_attachments(_cle(tmp_path, _REGLAGES))


def test_add_attach_key_pose_marqueur_et_pieces_jointes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = creer_base(tmp_path)
    cle = _cle(tmp_path)
    monkeypatch.setattr(sys, "stdin", FauxStdin(b"phrase-sentinelle\n"))
    client = KeePassXC(config, StderrLogger())

    code = main(["add", "deploy", "--user", "fred", "--attach-key", str(cle)], client)

    assert code == 0
    base, _, _ = client._open()
    [entree] = base.root.find_entries(title="deploy")
    assert entree.password == "phrase-sentinelle"
    assert entree.custom_properties == MARQUEUR_SSH
    assert entree.attachments == ssh_key_attachments(cle)


def _lien(dossier: Path) -> Path:
    lien = dossier / "lien"
    lien.symlink_to(_cle(dossier))
    return lien


def _fifo(dossier: Path) -> Path:
    fifo = dossier / "fifo"
    os.mkfifo(fifo, 0o600)
    return fifo


def _ouvert(dossier: Path) -> Path:
    cle = _cle(dossier)
    cle.chmod(0o644)
    return cle


def _non_cle(dossier: Path) -> Path:
    return _prive(dossier / "id.pub", b"ssh-ed25519 AAAAC3Nza-sentinelle fred@poste\n")


@pytest.mark.parametrize(
    "fichier",
    [
        pytest.param(_lien, id="refuse_lien"),
        pytest.param(_fifo, id="refuse_fifo"),
        pytest.param(_ouvert, id="refuse_mode_0644"),
        pytest.param(_non_cle, id="refuse_contenu_non_cle"),
    ],
)
def test_add_attach_key_refuse_sans_rien_inscrire(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fichier: Callable[[Path], Path],
) -> None:
    config = creer_base(tmp_path)
    avant = config.database.read_bytes()
    stdin = FauxStdin(b"phrase-sentinelle\n")
    monkeypatch.setattr(sys, "stdin", stdin)
    argv = ["add", "deploy", "--user", "fred", "--attach-key", str(fichier(tmp_path))]

    assert main(argv, KeePassXC(config, StderrLogger())) == 1

    assert config.database.read_bytes() == avant
    assert stdin.buffer.tell() == 0  # clé contrôlée avant de lire la phrase
    assert "sentinelle" not in capsys.readouterr().err
