"""Poste de travail : import des sous-clés depuis leur coffre."""

from __future__ import annotations

import os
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


def propose_gpg_conf(home: Path, ctx: runtime.Ctx, *, dry_run: bool) -> None:
    """Crée ``gpg.conf`` s'il est absent ; sinon affiche les lignes manquantes.

    Un fichier présent n'est jamais modifié ; la création demande ``oui``.

    Args:
        home: Dossier du trousseau.
        ctx: Accès système.
        dry_run: Annonce la création sans rien demander ni écrire.

    Raises:
        GpgKeysError: Si le fichier est illisible ou ne peut pas être créé
            (lien symbolique pendant compris).
    """
    path = home / "gpg.conf"
    try:
        if path.exists():
            _show_missing(path, ctx)
        elif dry_run:
            ctx.say(f"Simulation : {path} serait proposé à la création.\n")
        elif ctx.ask(f"Créer {path} ? (oui/non) ").strip() == "oui":
            # O_EXCL et O_NOFOLLOW : ni remplacement, ni écriture à travers un lien.
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            descriptor = os.open(path, flags, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(runtime.GPG_CONF)
    except OSError as error:
        msg = f"{path} : {error.strerror}"
        raise runtime.GpgKeysError(msg) from error


def _show_missing(path: Path, ctx: runtime.Ctx) -> None:
    """Affiche les réglages de ``GPG_CONF`` absents du fichier."""
    lines = path.read_text("utf-8", errors="replace").splitlines()
    present = {" ".join(line.split()) for line in lines}
    missing = [
        line
        for line in runtime.GPG_CONF.splitlines()
        if line and not line.startswith("#") and line not in present
    ]
    if not missing:
        ctx.say(f"{path} porte déjà les réglages.\n")
        return
    ctx.say(f"{path} existe, rien n'y est modifié. Lignes absentes :\n")
    ctx.say("".join(f"{line}\n" for line in missing))
