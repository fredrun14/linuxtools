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


def _number(path: Path) -> str:
    """« majeur:mineur » du périphérique d'un chemin, comme dans ``mountinfo``."""
    device = path.stat().st_dev
    return f"{os.major(device)}:{os.minor(device)}"


def _mounted(tmp_path: Path, *lines: tuple[str, str]) -> runtime.Ctx:
    """``Ctx`` dont ``mountinfo`` porte les montages (point, type) donnés.

    Chaque montage déclare le périphérique de ``tmp_path``.
    """
    number = _number(tmp_path)
    proc = tmp_path / "racine/proc/self"
    proc.mkdir(parents=True)
    (proc / "mountinfo").write_text(
        "".join(
            f"{index} 1 {number} / {point} rw shared:1 - {fstype} source rw\n"
            for index, (point, fstype) in enumerate(lines, start=20)
        ),
        encoding="utf-8",
    )
    return FakeSystem().ctx(tmp_path / "racine")


def test_require_tmpfs_refuse_autre_que_tmpfs(tmp_path: Path) -> None:
    ctx = _mounted(tmp_path, ("/", "ext4"))

    with pytest.raises(runtime.GpgKeysError, match="tmpfs"):
        runtime.require_tmpfs(tmp_path, ctx)


def test_require_tmpfs_retient_le_montage_le_plus_profond(tmp_path: Path) -> None:
    inner = tmp_path / "avec espace"
    inner.mkdir()
    point = str(inner).replace(" ", "\\040")
    ctx = _mounted(tmp_path, (point, "tmpfs"), ("/", "ext4"))

    runtime.require_tmpfs(inner, ctx)


def test_require_tmpfs_refuse_un_disque_monte_sous_un_tmpfs(tmp_path: Path) -> None:
    ctx = _mounted(tmp_path, ("/", "tmpfs"), (str(tmp_path), "ext4"))

    with pytest.raises(runtime.GpgKeysError, match="tmpfs"):
        runtime.require_tmpfs(tmp_path, ctx)


@pytest.mark.parametrize(
    ("stack", "accepted"), [(("ext4", "tmpfs"), True), (("tmpfs", "ext4"), False)]
)
def test_require_tmpfs_retient_le_dernier_montage_empile(
    tmp_path: Path, stack: tuple[str, str], accepted: bool
) -> None:
    ctx = _mounted(tmp_path, *((str(tmp_path), fstype) for fstype in stack))

    if accepted:
        runtime.require_tmpfs(tmp_path, ctx)
    else:
        with pytest.raises(runtime.GpgKeysError, match="tmpfs"):
            runtime.require_tmpfs(tmp_path, ctx)


def test_require_tmpfs_ignore_un_prefixe_de_nom(tmp_path: Path) -> None:
    (tmp_path / "runX").mkdir()
    ctx = _mounted(tmp_path, ("/", "ext4"), (str(tmp_path / "run"), "tmpfs"))

    with pytest.raises(runtime.GpgKeysError, match="tmpfs"):
        runtime.require_tmpfs(tmp_path / "runX", ctx)


def test_require_tmpfs_suit_les_liens_symboliques(tmp_path: Path) -> None:
    (tmp_path / "disque").mkdir()
    (tmp_path / "run").symlink_to(tmp_path / "disque")
    ctx = _mounted(tmp_path, ("/", "tmpfs"), (str(tmp_path / "disque"), "ext4"))

    with pytest.raises(runtime.GpgKeysError, match="tmpfs"):
        runtime.require_tmpfs(tmp_path / "run", ctx)


@pytest.mark.parametrize("content", [None, b"", b"36 21 0:1 / /\n", b"x - tmpfs\n"])
def test_require_tmpfs_refuse_un_mountinfo_inexploitable(
    tmp_path: Path, content: bytes | None
) -> None:
    ctx = _mounted(tmp_path)
    mountinfo = ctx.root / "proc/self/mountinfo"
    if content is None:
        mountinfo.unlink()
    else:
        mountinfo.write_bytes(content)

    with pytest.raises(runtime.GpgKeysError, match=r"mountinfo|tmpfs"):
        runtime.require_tmpfs(tmp_path, ctx)


def test_require_tmpfs_refuse_un_dossier_absent(tmp_path: Path) -> None:
    ctx = _mounted(tmp_path, ("/", "tmpfs"))

    with pytest.raises(runtime.GpgKeysError, match="tmpfs"):
        runtime.require_tmpfs(tmp_path / "absent", ctx)


def test_require_tmpfs_refuse_un_tmpfs_masque_par_un_montage_parent(
    tmp_path: Path,
) -> None:
    """F12 : le montage le plus profond n'est pas celui qui porte le dossier."""
    (tmp_path / "run").mkdir()
    ctx = _mounted(tmp_path)
    # Le tmpfs de « run » (0:999) est recouvert : le dossier est sur le parent.
    (ctx.root / "proc/self/mountinfo").write_text(
        f"21 1 0:999 / {tmp_path / 'run'} rw - tmpfs tmpfs rw\n"
        f"22 1 {_number(tmp_path)} / {tmp_path} rw - ext4 /dev/sda1 rw\n",
        encoding="utf-8",
    )

    with pytest.raises(runtime.GpgKeysError, match="tmpfs"):
        runtime.require_tmpfs(tmp_path / "run", ctx)
