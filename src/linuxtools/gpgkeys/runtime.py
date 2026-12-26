"""Session live et briques communes de l'automatisation des clés GPG.

Ce fichier est copié sur une clé USB puis lancé par ``/usr/bin/python3 -I`` :
stdlib seule, aucun import de ``linuxtools``, syntaxe lisible par Python 3.11,
binaires en chemins absolus. Aucun journal.
"""

from __future__ import annotations

import enum
import getpass
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

GPG = "/usr/bin/gpg"
GPGCONF = "/usr/bin/gpgconf"
KEEPASSXC_CLI = "/usr/bin/keepassxc-cli"

# Bloc « ~/.gnupg/gpg.conf » du workflow 2026 (§ 2), à l'identique.
GPG_CONF = """\
# Affichage
keyid-format 0xlong
with-fingerprint
list-options show-uid-validity
verify-options show-uid-validity

# Préférences, du plus fort au plus faible
personal-cipher-preferences AES256 AES192 AES
personal-digest-preferences SHA512 SHA384 SHA256
personal-compress-preferences ZLIB BZIP2 ZIP Uncompressed
default-preference-list SHA512 SHA384 SHA256 AES256 AES192 AES ZLIB BZIP2 ZIP \
Uncompressed

# Certifications
cert-digest-algo SHA512
weak-digest SHA1

# Exports sans les signatures de tiers
export-options export-minimal
"""
AGENT_CONF = "no-allow-external-cache\n"
MAX_EXPORT_BYTES = 1_000_000
MIN_FREE_BYTES = 1_048_576
# Donnée fixe signée puis chiffrée pour prouver que les sous-clés servent.
_PROOF = b"linuxtools-gpgkeys : preuve\n"
# mountinfo écrit espace, tabulation, saut de ligne et « \ » en octal (\040).
_OCTAL_ESCAPE = re.compile(r"\\([0-7]{3})")
# Jusqu'au point de montage : id, parent, majeur:mineur, racine, point.
_MOUNT_FIELDS = 5
# Nom de l'opération d'une commande gpg, pour les messages d'erreur.
_OPERATIONS = {
    "--list-secret-keys": "lecture des clés secrètes",
    "--list-keys": "lecture des clés publiques",
    "--quick-generate-key": "génération de la clé maître",
    "--quick-add-key": "ajout d'une sous-clé",
    "--export": "export de la clé publique",
    "--export-secret-keys": "export de la clé secrète",
    "--export-secret-subkeys": "export des sous-clés",
    "--dearmor": "conversion en binaire",
    "--import": "import de la clé",
    "--import-ownertrust": "accord de la confiance",
    "--clearsign": "signature d'essai",
    "--verify": "vérification de la signature d'essai",
    "--encrypt": "chiffrement d'essai",
    "--decrypt": "déchiffrement d'essai",
}


class GpgKeysError(Exception):
    """Refus ou échec, avec un message destiné à l'utilisateur."""


Runner = Callable[
    [Sequence[str], bytes | None, Mapping[str, str], tuple[int, ...]],
    subprocess.CompletedProcess[bytes],
]


@dataclass(frozen=True)
class Ctx:
    """Accès système, injectés pour les tests."""

    run: Runner
    ask: Callable[[str], str]
    ask_secret: Callable[[str], str]
    say: Callable[[str], None]
    root: Path  # racine de /sys et /proc
    environ: Mapping[str, str]


@dataclass(frozen=True)
class Subkey:
    """Sous-clé lue dans un trousseau."""

    fingerprint: str
    capabilities: str  # lettres minuscules : "s", "e", "a"
    algorithm: str  # "ed25519", "cv25519"
    expires: int | None  # secondes depuis 1970
    has_secret: bool


@dataclass(frozen=True)
class Key:
    """Clé maître lue dans un trousseau, avec ses sous-clés."""

    fingerprint: str
    uid: str
    capabilities: str
    algorithm: str
    expires: int | None
    has_secret: bool
    subkeys: tuple[Subkey, ...]


def default_run(
    argv: Sequence[str],
    data: bytes | None,
    env: Mapping[str, str],
    pass_fds: tuple[int, ...],
) -> subprocess.CompletedProcess[bytes]:
    """Lance la commande sans shell et capture les deux sorties.

    Aucun délai maximal : ``gpg`` attend la saisie de la phrase.

    Args:
        argv: Commande et arguments (chemin absolu en tête).
        data: Octets transmis sur l'entrée standard.
        env: Environnement complet du processus.
        pass_fds: Descripteurs laissés ouverts pour le processus.

    Returns:
        Le processus terminé.

    Raises:
        OSError: Si le programme est introuvable ou non exécutable.
    """
    # S603 : argv en liste, sans shell, binaire en chemin absolu (jamais de $PATH).
    return subprocess.run(  # noqa: S603
        list(argv),
        input=data,
        env=dict(env),
        pass_fds=pass_fds,
        capture_output=True,
        check=False,
    )


def parse_keys(colons: str) -> list[Key]:
    """Lit la sortie ``--with-colons`` de gpg.

    Args:
        colons: Sortie de ``--list-keys`` ou ``--list-secret-keys``.

    Returns:
        Les clés dans l'ordre de la sortie.
    """
    # Chaque clé : [enregistrement maître, enregistrements de ses sous-clés].
    records: list[tuple[dict[str, str], list[dict[str, str]]]] = []
    current: dict[str, str] = {}
    for line in colons.splitlines():
        fields = line.split(":")
        kind = fields[0]
        if kind in {"sec", "pub", "ssb", "sub"}:
            current = {
                "capabilities": "".join(c for c in fields[11] if c.islower()),
                "algorithm": fields[16],
                "expires": fields[6],
                "presence": fields[14],  # champ 15 : "+" ou "#"
            }
            if kind in {"sec", "pub"}:
                records.append((current, []))
            else:
                records[-1][1].append(current)
        elif kind == "fpr":
            current["fingerprint"] = fields[9]
        elif kind == "uid":
            records[-1][0].setdefault("uid", fields[9])
    return [_key(primary, subkeys) for primary, subkeys in records]


def _key(primary: dict[str, str], subkeys: list[dict[str, str]]) -> Key:
    """Fige les champs lus d'une clé et de ses sous-clés."""
    return Key(
        fingerprint=primary["fingerprint"],
        uid=primary.get("uid", ""),
        capabilities=primary["capabilities"],
        algorithm=primary["algorithm"],
        expires=int(primary["expires"]) if primary["expires"] else None,
        has_secret=primary["presence"] == "+",
        subkeys=tuple(
            Subkey(
                fingerprint=sub["fingerprint"],
                capabilities=sub["capabilities"],
                algorithm=sub["algorithm"],
                expires=int(sub["expires"]) if sub["expires"] else None,
                has_secret=sub["presence"] == "+",
            )
            for sub in subkeys
        ),
    )


class Keyring:
    """Trousseau GnuPG d'un dossier donné, toujours passé par ``--homedir``."""

    def __init__(self, home: Path, ctx: Ctx) -> None:
        self._home = home
        self._ctx = ctx

    @property
    def ctx(self) -> Ctx:
        """Accès système du trousseau, pour ses trousseaux jetables."""
        return self._ctx

    def exists(self) -> bool:
        """Dit si le dossier du trousseau existe (gpg échoue sur un dossier absent)."""
        return self._home.is_dir()

    def create_home(self) -> None:
        """Crée le dossier en 0700 s'il manque, sans toucher à un dossier présent.

        Raises:
            OSError: Si le dossier ne peut pas être créé.
        """
        self._home.mkdir(mode=0o700, parents=True, exist_ok=True)

    def setup(self) -> None:
        """Crée le dossier en 0700 avec ses ``gpg.conf`` et ``gpg-agent.conf``.

        Les deux fichiers sont réécrits : réservé à un trousseau dédié à l'outil,
        jamais à celui de l'utilisateur.

        Raises:
            GpgKeysError: Si le dossier ou un fichier ne peut pas être écrit.
        """
        try:
            self._home.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._home.chmod(0o700)
            (self._home / "gpg.conf").write_text(GPG_CONF, encoding="utf-8")
            (self._home / "gpg-agent.conf").write_text(AGENT_CONF, encoding="utf-8")
        except OSError as error:
            msg = f"trousseau {self._home} impossible à préparer : {error.strerror}"
            raise GpgKeysError(msg) from error

    def list_secret(self) -> list[Key]:
        """Liste les clés secrètes du trousseau (liste vide permise).

        Raises:
            GpgKeysError: Si gpg échoue.
        """
        output = self._gpg(["--with-colons", "--list-secret-keys"])
        return parse_keys(output.decode("utf-8", errors="replace"))

    def list_public(self) -> list[Key]:
        """Liste toutes les clés du trousseau, avec ou sans partie secrète.

        Raises:
            GpgKeysError: Si gpg échoue.
        """
        output = self._gpg(["--with-colons", "--list-keys"])
        return parse_keys(output.decode("utf-8", errors="replace"))

    def generate_primary(self, uid: str) -> None:
        """Génère la clé maître : ed25519, certification seule, sans expiration.

        Args:
            uid: Identité « Nom <adresse> ».

        Raises:
            GpgKeysError: Si gpg échoue ou si la phrase est annulée.
        """
        self._gpg(["--quick-generate-key", "--", uid, "ed25519", "cert", "never"])

    def add_subkey(
        self, fingerprint: str, algorithm: str, usage: str, expire: str
    ) -> None:
        """Ajoute une sous-clé à la clé maître.

        Args:
            fingerprint: Empreinte de la maître.
            algorithm: ``ed25519`` ou ``cv25519``.
            usage: ``sign``, ``encr`` ou ``auth``.
            expire: Durée de validité, par exemple ``2y``.

        Raises:
            GpgKeysError: Si gpg échoue ou si la phrase est annulée.
        """
        self._gpg(["--quick-add-key", "--", fingerprint, algorithm, usage, expire])

    def export_public(self, fingerprint: str) -> bytes:
        """Exporte la clé publique en ASCII.

        Raises:
            GpgKeysError: Si gpg échoue ou n'exporte rien.
        """
        return self._output(["--armor", "--export", "--", fingerprint])

    def export_secret(self, fingerprint: str) -> bytes:
        """Exporte la clé secrète complète en ASCII.

        Raises:
            GpgKeysError: Si gpg échoue ou n'exporte rien.
        """
        return self._output(["--armor", "--export-secret-keys", "--", fingerprint])

    def export_secret_subkeys(self, fingerprint: str) -> bytes:
        """Exporte les sous-clés secrètes, sans la maître, en ASCII.

        Raises:
            GpgKeysError: Si gpg échoue ou n'exporte rien.
        """
        return self._output(["--armor", "--export-secret-subkeys", "--", fingerprint])

    def dearmor(self, armored: bytes) -> bytes:
        """Rend la forme binaire d'un bloc ASCII.

        Raises:
            GpgKeysError: Si gpg échoue ou ne rend rien.
        """
        return self._output(["--dearmor"], armored)

    def revocation(self, fingerprint: str) -> bytes:
        """Lit le certificat de révocation créé par GnuPG à la génération.

        Raises:
            GpgKeysError: Si le certificat est absent, illisible ou vide.
        """
        path = self._home / "openpgp-revocs.d" / f"{fingerprint}.rev"
        try:
            certificate = path.read_bytes()
        except OSError as error:
            msg = f"certificat de révocation illisible : {path} ({error.strerror})"
            raise GpgKeysError(msg) from error
        if not certificate:
            msg = f"certificat de révocation vide : {path}"
            raise GpgKeysError(msg)
        return certificate

    def import_key(self, data: bytes) -> None:
        """Importe une clé dans le trousseau.

        Raises:
            GpgKeysError: Si gpg échoue.
        """
        self._gpg(["--import"], data)

    def trust_ultimate(self, fingerprint: str) -> None:
        """Accorde la confiance ultime à cette seule empreinte.

        Raises:
            GpgKeysError: Si gpg échoue.
        """
        self._gpg(["--import-ownertrust"], f"{fingerprint}:6:\n".encode("ascii"))

    def prove(self, fingerprint: str) -> None:
        """Prouve que les sous-clés signent, chiffrent et déchiffrent.

        Raises:
            GpgKeysError: Au premier échec, ou si le clair relu diffère.
        """
        signed = self._output(["--local-user", fingerprint, "--clearsign"], _PROOF)
        self._gpg(["--verify"], signed)
        cipher = self._output(["--encrypt", "--recipient", fingerprint], _PROOF)
        if self._output(["--decrypt"], cipher) != _PROOF:
            msg = "la donnée déchiffrée diffère de la donnée chiffrée"
            raise GpgKeysError(msg)

    def kill_agent(self) -> None:
        """Arrête les démons de ce trousseau, sans échouer s'il n'y en a pas."""
        self._ctx.run(
            [GPGCONF, "--homedir", str(self._home), "--kill", "all"],
            None,
            self._ctx.environ,
            (),
        )

    def _output(self, args: Sequence[str], data: bytes | None = None) -> bytes:
        """Comme ``_gpg``, mais une sortie vide vaut échec."""
        output = self._gpg(args, data)
        if not output:
            msg = f"gpg n'a rien rendu : {_operation(args)}, sortie vide"
            raise GpgKeysError(msg)
        return output

    def _gpg(self, args: Sequence[str], data: bytes | None = None) -> bytes:
        """Lance gpg sur ce trousseau et rend sa sortie standard."""
        try:
            result = self._ctx.run(
                [
                    GPG,
                    "--homedir",
                    str(self._home),
                    "--charset",
                    "utf-8",
                    "--batch",
                    *args,
                ],
                data,
                self._ctx.environ,
                (),
            )
        except OSError as error:
            msg = f"{GPG} ne peut pas être lancé : {error.strerror}"
            raise GpgKeysError(msg) from error
        if result.returncode != 0:
            # La sortie peut porter du secret : seul le code est rapporté.
            msg = f"gpg a échoué : {_operation(args)} (code {result.returncode})"
            raise GpgKeysError(msg)
        return result.stdout


def _operation(args: Sequence[str]) -> str:
    """Nom de l'opération : la première option connue précède toute saisie."""
    return next(_OPERATIONS[arg] for arg in args if arg in _OPERATIONS)


def inspect_export(data: bytes, base: Path, ctx: Ctx) -> Key:
    """Dit ce que contient un fichier de clé, par import dans un trousseau jetable.

    ``--show-keys`` affiche de la même façon une maître secrète et une maître
    absente : seul un import les distingue.

    Args:
        data: Contenu du fichier de clé.
        base: Dossier en mémoire, à chemin court, où créer le trousseau jetable.
        ctx: Accès système.

    Returns:
        L'unique clé secrète importée.

    Raises:
        GpgKeysError: Si gpg échoue, si le fichier ne porte pas exactement une
            clé, secrète, ou s'il dépasse ``MAX_EXPORT_BYTES``.
    """
    if len(data) > MAX_EXPORT_BYTES:
        msg = f"fichier de clé trop gros (plus de {MAX_EXPORT_BYTES} octets)"
        raise GpgKeysError(msg)
    # Nom court : le chemin du socket de l'agent est limité en longueur.
    home = Path(tempfile.mkdtemp(prefix="g-", dir=base))
    keyring = Keyring(home, ctx)
    try:
        keyring.import_key(data)
        keys = keyring.list_secret()
        public = keyring.list_public()
    finally:
        try:
            keyring.kill_agent()
        finally:
            shutil.rmtree(home)
    # La liste publique compte aussi la clé d'un tiers, qui sinon entrerait
    # dans le trousseau du poste à l'import.
    if len(keys) != 1 or len(public) != 1:
        msg = (
            "une seule clé attendue, avec sa partie secrète : "
            f"{len(public)} clés dont {len(keys)} secrètes"
        )
        raise GpgKeysError(msg)
    return keys[0]


class Vault:
    """Coffre KeePass dédié ; le mot de passe ne sort que par l'entrée standard."""

    def __init__(self, path: Path, password: str, config_home: Path, ctx: Ctx) -> None:
        self._path = path
        self._password = password
        self._config_home = config_home
        self._ctx = ctx

    def __repr__(self) -> str:
        """Montre le chemin seul, jamais le mot de passe."""
        return f"Vault({str(self._path)!r})"

    def create(self, entry: str, attachments: Mapping[str, bytes]) -> None:
        """Crée le coffre, son entrée et ses pièces jointes, sans rien remplacer.

        Args:
            entry: Nom de l'unique entrée.
            attachments: Contenu de chaque pièce jointe, par nom.

        Raises:
            GpgKeysError: Si keepassxc-cli échoue.
        """
        path = str(self._path)
        # -t 1000 : sans lui, l'ouverture du coffre ne coûte que 0,04 s.
        self._cli(["db-create", "-q", "-p", "-t", "1000", path], lines=2)
        self._cli(["add", "-q", path, entry])
        for name, content in attachments.items():
            descriptor = os.memfd_create(name)
            try:
                os.write(descriptor, content)
                source = f"/proc/self/fd/{descriptor}"
                self._cli(
                    ["attachment-import", "-q", path, entry, name, source],
                    pass_fds=(descriptor,),
                )
            finally:
                os.close(descriptor)

    def read(self, entry: str, name: str) -> bytes:
        """Sort une pièce jointe du coffre, en mémoire.

        Args:
            entry: Nom de l'entrée.
            name: Nom de la pièce jointe.

        Returns:
            Le contenu de la pièce.

        Raises:
            GpgKeysError: Si keepassxc-cli échoue ou si la pièce dépasse
                ``MAX_EXPORT_BYTES``.
        """
        content = self._export(entry, name)
        if len(content) > MAX_EXPORT_BYTES:
            msg = f"pièce jointe trop grosse : {name}"
            raise GpgKeysError(msg)
        return content

    def contains(self, entry: str, name: str) -> bool:
        """Dit si la pièce jointe est dans le coffre, quelle que soit sa taille.

        Tout échec de keepassxc-cli rend ``False`` : à n'appeler qu'après une
        lecture réussie avec le même mot de passe.
        """
        try:
            self._export(entry, name)
        except GpgKeysError:
            return False
        return True

    def _export(self, entry: str, name: str) -> bytes:
        """Exporte la pièce en mémoire ; la lit au plus à un octet de la borne."""
        descriptor = os.memfd_create(name)
        try:
            target = f"/proc/self/fd/{descriptor}"
            self._cli(
                ["attachment-export", "-q", str(self._path), entry, name, target],
                pass_fds=(descriptor,),
            )
            # Un octet de plus que la borne : distingue « à la borne » de « trop ».
            return os.pread(descriptor, MAX_EXPORT_BYTES + 1, 0)
        finally:
            os.close(descriptor)

    def _cli(
        self, args: Sequence[str], *, lines: int = 1, pass_fds: tuple[int, ...] = ()
    ) -> None:
        """Lance keepassxc-cli, le mot de passe répété ``lines`` fois en entrée."""
        try:
            result = self._ctx.run(
                [KEEPASSXC_CLI, *args],
                f"{self._password}\n".encode() * lines,
                {**self._ctx.environ, "XDG_CONFIG_HOME": str(self._config_home)},
                pass_fds,
            )
        except OSError as error:
            msg = f"{KEEPASSXC_CLI} ne peut pas être lancé : {error.strerror}"
            raise GpgKeysError(msg) from error
        if result.returncode != 0:
            # Ni sortie ni détail : ils pourraient porter un secret.
            msg = "mot de passe refusé ou coffre altéré"
            raise GpgKeysError(msg)


def _mounts(ctx: Ctx) -> list[tuple[str, Path, str]]:
    """Lit ``mountinfo`` : (majeur:mineur, point de montage, type) par montage.

    Raises:
        OSError: Si le fichier est illisible.
        GpgKeysError: Si une ligne n'a pas la forme attendue.
    """
    # Octets puis « \n » seul : ni un nom non UTF-8 ni un « \r » dans le nom d'un
    # montage ne doivent casser la lecture.
    content = (ctx.root / "proc/self/mountinfo").read_bytes()
    mounts: list[tuple[str, Path, str]] = []
    for line in content.decode("utf-8", errors="surrogateescape").split("\n"):
        if not line:
            continue
        head, _, tail = line.partition(" - ")
        fields = head.split(" ")
        if len(fields) < _MOUNT_FIELDS or not tail:
            msg = "proc/self/mountinfo : ligne inattendue"
            raise GpgKeysError(msg)
        point = _OCTAL_ESCAPE.sub(lambda found: chr(int(found[1], 8)), fields[4])
        mounts.append((fields[2], Path(point), tail.split(" ")[0]))
    return mounts


def _device_number(device: int) -> str:
    """« majeur:mineur » d'un ``st_dev``, comme dans ``mountinfo`` et ``/sys``."""
    return f"{os.major(device)}:{os.minor(device)}"


def require_tmpfs(path: Path, ctx: Ctx) -> None:
    """Prouve qu'un dossier est en mémoire (tmpfs), avant d'y écrire un secret.

    Args:
        path: Dossier existant.
        ctx: Accès système (``root`` porte ``/proc``).

    Raises:
        GpgKeysError: Si le tmpfs n'est pas prouvé, quelle qu'en soit la raison.
    """
    try:
        resolved = path.resolve(strict=True)
        number = _device_number(resolved.stat().st_dev)
        mounts = _mounts(ctx)
    except (OSError, RuntimeError) as error:  # RuntimeError : boucle de liens
        msg = f"{path} : tmpfs non prouvé ({error})"
        raise GpgKeysError(msg) from error
    retained = None
    depth = 0
    for device_number, point, kind in mounts:
        # Le plus profond l'emporte ; à égalité, le dernier monté recouvre.
        if resolved.is_relative_to(point) and len(point.parts) >= depth:
            retained, depth = (device_number, kind), len(point.parts)
    # Le périphérique écarte un montage profond masqué par un montage parent.
    if retained != (number, "tmpfs"):
        msg = f"{path} : n'est pas sur un tmpfs, aucun secret n'y sera écrit"
        raise GpgKeysError(msg)


def check_support(path: Path, ctx: Ctx) -> int:
    """Vérifie LUKS + ext4 sans root et rend le numéro de périphérique.

    Args:
        path: Dossier du support, là où ira le coffre.
        ctx: Accès système (``root`` porte ``/sys`` et ``/proc``).

    Returns:
        Le numéro de périphérique du support.

    Raises:
        GpgKeysError: Au moindre doute sur le support, avec la raison.
    """
    try:
        if not path.is_dir():
            msg = f"support refusé, {path} : ce n'est pas un dossier"
            raise GpgKeysError(msg)
        device = path.stat().st_dev
        number = _device_number(device)
        uuid = (ctx.root / "sys/dev/block" / number / "dm/uuid").read_text("ascii")
        mounts = _mounts(ctx)
        space = os.statvfs(path)
    except OSError as error:
        msg = f"support refusé, {path} : {error.strerror} ({error.filename})"
        raise GpgKeysError(msg) from error
    except UnicodeDecodeError as error:
        msg = f"support refusé, {path} : dm/uuid illisible"
        raise GpgKeysError(msg) from error
    if not uuid.startswith("CRYPT-LUKS"):
        msg = f"support refusé, {path} : pas un volume LUKS"
        raise GpgKeysError(msg)
    types = {fstype for device_number, _, fstype in mounts if device_number == number}
    if types != {"ext4"}:
        msg = f"support refusé, {path} : ext4 attendu"
        raise GpgKeysError(msg)
    if not os.access(path, os.W_OK):
        msg = f"support refusé, {path} : pas de droit d'écriture"
        raise GpgKeysError(msg)
    if space.f_bavail * space.f_frsize < MIN_FREE_BYTES:
        msg = f"support refusé, {path} : pas assez de place libre"
        raise GpgKeysError(msg)
    return device


def publish(source: Path, destination: Path) -> None:
    """Copie un coffre terminé : fichier complet et relu, ou rien.

    Args:
        source: Coffre construit en mémoire.
        destination: Nom final sur le support, jamais remplacé.

    Raises:
        GpgKeysError: Si le nom existe déjà, si la relecture diffère, si
            l'écriture échoue ou si le temporaire reste sur le support.
    """
    temporary = destination.with_name(f".{destination.name}.tmp-{secrets.token_hex(4)}")
    problems: list[str] = []
    cause: OSError | None = None
    try:
        content = source.read_bytes()
        write_private(temporary, content)
        if temporary.read_bytes() != content:
            problems.append("la relecture diffère de l'original")
        else:
            os.link(temporary, destination)
            _sync_directory(destination.parent)
    except FileExistsError as error:
        problems.append("le fichier existe déjà, rien n'est remplacé")
        cause = error
    except OSError as error:
        problems.append(str(error.strerror))
        cause = error
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            problems.append(f"temporaire à retirer à la main : {temporary}")
    if problems:
        msg = f"publication de {destination} : {' ; '.join(problems)}"
        raise GpgKeysError(msg) from cause


def write_private(path: Path, content: bytes) -> None:
    """Crée ``path`` en 0600, sans rien remplacer, et le pousse sur le support.

    Args:
        path: Fichier à créer ; un lien symbolique n'est pas suivi.
        content: Contenu complet du fichier.

    Raises:
        OSError: Si le nom existe déjà ou si l'écriture échoue.
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, 0o600), "wb") as stream:
        os.fchmod(stream.fileno(), 0o600)  # quel que soit l'umask
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
        # Sans cache, la relecture interroge le support lui-même.
        os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def _sync_directory(path: Path) -> None:
    """Pousse les entrées du dossier sur le support."""
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class VaultKind(enum.StrEnum):
    """Les deux coffres : clé maître, ou sous-clés seules."""

    MASTER = "maitre"
    SUBKEYS = "sous-cles"


ATTACHMENTS = {
    VaultKind.MASTER: (
        "secret_key.asc",
        "secret_key.gpg",
        "public_key.asc",
        "revocation.rev",
    ),
    VaultKind.SUBKEYS: ("secret_subkeys.asc", "public_key.asc"),
}


def vault_name(fingerprint: str, kind: VaultKind) -> str:
    """Nom du coffre d'une clé sur un support."""
    return f"gpg-{fingerprint}-{kind}.kdbx"


def parse_vault_name(name: str) -> tuple[str, VaultKind] | None:
    """Relit un nom écrit par ``vault_name`` : (empreinte, type), sinon None."""
    found = re.search(r"[0-9A-F]{40}", name)
    if found is not None:
        for kind in VaultKind:
            # Comparaison au nom reconstruit : le format reste dans vault_name.
            if name == vault_name(found[0], kind):
                return found[0], kind
    return None


def collect(keyring: Keyring, fingerprint: str, kind: VaultKind) -> dict[str, bytes]:
    """Sort du trousseau les pièces d'un coffre.

    Args:
        keyring: Trousseau qui porte la clé.
        fingerprint: Empreinte de la maître.
        kind: Coffre de la maître ou des sous-clés.

    Returns:
        Le contenu de chaque pièce de ``ATTACHMENTS[kind]``.

    Raises:
        GpgKeysError: Si un export échoue ou reste vide.
    """
    public = keyring.export_public(fingerprint)
    if kind is VaultKind.SUBKEYS:
        return {
            "secret_subkeys.asc": keyring.export_secret_subkeys(fingerprint),
            "public_key.asc": public,
        }
    # Un seul export secret (deux exports diffèrent) : le binaire en est tiré.
    armored = keyring.export_secret(fingerprint)
    return {
        "secret_key.asc": armored,
        "secret_key.gpg": keyring.dearmor(armored),
        "public_key.asc": public,
        "revocation.rev": keyring.revocation(fingerprint),
    }


# Signature fixée par le plan, chaque argument est une donnée distincte.
def verify_vault(  # noqa: PLR0913, PLR0917
    vault: Vault,
    kind: VaultKind,
    fingerprint: str,
    keyring: Keyring,
    base: Path,
    originals: Mapping[str, bytes] | None = None,
) -> None:
    """Contrôle qu'un coffre porte exactement la sauvegarde attendue.

    Args:
        vault: Coffre à vérifier.
        kind: Coffre de la maître ou des sous-clés.
        fingerprint: Empreinte de la clé sauvegardée.
        keyring: Trousseau qui a produit la sauvegarde.
        base: Dossier en mémoire pour le trousseau jetable.
        originals: Pièces d'un coffre neuf, comparées octet à octet.

    Raises:
        GpgKeysError: Au premier écart, avec le nom de la pièce.
    """
    pieces = _read_pieces(vault, fingerprint, ATTACHMENTS[kind])
    for name, content in pieces.items():
        if originals is not None and originals[name] != content:
            msg = f"{name} : diffère de l'original"
            raise GpgKeysError(msg)
    # La première pièce de chaque table est la clé secrète en ASCII.
    secret = ATTACHMENTS[kind][0]
    key = _inspect_piece(secret, pieces[secret], base, keyring.ctx)
    _check_identity(secret, key, fingerprint, keyring)
    expected = {"public_key.asc": keyring.export_public(fingerprint)}
    if kind is VaultKind.MASTER:
        if not key.has_secret:
            msg = f"{secret} : la clé maître secrète est absente"
            raise GpgKeysError(msg)
        expected["secret_key.gpg"] = keyring.dearmor(pieces[secret])
        expected["revocation.rev"] = keyring.revocation(fingerprint)
    elif key.has_secret:
        msg = f"{secret} : porte la clé maître secrète"
        raise GpgKeysError(msg)
    for name, content in expected.items():
        if pieces[name] != content:
            msg = f"{name} : diffère de la clé du trousseau"
            raise GpgKeysError(msg)
    if kind is VaultKind.SUBKEYS:
        check_no_master_piece(vault, fingerprint)


def _read_pieces(vault: Vault, entry: str, names: Sequence[str]) -> dict[str, bytes]:
    """Sort les pièces du coffre ; l'échec nomme la pièce."""
    pieces: dict[str, bytes] = {}
    for name in names:
        try:
            pieces[name] = vault.read(entry, name)
        except GpgKeysError as error:
            msg = f"{name} : {error}"
            raise GpgKeysError(msg) from error
    return pieces


def _inspect_piece(name: str, data: bytes, base: Path, ctx: Ctx) -> Key:
    """``inspect_export`` dont l'échec nomme la pièce."""
    try:
        return inspect_export(data, base, ctx)
    except GpgKeysError as error:
        msg = f"{name} : {error}"
        raise GpgKeysError(msg) from error


def _check_identity(name: str, key: Key, fingerprint: str, keyring: Keyring) -> None:
    """Même maître que prévu, et toutes les sous-clés secrètes du trousseau."""
    if key.fingerprint != fingerprint:
        msg = f"{name} : autre empreinte que {fingerprint}"
        raise GpgKeysError(msg)
    held = {sub.fingerprint for sub in key.subkeys if sub.has_secret}
    expected = {
        sub.fingerprint
        for known in keyring.list_secret()
        if known.fingerprint == fingerprint
        for sub in known.subkeys
    }
    if not held or held != expected:
        msg = f"{name} : sous-clés secrètes différentes de celles du trousseau"
        raise GpgKeysError(msg)


def check_no_master_piece(vault: Vault, fingerprint: str) -> None:
    """Aucune pièce propre au coffre maître dans celui des sous-clés.

    À n'appeler qu'après une lecture réussie (voir ``Vault.contains``).

    Raises:
        GpgKeysError: Si une pièce de la maître est présente, ou si la pièce
            témoin ne sort plus : les recherches négatives ne prouvent alors rien.
    """
    shared = ATTACHMENTS[VaultKind.SUBKEYS]
    for name in ATTACHMENTS[VaultKind.MASTER]:
        if name not in shared and vault.contains(fingerprint, name):
            msg = f"{name} : n'a rien à faire dans le coffre des sous-clés"
            raise GpgKeysError(msg)
    # ``contains`` rend False pour tout échec de keepassxc-cli (support retiré) :
    # la pièce témoin doit encore sortir après les recherches.
    try:
        vault.read(fingerprint, "public_key.asc")
    except GpgKeysError as error:
        msg = f"public_key.asc : {error} ; contrôle des pièces non concluant"
        raise GpgKeysError(msg) from error


def ask_password(prompt: str) -> str:
    """Saisit un mot de passe sans écho.

    Raises:
        GpgKeysError: Si la saisie ne peut pas être masquée.
    """
    try:
        with warnings.catch_warnings():
            # Sans terminal, getpass avertit puis lit en clair : on refuse avant.
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass(prompt)
    except getpass.GetPassWarning as error:
        msg = "saisie masquée impossible : lancer la commande dans un terminal"
        raise GpgKeysError(msg) from error


def _say(text: str) -> None:
    """Écrit sur la sortie standard, sans lever sur un chemin non UTF-8.

    Ce que l'encodage de la sortie ne sait pas écrire (les surrogates d'un nom de
    fichier, ou un accent sous ASCII) s'affiche en ``backslashreplace``.
    """
    encoding = sys.stdout.encoding or "utf-8"
    sys.stdout.write(text.encode(encoding, "backslashreplace").decode(encoding))


def default_ctx() -> Ctx:
    """Accès système réels, avec ``GPG_TTY`` si l'entrée est un terminal."""
    environ = dict(os.environ)
    if sys.stdin.isatty():
        environ["GPG_TTY"] = os.ttyname(sys.stdin.fileno())
    return Ctx(
        run=default_run,
        ask=input,
        ask_secret=ask_password,
        say=_say,
        root=Path("/"),
        environ=environ,
    )
