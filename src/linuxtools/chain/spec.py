"""Spécification d'une chaîne de services : schéma TOML fermé et rendu des unités.

Fonctions pures : aucun I/O hors ``load_chain``. Le jeton Gotify n'est jamais
lu ici : seul le nom de la variable et le fichier d'environnement sont rendus.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from linuxtools.chain.runtime import (
    NAME_RE,
    NOTHING_MARK,
    SAFE_PATH_RE,
    TOKEN_ENV_RE,
    UNIT_RE,
    URL_RE,
)
from linuxtools.systemd.base_config import ServiceConfig, TimerConfig
from linuxtools.systemd.validators import reject_control_chars

# Marqueur posé dans la Description des unités générées (garde de collision).
MARKER = "linuxtools.chain"

_PYTHON = "/usr/bin/python3"
_SCOPES = ("system", "user")
_POLICIES = ("continue", "stop")


_CHAIN_KEYS = frozenset({"name", "scope", "on_calendar", "policy", "notify", "step"})
_CHAIN_OPTIONAL = frozenset({"persistent", "notify_success"})
_NOTIFY_OPTIONAL = frozenset({"url", "token_env", "environment_file"})
_STEP_KEYS = frozenset({"unit"})
_STEP_OPTIONAL = frozenset({"nothing_to_do"})
# Clés de [notify] par canal (table fermée).
_CHANNEL_KEYS = {
    "gotify": frozenset({"channel", "url", "token_env", "environment_file"}),
    "desktop": frozenset({"channel"}),
}


@dataclass(frozen=True)
class ChainStep:
    """Étape d'une chaîne.

    Attributes:
        unit: Nom complet de l'unité ``.service`` de l'étape.
        nothing_to_do: L'unité porte sa vérification en ``ExecCondition=``
            (0 = à faire, 1-254 = rien à faire, 255 = échec).

    Raises:
        ValueError: Si l'unité est invalide ou ``nothing_to_do`` n'est pas un
            booléen.
    """

    unit: str
    nothing_to_do: bool = False

    def __post_init__(self) -> None:
        """Valide l'unité (motif strict) et le booléen ``nothing_to_do``."""
        if not UNIT_RE.fullmatch(self.unit):
            msg = f"unit : nom d'unité invalide {self.unit!r}"
            raise ValueError(msg)
        flag: object = self.nothing_to_do  # contrôle à l'exécution (appel à la main)
        if type(flag) is not bool:
            msg = "nothing_to_do : booléen attendu"
            raise ValueError(msg)


@dataclass(frozen=True)
class GotifyChannel:
    """Canal Gotify : le jeton vient de l'environnement, jamais du TOML.

    Attributes:
        url: URL du serveur (http ou https).
        token_env: Nom de la variable d'environnement portant le jeton.
        environment_file: Chemin absolu du fichier chargé par ``EnvironmentFile=``.

    Raises:
        ValueError: Si une valeur sort de son motif.
    """

    url: str
    token_env: str
    environment_file: str

    def __post_init__(self) -> None:
        """Valide les trois champs contre leur motif strict."""
        for key, value, pattern in (
            ("url", self.url, URL_RE),
            ("token_env", self.token_env, TOKEN_ENV_RE),
            ("environment_file", self.environment_file, SAFE_PATH_RE),
        ):
            if not pattern.fullmatch(value):
                msg = f"{key} : valeur invalide {value!r}"
                raise ValueError(msg)


@dataclass(frozen=True)
class DesktopChannel:
    """Canal notification bureau (scope utilisateur seulement)."""


@dataclass(frozen=True)
class Chain:
    """Chaîne ordonnée d'unités avec un seul déclencheur.

    Attributes:
        name: Nom de la chaîne (motif ``NAME_RE``).
        scope: ``system`` ou ``user``.
        on_calendar: Expression ``OnCalendar`` du timer.
        persistent: Rattrape les exécutions manquées.
        policy: ``continue`` ou ``stop`` après un échec d'étape.
        channel: Canal de notification des échecs.
        steps: Étapes dans l'ordre d'exécution.
        notify_success: Notifie un succès quand toutes les étapes ont réussi
            (aucune sautée ni en échec).

    Raises:
        ValueError: Si une valeur est invalide ou la combinaison interdite.
    """

    name: str
    scope: str
    on_calendar: str
    persistent: bool
    policy: str
    channel: GotifyChannel | DesktopChannel
    steps: tuple[ChainStep, ...]
    notify_success: bool = False

    def __post_init__(self) -> None:
        """Valide les valeurs et les combinaisons de la chaîne."""
        flag: object = self.notify_success  # contrôle à l'exécution (appel à la main)
        if type(flag) is not bool:
            msg = "notify_success : booléen attendu"
            raise ValueError(msg)
        if not NAME_RE.fullmatch(self.name):
            msg = f"name : nom de chaîne invalide {self.name!r}"
            raise ValueError(msg)
        if self.scope not in _SCOPES:
            msg = f"scope : valeur attendue parmi {', '.join(_SCOPES)}"
            raise ValueError(msg)
        if self.policy not in _POLICIES:
            msg = f"policy : valeur attendue parmi {', '.join(_POLICIES)}"
            raise ValueError(msg)
        reject_control_chars(self.on_calendar, "on_calendar")
        if not self.on_calendar or "%" in self.on_calendar:
            msg = "on_calendar : expression non vide et sans '%' attendue"
            raise ValueError(msg)
        if isinstance(self.channel, DesktopChannel) and self.scope == "system":
            msg = "channel : 'desktop' interdit en scope système"
            raise ValueError(msg)
        if not self.steps:
            msg = "step : au moins une étape attendue"
            raise ValueError(msg)
        self._check_steps()

    def _check_steps(self) -> None:
        """Refuse une étape en double ou nommée comme une unité de la chaîne."""
        units = [step.unit for step in self.steps]
        for unit in units:
            if units.count(unit) > 1:
                msg = f"step : étape en double {unit!r}"
                raise ValueError(msg)
        own = (f"{self.name}-chain.service", f"{self.name}-chain-run.service")
        for unit in units:
            if unit in own:
                msg = (
                    f"step : {unit!r} est une unité de la chaîne "
                    "(la chaîne s'attendrait elle-même)"
                )
                raise ValueError(msg)

    def units(self, runtime_path: str) -> dict[str, str]:
        """Rend les trois unités de la chaîne.

        Args:
            runtime_path: Chemin absolu du runtime sur la cible
                (``[A-Za-z0-9/._-]`` seulement).

        Returns:
            Nom de fichier → contenu : ``<nom>-chain.timer``,
            ``<nom>-chain.service`` (déclencheur) et ``<nom>-chain-run.service``.

        Raises:
            ValueError: Si ``runtime_path`` est hors motif.
        """
        if not SAFE_PATH_RE.fullmatch(runtime_path):
            msg = f"runtime_path : chemin absolu invalide {runtime_path!r}"
            raise ValueError(msg)
        user = self.scope == "user"
        tail = [*self._channel_args(), *(["--user"] if user else [])]
        run_tail = [*tail, *(["--notify-success"] if self.notify_success else [])]
        base = [_PYTHON, "-I", runtime_path]
        steps = [
            arg
            for step in self.steps
            for arg in (
                "--step",
                step.unit if not step.nothing_to_do else f"{step.unit}={NOTHING_MARK}",
            )
        ]
        trigger_name = f"{self.name}-chain.service"
        run_name = f"{self.name}-chain-run.service"
        timer = TimerConfig(
            description=f"{MARKER} : timer de la chaîne {self.name}",
            unit=trigger_name,
            on_calendar=self.on_calendar,
            persistent=self.persistent,
        )
        return {
            f"{self.name}-chain.timer": timer.to_unit_file(),
            trigger_name: self._service(
                f"{MARKER} : déclencheur de la chaîne {self.name}",
                [*base, "trigger", self.name, *tail],
            ),
            run_name: self._service(
                f"{MARKER} : exécution de la chaîne {self.name}",
                [*base, "run", self.name, "--policy", self.policy, *steps, *run_tail],
            ),
        }

    def _channel_args(self) -> list[str]:
        """Arguments de canal du runtime."""
        if isinstance(self.channel, GotifyChannel):
            return ["--gotify", self.channel.url, "--token-env", self.channel.token_env]
        return ["--desktop"]

    def _service(self, description: str, argv: list[str]) -> str:
        """Rend un service oneshot, durci en scope système seulement."""
        env_file = (
            self.channel.environment_file
            if isinstance(self.channel, GotifyChannel)
            else ""
        )
        user = self.scope == "user"
        return ServiceConfig(
            description=description,
            exec_start=" ".join(argv),
            type="oneshot",
            environment_file=env_file,
            wanted_by="default.target" if user else "multi-user.target",
            no_new_privileges=not user,
            protect_system="" if user else "strict",
            protect_home=not user,
            private_tmp=not user,
        ).to_unit_file()


def _table(value: object, where: str) -> dict[str, object]:
    """Exige une table TOML."""
    if not isinstance(value, dict):
        msg = f"{where} : table attendue"
        raise ValueError(msg)  # noqa: TRY004 (ValueError : contrat de configuration)
    return value


def _check_keys(
    table: dict[str, object],
    where: str,
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
) -> None:
    """Schéma fermé : refuse toute clé inconnue ou obligatoire absente."""
    unknown = sorted(set(table) - required - optional)
    if unknown:
        msg = f"{where} : clé inconnue {unknown[0]!r}"
        raise ValueError(msg)
    missing = sorted(required - set(table))
    if missing:
        msg = f"{where} : clé obligatoire absente {missing[0]!r}"
        raise ValueError(msg)


def _get[T](table: dict[str, object], key: str, kind: type[T]) -> T:
    """Lit une clé au type exact (un booléen n'est pas un entier)."""
    value = table[key]
    if type(value) is not kind:
        msg = f"{key} : type {kind.__name__} attendu"
        raise ValueError(msg)
    return value


def _load_channel(notify: dict[str, object]) -> GotifyChannel | DesktopChannel:
    """Construit le canal de ``[notify]`` selon sa table fermée de clés."""
    _check_keys(notify, "[notify]", frozenset({"channel"}), _NOTIFY_OPTIONAL)
    channel = _get(notify, "channel", str)
    if channel not in _CHANNEL_KEYS:
        msg = f"channel : valeur attendue parmi {', '.join(_CHANNEL_KEYS)}"
        raise ValueError(msg)
    _check_keys(notify, "[notify]", _CHANNEL_KEYS[channel])
    if channel == "desktop":
        return DesktopChannel()
    return GotifyChannel(
        url=_get(notify, "url", str),
        token_env=_get(notify, "token_env", str),
        environment_file=_get(notify, "environment_file", str),
    )


def _load_step(raw: object) -> ChainStep:
    """Construit une étape depuis une table ``[[step]]``."""
    table = _table(raw, "step")
    _check_keys(table, "[[step]]", _STEP_KEYS, _STEP_OPTIONAL)
    return ChainStep(
        unit=_get(table, "unit", str),
        nothing_to_do=_get(table, "nothing_to_do", bool)
        if "nothing_to_do" in table
        else False,
    )


def load_chain(path: Path) -> Chain:
    """Lit et valide un TOML de chaîne (schéma fermé).

    Args:
        path: Fichier TOML.

    Returns:
        La chaîne validée.

    Raises:
        ValueError: Si le TOML est invalide, ou si une clé est inconnue, mal
            typée ou hors motif (le message nomme la clé fautive).
    """
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        msg = f"{path} : TOML invalide ({exc})"
        raise ValueError(msg) from exc
    _check_keys(data, "chaîne", _CHAIN_KEYS, _CHAIN_OPTIONAL)
    raw_steps = data["step"]
    if not isinstance(raw_steps, list) or not raw_steps:
        msg = "step : au moins une table [[step]] attendue"
        raise ValueError(msg)
    persistent = _get(data, "persistent", bool) if "persistent" in data else True
    notify_success = (
        _get(data, "notify_success", bool) if "notify_success" in data else False
    )
    return Chain(
        name=_get(data, "name", str),
        scope=_get(data, "scope", str),
        on_calendar=_get(data, "on_calendar", str),
        persistent=persistent,
        policy=_get(data, "policy", str),
        channel=_load_channel(_table(data["notify"], "notify")),
        steps=tuple(_load_step(raw) for raw in raw_steps),
        notify_success=notify_success,
    )
