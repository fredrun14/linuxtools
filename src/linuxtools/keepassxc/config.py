"""Configuration de `linuxtools.keepassxc` : TOML à schéma fermé sous XDG."""

import tomllib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

from linuxtools.config.xdg import XdgAppConfig
from linuxtools.keepassxc.exceptions import KeePassXCError

_APP_NAME = "keepassxc-tools"
_CONFIG_FILENAME = "keepassxc.toml"
_EXAMPLE_FILENAME = "keepassxc.example.toml"
_KEYS = frozenset({"database", "key_file", "password_file", "clipboard_delay"})
# Bornes du délai d'effacement (secondes), partagées avec le client
DELAY_RANGE = range(1, 301)


@dataclass(frozen=True)
class KeePassXCConfig:
    """Réglages de la base dédiée.

    Attributes:
        database: Chemin de la base KDBX.
        key_file: Fichier-clé, ou ``None``.
        password_file: Fichier d'une ligne portant le mot de passe, ou ``None``.
        clipboard_delay: Secondes avant effacement du presse-papiers, dans [1, 300].
    """

    database: Path
    key_file: Path | None = None
    password_file: Path | None = None
    clipboard_delay: int = 10

    def __post_init__(self) -> None:
        """Valide les identifiants et le délai.

        Raises:
            ValueError: Aucun identifiant, ou délai non entier hors de [1, 300].
        """
        if self.key_file is None and self.password_file is None:
            msg = "key_file ou password_file requis"
            raise ValueError(msg)
        if type(self.clipboard_delay) is not int or (
            self.clipboard_delay not in DELAY_RANGE
        ):
            msg = "clipboard_delay doit être un entier de 1 à 300"
            raise ValueError(msg)


def _path(data: dict[str, Any], key: str, *, strict: bool = True) -> Path | None:
    """Rend le chemin absolu résolu d'une clé du TOML, ou None si elle est absente.

    Args:
        data: Contenu du TOML.
        key: Nom de la clé.
        strict: Exige que le chemin existe. Sinon seul le dossier parent doit
            exister : le dernier composant est gardé tel quel, car résoudre un
            lien cassé en suivrait la cible (F23).

    Returns:
        Le chemin résolu, ou ``None``.

    Raises:
        KeePassXCError: Valeur non chaîne, chemin relatif, introuvable ou en boucle.
    """
    if (value := data.get(key)) is None:
        return None
    if (
        not isinstance(value, str)
        or not (path := Path(value).expanduser()).is_absolute()
    ):
        msg = f"{key} : chemin absolu attendu"
        raise KeePassXCError(msg)
    try:
        if strict:
            return path.resolve(strict=True)
        return path.parent.resolve(strict=True) / path.name
    except (OSError, RuntimeError) as exc:
        msg = f"{key} : chemin introuvable ou boucle de liens"
        raise KeePassXCError(msg) from exc


def load_config(
    *,
    database_must_exist: bool = True,
    absent_ok: frozenset[str] = frozenset(),
) -> KeePassXCConfig:
    """Lit et valide ``keepassxc.toml`` (sans cascade ``/etc``).

    Args:
        database_must_exist: ``False`` pour ``init`` : la base à créer est absente.
        absent_ok: Noms parmi ``key_file`` et ``password_file`` que ``init`` va
            générer : leur dossier parent doit exister, pas le fichier.

    Returns:
        Les réglages validés.

    Raises:
        KeePassXCError: Fichier introuvable, illisible ou invalide, clé inconnue,
            chemin invalide, identifiant manquant ou délai hors borne.
    """
    config_file = XdgAppConfig(_APP_NAME).config_dir / _CONFIG_FILENAME
    try:
        data = tomllib.loads(config_file.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        example = files(__package__).joinpath(_EXAMPLE_FILENAME)
        msg = f"{config_file} introuvable ; copier l'exemple {example}"
        raise KeePassXCError(msg) from exc
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"{config_file} illisible ou invalide"
        raise KeePassXCError(msg) from exc
    if unknown := data.keys() - _KEYS:
        msg = f"{config_file} : clé(s) inconnue(s) {sorted(unknown)}"
        raise KeePassXCError(msg)
    if (database := _path(data, "database", strict=database_must_exist)) is None:
        msg = "database : clé requise"
        raise KeePassXCError(msg)
    try:
        return KeePassXCConfig(
            database,
            _path(data, "key_file", strict="key_file" not in absent_ok),
            _path(data, "password_file", strict="password_file" not in absent_ok),
            data.get("clipboard_delay", 10),
        )
    except ValueError as exc:
        raise KeePassXCError(str(exc)) from exc
