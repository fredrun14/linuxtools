"""Publication et vérification des coffres de ``gpgkeys.runtime`` (T7, T8, [SEC])."""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime

CONTENT = b"coffre chiffre" * 100


def _names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def _source_and_support(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "travail.kdbx"
    source.write_bytes(CONTENT)
    support = tmp_path / "support"
    support.mkdir()
    return source, support


def test_publish_refuse_fichier_present(tmp_path: Path) -> None:
    source, support = _source_and_support(tmp_path)
    (support / "coffre.kdbx").write_bytes(b"ancien coffre")

    with pytest.raises(runtime.GpgKeysError, match="existe déjà"):
        runtime.publish(source, support / "coffre.kdbx")

    assert (support / "coffre.kdbx").read_bytes() == b"ancien coffre"
    assert _names(support) == ["coffre.kdbx"]


def test_publish_cree_en_0600(tmp_path: Path) -> None:
    source, support = _source_and_support(tmp_path)
    previous = os.umask(0o277)
    try:
        runtime.publish(source, support / "coffre.kdbx")
    finally:
        os.umask(previous)

    published = support / "coffre.kdbx"
    assert stat.S_IMODE(published.stat().st_mode) == 0o600
    assert published.read_bytes() == CONTENT
    assert _names(support) == ["coffre.kdbx"]


def test_publish_relecture_differente_ne_laisse_rien(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, support = _source_and_support(tmp_path)
    synced: list[int] = []

    def corrupt(descriptor: int, _offset: int, _length: int, _advice: int) -> None:
        # Le support rend autre chose que ce qui a été écrit.
        assert synced == [descriptor], "cache abandonné avant le fsync"
        os.pwrite(descriptor, b"X", 0)

    monkeypatch.setattr(os, "fsync", synced.append)
    monkeypatch.setattr(os, "posix_fadvise", corrupt)

    with pytest.raises(runtime.GpgKeysError, match="relecture"):
        runtime.publish(source, support / "coffre.kdbx")

    assert _names(support) == []


def _disk_full(_descriptor: int) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def test_publish_erreur_d_ecriture_retire_le_temporaire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, support = _source_and_support(tmp_path)
    monkeypatch.setattr(os, "fsync", _disk_full)

    with pytest.raises(runtime.GpgKeysError, match="No space left"):
        runtime.publish(source, support / "coffre.kdbx")

    assert _names(support) == []


def test_publish_synchronise_le_dossier_du_support(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, support = _source_and_support(tmp_path)
    synced: list[tuple[int, list[str]]] = []
    real_fsync = os.fsync

    def record(descriptor: int) -> None:
        synced.append((os.fstat(descriptor).st_ino, _names(support)))
        real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", record)

    runtime.publish(source, support / "coffre.kdbx")

    # Dernier fsync : le dossier, une fois le nom final posé.
    assert synced[-1][0] == support.stat().st_ino
    assert "coffre.kdbx" in synced[-1][1]


def _keep(path: Path, *, missing_ok: bool = False) -> None:
    raise OSError(errno.EIO, "Input/output error", str(path))


@pytest.mark.parametrize("disk_full", [False, True])
def test_publish_temporaire_impossible_a_retirer_est_signale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disk_full: bool
) -> None:
    source, support = _source_and_support(tmp_path)
    monkeypatch.setattr(Path, "unlink", _keep)
    if disk_full:
        monkeypatch.setattr(os, "fsync", _disk_full)

    with pytest.raises(runtime.GpgKeysError) as excinfo:
        runtime.publish(source, support / "coffre.kdbx")

    (temporary,) = [n for n in _names(support) if n != "coffre.kdbx"]
    assert temporary.startswith(".coffre.kdbx.tmp-")
    assert str(support / temporary) in str(excinfo.value)
    assert ("No space left" in str(excinfo.value)) is disk_full
