"""Écriture atomique d'un fichier."""

import os
import stat
import tempfile
from pathlib import Path

_NEW_FILE_MODE = 0o600


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Remplace `path` de façon atomique par `data` (temporaire, fsync, os.replace).

    Le contenu est écrit dans un temporaire du dossier cible (mode conservé,
    sinon 0600), puis substitué par `os.replace` ; fichier et dossier sont
    synchronisés. Un lien symbolique reste un lien (la cible est écrasée). Le
    temporaire est supprimé sur toute exception. Le propriétaire et le groupe du
    fichier remplacé ne sont pas conservés.

    Args:
        path: fichier à remplacer (créé s'il n'existe pas).
        data: nouveau contenu.

    Raises:
        OSError: écriture impossible. Avant `os.replace` le fichier d'origine
            reste intact ; si seule la synchronisation du dossier échoue, le
            nouveau contenu est déjà en place.
    """
    target = path.resolve()
    mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else _NEW_FILE_MODE
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fchmod(file.fileno(), mode)
            os.fsync(file.fileno())
        temp.replace(target)
        dir_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
