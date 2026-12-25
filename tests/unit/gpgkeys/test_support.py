"""``gpgkeys.runtime.check_support`` : LUKS + ext4 prouvés sans root (T6, [SEC])."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime

from .conftest import FakeSystem

LUKS = "CRYPT-LUKS2-0123456789abcdef-luks-support\n"


def _support(
    tmp_path: Path, *, uuid: str | None = LUKS, fstype: str = "ext4"
) -> tuple[Path, runtime.Ctx, int]:
    """Dossier support, avec les faux ``/sys`` et ``/proc`` de son périphérique."""
    support = tmp_path / "support"
    support.mkdir()
    device = support.stat().st_dev
    number = f"{os.major(device)}:{os.minor(device)}"
    root = tmp_path / "racine"
    if uuid is not None:
        dm = root / "sys/dev/block" / number / "dm"
        dm.mkdir(parents=True)
        (dm / "uuid").write_text(uuid, encoding="ascii")
    (root / "proc/self").mkdir(parents=True)
    (root / "proc/self/mountinfo").write_text(
        "21 1 0:1 / / rw shared:1 - tmpfs tmpfs rw\n"
        f"36 21 {number} / /media/cle rw,relatime - {fstype} /dev/mapper/x rw\n",
        encoding="utf-8",
    )
    return support, FakeSystem().ctx(root), device


def _statvfs(free_blocks: int) -> os.statvfs_result:
    """Système de fichiers à blocs de 4096 octets, ``free_blocks`` libres."""
    return os.statvfs_result((4096, 4096, 1000, 1000, free_blocks, 0, 0, 0, 0, 255))


def test_check_support_refuse_non_chiffre(tmp_path: Path) -> None:
    support, ctx, _ = _support(tmp_path, uuid="LVM-abcdef\n")

    with pytest.raises(runtime.GpgKeysError, match="LUKS"):
        runtime.check_support(support, ctx)


@pytest.mark.parametrize("fstype", ["vfat", "ext3"])
def test_check_support_refuse_autre_que_ext4(tmp_path: Path, fstype: str) -> None:
    support, ctx, _ = _support(tmp_path, fstype=fstype)

    with pytest.raises(runtime.GpgKeysError, match="ext4"):
        runtime.check_support(support, ctx)


def test_check_support_refuse_uuid_illisible(tmp_path: Path) -> None:
    support, ctx, _ = _support(tmp_path, uuid=None)

    with pytest.raises(runtime.GpgKeysError, match="No such file"):
        runtime.check_support(support, ctx)


def test_check_support_refuse_mountinfo_illisible(tmp_path: Path) -> None:
    support, ctx, _ = _support(tmp_path)
    (ctx.root / "proc/self/mountinfo").unlink()

    with pytest.raises(runtime.GpgKeysError, match="No such file"):
        runtime.check_support(support, ctx)


def test_check_support_accepte_un_autre_montage_au_nom_non_utf8(
    tmp_path: Path,
) -> None:
    """F04 : un volume étranger monté sous un nom en latin-1."""
    support, ctx, device = _support(tmp_path)
    with (ctx.root / "proc/self/mountinfo").open("ab") as stream:
        stream.write(b"40 21 0:9 / /media/cl\xe9 rw - vfat /dev/sdz rw\n")

    assert runtime.check_support(support, ctx) == device


def test_check_support_refuse_uuid_non_utf8(tmp_path: Path) -> None:
    support, ctx, device = _support(tmp_path)
    number = f"{os.major(device)}:{os.minor(device)}"
    (ctx.root / "sys/dev/block" / number / "dm/uuid").write_bytes(
        b"CRYPT-LUKS2-cl\xe9\n"
    )

    with pytest.raises(runtime.GpgKeysError, match=r"dm/uuid illisible"):
        runtime.check_support(support, ctx)


@pytest.mark.parametrize("name", ["absent", "fichier"])
def test_check_support_refuse_autre_qu_un_dossier(tmp_path: Path, name: str) -> None:
    (tmp_path / "fichier").write_bytes(b"")

    with pytest.raises(runtime.GpgKeysError, match="dossier"):
        runtime.check_support(tmp_path / name, FakeSystem().ctx(tmp_path))


@pytest.mark.parametrize("free_blocks", [0, 255])
def test_check_support_refuse_plein(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, free_blocks: int
) -> None:
    support, ctx, _ = _support(tmp_path)
    monkeypatch.setattr(os, "statvfs", lambda _path: _statvfs(free_blocks))

    with pytest.raises(runtime.GpgKeysError, match="place"):
        runtime.check_support(support, ctx)


def test_check_support_refuse_non_inscriptible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support, ctx, _ = _support(tmp_path)
    monkeypatch.setattr(os, "access", lambda _path, _mode: False)

    with pytest.raises(runtime.GpgKeysError, match="écriture"):
        runtime.check_support(support, ctx)


def test_check_support_accepte_luks_ext4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    support, ctx, device = _support(tmp_path)
    # 256 blocs de 4096 octets : tout juste le minimum.
    monkeypatch.setattr(os, "statvfs", lambda _path: _statvfs(256))

    assert runtime.check_support(support, ctx) == device
