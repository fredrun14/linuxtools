"""Déroulés d'enrôlement et de renouvellement d'un composant."""

import os
import re
import stat
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization

from linuxtools.commands.base import CommandExecutor
from linuxtools.filesystem.atomic import write_bytes_atomic
from linuxtools.logging.base import Logger
from linuxtools.pki.certificate import (
    Authority,
    Expected,
    Usage,
    _dns_name,
    _printable,
    check,
)
from linuxtools.pki.deposit import _OPEN_TO_OTHERS, Slot, _open_protected
from linuxtools.pki.exceptions import ConfigError, PkiError, SlotError, TokenError
from linuxtools.pki.step import Pair, StepCa, Token

_MAX_CONFIG_BYTES = 64 * 1024
_REQUIRED = ("name", "pem", "owner", "ca_url", "root")
_OPTIONAL = ("duration", "renew_after", "reload", "step")
# Durée en heures, comme les bornes d'une CA ``step``.
_HOURS = re.compile(r"([0-9]{1,4})h")
_MIN_DURATION = timedelta(hours=1)
_MAX_DURATION = timedelta(hours=9999)
# La CA accorde un peu plus que demandé (168 h 01 pour 168 h).
_DURATION_MARGIN = timedelta(minutes=5)
RELOAD_TIMEOUT_S = 30


@dataclass(frozen=True)
class PkiConfig:
    """Réglages d'un composant.

    Attributes:
        name: Nom certifié, en minuscules (``npm``).
        pem: Fichier de la clé et de sa chaîne.
        owner: Compte qui lit ce fichier.
        ca_url: Adresse ``https`` de la CA.
        root: Racine de la CA.
        duration: Durée demandée à l'enrôlement.
        renew_after: Part de la durée écoulée avant de renouveler.
        reload: Commande de rechargement ; vide si aucune.
        step: Chemin de ``step``.

    Raises:
        ConfigError: Valeur invalide.
    """

    name: str
    pem: Path
    owner: str
    ca_url: str
    root: Path
    duration: timedelta = timedelta(hours=168)
    renew_after: float = 0.5
    reload: tuple[str, ...] = ()
    step: Path = Path("/usr/bin/step")

    def __post_init__(self) -> None:
        """Juge les valeurs et met le nom en minuscules."""
        try:
            name = _dns_name(self.name)
        except ValueError as exc:
            msg = f"clé « name » : {exc}"
            raise ConfigError(msg) from exc
        object.__setattr__(self, "name", name)
        if not _MIN_DURATION <= self.duration <= _MAX_DURATION:
            msg = "clé « duration » : durée de 1h à 9999h attendue"
            raise ConfigError(msg)
        # La comparaison écarte aussi ``nan`` et ``inf``.
        if not 0 < self.renew_after < 1:
            msg = "clé « renew_after » : nombre entre 0 et 1, exclus, attendu"
            raise ConfigError(msg)
        # ``object`` : une chaîne passée malgré le typage serait lue lettre à lettre.
        command: object = self.reload
        if not isinstance(command, tuple) or (
            command
            and not (
                all(_is_text(item) for item in command)
                and Path(command[0]).is_absolute()
            )
        ):
            msg = "clé « reload » : arguments en tuple, commande en chemin absolu"
            raise ConfigError(msg)


def load_config(path: Path) -> PkiConfig:
    """Lit le TOML d'un composant.

    Raises:
        ConfigError: Fichier absent, modifiable par un autre compte, clé inconnue ou
            manquante, ou valeur invalide ; même règle de protection pour la racine.
    """
    table = _table(path)
    name = _text(table, "name")
    root = Path(_text(table, "root"))
    config = PkiConfig(
        name,
        Path(_text(table, "pem")),
        _text(table, "owner"),
        _text(table, "ca_url"),
        root,
        duration=_duration(table),
        renew_after=_renew_after(table),
        reload=_reload_command(table),
        step=Path(_text(table, "step")) if "step" in table else PkiConfig.step,
    )
    # ``pem``, ``owner``, ``ca_url`` et ``step`` sont jugés par ``Slot`` et ``StepCa``.
    _read_protected(root)
    return config


def _table(path: Path) -> dict[str, object]:
    """Lit le TOML et refuse une clé inconnue ou une clé obligatoire absente."""
    content = _read_protected(path)
    table: dict[str, object] | None
    try:
        table = tomllib.loads(content.decode())
    # ``ValueError`` : syntaxe, encodage, entier démesuré.
    except (ValueError, RecursionError):
        table = None
    # Levé hors du ``except`` : ces erreurs gardent le contenu du fichier, qui
    # peut être une clé désignée par erreur.
    if table is None:
        msg = f"{path} : TOML invalide"
        raise ConfigError(msg)
    if unknown := sorted(set(table) - {*_REQUIRED, *_OPTIONAL}):
        msg = f"{path} : clé inconnue : {', '.join(map(repr, unknown))}"
        raise ConfigError(msg)
    if missing := [key for key in _REQUIRED if key not in table]:
        msg = f"{path} : clé absente : {', '.join(map(repr, missing))}"
        raise ConfigError(msg)
    return table


def _is_text(value: object) -> bool:
    """Vrai pour une chaîne non vide et sans octet NUL."""
    return isinstance(value, str) and value != "" and "\0" not in value


def _text(table: dict[str, object], key: str) -> str:
    """Valeur de la clé, qui doit être une chaîne non vide et sans octet NUL."""
    value = table[key]
    if not _is_text(value):
        msg = f"clé « {key} » : chaîne non vide, sans octet NUL, attendue"
        raise ConfigError(msg)
    return str(value)


def _duration(table: dict[str, object]) -> timedelta:
    """Durée demandée à l'enrôlement, écrite en heures."""
    if "duration" not in table:
        return PkiConfig.duration
    match = _HOURS.fullmatch(_text(table, "duration"))
    if match is None:
        msg = "clé « duration » : nombre d'heures attendu, de 1h à 9999h"
        raise ConfigError(msg)
    return timedelta(hours=int(match[1]))


def _renew_after(table: dict[str, object]) -> float:
    """Part de la durée écoulée avant de renouveler."""
    value = table.get("renew_after", PkiConfig.renew_after)
    if not isinstance(value, float):
        msg = "clé « renew_after » : nombre à virgule attendu"
        raise ConfigError(msg)
    return value


def _reload_command(table: dict[str, object]) -> tuple[str, ...]:
    """Commande de rechargement, lancée sans shell."""
    if "reload" not in table:
        return ()
    value = table["reload"]
    # La liste vide est refusée ici : elle vaudrait « aucune commande ».
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) for item in value)
    ):
        msg = "clé « reload » : liste d'arguments attendue, commande en chemin absolu"
        raise ConfigError(msg)
    return tuple(str(item) for item in value)


def _read_protected(path: Path) -> bytes:
    """Lit un fichier que seul root ou le compte courant peut modifier."""
    # ``absolute`` : le contrôle des dossiers part de la racine.
    path = path.absolute()
    # ``os.open`` lèverait ``ValueError``.
    if "\0" in str(path):
        msg = f"{str(path)!r} : octet NUL interdit"
        raise ConfigError(msg)
    try:
        dir_fd = _open_protected(path.parent)
        try:
            # ``O_NONBLOCK`` : l'ouverture d'un tube n'attend pas d'écrivain.
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(path.name, flags, dir_fd=dir_fd)
        finally:
            os.close(dir_fd)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                msg = f"{path} : pas un fichier ordinaire"
                raise ConfigError(msg)
            if info.st_uid not in (0, os.geteuid()):
                msg = f"{path} : appartient à un autre compte"
                raise ConfigError(msg)
            if info.st_mode & _OPEN_TO_OTHERS:
                msg = f"{path} : ouvert en écriture au groupe ou aux autres"
                raise ConfigError(msg)
            with os.fdopen(fd, "rb", closefd=False) as file:
                content = file.read(_MAX_CONFIG_BYTES + 1)
        finally:
            os.close(fd)
    except SlotError as exc:
        msg = f"{path} : emplacement refusé ({exc})"
        raise ConfigError(msg) from exc
    except OSError as exc:
        msg = f"{path} : lecture impossible ({exc.strerror})"
        raise ConfigError(msg) from exc
    if len(content) > _MAX_CONFIG_BYTES:
        msg = f"{path} : fichier trop gros ({_MAX_CONFIG_BYTES} octets au plus)"
        raise ConfigError(msg)
    return content


class Status(StrEnum):
    """Issue d'une opération."""

    DEPOSITED = "déposé"
    UP_TO_DATE = "rien à faire"
    SIMULATED = "simulation"
    FAILED = "échec"
    RELOAD_FAILED = "rechargement échoué"
    UNUSABLE = "réenrôlement nécessaire"


@dataclass(frozen=True)
class Outcome:
    """Résultat d'un enrôlement ou d'un renouvellement ; vrai s'il a réussi.

    Attributes:
        status: Issue.
        message: Explication, sans secret.
        serial: Série du dernier certificat accepté, en hexadécimal ; None sinon.
        expires: Sa fin de validité ; None sinon.
    """

    status: Status
    message: str
    serial: str | None = None
    expires: datetime | None = None

    def __bool__(self) -> bool:
        """Vrai si rien n'est à corriger."""
        return self.status in (Status.DEPOSITED, Status.UP_TO_DATE, Status.SIMULATED)


@dataclass
class _InPlace:
    """Ce qu'un échec survenu après coup doit encore dire.

    Attributes:
        certificate: Certificat accepté dont la paire est en place.
        reload_cause: Échec du rechargement, qu'une erreur à la sortie de
            ``Slot`` ferait perdre avec le résultat.
    """

    certificate: x509.Certificate | None = None
    reload_cause: str | None = None


def enroll(  # noqa: PLR0913 - quatre objets reçus et deux options nommées
    config: PkiConfig,
    token: Token,
    executor: CommandExecutor,
    logger: Logger,
    *,
    replace: bool = False,
    dry_run: bool = False,
) -> Outcome:
    """Obtient le premier certificat d'un composant et le dépose.

    Args:
        config: Réglages du composant.
        token: Jeton d'enrôlement, consommé dès que la CA l'a reçu.
        executor: Lance ``step`` et la commande de rechargement. Un exécuteur en
            simulation est interdit sans ``dry_run=True`` : ``step`` ne serait pas
            lancé et le jeton serait dit peut-être consommé.
        logger: Reçoit une ligne par opération, sans secret.
        replace: Remplace la paire en place, s'il y en a une.
        dry_run: Contrôle tout, interroge la CA, mais n'écrit ni ne demande rien.

    Returns:
        ``DEPOSITED``, ``SIMULATED``, ``RELOAD_FAILED`` ou ``FAILED``.
    """
    in_place = _InPlace()
    try:
        outcome = _enroll(
            config, token, executor, in_place, replace=replace, dry_run=dry_run
        )
    # Capté hors du contexte de ``Slot`` : ses notes sont alors posées.
    except PkiError as error:
        outcome = _failure(error, in_place)
    _log(logger, config.name, outcome)
    return outcome


def _enroll(  # noqa: PLR0913 - mêmes paramètres que ``enroll``
    config: PkiConfig,
    token: Token,
    executor: CommandExecutor,
    in_place: _InPlace,
    *,
    replace: bool,
    dry_run: bool,
) -> Outcome:
    """Déroulé de ``enroll`` ; les échecs remontent en ``PkiError``."""
    # Tout ce qui peut être refusé l'est avant que le jeton parte.
    if token.name != config.name:
        msg = f"jeton prévu pour « {token.name} », pas pour « {config.name} »"
        raise TokenError(msg)
    ca, expected = _authority(config, executor)
    ca.check_token(token)
    with Slot.open(config.pem, config.owner) as slot:
        if not replace and slot.read() is not None:
            msg = f"{config.pem} : paire déjà en place, à remplacer avec --replace"
            raise PkiError(msg)
        if dry_run:
            ca.health()
            return Outcome(Status.SIMULATED, "CA joignable ; rien demandé ni écrit")
        pair = ca.enroll(token, config.duration, slot.work_dir())
        try:
            certificate = _accept(pair, expected, config.duration, datetime.now(UTC))
            _deposit(slot, pair, certificate, in_place)
        except PkiError as exc:
            # Paire neuve en place : le jeton a servi, inutile d'en créer un autre.
            if in_place.certificate is not None:
                raise
            msg = f"{exc} ; le jeton est consommé : en créer un autre"
            raise PkiError(msg) from exc
        return _deposited(config, certificate, executor, in_place)


def _authority(config: PkiConfig, executor: CommandExecutor) -> tuple[StepCa, Expected]:
    """CA à interroger et certificat attendu d'elle.

    Raises:
        ConfigError: Réglage refusé par ``StepCa``.
        AuthorityError: Racine illisible ou qui n'est pas une CA.
    """
    try:
        ca = StepCa(config.ca_url, config.root, executor, step=config.step)
        authority = Authority.private(config.root)
        return ca, Expected(config.name, Usage.CLIENT, authority)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _accept(
    pair: Pair, expected: Expected, longest: timedelta | None, now: datetime
) -> x509.Certificate:
    """Juge une paire ; rend son certificat.

    Args:
        pair: Clé et chaîne non jugées.
        expected: Nom, usage et autorité attendus.
        longest: Durée de validité maximale, à 5 minutes près ; None sans limite.
        now: Instant du contrôle.

    Raises:
        PkiError: Paire refusée, avec toutes les causes.
    """
    # Le contenu tel qu'il sera déposé : sa taille totale est jugée aussi.
    content = pair.key + b"\n" + pair.chain
    verdict = check(content, expected, now=now)
    causes = [
        f"{item.cause} (attendu : {item.expected} ; trouvé : {item.found})"
        for item in verdict.refusals
    ]
    # Sans série, le certificat n'est pas lisible : rien d'autre à comparer.
    certificate = None
    if verdict.serial is not None:
        certificate = x509.load_pem_x509_certificates(content)[0]
        if cause := _key_cause(pair.key, certificate):
            causes.append(cause)
        lifetime = certificate.not_valid_after_utc - certificate.not_valid_before_utc
        if longest is not None and lifetime > longest + _DURATION_MARGIN:
            causes.append(f"durée trop longue : {lifetime} pour {longest} au plus")
    if certificate is None or causes:
        refused = "certificat refusé"
        # Lisible : sa série permet de le retrouver chez la CA.
        if certificate is not None:
            refused += f" ({_identity(certificate)})"
        msg = f"{refused} : {' ; '.join(causes)}"
        raise PkiError(msg)
    return certificate


def _check_successor(old: x509.Certificate, new: x509.Certificate) -> None:
    """Refuse un successeur qui garde la clé ou expire avant le certificat en place.

    Raises:
        PkiError: Certificat refusé, avec toutes les causes.
    """
    causes = []
    if new.public_key() == old.public_key():
        causes.append("clé publique inchangée")
    # Strictement : les dates sont à la seconde, l'égalité est admise.
    if new.not_valid_after_utc < old.not_valid_after_utc:
        causes.append(
            "expiration antérieure à celle en place "
            f"({old.not_valid_after_utc:%Y-%m-%d %H:%M:%S} UTC)"
        )
    if causes:
        msg = f"certificat refusé ({_identity(new)}) : {' ; '.join(causes)}"
        raise PkiError(msg)


def _identity(certificate: x509.Certificate) -> str:
    """Série et expiration d'un certificat, pour un message."""
    expires = certificate.not_valid_after_utc
    serial = format(certificate.serial_number, "x")
    return f"série {serial}, expire le {expires:%Y-%m-%d %H:%M} UTC"


def _key_cause(key: bytes, certificate: x509.Certificate) -> str | None:
    """Cause de refus de la clé ; None si c'est bien celle du certificat."""
    public = serialization.PublicFormat.SubjectPublicKeyInfo
    encoding = serialization.Encoding.DER
    try:
        private = serialization.load_pem_private_key(key, password=None)
        same = private.public_key().public_bytes(
            encoding, public
        ) == certificate.public_key().public_bytes(encoding, public)
    # Texte fixe : le message de la bibliothèque n'est pas repris.
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return "clé illisible"
    return None if same else "la clé ne correspond pas au certificat"


def _deposit(
    slot: Slot, pair: Pair, certificate: x509.Certificate, in_place: _InPlace
) -> None:
    """Dépose la paire et retient son certificat dès qu'elle est en place."""
    try:
        slot.replace(pair.key, pair.chain)
    except SlotError:
        # Certaines erreurs surviennent après le remplacement.
        if slot._replaced:  # noqa: SLF001 - état du dépôt, même paquet
            in_place.certificate = certificate
        raise
    in_place.certificate = certificate


def _deposited(
    config: PkiConfig,
    certificate: x509.Certificate,
    executor: CommandExecutor,
    in_place: _InPlace,
) -> Outcome:
    """Recharge le service, s'il y a lieu, après un dépôt."""
    message = f"paire déposée dans {config.pem}"
    if _reload_due(config, certificate):
        cause = _reload(config, certificate, executor)
        if cause:
            in_place.reload_cause = cause
            return _outcome(Status.RELOAD_FAILED, f"{message} ; {cause}", certificate)
    return _outcome(Status.DEPOSITED, message, certificate)


def _witness(config: PkiConfig) -> Path:
    """Témoin du dernier certificat pris en compte, à côté de la paire."""
    return config.pem.with_name(f".{config.pem.name}.reloaded")


def _fingerprint(certificate: x509.Certificate) -> bytes:
    """Contenu du témoin : empreinte SHA-256 du certificat."""
    return f"{certificate.fingerprint(hashes.SHA256()).hex()}\n".encode()


def _reload_due(config: PkiConfig, certificate: x509.Certificate) -> bool:
    """Vrai si une commande est déclarée et n'a pas réussi pour ce certificat."""
    if not config.reload:
        return False
    try:
        noted = _witness(config).read_bytes()
    except OSError:
        return True
    return noted != _fingerprint(certificate)


def _reload(
    config: PkiConfig, certificate: x509.Certificate, executor: CommandExecutor
) -> str | None:
    """Lance la commande et note le certificat rechargé ; rend la cause d'un échec."""
    try:
        result = executor.run([*config.reload], stdin="", timeout=RELOAD_TIMEOUT_S)
    except UnicodeDecodeError:
        return "rechargement en échec : sortie illisible de la commande"
    if result.return_code:
        detail = _printable(" ".join(result.stderr.split()))
        # -1 : délai dépassé, mais aussi lancement impossible, que le détail dit.
        if result.return_code == -1:
            cause = (
                f"rechargement en échec : aucune réponse en {RELOAD_TIMEOUT_S} s, "
                "ou lancement impossible"
            )
            return f"{cause} ({detail})" if detail else cause
        return (
            f"rechargement en échec (code {result.return_code}) : "
            f"{detail or 'aucun détail'}"
        )
    try:
        write_bytes_atomic(_witness(config), _fingerprint(certificate))
    except OSError as exc:
        return (
            f"service rechargé, mais non noté ({exc.strerror}) : la commande sera "
            "relancée"
        )
    return None


def _outcome(
    status: Status, message: str, certificate: x509.Certificate | None
) -> Outcome:
    """Résultat qui porte la série et l'expiration du certificat, s'il y en a un."""
    if certificate is None:
        return Outcome(status, message)
    serial = format(certificate.serial_number, "x")
    return Outcome(status, message, serial, certificate.not_valid_after_utc)


def _failure(error: PkiError, in_place: _InPlace) -> Outcome:
    """Échec : la cause, les notes ajoutées par ``Slot``, puis le rechargement."""
    causes = [str(error), *getattr(error, "__notes__", [])]
    if in_place.reload_cause:
        causes.append(in_place.reload_cause)
    message = " ; ".join(causes)
    return _outcome(Status.FAILED, message, in_place.certificate)


def _log(logger: Logger, name: str, outcome: Outcome, label: str = "") -> None:
    """Écrit la ligne de l'opération ; ``label`` introduit la série."""
    line = f"pki {name} : {outcome.status} ; {outcome.message}"
    if outcome.serial is not None:
        line += (
            f" ; {label}série {outcome.serial}, "
            f"expire le {outcome.expires:%Y-%m-%d %H:%M} UTC"
        )
    write = logger.log_info if outcome else logger.log_error
    write(line)


def renew(
    config: PkiConfig,
    executor: CommandExecutor,
    logger: Logger,
    *,
    dry_run: bool = False,
    now: datetime | None = None,
) -> Outcome:
    """Renouvelle le certificat d'un composant s'il est entré dans sa marge.

    Une paire en place refusée rend ``UNUSABLE`` sans contacter la CA. Un certificat
    reçu qui garde la clé publique en place, ou expire avant lui (égalité admise),
    n'est pas déposé : ``FAILED``. Un échec avant le remplacement ne touche pas à la
    paire en place. Après lui (dossier non synchronisé ou dossier de travail resté,
    rechargement en échec), la nouvelle paire est en place : la série rendue est la
    sienne.

    Args:
        config: Réglages du composant ; ``duration`` ne sert qu'à l'enrôlement.
        executor: Lance ``step`` et la commande de rechargement. Un exécuteur en
            simulation est interdit sans ``dry_run=True`` : un rechargement dû
            serait noté fait et dit réussi sans avoir été lancé.
        logger: Reçoit une ligne par opération, sans secret.
        dry_run: Contrôle tout, interroge la CA, mais n'écrit ni ne demande rien.
        now: Instant du contrôle, avec fuseau ; maintenant par défaut.

    Returns:
        ``DEPOSITED``, ``UP_TO_DATE``, ``SIMULATED``, ``UNUSABLE``,
        ``RELOAD_FAILED`` ou ``FAILED``.

    Raises:
        ValueError: ``now`` sans fuseau.
    """
    in_place = _InPlace()
    try:
        outcome = _renew(config, executor, in_place, dry_run=dry_run, now=now)
    # Capté hors du contexte de ``Slot`` : ses notes sont alors posées.
    except PkiError as error:
        outcome = _failure(error, in_place)
    # En échec, le message peut nommer un autre certificat, refusé.
    label = "en place : " if outcome.status is Status.FAILED else ""
    _log(logger, config.name, outcome, label)
    return outcome


def _renew(
    config: PkiConfig,
    executor: CommandExecutor,
    in_place: _InPlace,
    *,
    dry_run: bool,
    now: datetime | None,
) -> Outcome:
    """Déroulé de ``renew`` ; les échecs remontent en ``PkiError``."""
    ca, expected = _authority(config, executor)
    with Slot.open(config.pem, config.owner) as slot:
        content = slot.read()
        if content is None:
            msg = f"aucune paire dans {config.pem} ; enrôler avec enroll"
            return Outcome(Status.UNUSABLE, msg)
        current = _split(content)
        instant = now or datetime.now(UTC)
        try:
            certificate = _accept(current, expected, None, instant)
        except PkiError as exc:
            msg = f"{exc} ; réenrôler avec enroll --replace"
            return Outcome(Status.UNUSABLE, msg)
        in_place.certificate = certificate
        start = certificate.not_valid_before_utc
        lifetime = certificate.not_valid_after_utc - start
        due = start + lifetime * config.renew_after
        if instant < due:
            return _not_due(config, certificate, executor, due, dry_run=dry_run)
        if dry_run:
            ca.health()
            msg = "renouvellement dû, CA joignable ; rien demandé ni écrit"
            return _outcome(Status.SIMULATED, msg, certificate)
        pair = ca.rekey(current, slot.work_dir())
        # Jugé après l'émission : le nouveau certificat peut commencer à l'instant.
        new = _accept(pair, expected, lifetime, now or datetime.now(UTC))
        _check_successor(certificate, new)
        _deposit(slot, pair, new, in_place)
        return _deposited(config, new, executor, in_place)


def _split(content: bytes) -> Pair:
    """Sépare la clé de la chaîne, dans l'ordre où ``Slot`` les écrit."""
    key, marker, rest = content.partition(b"-----BEGIN CERTIFICATE-----")
    return Pair(chain=marker + rest, key=key)


def _not_due(
    config: PkiConfig,
    certificate: x509.Certificate,
    executor: CommandExecutor,
    due: datetime,
    *,
    dry_run: bool,
) -> Outcome:
    """Hors marge : rien à renouveler, mais un rechargement manqué est retenté."""
    message = f"prochain renouvellement à partir du {due:%Y-%m-%d %H:%M} UTC"
    if not _reload_due(config, certificate):
        return _outcome(Status.UP_TO_DATE, message, certificate)
    if dry_run:
        message = f"rechargement à retenter, non lancé ; {message}"
        return _outcome(Status.SIMULATED, message, certificate)
    if cause := _reload(config, certificate, executor):
        return _outcome(Status.RELOAD_FAILED, cause, certificate)
    message = f"service rechargé ; {message}"
    return _outcome(Status.UP_TO_DATE, message, certificate)
