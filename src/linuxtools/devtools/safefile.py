"""Lecteur de fichier sûr, unique et partagé par ``policy`` et ``snapshot``.

Les fichiers lus par le contrôle de conformité sont ceux de projets tiers :
aucun lien symbolique n'est suivi sous la racine, seul un fichier régulier est
lu, et la lecture est bornée. Aucune brique de ``linuxtools`` ne lit ainsi
(``filesystem`` écrit, ``validation`` ne lit pas) : ce module est donc propre
à ``devtools``.
"""

import errno
import os
import stat
from pathlib import Path

MAX_FILE_BYTES = 1_048_576  # 1 Mio : au-delà, le fichier est refusé

_OPEN_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
# Dossier : droit de traversée seul (pas de lecture du contenu), lien refusé
_DIR_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class UnsafeFileError(Exception):
    """Fichier présent mais refusé ; ``reason`` est un motif court, sans contenu."""

    def __init__(self, reason: str) -> None:
        """Mémorise le motif du refus."""
        super().__init__(reason)
        self.reason = reason


def _is_symlink(parent_fd: int, name: str) -> bool:
    """``name`` (dans ``parent_fd``) est-il un lien symbolique ?"""
    try:
        return stat.S_ISLNK(
            os.stat(name, dir_fd=parent_fd, follow_symlinks=False).st_mode
        )
    except OSError:
        return False


def _open_below(parent_fd: int, name: str, flags: int) -> int:
    """Ouvre ``name`` dans le dossier ``parent_fd`` sans suivre de lien.

    Raises:
        FileNotFoundError: ``name`` n'existe pas (ou ``parent_fd`` n'est pas
            un dossier).
        UnsafeFileError: ``name`` est un lien symbolique ou illisible.
    """
    try:
        return os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        # ``O_DIRECTORY`` + lien donne ENOTDIR : on distingue lien et fichier
        if exc.errno == errno.ELOOP or (
            exc.errno == errno.ENOTDIR and _is_symlink(parent_fd, name)
        ):
            raise UnsafeFileError("lien symbolique refusé") from exc
        if exc.errno in {errno.ENOENT, errno.ENOTDIR}:
            raise FileNotFoundError(name) from exc
        raise UnsafeFileError("lecture impossible") from exc


def _read_bounded(fd: int, max_bytes: int) -> bytes:
    """Lit au plus ``max_bytes`` octets de ``fd`` ; plus, c'est un refus."""
    chunks: list[bytes] = []
    remaining = max_bytes + 1
    while remaining > 0:
        try:
            chunk = os.read(fd, remaining)
        except OSError as exc:
            raise UnsafeFileError("lecture impossible") from exc
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        remaining -= len(chunk)
    raise UnsafeFileError("fichier trop gros")


def read_regular_text(path: Path, root: Path, max_bytes: int | None = None) -> str:
    """Lit un fichier régulier UTF-8 situé sous ``root``, sans suivre de lien.

    Chaque composant de ``path`` sous ``root`` est ouvert depuis son parent
    avec ``O_NOFOLLOW`` : un lien symbolique, à n'importe quel niveau, est
    refusé. ``root`` lui-même est suivi (choix de l'appelant).

    Args:
        path: Fichier à lire, sous ``root``.
        root: Racine de confiance.
        max_bytes: Plafond de taille (``MAX_FILE_BYTES`` par défaut).

    Returns:
        Le texte du fichier.

    Raises:
        FileNotFoundError: Le fichier n'existe pas.
        UnsafeFileError: Lien symbolique, pas un fichier régulier, trop gros,
            illisible ou UTF-8 invalide (motif court, sans contenu).
    """
    limit = MAX_FILE_BYTES if max_bytes is None else max_bytes
    fd = os.open(root, _DIR_FLAGS & ~os.O_NOFOLLOW)
    try:
        names = path.relative_to(root).parts
        for position, name in enumerate(names, start=1):
            flags = _OPEN_FLAGS if position == len(names) else _DIR_FLAGS
            child_fd = _open_below(fd, name, flags)
            os.close(fd)
            fd = child_fd
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise UnsafeFileError("n'est pas un fichier")
        if info.st_size > limit:
            raise UnsafeFileError("fichier trop gros")
        raw = _read_bounded(fd, limit)
    finally:
        os.close(fd)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsafeFileError("UTF-8 invalide") from exc
