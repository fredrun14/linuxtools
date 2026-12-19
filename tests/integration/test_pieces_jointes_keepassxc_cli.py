"""Pièces jointes du module `keepass` relues et écrites par `keepassxc-cli` (A-26).

Bases jetables dans `tmp_path` uniquement ; contenu binaire factice.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from linuxtools.keepass import Database, KdfSettings

_CLI = shutil.which("keepassxc-cli")
# Mot de passe jetable factice, transmis par l'entrée standard uniquement.
_MASTER = "mdp-maitre-jetable"
_KDF = KdfSettings(memory_kib=8192, iterations=2)
# Octets quelconques : nul, octets hauts, CRLF, sans saut de ligne final.
_OCTETS = b"\x00\x01-----BEGIN\r\n\xfe\xff fin"

pytestmark = [
    pytest.mark.integration,
    # Hors CI l'outil peut manquer (saut) ; en CI son absence doit échouer.
    pytest.mark.skipif(
        _CLI is None and not os.environ.get("CI"),
        reason="keepassxc-cli absent",
    ),
]


def _cli(*args: str | Path) -> bytes:
    """Lance `keepassxc-cli` (mot de passe sur stdin) et retourne sa sortie brute."""
    assert _CLI is not None  # garanti : échec franc en CI sans l'outil
    completed = subprocess.run(  # noqa: S603 - argv fixe, base dans tmp_path
        [_CLI, *map(str, args)],
        input=f"{_MASTER}\n".encode(),
        capture_output=True,
        timeout=120,
        check=True,
    )
    return completed.stdout


def _exporte(base: Path, nom: str) -> bytes:
    """Contenu de la pièce jointe `nom` de l'entrée `Cle`, lu par KeePassXC.

    Export vers un fichier de `tmp_path` : `--stdout` (2.8.0) passe par un flux texte
    qui remplace les octets non UTF-8, il ne rend pas les octets exacts.
    """
    cible = base.with_name(f"export-{nom}")
    _cli("attachment-export", "-q", base, "Cle", nom, cible)
    return cible.read_bytes()


def test_piece_jointe_ecrite_par_keepass_lue_par_keepassxc_cli(tmp_path: Path) -> None:
    base = tmp_path / "base.kdbx"
    database = Database.create(password=_MASTER, kdf=_KDF)
    database.root.add_entry("Cle", attachments={"id.bin": _OCTETS})
    database.save(base)

    assert _exporte(base, "id.bin") == _OCTETS


def test_piece_jointe_importee_par_keepassxc_relue_et_reecrite_sans_perte(
    tmp_path: Path,
) -> None:
    base = tmp_path / "base.kdbx"
    database = Database.create(password=_MASTER, kdf=_KDF)
    database.root.add_entry("Cle", attachments={"a.bin": b"premiere"})
    database.save(base)
    source = tmp_path / "importee.bin"
    source.write_bytes(_OCTETS)

    _cli("attachment-import", "-q", base, "Cle", "b.bin", source)
    relue = Database.open(base, password=_MASTER)
    entree = relue.root.find_entries(title="Cle")[0]
    attendu = {"a.bin": b"premiere", "b.bin": _OCTETS}
    assert entree.attachments == attendu

    entree.update(notes="réécrite par keepass")
    relue.save()

    assert _exporte(base, "a.bin") == b"premiere"
    assert _exporte(base, "b.bin") == _OCTETS
    reouverte = Database.open(base, password=_MASTER)
    assert reouverte.root.find_entries(title="Cle")[0].attachments == attendu


def test_piece_jointe_remplacee_et_supprimee_relue_par_keepassxc_cli(
    tmp_path: Path,
) -> None:
    base = tmp_path / "base.kdbx"
    database = Database.create(password=_MASTER, kdf=_KDF)
    attendu = {"a.bin": b"ancien", "b.bin": b"a supprimer"}
    entree = database.root.add_entry("Cle", attachments=attendu)
    database.save(base)

    # Les anciens binaires ne restent référencés que par l'historique
    entree.update(attachments={"a.bin": _OCTETS})
    entree.delete_attachment("b.bin")
    database.save()

    assert _exporte(base, "a.bin") == _OCTETS
    with pytest.raises(subprocess.CalledProcessError):
        _exporte(base, "b.bin")
    assert [v.attachments for v in entree.history][-2:] == [
        attendu,
        {"a.bin": _OCTETS, "b.bin": b"a supprimer"},
    ]
