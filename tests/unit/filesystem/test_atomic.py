"""`write_bytes_atomic` : remplacement atomique d'un fichier."""

import os
import stat
from pathlib import Path

import pytest

from linuxtools.filesystem import write_bytes_atomic


def test_write_bytes_atomic_remplace_le_contenu(tmp_path: Path) -> None:
    chemin = tmp_path / "f.bin"
    chemin.write_bytes(b"ancien")

    write_bytes_atomic(chemin, b"nouveau")

    assert chemin.read_bytes() == b"nouveau"
    assert list(tmp_path.iterdir()) == [chemin]


def test_write_bytes_atomic_conserve_le_mode(tmp_path: Path) -> None:
    chemin = tmp_path / "f.bin"
    chemin.write_bytes(b"ancien")
    chemin.chmod(0o640)

    write_bytes_atomic(chemin, b"nouveau")

    assert stat.S_IMODE(chemin.stat().st_mode) == 0o640


def test_write_bytes_atomic_cree_en_0600(tmp_path: Path) -> None:
    chemin = tmp_path / "neuf.bin"

    write_bytes_atomic(chemin, b"x")

    assert stat.S_IMODE(chemin.stat().st_mode) == 0o600
    assert chemin.read_bytes() == b"x"


def test_write_bytes_atomic_suit_un_lien_symbolique(tmp_path: Path) -> None:
    cible = tmp_path / "cible.bin"
    cible.write_bytes(b"ancien")
    lien = tmp_path / "lien.bin"
    lien.symlink_to(cible)

    write_bytes_atomic(lien, b"nouveau")

    assert lien.is_symlink()
    assert cible.read_bytes() == b"nouveau"
    assert len(list(tmp_path.iterdir())) == 2


def test_write_bytes_atomic_panne_replace_garde_l_original_sans_temporaire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chemin = tmp_path / "f.bin"
    chemin.write_bytes(b"ancien")

    def echec(*_: object) -> None:
        raise OSError("replace")

    monkeypatch.setattr(os, "replace", echec)

    with pytest.raises(OSError, match="replace"):
        write_bytes_atomic(chemin, b"nouveau")

    assert chemin.read_bytes() == b"ancien"
    assert list(tmp_path.iterdir()) == [chemin]
