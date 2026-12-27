"""Échanges avec une CA privée par l'outil ``step``."""

import base64
import json
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes

from linuxtools.commands.base import CommandExecutor
from linuxtools.filesystem.atomic import write_bytes_atomic
from linuxtools.pki.certificate import (
    MAX_PEM_BYTES,
    Authority,
    _dns_name,
    _printable,
)
from linuxtools.pki.exceptions import StepError, TokenError

STEP_TIMEOUT_S = 30
_MAX_TOKEN_BYTES = 8 * 1024
# Trois parties en base64url : en-tête, charge, signature.
_JWT = re.compile(r"[A-Za-z0-9_-]+\.([A-Za-z0-9_-]+)\.[A-Za-z0-9_-]+")
_SHA256_HEX = re.compile(r"[0-9a-fA-F]{64}")
# Séquences de couleur que ``step`` écrit même hors d'un terminal.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# Lignes d'habillage de ``step`` : elles repousseraient la cause hors du message.
_NOISE = ("✔", "Re-run with STEPDEBUG")
_UNREADABLE = "jeton illisible : ce n'est pas un jeton d'enrôlement de step"


@dataclass(frozen=True)
class Token:
    """Jeton d'enrôlement, à usage unique ; sa valeur ne s'affiche jamais.

    Sa signature n'est pas vérifiée : seule la CA le peut.
    """

    name: str
    root_sha256: str
    value: str = field(repr=False)

    @classmethod
    def load(cls, path: Path, name: str) -> Self:
        """Lit un jeton dans un fichier à soi que nul autre compte ne peut lire.

        Raises:
            TokenError: Fichier absent ou trop ouvert, ou jeton refusé par ``parse``.
            ValueError: Nom vide, joker ou mal formé.
        """
        try:
            content = _read_private(path)
        except OSError as exc:
            msg = f"{path} : lecture impossible ({exc.strerror})"
            raise TokenError(msg) from exc
        # « replace » : un octet hors ASCII est refusé par ``parse``, sans
        # ``UnicodeDecodeError``, qui garderait le contenu du fichier.
        return cls.parse(content.decode("ascii", errors="replace"), name)

    @classmethod
    def parse(cls, text: str, name: str) -> Self:
        """Vérifie la forme d'un jeton et le nom qu'il autorise.

        Raises:
            TokenError: Jeton vide, mal formé, ou prévu pour un autre nom.
            ValueError: Nom vide, joker ou mal formé.
        """
        name = _dns_name(name)
        value = text.strip()
        if len(value) > _MAX_TOKEN_BYTES:
            msg = f"jeton trop gros ({_MAX_TOKEN_BYTES} octets au plus)"
            raise TokenError(msg)
        shape = _JWT.fullmatch(value)
        claims = _claims(shape[1]) if shape else None
        # Levé hors de tout ``except`` : les erreurs de décodage gardent le
        # contenu du jeton, qui resterait dans ``__context__``.
        if claims is None:
            raise TokenError(_UNREADABLE)
        subject, names = claims.get("sub"), claims.get("sans")
        # Exactement ce nom : un jeton à deux noms donne un certificat à deux noms.
        if subject != name or names != [name]:
            found = _printable(f"sub {subject!r}, sans {names!r}")
            msg = f"jeton prévu pour un autre usage : attendu {name}, trouvé {found}"
            raise TokenError(msg)
        root_sha256 = claims.get("sha")
        if not isinstance(root_sha256, str) or not _SHA256_HEX.fullmatch(root_sha256):
            msg = "jeton sans empreinte de racine : identité de la CA invérifiable"
            raise TokenError(msg)
        return cls(name, root_sha256.lower(), value)


@dataclass(frozen=True)
class Pair:
    """Clé privée et chaîne rendues par la CA, **non jugées**."""

    # Non jugée, la chaîne pourrait contenir la clé : ni l'une ni l'autre affichée.
    chain: bytes = field(repr=False)
    key: bytes = field(repr=False)


class StepCa:
    """Seul point de contact avec ``step`` et la CA privée."""

    def __init__(
        self, url: str, root: Path, executor: CommandExecutor, *, step: Path
    ) -> None:
        """Vérifie les réglages ; ne contacte pas la CA.

        Raises:
            ValueError: Adresse autre que ``https://hôte[:port]``, chemin relatif, ou
                « = » dans le chemin de ``step``.
            AuthorityError: Racine illisible ou qui n'est pas une CA.
        """
        try:
            parts = urlsplit(url)
        except ValueError:
            parts = None
        # Levé hors du ``except`` : l'erreur de ``urlsplit`` peut citer l'adresse.
        # Reconstruite à l'identique : ni chemin, ni requête, ni fragment.
        if (
            parts is None
            or url != f"https://{parts.netloc}"
            or "@" in parts.netloc
            or not parts.hostname
        ):
            # « @ » annonce un compte, donc peut-être un mot de passe.
            shown = "non recopiée (« @ »)" if "@" in url else repr(url)
            msg = f"adresse de CA invalide, attendu https://hôte[:port] : {shown}"
            raise ValueError(msg)
        _ = parts.port  # lève ValueError sur un port mal écrit
        if not root.is_absolute() or not step.is_absolute():
            msg = f"il faut un chemin absolu pour la racine et step : {root}, {step}"
            raise ValueError(msg)
        # Lancé par ``env``, qui prendrait ce chemin pour une variable.
        if "=" in str(step):
            msg = f"« = » interdit dans le chemin de step : {step}"
            raise ValueError(msg)
        self._url, self._root, self._executor, self._step = url, root, executor, step
        certificate = Authority.private(root).roots[0]
        self._fingerprint = certificate.fingerprint(hashes.SHA256()).hex()

    def check_token(self, token: Token) -> None:
        """Refuse un jeton qui désigne une autre CA que la racine configurée.

        Raises:
            TokenError: Empreinte de racine différente.
        """
        if token.root_sha256 != self._fingerprint:
            msg = (
                f"jeton pour une autre CA que {self._root} : empreinte de racine "
                "différente"
            )
            raise TokenError(msg)

    def enroll(self, token: Token, duration: timedelta, work: Path) -> Pair:
        """Crée une clé et obtient un certificat pour le nom du jeton.

        À ne pas appeler en simulation : un exécuteur en ``dry_run`` ne lance pas
        ``step``, mais la copie du jeton est écrite le temps de l'appel et
        l'erreur levée le dit peut-être consommé. Utiliser ``check_token`` et
        ``health``.

        Args:
            token: Consommé dès que la CA l'a reçu, même si elle refuse ensuite.
            duration: Durée demandée, 1 s au moins ; la CA peut en accorder une autre.
            work: Dossier privé (``Slot.work_dir``).

        Raises:
            ValueError: Durée inférieure à 1 s ; rien n'est écrit ni lancé.
            TokenError: Jeton prévu pour une autre CA ; ``step`` n'est pas lancé.
            StepError: Refus, CA injoignable ou muette, réponse incomplète.
        """
        # « 0s » vaut pour ``step`` la durée par défaut de la CA, et une durée
        # négative consomme le jeton pour rien.
        if duration < timedelta(seconds=1):
            msg = f"durée demandée de {duration.total_seconds()} s : au moins 1 s"
            raise ValueError(msg)
        self.check_token(token)
        with _scratch(work) as steppath:
            # Le jeton passe par les réglages de ``step``, pas par ses arguments,
            # que tout compte du poste peut lire.
            config = steppath / "config"
            config.mkdir(mode=0o700)
            settings = json.dumps({"token": token.value}).encode()
            write_bytes_atomic(config / "defaults.json", settings)
            crt, key = steppath / "new.crt", steppath / "new.key"
            seconds = f"{int(duration.total_seconds())}s"
            arguments = ["certificate", token.name, str(crt), str(key)]
            try:
                self._run(
                    steppath, [*arguments, "--not-after", seconds], token=token.value
                )
                return _read_pair(crt, key)
            except StepError as exc:
                msg = f"{exc} ; le jeton est peut-être consommé : en créer un autre"
                raise StepError(msg) from exc

    def rekey(self, current: Pair, work: Path) -> Pair:
        """Obtient un nouveau certificat et une nouvelle clé avec la paire en cours.

        La paire en cours reste valable, même si l'appel échoue. La durée est celle
        du certificat en cours : la changer demande un nouvel enrôlement.

        Raises:
            StepError: Refus, CA injoignable ou muette, réponse incomplète.
        """
        with _scratch(work) as steppath:
            crt, key = steppath / "current.crt", steppath / "current.key"
            new_crt, new_key = steppath / "new.crt", steppath / "new.key"
            # Deux fichiers : ``step`` refuse la clé et la chaîne réunies.
            write_bytes_atomic(crt, current.chain)
            write_bytes_atomic(key, current.key)
            self._run(
                steppath,
                [
                    "rekey",
                    str(crt),
                    str(key),
                    "--out-cert",
                    str(new_crt),
                    "--out-key",
                    str(new_key),
                ],
            )
            return _read_pair(new_crt, new_key)

    def health(self) -> None:
        """Vérifie que la CA répond et que son identité est la bonne ; n'écrit rien.

        Raises:
            StepError: CA injoignable, muette, ou d'une autre racine.
        """
        # La simulation ne crée aucun dossier : des réglages qui n'existent pas.
        self._run(Path("/nonexistent"), ["health"], probe=True)

    def _run(
        self,
        steppath: Path,
        arguments: list[str],
        *,
        token: str = "",
        probe: bool = False,
    ) -> None:
        """Lance ``step ca`` sans aucune variable héritée.

        ``HOME`` est fixé au dossier de réglages : sans lui, ``step`` refuse tout
        si le compte n'est pas dans ``/etc/passwd``.

        Args:
            steppath: Dossier de réglages de ``step``.
            arguments: Sous-commande de ``step ca`` et ses arguments.
            token: Jeton à masquer dans la sortie d'erreur.
            probe: Lecture seule, faite aussi quand l'exécuteur simule.

        Raises:
            StepError: Code retour non nul, délai dépassé ou sortie illisible.
        """
        command = [
            "/usr/bin/env",
            "-i",
            f"STEPPATH={steppath}",
            f"HOME={steppath}",
            str(self._step),
            "ca",
            *arguments,
            "--ca-url",
            self._url,
            "--root",
            str(self._root),
        ]
        try:
            result = self._executor.run(
                command, stdin="", timeout=STEP_TIMEOUT_S, probe=probe
            )
        except UnicodeDecodeError:
            result = None
        # Levé hors du ``except`` : l'erreur de décodage garde la sortie de ``step``.
        if result is None:
            msg = f"{self._url} : réponse illisible de step"
            raise StepError(msg)
        if not result.return_code:
            return
        cause = _clean(result.stderr, token)
        # -1 : délai dépassé, mais aussi lancement impossible, que la cause dit.
        if result.return_code == -1:
            msg = f"{self._url} : aucune réponse en {STEP_TIMEOUT_S} s"
            if cause:
                msg = f"{msg}, ou lancement impossible ({cause})"
            raise StepError(msg)
        msg = (
            f"{self._url} : step a échoué (code {result.return_code}) : "
            f"{cause or 'aucun détail'}"
        )
        raise StepError(msg)


@contextmanager
def _scratch(work: Path) -> Iterator[Path]:
    """Dossier ``0700`` jetable dans ``work``.

    Un reste impossible à retirer est laissé à ``Slot``, qui le signale.
    """
    try:
        with TemporaryDirectory(dir=work, ignore_cleanup_errors=True) as directory:
            yield Path(directory)
    except OSError as exc:
        msg = f"{work} : dossier de travail inutilisable ({exc.strerror})"
        raise StepError(msg) from exc


def _clean(output: str, token: str) -> str:
    """Sortie de ``step``, non fiable, mise en forme pour un message.

    Sans couleur, ni jeton, ni habillage ; une seule ligne, affichable et bornée.
    """
    text = _ANSI.sub("", output)
    # Partie par partie : la CA ou ``step`` peut n'en répéter qu'une.
    for part in filter(None, token.split(".")):
        text = text.replace(part, "***")
    lines = (line.strip() for line in text.splitlines())
    return _printable(
        " ".join(line for line in lines if line and not line.startswith(_NOISE))
    )


def _read_pair(crt: Path, key: Path) -> Pair:
    """Relit la chaîne et la clé écrites par ``step``."""
    return Pair(chain=_read_pem(crt), key=_read_pem(key))


def _read_pem(path: Path) -> bytes:
    """Contenu d'un fichier rendu par ``step`` : ni vide, ni trop gros."""
    try:
        with path.open("rb") as file:
            content = file.read(MAX_PEM_BYTES + 1)
    except OSError as exc:
        msg = f"step n'a pas rendu {path.name} ({exc.strerror})"
        raise StepError(msg) from exc
    if not 0 < len(content) <= MAX_PEM_BYTES:
        msg = f"step a rendu un fichier {path.name} vide ou trop gros"
        raise StepError(msg)
    return content


def _read_private(path: Path) -> bytes:
    """Lit un fichier ordinaire du compte courant, fermé aux autres comptes."""
    # ``O_NONBLOCK`` : l'ouverture d'un tube n'attend pas d'écrivain.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            msg = f"{path} : pas un fichier ordinaire"
            raise TokenError(msg)
        if info.st_uid != os.geteuid():
            msg = f"{path} : appartient à un autre compte"
            raise TokenError(msg)
        if info.st_mode & 0o077:
            msg = f"{path} : fichier ouvert au groupe ou aux autres (attendu 0600)"
            raise TokenError(msg)
        with os.fdopen(fd, "rb", closefd=False) as file:
            content = file.read(_MAX_TOKEN_BYTES + 1)
    finally:
        os.close(fd)
    if len(content) > _MAX_TOKEN_BYTES:
        msg = f"{path} : fichier trop gros ({_MAX_TOKEN_BYTES} octets au plus)"
        raise TokenError(msg)
    return content


def _claims(payload: str) -> dict[str, object] | None:
    """Charge d'un jeton ; None si elle n'est pas un objet JSON lisible."""
    padding = "=" * (-len(payload) % 4)
    try:
        claims: object = json.loads(base64.urlsafe_b64decode(payload + padding))
    # RecursionError : JSON très imbriqué ; la profondeur qui le déclenche dépend de
    # la version de Python, la taille bornée du jeton ne suffit pas à l'exclure.
    except (ValueError, RecursionError):
        return None
    return claims if isinstance(claims, dict) else None
