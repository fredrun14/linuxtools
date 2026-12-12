"""Dataclasses de configuration pour les unités systemd."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar

from linuxtools.systemd.validators import (
    path_to_unit_name as _path_to_unit_name,
)
from linuxtools.systemd.validators import (
    reject_control_chars,
    validate_dependency_unit_name,
    validate_unit_name,
)

# Plage valide de la priorité `Nice=` systemd.
_NICE_MIN = -20
_NICE_MAX = 19

# Chemin absolu sans espace, '%', '$', '\\' ni caractère de contrôle
_MOUNT_PATH_RE = re.compile(r"^/[^\s%$\\\x00-\x1f]*$")


def _optional_line(label: str, value: str, field_name: str) -> str | None:
    """Retourne une ligne INI optionnelle ou None si la valeur est vide.

    Args:
        label: Clé INI (ex: ``OnCalendar``).
        value: Valeur du champ ; ignorée si vide.
        field_name: Nom du champ pour reject_control_chars.

    Returns:
        ``"label=value"`` ou None.

    Raises:
        ValueError: Si value contient un caractère de contrôle.
    """
    if not value:
        return None
    return f"{label}={reject_control_chars(value, field_name)}"


@dataclass(frozen=True)
class BaseSystemdConfig:
    """Configuration de base pour une unité systemd.

    Attributes:
        description: Description de l'unité pour systemd.
        created_at: Horodatage automatique de la création de la configuration.
    """

    description: str
    created_at: datetime = field(
        default_factory=datetime.now, compare=False, kw_only=True
    )


@dataclass(frozen=True)
class MountConfig(BaseSystemdConfig):
    """Configuration pour une unité .mount systemd.

    Attributes:
        what: Source du montage (ex: "192.168.1.10:/share", "//server/share").
        where: Chemin du point de montage local.
        type: Type de système de fichiers (nfs, cifs, sshfs, ext4, etc.).
        options: Options de montage (défaut: chaîne vide).
    """

    _DEVICE_FS: ClassVar[frozenset[str]] = frozenset(
        {"ext4", "ext3", "xfs", "btrfs", "vfat", "ntfs"}
    )

    what: str
    where: str
    type: str
    options: str = ""

    def __post_init__(self) -> None:
        """Valide que les champs requis sont présents et cohérents."""
        if not self.what or not self.where:
            raise ValueError("'what' et 'where' sont requis")
        if not self.where.startswith("/"):
            raise ValueError(f"'where' doit être un chemin absolu : {self.where!r}")
        if "\\" in self.where:
            raise ValueError(
                f"'where' ne doit pas contenir de backslash : {self.where!r}"
            )
        self._validate_what()

    def _validate_what(self) -> None:
        """Valide le champ 'what' selon le type de montage."""
        fs_type = self.type.lower()
        if fs_type in ("nfs", "nfs4"):
            if ":" not in self.what or self.what.startswith(":"):
                raise ValueError(
                    f"Format NFS invalide pour 'what' : {self.what!r}"
                    " (attendu : host:/path)"
                )
        elif fs_type == "cifs":
            if not self.what.startswith("//"):
                raise ValueError(
                    f"Format CIFS invalide pour 'what' : {self.what!r}"
                    " (attendu : //host/share)"
                )
        elif fs_type in self._DEVICE_FS and not self.what.startswith("/dev/"):
            raise ValueError(
                f"'what' doit être un device pour {fs_type} : "
                f"{self.what!r} (attendu : /dev/...)"
            )

    @property
    def unit_name(self) -> str:
        """Convertit le chemin de montage en nom d'unité systemd.

        Exemple: /media/nas/backup → media-nas-backup

        Returns:
            Nom de l'unité systemd (sans extension).
        """
        return _path_to_unit_name(self.where)

    def to_unit_file(self) -> str:
        """Génère le contenu d'un fichier .mount systemd.

        Returns:
            Contenu du fichier .mount.

        Raises:
            ValueError: Si un champ contient un caractère de contrôle.
        """
        desc = reject_control_chars(self.description, "description")
        what = reject_control_chars(self.what, "what")
        where = reject_control_chars(self.where, "where")
        fs_type = reject_control_chars(self.type, "type")
        options_line = (
            f"Options={reject_control_chars(self.options, 'options')}\n"
            if self.options
            else ""
        )
        return f"""[Unit]
Description={desc}
DefaultDependencies=no
After=network-online.target nss-lookup.target
Requires=network-online.target
Wants=nss-lookup.target
StartLimitIntervalSec=120
StartLimitBurst=5

[Mount]
What={what}
Where={where}
Type={fs_type}
{options_line}
TimeoutSec=30

[Install]
WantedBy=remote-fs.target
"""


@dataclass(frozen=True)
class AutomountConfig(BaseSystemdConfig):
    """Configuration pour une unité .automount systemd.

    Attributes:
        where: Chemin du point de montage local.
        timeout_idle_sec: Délai d'inactivité avant démontage automatique
            en secondes (0 = pas de démontage automatique).
    """

    where: str
    timeout_idle_sec: int = 0

    def __post_init__(self) -> None:
        """Valide que les champs requis sont présents."""
        if not self.where:
            raise ValueError("'where' est requis")
        if not self.where.startswith("/"):
            raise ValueError(f"'where' doit être un chemin absolu : {self.where!r}")
        if "\\" in self.where:
            raise ValueError(
                f"'where' ne doit pas contenir de backslash : {self.where!r}"
            )

    @property
    def unit_name(self) -> str:
        """Convertit le chemin de montage en nom d'unité systemd.

        Exemple: /media/nas/backup → media-nas-backup

        Returns:
            Nom de l'unité systemd (sans extension).
        """
        return _path_to_unit_name(self.where)

    def to_unit_file(self) -> str:
        """Génère le contenu d'un fichier .automount systemd.

        Returns:
            Contenu du fichier .automount.

        Raises:
            ValueError: Si un champ contient un caractère de contrôle.
        """
        desc = reject_control_chars(self.description, "description")
        where = reject_control_chars(self.where, "where")
        timeout_line = ""
        if self.timeout_idle_sec > 0:
            timeout_line = f"TimeoutIdleSec={self.timeout_idle_sec}\n"
        return f"""[Unit]
Description=Automontage {desc}
DefaultDependencies=no
ConditionPathExists={where}

[Automount]
Where={where}
{timeout_line}
DirectoryMode=0750

[Install]
WantedBy=remote-fs.target
"""


@dataclass(frozen=True)
class TimerConfig(BaseSystemdConfig):
    """Configuration pour une unité .timer systemd.

    Attributes:
        unit: Nom de l'unité à déclencher (ex: "backup.service").
        on_calendar: Expression de calendrier (ex: "daily", "*-*-* 06:00:00").
        on_boot_sec: Délai après le démarrage (ex: "5min").
        on_unit_active_sec: Délai après la dernière activation de l'unité.
        persistent: Rattraper les exécutions manquées après un arrêt.
        randomized_delay_sec: Délai aléatoire ajouté (ex: "1h").
    """

    unit: str
    on_calendar: str = ""
    on_boot_sec: str = ""
    on_unit_active_sec: str = ""
    persistent: bool = False
    randomized_delay_sec: str = ""

    def __post_init__(self) -> None:
        """Valide que les champs requis sont présents."""
        if not self.unit:
            raise ValueError("'unit' est requis")

    @property
    def timer_name(self) -> str:
        """Extrait le nom du timer depuis le nom de l'unité cible.

        Exemple: backup.service → backup

        Returns:
            Nom du timer (sans extension).
        """
        return self.unit.rsplit(".", 1)[0]

    def to_unit_file(self) -> str:
        """Génère le contenu d'un fichier .timer systemd.

        Returns:
            Contenu du fichier .timer.

        Raises:
            ValueError: Si un champ contient un caractère de contrôle.
        """
        lines = [
            "[Unit]",
            f"Description={reject_control_chars(self.description, 'description')}",
            "",
            "[Timer]",
            f"Unit={reject_control_chars(self.unit, 'unit')}",
        ]

        lines.extend(
            filter(
                None,
                [
                    _optional_line("OnCalendar", self.on_calendar, "on_calendar"),
                    _optional_line("OnBootSec", self.on_boot_sec, "on_boot_sec"),
                    _optional_line(
                        "OnUnitActiveSec",
                        self.on_unit_active_sec,
                        "on_unit_active_sec",
                    ),
                    "Persistent=true" if self.persistent else None,
                    _optional_line(
                        "RandomizedDelaySec",
                        self.randomized_delay_sec,
                        "randomized_delay_sec",
                    ),
                ],
            )
        )

        lines.extend(
            [
                "",
                "[Install]",
                "WantedBy=timers.target",
            ]
        )

        return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class ServiceConfig(BaseSystemdConfig):
    """Configuration pour une unité .service systemd.

    Attributes:
        exec_start: Commande à exécuter au démarrage.
        type: Type de service (simple, oneshot, forking, notify, dbus, idle).
        user: Utilisateur sous lequel exécuter le service.
        group: Groupe sous lequel exécuter le service.
        working_directory: Répertoire de travail.
        environment: Variables d'environnement (dict).
        environment_file: Chemin d'un fichier EnvironmentFile= (ex.
            secrets 0600) ; non rendu si vide.
        restart: Politique de redémarrage (no, always, on-failure, etc.).
        restart_sec: Délai avant redémarrage en secondes.
        wanted_by: Cible d'installation (défaut: multi-user.target).
        no_new_privileges: Ajoute ``NoNewPrivileges=true`` si True.
        protect_system: Valeur de ``ProtectSystem`` ("", true, full,
            strict) ; non rendu si vide.
        protect_home: Ajoute ``ProtectHome=true`` si True.
        private_tmp: Ajoute ``PrivateTmp=true`` si True.
        read_write_paths: Chemins inscriptibles (``ReadWritePaths``) ;
            non rendu si vide.
        on_failure: Unité déclenchée en cas d'échec du service (rendu
            dans [Unit] comme ``OnFailure=``) ; non rendu si vide. Permet
            de chaîner une notification (ex. un template
            ``notify-failure@%N.service``) sans dépendre d'un drop-in
            manuel non versionné.
        after: Unités citées dans ``After=`` (noms complets, ``target``
            admis) ; non rendu si vide.
        requires_mounts_for: Chemins absolus rendus dans
            ``RequiresMountsFor=`` ; non rendu si vide.
        nice: Valeur de ``Nice=`` (-20 à 19) ; ``None`` = non rendu
            (``0`` est rendu).
        io_scheduling_class: ``IOSchedulingClass=`` ("realtime",
            "best-effort", "idle") ; non rendu si vide.
        syslog_identifier: ``SyslogIdentifier=`` ; non rendu si vide.
        exec_condition: Commande de l'``ExecCondition=`` (code 0 = lancer,
            1 à 254 = sauter sans échec, 255 = échec) ; vide = aucune ligne.
    """

    _VALID_TYPES: ClassVar[tuple[str, ...]] = (
        "simple",
        "exec",
        "forking",
        "oneshot",
        "dbus",
        "notify",
        "idle",
    )
    _VALID_RESTART: ClassVar[tuple[str, ...]] = (
        "no",
        "always",
        "on-success",
        "on-failure",
        "on-abnormal",
        "on-abort",
        "on-watchdog",
    )
    _VALID_IO_CLASSES: ClassVar[tuple[str, ...]] = (
        "",
        "realtime",
        "best-effort",
        "idle",
    )
    _VALID_PROTECT_SYSTEM: ClassVar[tuple[str, ...]] = (
        "",
        "true",
        "full",
        "strict",
    )

    exec_start: str
    type: str = "simple"
    user: str = ""
    group: str = ""
    working_directory: str = ""
    environment: dict[str, str] = field(default_factory=dict)
    environment_file: str = ""
    restart: str = "no"
    restart_sec: int = 0
    wanted_by: str = "multi-user.target"
    # Durcissement systemd (tous optionnels, off par défaut = rendu inchangé)
    no_new_privileges: bool = False
    protect_system: str = ""
    protect_home: bool = False
    private_tmp: bool = False
    read_write_paths: tuple[str, ...] = ()
    on_failure: str = ""
    after: tuple[str, ...] = ()
    requires_mounts_for: tuple[str, ...] = ()
    nice: int | None = None
    io_scheduling_class: str = ""
    syslog_identifier: str = ""
    exec_condition: str = ""

    def __post_init__(self) -> None:
        """Valide que les champs requis sont présents et cohérents."""
        if not self.exec_start:
            raise ValueError("'exec_start' est requis")
        if self.type not in self._VALID_TYPES:
            raise ValueError(
                f"Type de service invalide : {self.type!r} "
                f"(valeurs acceptées : {', '.join(self._VALID_TYPES)})"
            )
        if self.restart not in self._VALID_RESTART:
            raise ValueError(
                f"Politique de redémarrage invalide : {self.restart!r} "
                f"(valeurs acceptées : "
                f"{', '.join(self._VALID_RESTART)})"
            )
        self._validate_environment()
        self._validate_protect_system()
        self._validate_dependencies()

    def _validate_protect_system(self) -> None:
        """Valide que ``protect_system`` est une valeur systemd connue.

        Raises:
            ValueError: Si la valeur n'est pas dans la liste blanche.
        """
        if self.protect_system not in self._VALID_PROTECT_SYSTEM:
            raise ValueError(
                f"protect_system invalide : {self.protect_system!r} "
                f"(valeurs : {', '.join(self._VALID_PROTECT_SYSTEM)})"
            )

    def _validate_dependencies(self) -> None:
        """Valide nice, classe d'E/S, After, montages et identifiant syslog.

        Raises:
            ValueError: Si une valeur est hors plage ou mal formée.
        """
        # Vu comme ``object`` : le typage ne protège pas à l'exécution.
        nice: object = self.nice
        if nice is not None and (
            not isinstance(nice, int)
            or isinstance(nice, bool)
            or not _NICE_MIN <= nice <= _NICE_MAX
        ):
            raise ValueError(f"nice invalide : {self.nice!r} (entier de -20 à 19)")
        if self.io_scheduling_class not in self._VALID_IO_CLASSES:
            raise ValueError(
                f"io_scheduling_class invalide : "
                f"{self.io_scheduling_class!r} "
                f"(valeurs : {', '.join(self._VALID_IO_CLASSES)})"
            )
        for unit in self.after:
            validate_dependency_unit_name(unit)
        for path in self.requires_mounts_for:
            if not _MOUNT_PATH_RE.fullmatch(path):
                raise ValueError(f"Chemin de montage invalide : {path!r}")
        if self.syslog_identifier:
            if "\\" in self.syslog_identifier:
                raise ValueError(
                    "Identifiant syslog invalide (backslash interdit) : "
                    f"{self.syslog_identifier!r}"
                )
            validate_unit_name(self.syslog_identifier)

    def _validate_environment(self) -> None:
        """Valide les variables d'environnement contre l'injection."""
        for key, value in self.environment.items():
            if "\n" in key or "=" in key:
                raise ValueError(f"Clé d'environnement invalide : {key!r}")
            if "\n" in value:
                raise ValueError(
                    f"Valeur d'environnement invalide pour "
                    f"{key!r} : retour à la ligne interdit"
                )

    def _hardening_lines(self) -> list[str]:
        """Rend les directives de durcissement et de priorité activées.

        Returns:
            Lignes ``[Service]`` (NoNewPrivileges, ProtectSystem,
            ProtectHome, PrivateTmp, ReadWritePaths, Nice) dans l'ordre
            de rendu ; vide si rien n'est activé.

        Raises:
            ValueError: Si un chemin de ``read_write_paths`` contient un
                caractère de contrôle.
        """
        # Durcissement : ne rend que les directives activées
        out: list[str] = []
        if self.no_new_privileges:
            out.append("NoNewPrivileges=true")
        if self.protect_system:
            out.append(f"ProtectSystem={self.protect_system}")
        if self.protect_home:
            out.append("ProtectHome=true")
        if self.private_tmp:
            out.append("PrivateTmp=true")
        if self.read_write_paths:
            joined = " ".join(
                reject_control_chars(path, "read_write_paths")
                for path in self.read_write_paths
            )
            out.append(f"ReadWritePaths={joined}")
        if self.nice is not None:
            out.append(f"Nice={self.nice}")
        return out

    def to_unit_file(self) -> str:
        """Génère le contenu d'un fichier .service systemd.

        Returns:
            Contenu du fichier .service.

        Raises:
            ValueError: Si un champ contient un caractère de contrôle.
        """
        lines = [
            "[Unit]",
            f"Description={reject_control_chars(self.description, 'description')}",
        ]
        if self.after:
            joined_after = " ".join(
                reject_control_chars(unit, "after") for unit in self.after
            )
            lines.append(f"After={joined_after}")
        if self.requires_mounts_for:
            joined_mounts = " ".join(
                reject_control_chars(path, "requires_mounts_for")
                for path in self.requires_mounts_for
            )
            lines.append(f"RequiresMountsFor={joined_mounts}")
        on_failure_line = _optional_line("OnFailure", self.on_failure, "on_failure")
        if on_failure_line:
            lines.append(on_failure_line)
        exec_condition_line = _optional_line(
            "ExecCondition", self.exec_condition, "exec_condition"
        )
        lines.extend(
            [
                "",
                "[Service]",
                f"Type={self.type}",
                *([exec_condition_line] if exec_condition_line else []),
                f"ExecStart={reject_control_chars(self.exec_start, 'exec_start')}",
            ]
        )

        lines.extend(
            filter(
                None,
                [
                    _optional_line("User", self.user, "user"),
                    _optional_line("Group", self.group, "group"),
                    _optional_line(
                        "WorkingDirectory",
                        self.working_directory,
                        "working_directory",
                    ),
                    _optional_line(
                        "EnvironmentFile",
                        self.environment_file,
                        "environment_file",
                    ),
                ],
            )
        )

        for key, value in self.environment.items():
            lines.append(f"Environment={key}={value}")

        if self.restart != "no":
            lines.append(f"Restart={self.restart}")
            if self.restart_sec > 0:
                lines.append(f"RestartSec={self.restart_sec}")

        lines.extend(self._hardening_lines())
        for label, value, name in (
            (
                "IOSchedulingClass",
                self.io_scheduling_class,
                "io_scheduling_class",
            ),
            ("SyslogIdentifier", self.syslog_identifier, "syslog_identifier"),
        ):
            line = _optional_line(label, value, name)
            if line:
                lines.append(line)

        lines.extend(
            [
                "",
                "[Install]",
                f"WantedBy={reject_control_chars(self.wanted_by, 'wanted_by')}",
            ]
        )

        return "\n".join(lines) + "\n"
