"""Déroulés d'enrôlement et de renouvellement d'un composant."""

import os
import re
import stat
import tomllib
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from linuxtools.pki.certificate import _dns_name
from linuxtools.pki.deposit import _OPEN_TO_OTHERS, _open_protected
from linuxtools.pki.exceptions import ConfigError, SlotError

_MAX_CONFIG_BYTES = 64 * 1024
_REQUIRED = ("name", "pem", "owner", "ca_url", "root")
_OPTIONAL = ("duration", "renew_after", "reload", "step")
# Durée en heures, comme les bornes d'une CA ``step``.
_HOURS = re.compile(r"([1-9][0-9]{0,3})h")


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


def load_config(path: Path) -> PkiConfig:
    """Lit le TOML d'un composant.

    Raises:
        ConfigError: Fichier absent, modifiable par un autre compte, clé inconnue ou
            manquante, ou valeur invalide ; même règle de protection pour la racine.
    """
    table = _table(path)
    name = _text(table, "name")
    try:
        name = _dns_name(name)
    except ValueError as exc:
        msg = f"clé « name » : {exc}"
        raise ConfigError(msg) from exc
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
    # La comparaison écarte aussi ``nan``.
    if not isinstance(value, float) or not 0 < value < 1:
        msg = "clé « renew_after » : nombre à virgule entre 0 et 1, exclus, attendu"
        raise ConfigError(msg)
    return value


def _reload_command(table: dict[str, object]) -> tuple[str, ...]:
    """Commande de rechargement, lancée sans shell."""
    if "reload" not in table:
        return ()
    value = table["reload"]
    if (
        not isinstance(value, list)
        or not value
        or not all(_is_text(item) for item in value)
        or not Path(value[0]).is_absolute()
    ):
        msg = "clé « reload » : liste d'arguments attendue, commande en chemin absolu"
        raise ConfigError(msg)
    return tuple(str(item) for item in value)


def _read_protected(path: Path) -> bytes:
    """Lit un fichier que seul root ou le compte courant peut modifier."""
    # ``absolute`` : le contrôle des dossiers part de la racine.
    path = path.absolute()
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
