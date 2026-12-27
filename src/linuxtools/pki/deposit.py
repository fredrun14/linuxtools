"""Dépôt d'une clé et de son certificat dans un emplacement protégé."""

import fcntl
import os
import pwd
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Self

from linuxtools.filesystem.atomic import write_bytes_atomic
from linuxtools.pki.certificate import MAX_PEM_BYTES
from linuxtools.pki.exceptions import SlotBusyError, SlotError

# Un niveau du chemin : un dossier, jamais un lien.
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
# Droits d'écriture du groupe et des autres. Une ACL qui donne l'écriture à un
# compte apparaît dans les droits du groupe (masque ACL) : elle est vue ici.
_OPEN_TO_OTHERS = stat.S_IWGRP | stat.S_IWOTH
# Nom de fichier : 255 octets au plus (NAME_MAX), moins les 20 du plus long nom
# dérivé : le témoin de rechargement « .<nom>.reloaded » (10) écrit par
# write_bytes_atomic, dont le temporaire (« .<témoin>. » et 8 caractères) en ajoute
# 10. Le dossier de travail « .<nom>.work » n'en ajoute que 6.
_MAX_NAME_BYTES = 255 - 20


class Slot:
    """Emplacement protégé d'une clé et de son certificat, dans un seul PEM.

    S'obtient par ``Slot.open``, jamais directement. Un dossier par composant :
    le verrou porte sur le dossier.
    """

    def __init__(self, path: Path, dir_fd: int, account: pwd.struct_passwd) -> None:
        """Réservé à ``open``, qui a contrôlé et verrouillé l'emplacement."""
        self._path = path
        self._dir_fd = dir_fd
        self._account = account
        # Renseigné par work_dir : seul un dossier créé ici est retiré à la sortie.
        self._work: Path | None = None
        # Posé dès que la nouvelle paire a pris la place de l'ancienne.
        self._replaced = False
        # Posé à la sortie : sans le verrou, plus aucun accès à l'emplacement.
        self._closed = False

    def _check_open(self) -> None:
        """Refuse tout usage une fois le contexte quitté."""
        if self._closed:
            msg = f"{self._path} : emplacement refermé, à rouvrir par Slot.open"
            raise SlotError(msg)

    def read(self) -> bytes | None:
        """Contenu en place, non jugé ; None si l'emplacement est libre.

        Returns:
            Au plus ``MAX_PEM_BYTES + 1`` octets : un contenu trop gros reste
            reconnaissable, sans être chargé en entier.

        Raises:
            SlotError: Emplacement refermé, ou fichier en place impossible à lire.
        """
        self._check_open()
        try:
            fd = os.open(
                self._path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=self._dir_fd
            )
            with os.fdopen(fd, "rb") as file:
                return file.read(MAX_PEM_BYTES + 1)
        except FileNotFoundError:
            return None
        except OSError as exc:
            msg = f"{self._path} : lecture impossible ({exc.strerror})"
            raise SlotError(msg) from exc

    def work_dir(self) -> Path:
        """Dossier ``0700`` voisin du fichier, vidé de tout reste, retiré à la sortie.

        Un second appel dans le même contexte rend le même dossier.

        Raises:
            SlotError: Emplacement refermé, ou dossier impossible à créer ou à vider.
        """
        self._check_open()
        if self._work is None:
            work = self._path.parent / f".{self._path.name}.work"
            try:
                # rmtree refuse un lien : rien n'est supprimé à travers lui.
                with suppress(FileNotFoundError):
                    shutil.rmtree(work)
                work.mkdir(mode=0o700)
            except OSError as exc:
                reason = exc.strerror or exc
                msg = f"{work} : dossier de travail impossible à préparer ({reason})"
                raise SlotError(msg) from exc
            self._work = work
        return self._work

    def _remove_work_dir(self) -> str | None:
        """Retire le dossier de travail ; rend l'avertissement s'il reste en place."""
        if self._work is None:
            return None
        try:
            shutil.rmtree(self._work)
        except OSError as exc:
            # Déjà retiré : rien ne reste. Un « introuvable » venu d'ailleurs alors
            # que le dossier est là reste signalé. Le dossier n'est examiné que dans ce
            # cas : avant Python 3.14, `exists` relance les autres erreurs.
            if isinstance(exc, FileNotFoundError) and not self._work.exists(
                follow_symlinks=False
            ):
                return None
            done = "la nouvelle paire est en place ; " if self._replaced else ""
            return (
                f"{done}dossier de travail non supprimé ({exc.strerror or exc}), à "
                f"retirer à la main : {self._work} (une clé peut y rester)"
            )
        return None

    def replace(self, key: bytes, chain: bytes) -> None:
        """Pose la clé et sa chaîne en un seul remplacement.

        Ne vérifie pas que la clé et le certificat vont ensemble : l'appelant les a
        contrôlés.

        Args:
            key: Clé privée, en PEM.
            chain: Certificat, puis intermédiaires, en PEM.

        Raises:
            SlotError: Emplacement refermé, ou dépôt impossible ; le message dit
                alors quelle paire est en place.
        """
        self._check_open()
        # L'avertissement de nettoyage parle de ce dépôt, pas d'un précédent.
        self._replaced = False
        content = _ending_with_newline(key) + _ending_with_newline(chain)
        try:
            # Écrit à l'écart puis déplacé : un ancien fichier trop ouvert ne
            # prête pas ses droits à la nouvelle clé.
            staged = self.work_dir() / self._path.name
            # write_bytes_atomic garde les droits d'un fichier présent et suit un
            # lien : sans homonyme, il crée le fichier en 0600.
            staged.unlink(missing_ok=True)
            write_bytes_atomic(staged, content)
            fd = os.open(staged, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fchown(fd, self._account.pw_uid, self._account.pw_gid)
                os.fsync(fd)
            finally:
                os.close(fd)
            staged.replace(self._path)
            self._replaced = True
        except (OSError, SlotError) as exc:
            reason = getattr(exc, "strerror", None) or exc
            msg = f"{self._path} : dépôt impossible ({reason}) ; "
            msg += "l'emplacement est inchangé"
            raise SlotError(msg) from exc
        try:
            os.fsync(self._dir_fd)
        except OSError as exc:
            msg = (
                f"{self._path} : dossier non synchronisé ({exc.strerror}) ; la "
                "nouvelle paire est en place, mais une coupure pourrait la faire perdre"
            )
            raise SlotError(msg) from exc

    @classmethod
    @contextmanager
    def open(cls, path: Path, owner: str) -> Iterator[Self]:
        """Contrôle l'emplacement et le verrouille ; n'écrit rien.

        Args:
            path: Fichier PEM, en chemin absolu ; son dossier doit exister.
            owner: Compte qui lira le fichier.

        Yields:
            L'emplacement, verrouillé jusqu'à la sortie du contexte.

        Raises:
            SlotBusyError: Une autre opération est en cours.
            SlotError: Chemin non protégé, ou compte impossible à servir ; ou, à la
                sortie, dossier de travail non supprimé. Si le contexte se quitte
                déjà sur une exception, celle-ci remonte inchangée et le dossier
                resté est ajouté en note (``__notes__``), à afficher par l'appelant.
        """
        if not path.is_absolute() or ".." in path.parts or not path.name:
            msg = f"{path} : il faut un fichier en chemin absolu, sans « .. »"
            raise SlotError(msg)
        if "\0" in str(path) or "\0" in owner:
            msg = f"{str(path)!r}, {owner!r} : octet NUL interdit"
            raise SlotError(msg)
        if len(os.fsencode(path.name)) > _MAX_NAME_BYTES:
            msg = (
                f"{path} : nom de fichier trop long ({_MAX_NAME_BYTES} octets au plus)"
            )
            raise SlotError(msg)
        account = _check_account(owner)
        dir_fd = _open_protected(path.parent)
        try:
            _lock(dir_fd, path)
            _check_in_place(dir_fd, path)
            slot = cls(path, dir_fd, account)
            try:
                try:
                    yield slot
                except BaseException as exc:
                    # L'erreur en cours prime, interruption comprise.
                    if warning := slot._remove_work_dir():
                        exc.add_note(warning)
                    raise
                if warning := slot._remove_work_dir():
                    raise SlotError(warning)
            finally:
                slot._closed = True
        finally:
            os.close(dir_fd)


def _ending_with_newline(block: bytes) -> bytes:
    """Bloc PEM terminé par un saut de ligne, pour pouvoir en coller un autre."""
    return block if block.endswith(b"\n") else block + b"\n"


def _check_account(owner: str) -> pwd.struct_passwd:
    """Rend le compte ; refuse celui à qui le fichier ne pourrait pas être donné."""
    try:
        account = pwd.getpwnam(owner)
    except KeyError as exc:
        msg = f"{owner} : compte inconnu"
        raise SlotError(msg) from exc
    euid = os.geteuid()
    if euid not in (0, account.pw_uid):
        msg = f"{owner} : seul root peut donner le fichier à un autre compte"
        raise SlotError(msg)
    return account


def _open_protected(directory: Path) -> int:
    """Ouvre le dossier après contrôle de chaque niveau, depuis la racine."""
    # Chaque niveau est ouvert depuis le précédent et aucun n'est modifiable par
    # un autre compte que root (ou le compte courant) : le chemin contrôlé reste
    # donc sûr ensuite, et peut être repris tel quel.
    level = Path(directory.anchor)
    try:
        fd = os.open(level, _DIR_FLAGS)
        try:
            for name in directory.parts[1:]:
                _check_level(fd, level, last=False)
                level /= name
                child = os.open(name, _DIR_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
            _check_level(fd, level, last=True)
        except BaseException:
            os.close(fd)
            raise
    except OSError as exc:
        msg = f"{level} : dossier absent, illisible ou lien ({exc.strerror})"
        raise SlotError(msg) from exc
    return fd


def _check_level(fd: int, level: Path, *, last: bool) -> None:
    """Refuse un niveau qu'un autre compte pourrait modifier."""
    info = os.fstat(fd)
    if info.st_uid not in (0, os.geteuid()):
        msg = f"{level} : appartient à un autre compte"
        raise SlotError(msg)
    # Seule exception : un parent de root avec le bit « sticky », comme /tmp,
    # où nul ne renomme ni ne retire l'entrée d'un autre.
    sticky = not last and info.st_uid == 0 and info.st_mode & stat.S_ISVTX
    if info.st_mode & _OPEN_TO_OTHERS and not sticky:
        msg = f"{level} : ouvert en écriture au groupe ou aux autres"
        raise SlotError(msg)


def _lock(dir_fd: int, path: Path) -> None:
    """Verrouille le dossier sans attendre ; la fermeture rend le verrou."""
    try:
        fcntl.flock(dir_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        msg = f"{path} : une autre opération est en cours sur cet emplacement"
        raise SlotBusyError(msg) from exc
    except OSError as exc:
        msg = f"{path} : verrou impossible ({exc.strerror})"
        raise SlotError(msg) from exc


def _check_in_place(dir_fd: int, path: Path) -> None:
    """Refuse, à la place du fichier, autre chose qu'un fichier ordinaire."""
    try:
        mode = os.lstat(path.name, dir_fd=dir_fd).st_mode
    except FileNotFoundError:
        return
    except OSError as exc:
        msg = f"{path} : fichier impossible à examiner ({exc.strerror})"
        raise SlotError(msg) from exc
    if not stat.S_ISREG(mode):
        msg = f"{path} : pas un fichier ordinaire"
        raise SlotError(msg)
