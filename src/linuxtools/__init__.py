"""Linux Python Utils - Bibliothèque utilitaire pour systèmes Linux.

Modules disponibles:
- logging: Gestion des logs (Logger, FileLogger)
- config: Chargement de configuration (TOML, JSON)
- filesystem: Opérations sur fichiers (FileManager, FileBackup)
- systemd: Gestion des services systemd
- integrity: Vérification d'intégrité (checksums)
- dotconf: Gestion de fichiers de configuration INI (.conf)
- notification: Notifications multi-canaux et comptes rendus d'exécution
  (Notifier, NotifierChain, ExecutionReport, NotificationConfig)
- scripts: Génération de scripts bash (BashScriptConfig)
- commands: Exécution de commandes système (CommandBuilder,
  LinuxCommandExecutor)
- validation: Validation de chemins et données (Validator, PathChecker)
- network: Gestion des peripheriques reseau (scanners, inventaire,
  DHCP, DNS, rapports)
- credentials: Gestion des secrets (env, .env, keyring systeme)
- cli: Framework CLI Command Pattern (CliCommand, CliApplication)
- identity: Gestion idempotente des groupes et utilisateurs Unix
- deploy: Déployeur/updateur d'outil Python sur hôte, local ou
  distant via SSH (Deployer, DeployConfig, DeployCommand,
  check_target_version). Bascule atomique du venv déployé, opt-in
  (VenvReleaser, DeployConfig.atomic_swap)
- distro: Helpers spécifiques à une distribution (fedora_version) —
  seul module lié à une distribution, isolé volontairement
- updates: Vérification de mise à jour disponible via les releases
  Forgejo (check_for_update, check_and_notify_update,
  UpdateCheckResult, format_update_notice)
- vaults: Catalogue des vaults par rôle (VaultCatalog, VaultCatalogError)
- jobnotify: Job systemd notifié, décrit par ses données (NotifiedJob,
  sondes, Outcome, NotifiedJobInstaller) — chargé à la demande
"""

from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _version

try:
    __version__ = _version("linuxtools")
except _PackageNotFoundError:
    # Paquet non installé (ex. import direct du code source sans
    # `pip install -e .`) — repli sur une valeur explicite plutôt qu'un
    # crash à l'import.
    __version__ = "0.0.0+unknown"

from typing import TYPE_CHECKING

from linuxtools._lazy import make_lazy_getattr
from linuxtools.cli import CliApplication, CliCommand
from linuxtools.commands import (
    AnsiCommandFormatter,
    CommandBuilder,
    CommandExecutor,
    CommandFormatter,
    CommandResult,
    LinuxCommandExecutor,
    PlainCommandFormatter,
)
from linuxtools.config import (
    ConfigLoader,
    ConfigManager,
    ConfigurationManager,
    FileConfigLoader,
    XdgAppConfig,
)
from linuxtools.credentials import (
    # Modeles
    Credential,
    # Chaine et facade
    CredentialChain,
    CredentialKey,
    CredentialManager,
    # Exceptions
    CredentialNotFoundError,
    # ABCs
    CredentialProvider,
    CredentialProviderUnavailableError,
    CredentialStore,
    CredentialStoreError,
    DotEnvCredentialProvider,
    # Providers
    EnvCredentialProvider,
    KeyringCredentialProvider,
    SystemdCredentialProvider,
)
from linuxtools.deploy import (
    CheckResult,
    CheckVersionCommand,
    DeployCommand,
    DeployConfig,
    Deployer,
    DeployPhase,
    DeployReport,
    DeployTarget,
    InstallVerifier,
    RsyncTransport,
    SshCommandExecutor,
    Transport,
    VenvInstaller,
    VenvReleaser,
    VerificationSpec,
    VersionChecker,
    VersionCheckResult,
    check_target_version,
    find_editable_source,
    find_project_source,
    read_source_version,
)
from linuxtools.distro import (
    fedora_version,
)
from linuxtools.dotconf import (
    IniConfig,
    IniConfigManager,
    IniSection,
    LinuxIniConfigManager,
    SectionAwareEditor,
    ValidatedSection,
    build_validators,
    parse_validator,
)
from linuxtools.filesystem import (
    FileBackup,
    FileManager,
    LinuxFileBackup,
    LinuxFileManager,
)
from linuxtools.identity import (
    GroupManagerBase,
    LinuxGroupManager,
    LinuxUserManager,
    UserManagerBase,
)
from linuxtools.integrity import (
    ChecksumCalculator,
    HashLibChecksumCalculator,
    IntegrityChecker,
    SHA256IntegrityChecker,
    calculate_checksum,
)
from linuxtools.logging import (
    ConsoleLogger,
    FileLogger,
    Logger,
    SecurityEvent,
    SecurityEventType,
    SecurityLogger,
)
from linuxtools.network import (
    # Rapports
    ConsoleTableReporter,
    CsvReporter,
    DeviceReporter,
    DeviceRepository,
    DhcpRange,
    DhcpReservationManager,
    DiffReporter,
    DnsConfig,
    DnsManager,
    # Repository
    JsonDeviceRepository,
    JsonReporter,
    # Modeles
    LanClient,
    # Scanners
    LinuxArpScanner,
    # DHCP
    LinuxDhcpReservationManager,
    LinuxDnsmasqConfigGenerator,
    # DNS
    LinuxHostsFileManager,
    LinuxNmapScanner,
    # Configuration et modeles
    NetworkConfig,
    NetworkDevice,
    # ABCs
    NetworkScanner,
    load_lan_clients,
    validate_cidr,
    validate_hostname,
    # Validateurs
    validate_ipv4,
    validate_mac,
)
from linuxtools.notification import (
    DesktopNotifier,
    ExecutionReport,
    GotifyNotifier,
    JournaldNotifier,
    Notification,
    NotificationConfig,
    NotificationError,
    NotificationSendError,
    Notifier,
    NotifierChain,
    SmtpEmailNotifier,
    StepResult,
    TelegramNotifier,
    Urgency,
)
from linuxtools.scripts import (
    BashScriptConfig,
    BashScriptInstaller,
    CliInstaller,
    InstallReport,
    LinuxCliInstaller,
    LinuxScriptChecker,
    MissingDependency,
    PythonCliConfig,
    ScriptChecker,
    ScriptInstaller,
    ScriptPaths,
)
from linuxtools.systemd import (
    AutomountConfig,
    # Installateur mount + automount
    AutomountInstaller,
    AutomountSettings,
    BashScriptConfigLoader,
    # Implémentations système
    LinuxMountUnitManager,
    LinuxServiceUnitManager,
    LinuxTimerUnitManager,
    LinuxUserServiceUnitManager,
    # Implémentations utilisateur
    LinuxUserTimerUnitManager,
    # Configurations
    MountConfig,
    MountConfigLoader,
    MountUnitManager,
    # Installateur de tâches planifiées
    ScheduledTaskInstaller,
    ServiceConfig,
    # Chargeurs de configuration
    ServiceConfigLoader,
    # Installateur service + timer (sans script)
    ServiceTimerInstaller,
    ServiceUnitManager,
    SystemdAutomountInstaller,
    # Exécuteurs systemctl
    SystemdExecutor,
    SystemdScheduledTaskInstaller,
    SystemdServiceTimerInstaller,
    # Export / restauration génériques
    SystemdUnitExporter,
    SystemdUnitRestorer,
    TimerConfig,
    TimerConfigLoader,
    TimerUnitManager,
    # Classes abstraites système
    UnitManager,
    UserServiceUnitManager,
    UserSystemdExecutor,
    UserTimerUnitManager,
    # Classes abstraites utilisateur
    UserUnitManager,
)
from linuxtools.validation import (
    PathChecker,
    PathCheckerGroupAccess,
    PathCheckerPermission,
    PathCheckerWorldWritable,
    SystemCommandValidator,
    Validator,
)
from linuxtools.vaults import VaultCatalog, VaultCatalogError

if TYPE_CHECKING:
    from linuxtools.jobnotify import (
        Dnf5Probe,
        FingerprintProbe,
        FwupdProbe,
        NoProbe,
        NotifiedJob,
        NotifiedJobInstaller,
        Outcome,
    )
    from linuxtools.network import (
        AsusRouterClient,
        AsusRouterDhcpManager,
        AsusRouterMacFilterManager,
        AsusRouterScanner,
        RouterAuthError,
        RouterConfig,
    )
    from linuxtools.updates import (
        UpdateCheckResult,
        check_and_notify_update,
        check_for_update,
        format_update_notice,
    )

# Noms dépendant de l'extra optionnel `http` (`linuxtools.webapi`) : chargés au
# premier accès, pour que `import linuxtools` reste possible sans l'extra
# (CDC-20260910, Q-02 : l'échec n'a lieu qu'à l'usage).
_NOMS_ROUTEUR = (
    "AsusRouterClient",
    "AsusRouterDhcpManager",
    "AsusRouterMacFilterManager",
    "AsusRouterScanner",
    "RouterAuthError",
    "RouterConfig",
)
_NOMS_UPDATES = (
    "UpdateCheckResult",
    "check_and_notify_update",
    "check_for_update",
    "format_update_notice",
)
# Brique « job systemd notifié » : chargée au premier accès (l'installeur tire
# systemd et la copie du runtime ; `import linuxtools` reste léger).
_NOMS_JOBNOTIFY = (
    "Dnf5Probe",
    "FingerprintProbe",
    "FwupdProbe",
    "NoProbe",
    "NotifiedJob",
    "NotifiedJobInstaller",
    "Outcome",
)
__getattr__ = make_lazy_getattr(
    __name__,
    {
        **dict.fromkeys(_NOMS_ROUTEUR, "linuxtools.network"),
        **dict.fromkeys(_NOMS_UPDATES, "linuxtools.updates"),
        **dict.fromkeys(_NOMS_JOBNOTIFY, "linuxtools.jobnotify"),
    },
)

__all__ = [  # noqa: RUF022 — regroupé par domaine (sections commentées)
    # Logging
    "Logger",
    "ConsoleLogger",
    "FileLogger",
    "SecurityEvent",
    "SecurityEventType",
    "SecurityLogger",
    # Config
    "ConfigManager",
    "ConfigLoader",
    "FileConfigLoader",
    "ConfigurationManager",
    "XdgAppConfig",
    # Filesystem
    "FileManager",
    "LinuxFileManager",
    "FileBackup",
    "LinuxFileBackup",
    # Systemd - Exécuteurs
    "SystemdExecutor",
    "UserSystemdExecutor",
    # Systemd - Classes abstraites système
    "UnitManager",
    "MountUnitManager",
    "TimerUnitManager",
    "ServiceUnitManager",
    # Systemd - Classes abstraites utilisateur
    "UserUnitManager",
    "UserTimerUnitManager",
    "UserServiceUnitManager",
    # Systemd - Configurations
    "MountConfig",
    "AutomountConfig",
    "TimerConfig",
    "ServiceConfig",
    # Systemd - Implémentations système
    "LinuxMountUnitManager",
    "LinuxTimerUnitManager",
    "LinuxServiceUnitManager",
    # Systemd - Implémentations utilisateur
    "LinuxUserTimerUnitManager",
    "LinuxUserServiceUnitManager",
    # Systemd - Installateur de tâches planifiées
    "ScheduledTaskInstaller",
    "SystemdScheduledTaskInstaller",
    # Systemd - Installateur service + timer (sans script)
    "ServiceTimerInstaller",
    "SystemdServiceTimerInstaller",
    # Systemd - Installateur mount + automount
    "AutomountInstaller",
    "SystemdAutomountInstaller",
    # Systemd - Chargeurs de configuration
    "ServiceConfigLoader",
    "TimerConfigLoader",
    "MountConfigLoader",
    "AutomountSettings",
    "BashScriptConfigLoader",
    # Systemd - Export / restauration génériques
    "SystemdUnitExporter",
    "SystemdUnitRestorer",
    # Integrity
    "ChecksumCalculator",
    "HashLibChecksumCalculator",
    "IntegrityChecker",
    "SHA256IntegrityChecker",
    "calculate_checksum",
    # DotConf - Interfaces
    "IniSection",
    "IniConfig",
    "IniConfigManager",
    # DotConf - Implémentations
    "ValidatedSection",
    "LinuxIniConfigManager",
    "SectionAwareEditor",
    # DotConf - Utilitaires
    "parse_validator",
    "build_validators",
    # Notification
    "DesktopNotifier",
    "ExecutionReport",
    "GotifyNotifier",
    "JournaldNotifier",
    "Notification",
    "NotificationConfig",
    "NotificationError",
    "NotificationSendError",
    "Notifier",
    "NotifierChain",
    "SmtpEmailNotifier",
    "StepResult",
    "TelegramNotifier",
    "Urgency",
    # Scripts
    "BashScriptConfig",
    "PythonCliConfig",
    "ScriptInstaller",
    "BashScriptInstaller",
    "CliInstaller",
    "LinuxCliInstaller",
    "ScriptPaths",
    "ScriptChecker",
    "LinuxScriptChecker",
    "InstallReport",
    "MissingDependency",
    # Commands - Structures de données
    "CommandResult",
    # Commands - Interface abstraite
    "CommandExecutor",
    # Commands - Constructeur
    "CommandBuilder",
    # Commands - Formateurs
    "CommandFormatter",
    "PlainCommandFormatter",
    "AnsiCommandFormatter",
    # Commands - Implémentation
    "LinuxCommandExecutor",
    # Validation
    "Validator",
    "PathChecker",
    "PathCheckerPermission",
    "PathCheckerWorldWritable",
    "PathCheckerGroupAccess",
    "SystemCommandValidator",
    # Credentials - ABCs
    "CredentialProvider",
    "CredentialStore",
    # Credentials - Modeles
    "Credential",
    "CredentialKey",
    # Credentials - Exceptions
    "CredentialNotFoundError",
    "CredentialProviderUnavailableError",
    "CredentialStoreError",
    # Credentials - Providers
    "EnvCredentialProvider",
    "DotEnvCredentialProvider",
    "KeyringCredentialProvider",
    "SystemdCredentialProvider",
    # Credentials - Chaine et facade
    "CredentialChain",
    "CredentialManager",
    # Network - Modeles
    "NetworkDevice",
    "LanClient",
    "load_lan_clients",
    # Network - Configuration
    "NetworkConfig",
    "DhcpRange",
    "DnsConfig",
    # Network - ABCs
    "NetworkScanner",
    "DeviceRepository",
    "DhcpReservationManager",
    "DnsManager",
    "DeviceReporter",
    # Network - Scanners
    "LinuxArpScanner",
    "LinuxNmapScanner",
    # Network - Repository
    "JsonDeviceRepository",
    # Network - DHCP
    "LinuxDhcpReservationManager",
    # Network - DNS
    "LinuxHostsFileManager",
    "LinuxDnsmasqConfigGenerator",
    # Network - Rapports
    "ConsoleTableReporter",
    "CsvReporter",
    "JsonReporter",
    "DiffReporter",
    # Network - Validateurs
    "validate_ipv4",
    "validate_mac",
    "validate_cidr",
    "validate_hostname",
    # Network - Routeur ASUS (extra `http`, réexport paresseux)
    "AsusRouterClient",
    "AsusRouterDhcpManager",
    "AsusRouterMacFilterManager",
    "AsusRouterScanner",
    "RouterAuthError",
    "RouterConfig",
    # CLI - Framework Command Pattern
    "CliCommand",
    "CliApplication",
    # Deploy - Orchestrateur et configuration
    "Deployer",
    "DeployConfig",
    "DeployTarget",
    "VerificationSpec",
    "DeployReport",
    "DeployPhase",
    "CheckResult",
    # Deploy - Exécution et transport
    "SshCommandExecutor",
    "Transport",
    "RsyncTransport",
    # Deploy - Installation et vérification
    "VenvInstaller",
    "VenvReleaser",
    "InstallVerifier",
    # Deploy - Vérification de version
    "VersionChecker",
    "VersionCheckResult",
    "check_target_version",
    "read_source_version",
    # Deploy - CLI
    "DeployCommand",
    "CheckVersionCommand",
    # Deploy - Auto-détection
    "find_project_source",
    "find_editable_source",
    # Identity
    "GroupManagerBase",
    "UserManagerBase",
    "LinuxGroupManager",
    "LinuxUserManager",
    # Distro - Helpers Fedora / RPM
    "fedora_version",
    # Updates - Vérification de mise à jour via Forgejo
    "UpdateCheckResult",
    "check_and_notify_update",
    "check_for_update",
    "format_update_notice",
    # Vaults - Catalogue des vaults par rôle
    "VaultCatalog",
    "VaultCatalogError",
    # Jobnotify - Job systemd notifié (chargé à la demande)
    "NotifiedJob",
    "NotifiedJobInstaller",
    "Outcome",
    "NoProbe",
    "FingerprintProbe",
    "Dnf5Probe",
    "FwupdProbe",
]
