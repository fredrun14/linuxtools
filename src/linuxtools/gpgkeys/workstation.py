"""Poste de travail : import des sous-clés depuis leur coffre."""

from __future__ import annotations

import os
import re
import time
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


def import_subkeys(
    keyring: runtime.Keyring, data: bytes, key: runtime.Key, ctx: runtime.Ctx
) -> None:
    """Importe les sous-clés, accorde la confiance ultime et prouve l'état final.

    Une clé déjà en ``sec#`` suit le même chemin qu'une clé absente : l'import
    ajoute les sous-clés nouvelles sans en retirer, et répare une confiance
    manquante.

    Args:
        keyring: Trousseau du poste.
        data: Sous-clés inspectées par ``read_subkeys``.
        key: Clé que portent ces octets.
        ctx: Accès système.

    Raises:
        GpgKeysError: Si la maître secrète est présente, si la confirmation est
            refusée, si gpg échoue ou si l'état final n'est pas celui attendu.
    """
    if any(
        known.fingerprint == key.fingerprint and known.has_secret
        for known in keyring.list_secret()
    ):
        msg = (
            f"{key.fingerprint} : la clé maître secrète est présente dans ce "
            "trousseau, rien n'est modifié"
        )
        raise runtime.GpgKeysError(msg)
    ctx.say(f"Clé à importer : {key.fingerprint}\n")
    if ctx.ask("Importer ces sous-clés ? (oui/non) ").strip() != "oui":
        msg = "import abandonné, rien n'est modifié"
        raise runtime.GpgKeysError(msg)
    keyring.import_key(data)
    keyring.trust_ultimate(key.fingerprint)
    _check_imported(keyring, key.fingerprint)
    keyring.prove(key.fingerprint)


def _check_imported(keyring: runtime.Keyring, fingerprint: str) -> None:
    """Contrôle l'état du trousseau après l'import."""
    now = time.time()
    # Une ancienne sous-clé expirée peut rester : il suffit d'une valide par usage.
    found = [k for k in keyring.list_secret() if k.fingerprint == fingerprint]
    if not found or found[0].has_secret:
        msg = f"contrôle : {fingerprint} attendue sans sa maître secrète (sec#)"
        raise runtime.GpgKeysError(msg)
    usable = {
        usage
        for sub in found[0].subkeys
        if sub.has_secret and (sub.expires is None or sub.expires > now)
        for usage in sub.capabilities
    }
    for usage, label in (("s", "signature"), ("e", "chiffrement")):
        if usage not in usable:
            msg = f"contrôle : aucune sous-clé de {label} secrète et non expirée"
            raise runtime.GpgKeysError(msg)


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
