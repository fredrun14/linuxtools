"""Lecture de l'inventaire des installations de pve."""

# stdlib
import re
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Noms : jamais de « - » en tête (pip, git ou systemctl y liraient une option).
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_VENV_RE = re.compile(r"/opt(?:/[A-Za-z0-9][A-Za-z0-9._-]*)+")
# Préfixe « - » : fichier facultatif, comme dans une unité systemd.
_ENV_FILE_RE = re.compile(r"-?(?:/[A-Za-z0-9._-]+)+")
_MAX_CODE = 255
# Options qui font agir un outil : jamais dans une simulation.
_EFFECT_OPTIONS = ("--apply", "--notify")
_DASHES = len("--")


class InventoryError(Exception):
    """Inventaire illisible ou refusé (motif dans le message)."""


@dataclass(frozen=True, slots=True)
class Simulation:
    """Commande sans effet, lancée dans le contexte d'une unité."""

    unit: str
    args: tuple[str, ...]
    env_files: tuple[str, ...] = ()
    codes: frozenset[int] = frozenset({0})


@dataclass(frozen=True, slots=True)
class Installation:
    """Outil installé dans son venv sur pve."""

    name: str
    venv: Path
    repo: str
    package: str
    extras: tuple[str, ...]
    bin: str
    units: tuple[str, ...]
    simulations: tuple[Simulation, ...]


@dataclass(frozen=True, slots=True)
class Inventory:
    """Hôte et installations, dans l'ordre de traitement."""

    host: str
    installations: tuple[Installation, ...]


def _table(
    value: object, where: str, required: set[str], optional: set[str]
) -> dict[str, Any]:
    """Exige une table aux clés connues (schéma fermé)."""
    if not isinstance(value, dict):
        raise InventoryError(f"{where} : table attendue")
    if unknown := sorted(set(value) - required - optional):
        raise InventoryError(f"{where} : clé inconnue : {', '.join(unknown)}")
    if missing := sorted(required - set(value)):
        raise InventoryError(f"{where} : clé absente : {', '.join(missing)}")
    return value


def _text(value: object, where: str) -> str:
    """Exige une chaîne."""
    if not isinstance(value, str):
        raise InventoryError(f"{where} : chaîne attendue")
    return value


def _texts(value: object, where: str) -> tuple[str, ...]:
    """Exige une liste de chaînes."""
    if not isinstance(value, list):
        raise InventoryError(f"{where} : liste attendue")
    return tuple(_text(item, where) for item in value)


def _name(value: object, where: str) -> str:
    """Exige un nom au format fermé."""
    text = _text(value, where)
    if not _NAME_RE.fullmatch(text):
        raise InventoryError(f"{where} : nom refusé : {text!r}")
    return text


def _names(value: object, where: str) -> tuple[str, ...]:
    """Exige une liste de noms."""
    return tuple(_name(item, where) for item in _texts(value, where))


def _path(value: object, where: str, pattern: re.Pattern[str]) -> str:
    """Exige un chemin au format fermé, sans ``..``."""
    text = _text(value, where)
    if ".." in text or not pattern.fullmatch(text):
        raise InventoryError(f"{where} : chemin refusé : {text!r}")
    return text


def _tables(value: object, where: str) -> list[object]:
    """Exige un tableau de tables."""
    if not isinstance(value, list):
        raise InventoryError(f"{where} : tableau de tables attendu")
    return value


def _codes(value: object, where: str) -> frozenset[int]:
    """Exige une liste non vide de codes de retour."""
    # `type(...) is int` : un booléen n'est pas un code de retour
    if (
        not isinstance(value, list)
        or not value
        or not all(type(c) is int and 0 <= c <= _MAX_CODE for c in value)
    ):
        raise InventoryError(f"{where} : codes de retour (0 à 255) attendus")
    return frozenset(value)


def _args(value: object, where: str) -> tuple[str, ...]:
    """Exige des arguments sans option à effet.

    Les abréviations sont refusées aussi : ``argparse`` accepte ``--app``
    pour ``--apply``.
    """
    args = _texts(value, where)
    for arg in args:
        option = arg.partition("=")[0]
        if len(option) > _DASHES and any(
            effect.startswith(option) for effect in _EFFECT_OPTIONS
        ):
            raise InventoryError(f"{where} : option à effet refusée : {arg!r}")
    return args


def _simulation(value: object, where: str) -> Simulation:
    """Valide et construit une simulation."""
    data = _table(value, where, {"unit", "args"}, {"env_files", "codes"})
    env_files = _texts(data.get("env_files", []), f"{where}.env_files")
    return Simulation(
        unit=_text(data["unit"], f"{where}.unit"),
        args=_args(data["args"], f"{where}.args"),
        env_files=tuple(
            _path(f, f"{where}.env_files", _ENV_FILE_RE) for f in env_files
        ),
        codes=_codes(data.get("codes", [0]), f"{where}.codes"),
    )


def _installation(value: object, where: str) -> Installation:
    """Valide et construit une installation."""
    required = {"name", "venv", "repo", "package", "extras", "bin", "units"}
    data = _table(value, where, required, {"simulations"})
    name = _name(data["name"], f"{where}.name")
    where = f"installation {name!r}"
    simulations = _tables(data.get("simulations", []), f"{where}.simulations")
    units = _names(data["units"], f"{where}.units")
    parsed = tuple(_simulation(s, f"{where}.simulations") for s in simulations)
    for simulation in parsed:
        if simulation.unit not in units:
            raise InventoryError(f"{where} : unité non déclarée : {simulation.unit!r}")
    return Installation(
        name=name,
        venv=Path(_path(data["venv"], f"{where}.venv", _VENV_RE)),
        repo=_name(data["repo"], f"{where}.repo"),
        package=_name(data["package"], f"{where}.package"),
        extras=_names(data["extras"], f"{where}.extras"),
        bin=_name(data["bin"], f"{where}.bin"),
        units=units,
        simulations=parsed,
    )


def _refuse_duplicates(values: list[str], field: str) -> None:
    """Refuse une valeur déclarée par deux installations."""
    if repeated := sorted(v for v, n in Counter(values).items() if n > 1):
        raise InventoryError(f"{field} en double : {', '.join(repeated)}")


def load(path: Path) -> Inventory:
    """Lit et valide l'inventaire.

    Args:
        path: Fichier TOML de l'inventaire.

    Returns:
        Les installations, dans l'ordre du fichier.

    Raises:
        InventoryError: Fichier illisible ou contenu refusé.
    """
    try:
        content = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise InventoryError(f"inventaire illisible : {path} : {exc}") from exc
    data = _table(content, "inventaire", {"host", "installation"}, set())
    installations = _tables(data["installation"], "installation")
    if not installations:
        raise InventoryError("installation : aucune installation déclarée")
    host = _name(data["host"], "host")
    result = tuple(_installation(i, "installation") for i in installations)
    _refuse_duplicates([i.name for i in result], "name")
    _refuse_duplicates([str(i.venv) for i in result], "venv")
    return Inventory(host=host, installations=result)
