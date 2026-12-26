"""Poste de travail : import des sous-clés depuis leur coffre."""

from __future__ import annotations

import argparse
import contextlib
import enum
import stat
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

from linuxtools.cli.dry_run import add_dry_run_argument
from linuxtools.gpgkeys import runtime


class _Step(enum.StrEnum):
    """Étapes qui écrivent sur le poste, dans leur ordre d'exécution."""

    IMPORT = "import des sous-clés"
    TRUST = "confiance ultime"
    CHECK = "contrôle du trousseau"
    PROOF = "essai de signature et de chiffrement"
    CONF = "réglages gpg.conf"


@contextlib.contextmanager
def _step(step: _Step, ctx: runtime.Ctx) -> Iterator[None]:
    """Annonce l'étape et son résultat ; en échec, dit où en est le trousseau."""
    ctx.say(f"Étape : {step}\n")
    try:
        yield
    except BaseException:  # Ctrl-C compris ; l'exception est toujours relancée.
        steps = list(_Step)
        index = steps.index(step)
        if index:
            ctx.say(
                f"Fait : {', '.join(steps[:index])}.\n"
                f"Reste : {', '.join(steps[index:])}.\n"
            )
        else:
            # gpg écrit les clés une à une : un arrêt peut en laisser une partie.
            ctx.say(
                "L'état du trousseau est incertain : gpg a pu importer une partie "
                "des clés.\nLe voir avec : gpg --list-secret-keys\n"
            )
        ctx.say("Relancer la même commande est sans danger.\n")
        raise
    ctx.say(f"  {step} : terminé\n")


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
    entry = _entry_name(vault_path)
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


def _entry_name(vault_path: Path) -> str:
    """Nom de l'entrée d'un coffre de sous-clés : l'empreinte que porte son nom."""
    named = runtime.parse_vault_name(vault_path.name)
    if named is None or named[1] is not runtime.VaultKind.SUBKEYS:
        expected = runtime.vault_name("<empreinte>", runtime.VaultKind.SUBKEYS)
        msg = f"{vault_path.name} : nom attendu {expected}"
        raise runtime.GpgKeysError(msg)
    return named[0]


def _check_vault_file(vault_path: Path) -> None:
    """Refuse avant toute saisie un coffre mal nommé, absent ou illisible."""
    _entry_name(vault_path)
    try:
        if not stat.S_ISREG(vault_path.stat().st_mode):
            msg = f"{vault_path} : ce n'est pas un fichier"
            raise runtime.GpgKeysError(msg)
        with vault_path.open("rb") as stream:
            stream.read(1)
    except FileNotFoundError as error:
        msg = f"{vault_path} : coffre introuvable"
        raise runtime.GpgKeysError(msg) from error
    except OSError as error:
        msg = f"{vault_path} : coffre illisible ({error.strerror})"
        raise runtime.GpgKeysError(msg) from error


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
    # Un trousseau absent est vide : rien n'est créé avant la confirmation.
    if keyring.exists() and any(
        known.fingerprint == key.fingerprint and known.has_secret
        for known in keyring.list_secret()
    ):
        msg = (
            f"{key.fingerprint} : la clé maître secrète est présente dans ce "
            "trousseau, rien n'est modifié"
        )
        raise runtime.GpgKeysError(msg)
    ctx.say(f"Clé à importer : {key.fingerprint}\n  identité : {key.uid}\n")
    if ctx.ask("Importer ces sous-clés ? (oui/non) ").strip() != "oui":
        msg = "import abandonné, rien n'est modifié"
        raise runtime.GpgKeysError(msg)
    # Hors de l'étape : un dossier impossible à créer n'a rien importé.
    keyring.create_home()
    with _step(_Step.IMPORT, ctx):
        keyring.import_key(data)
    with _step(_Step.TRUST, ctx):
        keyring.trust_ultimate(key.fingerprint)
    with _step(_Step.CHECK, ctx):
        _check_imported(keyring, key.fingerprint)
    with _step(_Step.PROOF, ctx):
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
            # Ni remplacement, ni écriture à travers un lien.
            runtime.write_private(path, runtime.GPG_CONF.encode("utf-8"))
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


def main(argv: Sequence[str] | None = None, ctx: runtime.Ctx | None = None) -> int:
    """``linuxtools-gpgkeys import <coffre.kdbx> [--dry-run]``.

    Args:
        argv: Arguments (``sys.argv[1:]`` si None).
        ctx: Accès système (ceux du processus si None).

    Returns:
        0 succès, 1 refus ou échec, 2 erreur d'usage.
    """
    parser = argparse.ArgumentParser(
        prog="linuxtools-gpgkeys",
        description="Importe sur ce poste les sous-clés GPG sauvegardées.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    importer = subparsers.add_parser("import", help="Importer un coffre de sous-clés.")
    importer.add_argument("vault", type=Path, metavar="coffre.kdbx")
    add_dry_run_argument(importer)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    ctx = ctx or runtime.default_ctx()
    try:
        _import_vault(args.vault, ctx, dry_run=args.dry_run)
    except (runtime.GpgKeysError, OSError) as error:
        # OSError : gpgconf introuvable à l'arrêt d'un agent, dossier inaccessible.
        ctx.say(f"Erreur : {error}\n")
        return 1
    except (KeyboardInterrupt, EOFError):
        ctx.say("\nInterrompu.\n")
        return 1
    return 0


def _import_vault(vault_path: Path, ctx: runtime.Ctx, *, dry_run: bool) -> None:
    """Enchaîne la lecture du coffre, l'import et ``gpg.conf``."""
    runtime_dir = ctx.environ.get("XDG_RUNTIME_DIR")
    if not runtime_dir:
        msg = "XDG_RUNTIME_DIR n'est pas défini : pas de dossier en mémoire"
        raise runtime.GpgKeysError(msg)
    # Simulation comprise : le coffre y est déjà lu et inspecté.
    runtime.require_tmpfs(Path(runtime_dir), ctx)
    with tempfile.TemporaryDirectory(prefix="gk-", dir=runtime_dir) as temporary:
        base = Path(temporary)
        # Sans ce contrôle, un coffre absent passerait pour un mot de passe refusé.
        _check_vault_file(vault_path)
        password = ctx.ask_secret(f"Mot de passe du coffre {vault_path.name} : ")
        data, key = read_subkeys(vault_path, password, base, ctx)
        ctx.say("Coffre lu et contrôlé : sous-clés seules, sans la clé maître.\n")
        home = Path(ctx.environ.get("GNUPGHOME") or Path.home() / ".gnupg")
        if dry_run:
            ctx.say(
                f"Simulation : les sous-clés de {key.fingerprint} seraient importées "
                f"dans {home}, avec la confiance ultime, puis contrôlées.\n"
            )
        else:
            import_subkeys(runtime.Keyring(home, ctx), data, key, ctx)
        if dry_run:
            propose_gpg_conf(home, ctx, dry_run=True)
            return
        conf = home / "gpg.conf"
        conf_existed = conf.exists()
        with _step(_Step.CONF, ctx):
            propose_gpg_conf(home, ctx, dry_run=False)
        written = f"sous-clés dans {home}"
        if not conf_existed and conf.exists():
            written += f", et {conf}"
        _recap(key, written, ctx)


def _recap(key: runtime.Key, written: str, ctx: runtime.Ctx) -> None:
    """Résume l'import, sans aucun secret."""
    ctx.say(f"Import terminé : {key.fingerprint}\n")
    labels = {"s": "signature", "e": "chiffrement", "a": "authentification"}
    for sub in key.subkeys:
        end = "sans expiration"
        if sub.expires is not None:
            end = f"expire le {datetime.fromtimestamp(sub.expires, tz=UTC).date()}"
        usage = ", ".join(labels[c] for c in sub.capabilities if c in labels)
        ctx.say(f"  {usage} : {end}\n")
    ctx.say(f"Écrit : {written}\n")
    # L'outil ne monte ni ne démonte rien : le support reste à l'utilisateur.
    ctx.say("Reste à faire : démonter la clé USB des sous-clés et la ranger.\n")
    ctx.say(
        "Option, pour une phrase propre à ce poste : "
        f"gpg --edit-key {key.fingerprint} passwd\n"
    )


if __name__ == "__main__":
    sys.exit(main())
