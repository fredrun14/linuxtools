"""Poste de travail : import des sous-clés depuis leur coffre."""

from __future__ import annotations

import re
from pathlib import Path

from linuxtools.gpgkeys import runtime

_VAULT_NAME = re.compile(r"gpg-([0-9A-F]{40})-sous-cles\.kdbx")


def read_subkeys(
    vault_path: Path, password: str, base: Path, ctx: runtime.Ctx
) -> tuple[bytes, runtime.Key]:
    """Sort les sous-clés du coffre et prouve qu'elles ne portent pas la maître.

    Args:
        vault_path: Coffre des sous-clés, sous son nom d'origine.
        password: Mot de passe du coffre.
        base: Dossier en mémoire (trousseau jetable et configuration KeePassXC).
        ctx: Accès système.

    Returns:
        Les octets inspectés, à importer tels quels, et la clé qu'ils portent.

    Raises:
        GpgKeysError: Si le nom ou le contenu du coffre n'est pas celui d'un
            coffre de sous-clés, ou si un outil échoue.
    """
    # Le nom donne celui de l'entrée : l'empreinte de la clé sauvegardée.
    named = _VAULT_NAME.fullmatch(vault_path.name)
    if named is None:
        msg = f"{vault_path.name} : nom attendu gpg-<empreinte>-sous-cles.kdbx"
        raise runtime.GpgKeysError(msg)
    entry = named[1]
    vault = runtime.Vault(vault_path, password, base, ctx)
    data = vault.read(entry, "secret_subkeys.asc")
    runtime.check_no_master_piece(vault, entry)
    key = runtime.inspect_export(data, base, ctx)
    if key.has_secret:
        msg = f"{vault_path.name} : porte la clé maître secrète, rien n'est importé"
        raise runtime.GpgKeysError(msg)
    if key.fingerprint != entry:
        msg = f"{vault_path.name} : la clé contenue a une autre empreinte que le nom"
        raise runtime.GpgKeysError(msg)
    if not any(sub.has_secret for sub in key.subkeys):
        msg = f"{vault_path.name} : aucune sous-clé secrète"
        raise runtime.GpgKeysError(msg)
    return data, key
