# 🐧 Linux Python Utils

[![Python](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/Tests-passing-brightgreen.svg)]()
[![Code Style](https://img.shields.io/badge/Code%20Style-PEP8-black.svg)]()
[![SOLID](https://img.shields.io/badge/Architecture-SOLID-purple.svg)]()
[![Forgejo](https://img.shields.io/badge/Forgejo-self--hosted-FB923C.svg?logo=forgejo&logoColor=white)](https://git.ricfasohel.fr/fred/linuxtools)

> Bibliothèque utilitaire Python pour systèmes Linux, conçue avec les principes SOLID.

Fournit des classes réutilisables et extensibles pour le logging, la configuration, la gestion de fichiers, les services systemd, l'exécution de commandes, la gestion d'identités Unix, la gestion de fichiers INI, la validation de données et la vérification d'intégrité. Architecture basée sur des Abstract Base Classes (ABC) permettant l'injection de dépendances et facilitant les tests unitaires.

## 📋 Table des Matières

- [Fonctionnalités](#-fonctionnalités)
- [Prérequis](#-prérequis)
- [Installation](#-installation)
- [Architecture Globale](#-architecture-globale)
- [Structure du Projet](#-structure-du-projet)
- [Module logging](#-module-logging)
- [Module errors](#-module-errors)
- [Module config](#-module-config)
- [Module commands](#-module-commands)
- [Module filesystem](#-module-filesystem)
- [Module systemd](#-module-systemd)
- [Module scripts](#-module-scripts)
- [Module deploy](#-module-deploy)
- [Module updates](#-module-updates)
- [Module network](#-module-network)
- [Module identity](#-module-identity)
- [Module cli](#-module-cli)
- [Module dotconf](#-module-dotconf)
- [Module integrity](#-module-integrity)
- [Module credentials](#-module-credentials)
- [Module validation](#-module-validation)
- [Module notification](#-module-notification)
- [Module vaults](#-module-vaults)
- [Module jobnotify](#-module-jobnotify)
- [Module chain](#️-module-chain)
- [Module keepass](#-module-keepass)
- [Module keepassxc](#-module-keepassxc)
- [Module gpgkeys](#️-module-gpgkeys)
- [Module pki](#-module-pki)
- [Exemple Complet](#-exemple-complet)
- [Tests](#-tests)
- [Troubleshooting](#-troubleshooting)
- [Contribution](#-contribution)
- [Licence](#-licence)

## ✨ Fonctionnalités

- **📝 Logging robuste** — `FileLogger` (fichier + console, UTF-8), `RotatingFileLogger` (rotation par taille, TOCTOU-safe), `ConsoleLogger` (stdout/stderr sans fichier), `SecurityLogger` (JSON structuré pour audit trail), `build_logger` (factory pilotée par config TOML), `default_log_dir` (dossier de logs par défaut, FHS/XDG), `purge_old_logs` (rétention par âge des fichiers de logs)
- **⚙️ Configuration flexible** — Support TOML/JSON avec fusion profonde et profils
- **📁 Gestion de fichiers** — CRUD fichiers et sauvegardes TOCTOU-safe, copie récursive sécurisée (`copytree_secure`)
- **🔧 Systemd complet** — Gestion services, timers et unités de montage (système et utilisateur)
- **📄 Chargeurs de config** — Loaders typés pour créer des dataclasses depuis TOML ou JSON
- **🔐 Vérification d'intégrité** — Checksums SHA256/SHA512/MD5 pour fichiers et répertoires
- **🖥️ Exécution de commandes** — Construction fluent et exécution avec streaming temps réel
- **📋 Fichiers INI (.conf)** — Lecture, écriture et validation de fichiers de configuration INI ; `SectionAwareEditor` pour l'édition ligne-à-ligne préservant les commentaires
- **📝 Application déclarative de config** — `TomlSpecLoader` + `ConfigApplier` : décrire les blocs à appliquer dans un TOML `[target]`, les appliquer sur n'importe quel `.conf` (ajout, décommentage, idempotence garantie)
- **📜 Scripts bash et CLI** — Génération de scripts bash + déploiement de scripts Python CLI (FHS, uv, scope système/utilisateur, rapport d'installation)
- **🚀 Déploiement/màj d'outil Python** — `Deployer` : transport (rsync) → (ré)install venv → vérification déclarative (imports, sous-commandes, non-régression) → rollback automatique ; en local ou distant (SSH), API Python + `CliCommand`, mode dry-run
- **👤 Gestion d'identités Unix** — Création idempotente de groupes (`groupadd`/`groupmod`) et utilisateurs (`useradd`/`usermod`) avec vérification GID/UID
- **🔔 Notifications** — API Python multi-canaux (desktop, Gotify, Telegram, email SMTP, journald) avec comptes rendus d'exécution et chaîne best-effort, plus le générateur bash `notify-send` (spec freedesktop.org — GNOME, KDE Plasma, XFCE...)
- **✅ Validation** — Validation de chemins (existence, permissions, world-writable) et données avec support optionnel Pydantic
- **🚨 Gestion d'erreurs** — Hiérarchie d'exceptions applicatives + chaîne de handlers (Chain of Responsibility)
- **🔓 Bases KeePass** — module `keepass` (extra) : lecture et écriture KDBX 4 natives, écriture atomique, recherche sans XPath, historique, corbeille, références `{REF}`
- **🔏 Secrets de scripts** — module `keepassxc` (extra) : base KeePassXC dédiée aux scripts, inscription et rotation de jetons, restitution par stdin d'une commande (`systemd-creds`, `age`, `sops`), clé SSH à l'agent (`ssh-add`, clé en mot de passe ou en pièce jointe KeePassXC) ou presse-papiers effacé après délai
- **🪪 Certificats** — module `pki` (extra) : contrôle du nom, de l'autorité, de l'usage et des dates d'un certificat X.509, lu dans un fichier ou présenté par un service TLS ; dépôt protégé d'une clé et de son certificat ; obtention et renouvellement auprès d'une CA privée, par `step`
- **🔑 Secrets** — `CredentialChain` : systemd-creds → env → `.env` → keyring système (KWallet, KeePassXC, GNOME Keyring)
- **🌐 Réseau** — Scan ARP/nmap, inventaire JSON, DHCP, DNS, rapports (table, CSV, JSON, diff)
- **🖱️ Framework CLI** — `CliCommand` (ABC) + `CliApplication` (Command Pattern + argparse)
- **🏗️ Architecture SOLID** — ABCs, injection de dépendances, testabilité maximale
- **🔒 Sécurisé** — Validation des entrées, protection TOCTOU, permissions explicites
- **🛡️ Événements de sécurité** — `SecurityLogger` avec 10 types d'événements typés (`SecurityEventType`) en JSON structuré pour audit trail
- **🧪 Bien testé** — Tests unitaires couvrant tous les modules

## 📦 Prérequis

| Prérequis | Version | Vérification |
|-----------|---------|--------------|
| Python | 3.12+ | `python --version` |
| pip | 21.0+ | `pip --version` |
| Linux | Kernel 4.0+ | `uname -r` |

> **Note** : Python 3.12+ est requis (`requires-python = ">=3.12"`, génériques PEP 695 ; `tomllib` est dans la stdlib).

## 🔧 Installation

### Installation depuis les Sources

```bash
# 1. Cloner le repository
git clone https://github.com/user/linuxtools.git
cd linuxtools

# 2. Créer un environnement virtuel
python -m venv venv
source venv/bin/activate

# 3. Installer en mode développement
pip install -e .

# 4. (Optionnel) Installer les extras
pip install -e ".[validation]"   # validation Pydantic
pip install -e ".[credentials]"  # python-dotenv + keyring
pip install -e ".[deploy]"       # platformdirs (ScriptPaths, CLI installer)
pip install -e ".[conformity]"   # PyYAML (outil de mainteneur check-conformity)
pip install -e ".[keepass]"      # pycryptodomex + argon2-cffi (modules keepass, keepassxc)
pip install -e ".[pki]"          # cryptography (module pki)
pip install -e ".[http]"         # requests (linuxtools.webapi, network.router, updates)
pip install -e . --group dev        # outils de développement (pip >= 25.1) ; avec uv : uv sync
```

### Installation via pip

```bash
# Depuis GitHub
pip install git+https://github.com/user/linuxtools.git

# Avec extras
pip install "git+https://github.com/user/linuxtools.git[credentials]"
pip install "git+https://github.com/user/linuxtools.git[validation,credentials]"
```

### Commandes en ligne (`uv tool`)

Cinq commandes s'installent dans `~/.local/bin/`, sans `python -m` ni venv à
activer : `linuxtools-keepassxc` (exige l'extra `keepass`), son aide
`linuxtools-keepassxc-askpass` (lancée par `ssh-add`, jamais à la main : voir *Clé
SSH*), `linuxtools-pki` (exige l'extra `pki`, voir *Module pki*), `linuxtools-chain` et
`linuxtools-gpgkeys` (voir *Module gpgkeys*).

```bash
# Installer un tag
uv tool install "linuxtools[keepass] @ git+https://git.ricfasohel.fr/fred/linuxtools.git@vX.Y.Z"

# Mettre à jour : même commande avec le nouveau tag (--force seulement si un
# exécutable du même nom existe déjà dans ~/.local/bin/)
uv tool install "linuxtools[keepass] @ git+https://git.ricfasohel.fr/fred/linuxtools.git@vX.Y.Z"

# Désinstaller
uv tool uninstall linuxtools
```

Sans extra, `linuxtools-chain` et `linuxtools-gpgkeys` fonctionnent. `linuxtools-keepassxc` et
`linuxtools-chain` restent équivalentes à `python -m linuxtools.keepassxc` et
`python -m linuxtools.chain` ; l'aide askpass n'a pas d'équivalent `python -m`.

### Installation sans accès Git (copie directe)

```bash
# Sur la machine source : copier le répertoire du projet
scp -r linuxtools/ user@autrepc:~/

# Sur l'autre machine
cd linuxtools
python -m venv venv
source venv/bin/activate
pip install -e .
```

### Installation sur Fedora

Fedora protège le Python système — `sudo pip install` est à éviter. Trois approches propres :

**Par projet** (recommandé si la bibliothèque est utilisée dans un projet précis) :
```bash
cd mon-projet/
python -m venv .venv
source .venv/bin/activate
pip install git+https://github.com/user/linuxtools.git
```

**Niveau utilisateur** (disponible dans tous tes scripts sans activation de venv) :
```bash
pip install --user git+https://github.com/user/linuxtools.git
# Installé dans ~/.local/lib/python3.x/site-packages/
```

**venv dédié** (si la bibliothèque est partagée entre plusieurs scripts perso) :
```bash
python -m venv ~/.local/venvs/linuxtools
~/.local/venvs/linuxtools/bin/pip install git+https://github.com/user/linuxtools.git
```
Puis dans chaque script :
```python
#!/usr/bin/env ~/.local/venvs/linuxtools/bin/python
```

### Vérification de l'Installation

```python
import linuxtools
print(linuxtools.__version__)  # affiche la version installée
```

## 🏗️ Architecture Globale

### Vue d'Ensemble

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│                              linuxtools  v1.5                            │
├──────────────────────────────────────────────────────────────────────────────────┤
│  MODULES                                                                         │
│                                                                                  │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ │
│  │ logging  │ │  config  │ │filesystem│ │ systemd  │ │integrity │ │ dotconf  │ │
│  └──────────┘ └──────────┘ └──────────┘ └──────────┘ └──────────┘ └──────────┘ │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ │
│  │ commands │ │ scripts  │ │validation│ │  errors  │ │credential│ │ network  │ │
│  └──────────┘ └──────────┘ └──────────┘ └──────────┘ └──────────┘ └──────────┘ │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐                                         │
│  │ identity │ │   cli    │ │notificat.│                                         │
│  └──────────┘ └──────────┘ └──────────┘                                         │
│                                                                                  │
├──────────────────────────────────────────────────────────────────────────────────┤
│  ABCs (contrats publics)                                                         │
│                                                                                  │
│  Logger · ConfigLoader · ConfigManager · ConfigFileLoader[T]                     │
│  FileManager · FileBackup · CommandExecutor · CommandFormatter                   │
│  ChecksumCalculator · IniSection · IniConfig · IniConfigManager                 │
│  Validator · ErrorHandler · CredentialProvider · CredentialStore                 │
│  NetworkScanner · DeviceRepository · DhcpReservationManager                     │
│  DnsManager · DeviceReporter · ScriptInstaller · ScriptChecker                  │
│  CliCommand · GroupManagerBase · UserManagerBase                                 │
│  UnitManager · ServiceUnitManager · TimerUnitManager · MountUnitManager          │
│  UserUnitManager · UserServiceUnitManager · UserTimerUnitManager                 │
│  ScheduledTaskInstaller                                                          │
│                                                                                  │
├──────────────────────────────────────────────────────────────────────────────────┤
│  Implémentations Linux concrètes                                                 │
│                                                                                  │
│  FileLogger · ConsoleLogger · SecurityLogger                                     │
│  ConfigurationManager · FileConfigLoader                                         │
│  LinuxFileManager · LinuxFileBackup                                              │
│  LinuxCommandExecutor · CommandBuilder · AnsiCommandFormatter                    │
│  HashLibChecksumCalculator · SHA256IntegrityChecker · IniSectionIntegrityChecker │
│  ValidatedSection · LinuxIniConfigManager · SectionAwareEditor                   │
│  ConfigBlock · ConfigSpec · TomlSpecLoader · ConfigApplier                       │
│  PathCheckerPermission · PathCheckerWorldWritable                                │
│  ConsoleErrorHandler · LoggerErrorHandler · ErrorHandlerChain                    │
│  EnvCredentialProvider · DotEnvCredentialProvider · KeyringCredentialProvider    │
│  CredentialChain · CredentialManager                                             │
│  LinuxArpScanner · LinuxNmapScanner · JsonDeviceRepository                       │
│  LinuxDhcpReservationManager · LinuxHostsFileManager · LinuxDnsmasqConfigGen.    │
│  ConsoleTableReporter · CsvReporter · JsonReporter · DiffReporter                │
│  BashScriptInstaller · LinuxCliInstaller · LinuxScriptChecker                    │
│  LinuxGroupManager · LinuxUserManager                                            │
│  CliApplication · DryRunContext                                                  │
│  SystemdExecutor · LinuxServiceUnitManager · LinuxTimerUnitManager               │
│  LinuxMountUnitManager · LinuxUserServiceUnitManager · LinuxUserTimerUnitManager │
│  SystemdScheduledTaskInstaller                                                   │
│  SystemdUnitExporter · SystemdUnitRestorer                                       │
└──────────────────────────────────────────────────────────────────────────────────┘
```

### Principes SOLID Appliqués

| Principe | Application |
|----------|-------------|
| **S** - Single Responsibility | `SystemdExecutor` (commandes) séparé de `UnitManager` (fichiers unit) |
| **O** - Open/Closed | ABCs stables, nouvelles implémentations sans modification |
| **L** - Liskov Substitution | Toutes les implémentations respectent leurs contrats ABC |
| **I** - Interface Segregation | `MountUnitManager`, `TimerUnitManager`, `ServiceUnitManager` séparés |
| **D** - Dependency Inversion | Injection de `Logger` et `SystemdExecutor` dans les managers |

### Injection de Dépendances

```python
# Toutes les classes acceptent des abstractions en injection
class LinuxMountUnitManager(MountUnitManager):
    def __init__(
        self,
        logger: Logger,           # ABC injectée
        executor: SystemdExecutor  # Executor injecté
    ): ...

# Facilite les tests avec des mocks
class MockLogger(Logger):
    def log_info(self, message): pass
    def log_warning(self, message): pass
    def log_error(self, message): pass

class MockExecutor(SystemdExecutor):
    def reload_systemd(self): return True
    def enable_unit(self, name): return True
    # ...

mount_mgr = LinuxMountUnitManager(MockLogger(), MockExecutor(MockLogger()))
```

## 🗂️ Structure du Projet

```
linuxtools/
├── src/linuxtools/
│   ├── __init__.py              # Exports publics
│   ├── logging/
│   │   ├── __init__.py
│   │   ├── base.py                  # ABC Logger
│   │   ├── ansi_colors.py           # AnsiColors (StrEnum)
│   │   ├── console_logger.py        # ConsoleLogger (stdout/stderr, sans fichier)
│   │   ├── file_logger.py           # FileLogger (TOCTOU-safe, O_NOFOLLOW/0o600)
│   │   ├── rotating_file_logger.py  # RotatingFileLogger (rotation par taille)
│   │   ├── retention.py             # purge_old_logs() — rétention par âge
│   │   ├── factory.py               # build_logger() — factory pilotée par config
│   │   ├── security_logger.py       # SecurityLogger, SecurityEvent, SecurityEventType
│   │   └── tee_stream.py            # TeeStream (duplication flux, pattern tee Unix)
│   ├── config/
│   │   ├── __init__.py
│   │   ├── base.py              # ABC ConfigManager
│   │   ├── loader.py            # ABC ConfigLoader + FileConfigLoader
│   │   └── manager.py           # ConfigurationManager
│   ├── filesystem/
│   │   ├── __init__.py
│   │   ├── base.py              # ABC FileManager
│   │   ├── linux.py             # LinuxFileManager, write_text_secure
│   │   └── backup.py            # FileBackup, LinuxFileBackup, copytree_secure
│   ├── systemd/
│   │   ├── __init__.py          # Exports module systemd
│   │   ├── base.py              # ABCs + dataclasses (configs)
│   │   ├── executor.py          # SystemdExecutor, UserSystemdExecutor
│   │   ├── validators.py        # validate_unit_name(), validate_service_name()
│   │   ├── mount.py             # LinuxMountUnitManager
│   │   ├── timer.py             # LinuxTimerUnitManager
│   │   ├── service.py           # LinuxServiceUnitManager
│   │   ├── user_timer.py        # LinuxUserTimerUnitManager
│   │   ├── user_service.py      # LinuxUserServiceUnitManager
│   │   ├── scheduled_task.py    # SystemdScheduledTaskInstaller
│   │   ├── unit_porter.py       # SystemdUnitExporter, SystemdUnitRestorer
│   │   └── config_loaders/      # Chargeurs de configuration (TOML/JSON)
│   │       ├── __init__.py
│   │       ├── base.py          # ConfigFileLoader[T] (ABC)
│   │       ├── service_loader.py # ServiceConfigLoader
│   │       ├── timer_loader.py  # TimerConfigLoader
│   │       ├── mount_loader.py  # MountConfigLoader
│   │       └── script_loader.py # BashScriptConfigLoader
│   ├── integrity/
│   │   ├── __init__.py
│   │   ├── base.py              # ABCs + calculate_checksum
│   │   └── sha256.py            # SHA256IntegrityChecker
│   ├── dotconf/
│   │   ├── __init__.py
│   │   ├── base.py              # ABCs IniSection, IniConfig, IniConfigManager
│   │   ├── section.py           # ValidatedSection + parse_validator, build_validators
│   │   ├── manager.py           # LinuxIniConfigManager
│   │   ├── line_editor.py       # SectionAwareEditor (édition préservant commentaires)
│   │   ├── spec.py              # ConfigBlock, ConfigSpec (modèles de données purs)
│   │   ├── toml_spec_loader.py  # TomlSpecLoader (TOML → ConfigSpec, résolution ~/$VAR)
│   │   └── applier.py           # ConfigApplier (applique ConfigSpec via SectionAwareEditor)
│   ├── commands/
│   │   ├── __init__.py
│   │   ├── base.py              # CommandResult + ABC CommandExecutor
│   │   ├── builder.py           # CommandBuilder (API fluent)
│   │   ├── formatter.py         # CommandFormatter ABC + Plain + Ansi
│   │   └── runner.py            # LinuxCommandExecutor (subprocess)
│   ├── scripts/
│   │   ├── __init__.py
│   │   ├── config.py            # BashScriptConfig + PythonCliConfig
│   │   ├── installer.py         # ScriptInstaller, BashScriptInstaller, CliInstaller, LinuxCliInstaller
│   │   ├── paths.py             # ScriptPaths — chemins FHS via platformdirs
│   │   ├── checker.py           # ScriptChecker (ABC) + LinuxScriptChecker
│   │   └── report.py            # InstallReport + MissingDependency
│   ├── deploy/
│   │   ├── __init__.py
│   │   ├── models.py            # DeployConfig, DeployTarget, VerificationSpec, DeployReport, DeployPhase
│   │   ├── exceptions.py        # DeployError
│   │   ├── discovery.py         # find_project_source, find_editable_source
│   │   ├── usb_export.py        # UsbExporter (clé USB offline, modes sources/venv)
│   │   ├── ssh_executor.py      # SshCommandExecutor (CommandExecutor via ssh)
│   │   ├── transport.py         # Transport (ABC) + RsyncTransport
│   │   ├── venv_installer.py    # VenvInstaller (backup/install/restore/prune)
│   │   ├── verifier.py          # InstallVerifier (imports/subcmds/régression)
│   │   ├── version_checker.py   # VersionChecker, check_target_version, read_source_version
│   │   ├── journal.py           # open_deploy_journal, DeployJournal
│   │   ├── deployer.py          # Deployer (orchestrateur 4 phases + rollback)
│   │   └── cli.py               # DeployCommand, CheckVersionCommand (CliCommand)
│   ├── identity/
│   │   ├── __init__.py
│   │   ├── base.py              # ABCs GroupManagerBase, UserManagerBase
│   │   ├── group.py             # LinuxGroupManager (groupadd/groupmod)
│   │   └── user.py              # LinuxUserManager (useradd/usermod)
│   ├── notification/
│   │   ├── __init__.py
│   │   ├── base.py              # ABC Notifier
│   │   ├── models.py            # Notification, Urgency, StepResult, ExecutionReport
│   │   ├── exceptions.py        # NotificationError, NotificationSendError
│   │   ├── chain.py             # NotifierChain (best-effort)
│   │   ├── desktop.py           # DesktopNotifier (notify-send)
│   │   ├── gotify.py            # GotifyNotifier (push)
│   │   ├── telegram.py          # TelegramNotifier (bot Telegram, N destinataires)
│   │   ├── email_notifier.py    # SmtpEmailNotifier (SMTP)
│   │   ├── journal.py           # JournaldNotifier (socket journald)
│   │   └── config.py            # NotificationConfig (dataclass, bash)
│   ├── validation/
│   │   ├── __init__.py
│   │   ├── base.py                        # ABC Validator
│   │   ├── path_checker_exist.py          # PathChecker
│   │   ├── path_checker_permission.py     # PathCheckerPermission
│   │   └── path_checker_world_writable.py # PathCheckerWorldWritable
│   ├── errors/
│   │   ├── __init__.py
│   │   ├── base.py              # ABC ErrorHandler + ErrorHandlerChain
│   │   ├── exceptions.py        # Hiérarchie ApplicationError
│   │   ├── console_handler.py   # ConsoleErrorHandler
│   │   ├── logger_handler.py    # LoggerErrorHandler
│   │   └── context.py           # ErrorContext
│   ├── credentials/
│   │   ├── __init__.py
│   │   ├── base.py              # ABCs CredentialProvider, CredentialStore
│   │   ├── chain.py             # CredentialChain
│   │   ├── manager.py           # CredentialManager (façade)
│   │   ├── models.py            # Credential, CredentialKey
│   │   ├── exceptions.py        # CredentialError et sous-classes
│   │   └── providers/
│   │       ├── __init__.py
│   │       ├── env.py           # EnvCredentialProvider
│   │       ├── dotenv.py        # DotEnvCredentialProvider
│   │       ├── systemd_creds.py # SystemdCredentialProvider
│   │       └── keyring.py       # KeyringCredentialProvider
│   ├── network/
│   │   ├── __init__.py
│   │   ├── base.py              # ABCs NetworkScanner, DeviceRepository, etc.
│   │   ├── models.py            # NetworkDevice
│   │   ├── config.py            # NetworkConfig, DhcpRange, DnsConfig
│   │   ├── scanner.py           # LinuxArpScanner, LinuxNmapScanner
│   │   ├── repository.py        # JsonDeviceRepository
│   │   ├── dhcp.py              # LinuxDhcpReservationManager
│   │   ├── dns.py               # LinuxHostsFileManager, LinuxDnsmasqConfigGenerator
│   │   ├── reporter.py          # ConsoleTableReporter, CsvReporter, etc.
│   │   ├── router.py            # AsusRouterClient, AsusRouterScanner, etc.
│   │   └── validators.py        # validate_ipv4, validate_mac, etc.
│   ├── cli/
│   │   ├── __init__.py
│   │   ├── base.py              # CliCommand (ABC), CliApplication
│   │   └── dry_run.py           # DryRunContext, add_dry_run_argument
│   ├── vaults/
│   │   ├── __init__.py
│   │   ├── catalog.py           # VaultCatalog, VaultCatalogError
│   │   ├── _tables.py           # parseur privé de tableaux Markdown
│   │   └── vaults.example.toml  # exemple de configuration empaqueté
│   ├── jobnotify/
│   │   ├── __init__.py
│   │   ├── spec.py              # Outcome, NoProbe, FingerprintProbe, Dnf5Probe, NotifiedJob
│   │   ├── runtime.py           # hook stdlib seule, copié sur le poste (jamais importé)
│   │   └── installer.py         # NotifiedJobInstaller
│   ├── pki/
│   │   ├── certificate.py       # Expected, Authority, check, fetch_presented
│   │   ├── client.py            # PkiConfig, load_config, enroll, renew
│   │   ├── cli.py               # linuxtools-pki
│   │   ├── deposit.py           # Slot : dépôt clé + certificat
│   │   ├── step.py              # Token, StepCa : échanges avec la CA par step
│   │   └── exceptions.py        # PkiError et dérivées
│   └── keepassxc/
│       ├── client.py            # KeePassXC (base dédiée aux scripts)
│       ├── cli.py               # linuxtools-keepassxc (python -m linuxtools.keepassxc), linuxtools-keepassxc-askpass
│       ├── config.py            # KeePassXCConfig, load_config
│       ├── models.py            # NewEntry, EntryQuery, EntryView
│       ├── exceptions.py        # KeePassXCError et dérivées
│       └── keepassxc.example.toml  # exemple de configuration empaqueté
├── tests/
│   ├── __init__.py
│   ├── test_logging.py
│   ├── test_config.py
│   ├── test_config_validation.py
│   ├── test_integrity.py
│   ├── test_filesystem.py
│   ├── test_systemd_mount.py
│   ├── test_systemd_timer.py
│   ├── test_systemd_service.py
│   ├── test_systemd_executor.py
│   ├── test_systemd_validators.py
│   ├── test_systemd_scheduled_task.py
│   ├── test_systemd_config_loaders.py
│   ├── test_systemd_unit_porter.py
│   ├── test_dotconf.py
│   ├── test_dotconf_line_editor.py
│   ├── test_dotconf_spec.py
│   ├── test_dotconf_toml_spec_loader.py
│   ├── test_dotconf_applier.py
│   ├── test_commands.py
│   ├── test_scripts.py
│   ├── test_deploy_models.py
│   ├── test_deploy_discovery.py
│   ├── test_deploy_ssh_executor.py
│   ├── test_deploy_transport.py
│   ├── test_deploy_venv_installer.py
│   ├── test_deploy_verifier.py
│   ├── test_deploy_version_checker.py
│   ├── test_deploy_deployer.py
│   ├── test_deploy_cli.py
│   ├── test_notification.py
│   ├── test_notification_models.py
│   ├── test_notification_chain.py
│   ├── test_notification_notifiers.py
│   ├── test_validation.py
│   ├── test_identity_group.py
│   ├── test_identity_user.py
│   ├── test_cli.py
│   └── test_cli_dry_run.py
├── examples/
│   └── nfs-mounts.toml              # Exemple de configuration
├── pyproject.toml
├── Makefile
├── CLAUDE.md
└── README.md
```

---

## 📝 Module `logging`

Système de logging robuste avec quatre implémentations (`FileLogger`, `RotatingFileLogger`, `ConsoleLogger`, `SecurityLogger`), une factory pilotée par config TOML (`build_logger`) et un utilitaire de duplication de flux (`TeeStream`).

### Utilisation

```python
from linuxtools import FileLogger, ConsoleLogger

# Logger fichier (UTF-8, flush immédiat)
logger = FileLogger("/var/log/myapp.log")
logger.log_info("Application démarrée")
logger.log_warning("Attention: ressource limitée")
logger.log_error("Erreur critique")
logger.log_success("Opération terminée")  # délègue à log_info par défaut

# Avec sortie console simultanée
logger = FileLogger("/var/log/myapp.log", console_output=True)

# Dossier de logs par défaut : /var/log/<app> sous root, sinon
# $XDG_STATE_HOME/<app> (~/.local/state/<app>). Non créé : FileLogger le crée.
from linuxtools.logging import default_log_dir
logger = FileLogger(default_log_dir("myapp") / "app.log")

# Rétention : un fichier de log par exécution s'accumule sans limite.
# purge_old_logs supprime les fichiers réguliers du dossier qui correspondent
# au motif (nom seul, sans séparateur) et ont plus de 90 jours (mtime). Les
# liens symboliques, sous-dossiers et fichiers hors motif sont conservés ;
# `keep` protège le log du run. Best-effort : aucune OSError n'est propagée.
from linuxtools.logging import purge_old_logs
log_path = default_log_dir("myapp") / "run_2026.log"
removed = purge_old_logs(log_path.parent, "run_*.log", keep=log_path)
# max_age_days=30 pour changer la durée, dry_run=True pour lister sans supprimer

# Logger console uniquement (pas de fichier — dry-run, tests, scripts légers)
console = ConsoleLogger()
console.log_info("Démarrage...")      # → stdout
console.log_warning("Absent")        # → stderr : WARNING: Absent
console.log_error("Échec")           # → stderr : ERROR: Échec
```

#### `RotatingFileLogger` — Rotation automatique par taille

Même API que `FileLogger`, avec rotation automatique quand le fichier dépasse `max_bytes`. Chaque nouveau fichier (post-rotation inclus) est ouvert via `O_NOFOLLOW | 0o600` — protection TOCTOU préservée.

```python
from linuxtools.logging import RotatingFileLogger

logger = RotatingFileLogger(
    "/var/log/myapp/run.log",
    max_bytes=5_242_880,   # 5 Mo — défaut : 10 Mo
    backup_count=3,        # archives : run.log.1, run.log.2, run.log.3
)
logger.log_info("démarrage")
logger.log_success("sauvegarde terminée")
```

#### `build_logger` — Factory pilotée par config TOML

Instancie le bon logger depuis la section `[logging]` d'un fichier TOML (ou un dict équivalent). Découple le code appelant des classes concrètes.

```toml
# app.toml
[logging]
type = "rotating"
file = "/var/log/myapp/run.log"
level = "WARNING"
max_bytes = 5242880
backup_count = 3
console_output = true
```

```python
from linuxtools.config import ConfigurationManager
from linuxtools.logging import build_logger

cfg = ConfigurationManager("app.toml")
logger = build_logger(cfg.get_section("logging"))
logger.log_info("démarrage")  # → FileLogger, RotatingFileLogger ou ConsoleLogger
```

Types supportés : `"file"` | `"console"` | `"rotating"` (défaut : `"console"`).

#### `SecurityLogger` — Audit trail structuré JSON

Journalise les événements de sécurité en JSON structuré (SIEM-ready). Respecte le DIP : dépend de l'abstraction `Logger`, pas d'une implémentation concrète.

```python
from linuxtools.logging import (
    SecurityLogger,
    SecurityEvent,
    SecurityEventType,
)

# Initialisation avec n'importe quel Logger
sec_logger = SecurityLogger(logger)

# Journaliser une modification de configuration
sec_logger.log_event(SecurityEvent(
    event_type=SecurityEventType.CONFIG_CHANGE,
    resource="/etc/myapp/myapp.conf",
    details={
        "section": "main",
        "keys": ["timeout", "retries"],
        "backup": "/etc/myapp/myapp.conf.bak",
        "status": "appliqué",
    },
    severity="warning",
))

# Journaliser un accès refusé
sec_logger.log_event(SecurityEvent(
    event_type=SecurityEventType.ACCESS_DENIED,
    resource="/etc/shadow",
    details={"reason": "permission_denied"},
    severity="error",
    user_id="www-data",
))
```

Types d'événements disponibles (`SecurityEventType`) :

| Type | Valeur | Sévérité recommandée |
|------|--------|----------------------|
| `AUTH_SUCCESS` | `auth.success` | info |
| `AUTH_FAILURE` | `auth.failure` | warning |
| `AUTH_LOCKOUT` | `auth.lockout` | error |
| `ACCESS_DENIED` | `access.denied` | error |
| `ACCESS_ELEVATED` | `access.elevated` | warning |
| `DATA_EXPORT` | `data.export` | warning |
| `DATA_MODIFICATION` | `data.modification` | warning |
| `CONFIG_CHANGE` | `config.change` | warning |
| `RATE_LIMIT_HIT` | `rate_limit.hit` | warning |
| `SUSPICIOUS_ACTIVITY` | `suspicious.activity` | error |

#### `TeeStream` — Capturer stdout/stderr dans un fichier log

Inspiré de la commande Unix `tee` (raccord en T dans une tuyauterie) : tout ce
qui transite par un flux est envoyé **simultanément** vers deux destinations —
le terminal (affichage en temps réel) et un fichier log (trace persistante).

```
sys.stdout.write("hello")
        │
        ├──► terminal  (visible pendant l'exécution)
        └──► fichier   (trace consultable après coup)
```

> **`TeeStream` vs `FileLogger(console_output=True)` — quelle différence ?**
>
> `FileLogger(console_output=True)` ne capture que les messages qui passent
> explicitement par l'interface logger (`log_info`, `log_error`, etc.) :
>
> ```python
> logger.log_info("message")  # → fichier + console ✓
> print("résultat")           # → console seulement ✗  (pas dans le fichier)
> ```
>
> `TeeStream` capture **tout** ce qui passe par `sys.stdout` / `sys.stderr`,
> y compris les `print()`, les exceptions non catchées, et toute sortie directe :
>
> ```python
> logger.log_info("message")            # → fichier (FileLogger) + console ✓
> print("résultat")                     # → fichier (TeeStream)  + console ✓
> print("erreur", file=sys.stderr)      # → fichier (TeeStream)  + console ✓
> # traceback d'une exception           # → fichier (TeeStream)  + console ✓
> ```
>
> Les deux sont complémentaires : `FileLogger` pour les messages de log
> structurés, `TeeStream` pour capturer l'intégralité de ce que l'utilisateur
> voit à l'écran.

```python
import sys
from linuxtools.logging import TeeStream

log_fh = open("/var/log/myapp.log", "a", encoding="utf-8")
original_stdout, original_stderr = sys.stdout, sys.stderr

# Wrapper les deux flux APRÈS la création du FileLogger,
# pour que son StreamHandler garde une référence à l'stderr original
# et évite les doublons dans le fichier log.
sys.stdout = TeeStream(original_stdout, log_fh)
sys.stderr = TeeStream(original_stderr, log_fh)
try:
    ...  # tout print() et toute écriture stderr sont maintenant loggés
finally:
    sys.stdout = original_stdout
    sys.stderr = original_stderr
    log_fh.close()
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `Logger` | `FileLogger` | Logging fichier/console (UTF-8, flush immédiat, O_NOFOLLOW) |
| `Logger` | `RotatingFileLogger` | Rotation par taille (`max_bytes`), TOCTOU-safe post-rotation |
| `Logger` | `ConsoleLogger` | Logging stdout/stderr sans fichier (dry-run, tests) |
| — | `purge_old_logs` | Rétention par âge des fichiers de logs d'un dossier (90 jours par défaut) |
| — | `build_logger` | Factory — instancie le bon Logger depuis la section `[logging]` |
| — | `TeeStream` | Duplique stdout/stderr vers terminal ET fichier log |
| — | `SecurityLogger` | Journalisation structurée JSON des événements de sécurité |
| — | `SecurityEvent` | Dataclass représentant un événement de sécurité |
| — | `SecurityEventType` | Enum des 10 types d'événements de sécurité |

### Architecture des Classes

```
          ┌────────────────────────────────────────────┐
          │                Logger (ABC)                 │
          │  + log_info(message: str)    [abstract]     │
          │  + log_warning(message: str) [abstract]     │
          │  + log_error(message: str)   [abstract]     │
          │  + log_success(message: str) [→ log_info]   │
          └────────────────────┬───────────────────────┘
                               │ hérite
          ┌────────────────────┼───────────────────────┐
          ▼                    ▼                        ▼
  ┌──────────────┐  ┌──────────────────┐  ┌────────────────────────┐
  │ConsoleLogger │  │   FileLogger     │  │ RotatingFileLogger     │
  │              │  │ - log_file: Path │  │ - log_file: Path       │
  │ log_info  →  │  │ - config         │  │ - max_bytes: int       │
  │   stdout     │  │ - console_output │  │ - backup_count: int    │
  │ log_warn  →  │  │ O_NOFOLLOW/0o600 │  │ O_NOFOLLOW post-rotate │
  │   stderr     │  │ flush immédiat   │  │ flush immédiat         │
  └──────────────┘  └──────────────────┘  └────────────────────────┘

  build_logger(config: dict) -> Logger    (factory — factory.py)
  ┌────────────────────────────────────────────────┐
  │  config["type"] == "console"  → ConsoleLogger  │
  │  config["type"] == "file"     → FileLogger     │
  │  config["type"] == "rotating" → RotatingFile…  │
  └────────────────────────────────────────────────┘

  SecurityLogger  (composition — injecte Logger)
  ┌────────────────────────────────────────────────┐
  │  SecurityLogger                                │
  │  - _logger: Logger                             │
  │  + log_event(event_type, resource, details,    │
  │              severity, user_id) → JSON         │
  ├────────────────────────────────────────────────┤
  │  SecurityEventType (StrEnum)                   │
  │  AUTH_SUCCESS · AUTH_FAILURE · AUTH_LOCKOUT    │
  │  ACCESS_DENIED · ACCESS_ELEVATED               │
  │  DATA_EXPORT · DATA_MODIFICATION               │
  │  CONFIG_CHANGE · RATE_LIMIT_HIT                │
  │  SUSPICIOUS_ACTIVITY                           │
  ├────────────────────────────────────────────────┤
  │  SecurityEvent (frozen dataclass)              │
  │  - event_type / resource / details             │
  │  - severity / user_id / timestamp (UTC ISO)    │
  └────────────────────────────────────────────────┘
```

---

## 🚨 Module `errors`

Gestion centralisée des erreurs via une hiérarchie d'exceptions et une chaîne de handlers (pattern Chain of Responsibility).

### Utilisation

```python
from linuxtools.errors import (
    ApplicationError,
    ConfigurationError,
    ErrorHandlerChain,
    ConsoleErrorHandler,
    LoggerErrorHandler,
    ErrorContext,
)
from linuxtools import FileLogger

# Construire une chaîne de handlers
logger = FileLogger("/var/log/myapp.log")
chain = ErrorHandlerChain()
chain.add_handler(ConsoleErrorHandler())      # affiche sur stderr
chain.add_handler(LoggerErrorHandler(logger)) # logue dans le fichier

# Lever et capturer une erreur applicative
try:
    raise ConfigurationError("Clé 'timeout' manquante dans config.toml")
except ApplicationError as e:
    chain.handle(e)           # propagé aux deux handlers
    # ou :
    chain.handle_and_exit(e)  # propagé puis sys.exit(1)

# Hiérarchie des exceptions (toutes héritent de ApplicationError)
# ConfigurationError, FileConfigurationError
# SystemRequirementError, MissingDependencyError
# ValidationError, InstallationError
# AppPermissionError, RollbackError, IntegrityError
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `ErrorHandler` | `ConsoleErrorHandler` | Affiche les erreurs sur stderr |
| `ErrorHandler` | `LoggerErrorHandler` | Logue les erreurs via un `Logger` |
| — | `ErrorHandlerChain` | Diffuse l'erreur à tous les handlers enregistrés |
| — | `ErrorContext` | Contexte structuré attaché à une erreur |
| `ApplicationError` | `ConfigurationError` | Erreur de configuration |
| `ApplicationError` | `FileConfigurationError` | Erreur de fichier de configuration |
| `ApplicationError` | `SystemRequirementError` | Prérequis système absent |
| `ApplicationError` | `MissingDependencyError` | Dépendance Python manquante |
| `ApplicationError` | `ValidationError` | Échec de validation |
| `ApplicationError` | `InstallationError` | Erreur d'installation |
| `ApplicationError` | `AppPermissionError` | Permission refusée |
| `ApplicationError` | `RollbackError` | Échec du rollback |
| `ApplicationError` | `IntegrityError` | Violation d'intégrité |
| `ApplicationError` | `CommandExecutionError` | Commande système avec code non nul |

### Architecture des Classes

```
  ┌────────────────────────────────────┐
  │         ErrorHandler (ABC)         │
  │  + handle(error: Exception)        │
  │    [abstract]                      │
  └──────────────┬─────────────────────┘
                 │ hérite
       ┌─────────┴─────────┐
       ▼                   ▼
┌──────────────┐   ┌───────────────┐
│ ConsoleError │   │ LoggerError   │
│   Handler    │   │   Handler     │
│  → stderr    │   │  - logger     │
└──────────────┘   └───────────────┘

  ┌────────────────────────────────────┐
  │         ErrorHandlerChain          │  ← pas un ABC : orchestrateur
  │  - _handlers: list[ErrorHandler]   │
  │  + add_handler(h)                  │
  │  + handle(error) → best-effort     │
  │    (chaque handler isolé par       │
  │     try/except, fallback stderr)   │
  │  + handle_and_exit(error, code)    │
  └────────────────────────────────────┘

  Hiérarchie d'exceptions (errors/exceptions.py + credentials/exceptions.py)
  Exception
  └── ApplicationError
      ├── ConfigurationError
      │   └── FileConfigurationError
      ├── SystemRequirementError
      │   └── MissingDependencyError
      ├── ValidationError
      ├── InstallationError
      ├── AppPermissionError
      ├── RollbackError
      ├── IntegrityError
      ├── CommandExecutionError
      └── CredentialError            (définie dans credentials/exceptions.py)
          ├── CredentialNotFoundError
          ├── CredentialStoreError
          └── CredentialProviderUnavailableError
```

---

## ⚙️ Module `config`

Chargement et gestion de configuration TOML et JSON.

### Utilisation

#### Classe `FileConfigLoader`

```python
from linuxtools import FileConfigLoader

# Chargement TOML ou JSON (détection automatique)
loader = FileConfigLoader()
config = loader.load("/etc/myapp/config.toml")
print(config["section"]["key"])
```

#### Classe `ConfigurationManager`

```python
from linuxtools import ConfigurationManager

# Configuration par défaut avec profils
DEFAULT_CONFIG = {
    "logging": {"level": "INFO"},
    "backup": {"destination": "/media/backup"},
    "profiles": {
        "home": {"source": "~", "destination": "/media/backup/home"},
        "documents": {"source": "~/Documents", "destination": "/media/backup/docs"}
    }
}

# Chemins de recherche automatique
SEARCH_PATHS = [
    "~/.config/myapp/config.toml",
    "/etc/myapp/config.toml"
]

config = ConfigurationManager(
    default_config=DEFAULT_CONFIG,
    search_paths=SEARCH_PATHS
)

# Accès par chemin pointé
level = config.get("logging.level", "INFO")
dest = config.get("backup.destination")

# Gestion des profils
profiles = config.list_profiles()  # ["home", "documents"]
home_profile = config.get_profile("home")
# {"source": "/home/user", "destination": "/media/backup/home"}
```

**Fichier TOML exemple :**

```toml
[logging]
level = "DEBUG"

[backup]
destination = "/media/nas/backup"

[profiles.home]
source = "~"
destination = "/media/nas/backup/home"
```

**Pattern recommandé — XdgAppConfig + ConfigurationManager :**

```python
from linuxtools import ConfigurationManager, XdgAppConfig

DEFAULT_CONFIG = {
    "logging": {"level": "INFO"},
    "backup": {"destination": "/media/backup"},
}

xdg = XdgAppConfig("mon-appli")

# Crée ~/.config/mon-appli/global.toml s'il n'existe pas
# (tomllib = lecture seule — écriture déléguée à ConfigurationManager)
if not xdg.find_config_file():
    cfg_init = ConfigurationManager(default_config=DEFAULT_CONFIG)
    cfg_init.create_default_config(xdg.config_dir / "global.toml")

# find_config_file() suit la cascade : ~/.config/mon-appli/global.toml
# → /etc/mon-appli/global.toml → dossiers de XDG_CONFIG_DIRS
# (défaut /etc/xdg/mon-appli/global.toml)
cfg = ConfigurationManager(
    default_config=DEFAULT_CONFIG,
    search_paths=[
        xdg.find_config_file() or xdg.config_dir / "global.toml",
        xdg.system_config_dir / "global.toml",
    ],
)
level = cfg.get("logging.level", "INFO")
```

`xdg.xdg_config_dirs` retourne les dossiers de `XDG_CONFIG_DIRS` (chemins
absolus, dans l'ordre de la variable, sans doublon) ; ils sont en lecture
seule : seul `config_dir` reçoit des fichiers.

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `ConfigManager` | `ConfigurationManager` | Gestion de configuration, profils, `.validate()` Pydantic |
| `ConfigLoader` | `FileConfigLoader` | Chargement TOML/JSON, validation Pydantic optionnelle |
| — | `XdgAppConfig` | Résolution de chemins XDG Base Directory |

### Architecture des Classes

```
  ┌──────────────────────────────────┐   ┌────────────────────────────────┐
  │        ConfigLoader (ABC)        │   │       ConfigManager (ABC)      │
  │  + load(path) [abstract]         │   │  + get(key)         [abstract] │
  └────────────┬─────────────────────┘   │  + get_section(key)            │
               │                         │  + get_profile(key) [abstract] │
               ▼                         │  + list_profiles()             │
  ┌────────────────────────────────┐     │  + create_default_config()     │
  │       FileConfigLoader         │     └────────────────┬───────────────┘
  │  Supporte TOML + JSON          │                      │ hérite
  │  Validation Pydantic optionnelle│                     ▼
  └────────────────────────────────┘     ┌────────────────────────────────┐
                                         │     ConfigurationManager       │
  ┌────────────────────────────────┐     │  - _loader: ConfigLoader       │
  │    ConfigFileLoader[T] (ABC)   │     │  - default_config: dict        │
  │  Generic typé T (dataclass)    │     │  - search_paths: list[Path]    │
  │  - _config: dict               │     │  - config: dict                │
  │  + config (property)           │     │  + get(key, default)           │
  │  + _get_section(key)           │     │  + get_section(key)            │
  │  + _get_nested_value(key)      │     │  + get_profile(name)           │
  │  + load() [abstract]           │     │  + list_profiles()             │
  └──────────┬─────────────────────┘     │  + create_default_config()     │
             │ hérite                    │  + validate(schema) → T        │
  ┌──────────┴──────────┬──────────────┐ └────────────────────────────────┘
  ▼                     ▼              ▼
ServiceConfig   TimerConfig   MountConfig      ← loaders dans systemd/
Loader          Loader        Loader
BashScriptConfigLoader
```

---

## 🖥️ Module `commands`

Construction fluent et exécution de commandes système. Les commandes root et utilisateur sont distinguées visuellement dans les logs et la console.

### Utilisation

```python
from linuxtools import (
    FileLogger,
    CommandBuilder,
    LinuxCommandExecutor,
    AnsiCommandFormatter,
)

# Construire une commande avec l'API fluent
cmd = (
    CommandBuilder("rsync")
    .with_options(["-av", "--delete"])
    .with_option("--compress-level", "3")
    .with_flag("--stats")
    .with_args(["/src/", "/dest/"])
    .build()
)
# Résultat : ["rsync", "-av", "--delete",
#             "--compress-level=3", "--stats",
#             "/src/", "/dest/"]

# Exécuter — logs fichier avec préfixe [ROOT] ou [user]
logger = FileLogger("/var/log/commands.log")
executor = LinuxCommandExecutor(logger=logger)
result = executor.run(cmd)

print(result.success)           # True/False
print(result.return_code)       # 0
print(result.stdout)            # Sortie standard
print(result.duration)          # Durée en secondes
print(result.executed_as_root)  # True si lancé en root

# Console colorée (jaune gras=root, vert=user) + logs fichier
executor = LinuxCommandExecutor(
    logger=logger,
    console_formatter=AnsiCommandFormatter(),
)
# → fichier log : "[ROOT] Exécution : rsync -av ..."
# → console     : idem en jaune-or gras si root, vert si user

# Streaming temps réel vers le logger
result = executor.run_streaming(cmd)
# Commande à fort débit stderr : merge_stderr élimine le risque de deadlock
result = executor.run_streaming(cmd, merge_stderr=True)

# Mode dry-run (simulation sans exécution)
dry_executor = LinuxCommandExecutor(
    logger=logger, dry_run=True
)
result = dry_executor.run(cmd)  # Log "[user] [dry-run] ..." seulement

# Options conditionnelles
cmd = (
    CommandBuilder("rsync")
    .with_options(["-av"])
    .with_option_if("--bwlimit", "1000", condition=True)
    .with_option_if("--exclude", None)  # Ignoré (None)
    .with_args(["/src/", "/dest/"])
    .build()
)
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `CommandExecutor` | `LinuxCommandExecutor` | Exécution subprocess |
| — | `CommandBuilder` | Construction fluent de commandes |
| `CommandFormatter` | `PlainCommandFormatter` | Formatage texte brut (logs fichier) |
| `CommandFormatter` | `AnsiCommandFormatter` | Formatage ANSI coloré (console) |

**Dataclass `CommandResult`** (frozen) :

| Champ | Type | Description |
|-------|------|-------------|
| `command` | `tuple[str, ...]` | Commande exécutée (convertie en tuple par `__post_init__` pour l'immutabilité) |
| `return_code` | `int` | Code de retour |
| `stdout` | `str` | Sortie standard |
| `stderr` | `str` | Sortie d'erreur |
| `success` | `bool` | True si return_code == 0 |
| `duration` | `float` | Durée en secondes |
| `executed_as_root` | `bool` | True si lancé en root |

### Architecture des Classes

```
  ┌──────────────────────────────────────────────────────────┐
  │                  CommandResult (frozen dataclass)        │
  │  command: tuple[str,...]│ return_code: int │ stdout: str │
  │  stderr: str  │  success: bool  │  duration: float       │
  │  executed_as_root: bool                                  │
  └──────────────────────────────────────────────────────────┘

  ┌───────────────────────────────────────┐
  │      CommandBuilder                   │
  │  - _program: str                      │
  │  + with_options(list[str])            │  ← Builder Pattern (fluent API)
  │  + with_flag(flag)                    │
  │  + with_option(key, value)            │
  │  + with_option_if(k, v, *, condition) │
  │  + with_args(args)                    │
  │  + build() → list[str]                │
  └───────────────────────────────────────┘

  ┌───────────────────────────────┐    ┌─────────────────────────────────┐
  │    CommandFormatter (ABC)     │    │      CommandExecutor (ABC)      │
  │  + format_start()             │    │  + run(cmd, env, cwd, timeout)  │
  │  + format_dry_run()           │    │    [abstract] → CommandResult   │
  │  + format_line()  ← Template  │    │  + run_streaming(cmd, ...)      │
  │  + _decorate()    [abstract]  │    │    [abstract]                   │
  └──────────────┬────────────────┘    └──────────────┬──────────────────┘
     ┌───────────┴───────────┐                        │ hérite
     ▼                       ▼                        ▼
PlainCommand         AnsiCommand         ┌─────────────────────────────────┐
Formatter            Formatter           │      LinuxCommandExecutor       │
(texte brut)         (ANSI couleurs,     │  - logger: Logger               │
                      TTY-aware)         │  - _dry_run: bool               │
                                         │  - _is_root: bool               │
                                         │  - _console_formatter           │
                                         │  + run(cmd) → CommandResult     │
                                         │  + run_streaming(cmd)           │
                                         │  + _build_env()                 │
                                         │  + _make_dry_run_result()       │
                                         └─────────────────────────────────┘
```

### Gestion des privilèges root — deux patterns

`LinuxCommandExecutor` détecte si le processus courant tourne en root (`os.getuid() == 0`) pour préfixer les logs `[ROOT]` ou `[user]`, mais **ne préfixe jamais `sudo` sur les commandes**. Deux patterns existent selon le cas d'usage :

#### Pattern 1 — Process entier en root (recommandé pour les outils d'administration)

Le programme est lancé avec `sudo` une seule fois. Toutes les commandes héritent des droits root sans manipulation supplémentaire. Une garde `_require_root()` lève `AppPermissionError` immédiatement si le process n'est pas root.

```
sudo mon-outil sync
         └── os.getuid() == 0 ✓
             ├── dnf install ...   (root, pas de sudo)
             ├── systemctl enable  (root, pas de sudo)
             └── useradd ...       (root, pas de sudo)
```

```python
from linuxtools.errors import require_root

require_root()  # lève AppPermissionError si os.getuid() != 0
```

C'est le pattern approprié quand **la majorité des commandes requiert root** (outils post-install, provisioning système, gestion de paquets).

#### Pattern 2 — Élévation sélective par commande (sudo explicite)

Le process tourne comme utilisateur normal et élève uniquement les commandes qui le nécessitent, en traitant `sudo` comme le programme principal dans `CommandBuilder`.

```python
# Exemples dans network/scanner.py
cmd = CommandBuilder("sudo").with_args(["arp-scan", "--localnet"]).build()
# → ["sudo", "arp-scan", "--localnet"]

result = executor.run(cmd)
```

C'est le pattern approprié quand **seules quelques commandes requièrent une élévation** au sein d'un process utilisateur (scanner réseau, lecture de fichiers protégés, etc.). Inconvénient : nécessite que l'utilisateur ait `NOPASSWD` dans sudoers ou accepte de taper son mot de passe en cours d'exécution.

#### Résumé

| Critère | Process en root (`sudo mon-outil`) | Sudo par commande |
|---|---|---|
| La plupart des commandes requièrent root | ✅ Naturel | ❌ Verbeux |
| Quelques commandes seulement | ❌ Surpuissant | ✅ Ciblé |
| Invite de mot de passe | Une seule fois au lancement | Potentiellement à chaque commande |
| `LinuxCommandExecutor` | Pas de sudo dans les commandes | `CommandBuilder("sudo").with_args(...)` |

---

## 📁 Module `filesystem`

Opérations sur les fichiers et sauvegardes.

### Utilisation

```python
from linuxtools import FileLogger, LinuxFileManager, LinuxFileBackup

logger = FileLogger("/var/log/myapp.log")

# Gestion de fichiers (TOCTOU-safe, str | Path accepté)
fm = LinuxFileManager(logger)
fm.create_file("/tmp/test.txt", "Contenu du fichier")

if fm.file_exists("/tmp/test.txt"):
    content = fm.read_file("/tmp/test.txt")
    print(content)

fm.delete_file("/tmp/test.txt")

# Sauvegarde (contenu uniquement — métadonnées non préservées)
backup = LinuxFileBackup(logger)
backup.backup("/etc/myapp.conf", "/etc/myapp.conf.bak")
# ... modifications ...
backup.restore("/etc/myapp.conf", "/etc/myapp.conf.bak")
```

Copie récursive sécurisée (alternative TOCTOU-safe à `shutil.copytree`) :

```python
from linuxtools.filesystem import copytree_secure
from shutil import ignore_patterns

# Copie récursive — O_NOFOLLOW sur chaque fichier destination,
# symlinks source ignorés par défaut
copytree_secure("/etc/myapp", "/media/backup/myapp", dirs_exist_ok=True)

# Avec filtre et résolution des symlinks source
copytree_secure(
    "/home/user/project", "/media/backup/project",
    ignore=ignore_patterns("*.pyc", "__pycache__"),
    follow_symlinks=True,  # résout les symlinks source, O_NOFOLLOW côté dest
)
```

Pipeline backup + vérification d'intégrité :

```python
from linuxtools import FileLogger, LinuxFileBackup, SHA256IntegrityChecker

logger = FileLogger("/var/log/backup.log")
backup = LinuxFileBackup(logger)
checker = SHA256IntegrityChecker(logger)

src = "/etc/myapp.conf"
bak = "/etc/myapp.conf.bak"

# Sauvegarder puis vérifier l'intégrité de la copie
if backup.backup(src, bak):
    if not checker.verify_file(src, bak):
        logger.log_error("Corruption détectée après la sauvegarde !")
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `FileManager` | `LinuxFileManager` | CRUD fichiers |
| `FileBackup` | `LinuxFileBackup` | Sauvegarde/restauration |
| — | `copytree_secure()` | Copie récursive TOCTOU-safe (O_NOFOLLOW) |

### Architecture des Classes

```
  ┌─────────────────────────────────┐    ┌──────────────────────────────────┐
  │       FileManager (ABC)         │    │        FileBackup (ABC)          │
  │  + create_file(str|Path) [abst] │    │  + backup(str|Path)  [abstract]  │
  │  + file_exists(str|Path) [abst] │    │  + restore(str|Path) [abstract]  │
  │  + read_file(str|Path)   [abst] │    └─────────────────┬────────────────┘
  │  + delete_file(str|Path) [abst] │                      │ hérite
  └────────────────┬────────────────┘                      ▼
                   │ hérite
                   ▼
  ┌─────────────────────────────────┐    ┌──────────────────────────────────┐
  │      LinuxFileManager           │    │       LinuxFileBackup            │
  │  - logger: Logger               │    │  - logger: Logger                │
  │  + create_file(path, content)   │    │  + backup(src, dst)              │
  │  + file_exists(path)            │    │    (contenu uniquement, pas       │
  │  + read_file(path)              │    │     les métadonnées)             │
  │  (TOCTOU-safe: O_NOFOLLOW)      │    │  + restore(bak, dst)             │
  └─────────────────────────────────┘    └──────────────────────────────────┘

  copytree_secure(src, dst, *, dirs_exist_ok, ignore, follow_symlinks)
  └── Copie récursive TOCTOU-safe — délègue à _copy_secure() par fichier
      O_NOFOLLOW côté destination, symlinks source ignorés ou résolus
```

---

## 🔧 Module `systemd`

Gestion complète des unités systemd : services, timers et montages, en mode système (root) ou utilisateur.

### Utilisation

#### Architecture de haut niveau

```
┌─────────────────────┐          ┌─────────────────────┐
│   SystemdExecutor   │          │ UserSystemdExecutor │
│  systemctl          │          │  systemctl --user   │
│  /etc/systemd/system│          │  ~/.config/systemd/ │
└─────────┬───────────┘          └─────────┬───────────┘
          │                                │
    ┌─────┼─────┐                    ┌─────┼─────┐
    ▼     ▼     ▼                    ▼           ▼
 Mount  Timer Service          UserTimer   UserService
 UnitMgr UnitMgr UnitMgr       UnitMgr     UnitMgr
```

#### Unités Système (requiert root)

##### Unités de Montage (.mount / .automount)

```python
from linuxtools import (
    FileLogger,
    SystemdExecutor,
    LinuxMountUnitManager,
    MountConfig
)

logger = FileLogger("/var/log/mount.log")
executor = SystemdExecutor(logger)
mount_mgr = LinuxMountUnitManager(logger, executor)

# Configuration du montage NFS
config = MountConfig(
    description="NAS Backup",
    what="192.168.1.10:/share",
    where="/media/nas/backup",
    type="nfs",
    options="defaults,soft,timeo=10"
)

# Installer avec automount (montage à la demande)
mount_mgr.install_mount_unit(config, with_automount=True, automount_timeout=60)

# Activer le montage
mount_mgr.enable_mount("/media/nas/backup", with_automount=True)

# Vérifier le statut
if mount_mgr.is_mounted("/media/nas/backup"):
    print("Montage actif")

# Désactiver et supprimer
mount_mgr.disable_mount("/media/nas/backup")
mount_mgr.remove_mount_unit("/media/nas/backup")
```

##### Timers Système

```python
from linuxtools import (
    FileLogger,
    SystemdExecutor,
    LinuxTimerUnitManager,
    TimerConfig
)

logger = FileLogger("/var/log/timer.log")
executor = SystemdExecutor(logger)
timer_mgr = LinuxTimerUnitManager(logger, executor)

# Configuration du timer
config = TimerConfig(
    description="Backup quotidien",
    unit="backup.service",
    on_calendar="*-*-* 02:00:00",  # Tous les jours à 2h
    persistent=True,  # Rattraper les exécutions manquées
    randomized_delay_sec="1h"
)

# Installer et activer
timer_mgr.install_timer_unit(config)
timer_mgr.enable_timer("backup")

# Lister les timers actifs
timers = timer_mgr.list_timers()
for t in timers:
    print(f"{t['unit']}: prochaine exécution {t['next']}")
```

##### Services Système

```python
from linuxtools import (
    FileLogger,
    SystemdExecutor,
    LinuxServiceUnitManager,
    ServiceConfig
)

logger = FileLogger("/var/log/service.log")
executor = SystemdExecutor(logger)
service_mgr = LinuxServiceUnitManager(logger, executor)

# Configuration du service
config = ServiceConfig(
    description="Mon application web",
    exec_start="/usr/bin/python /opt/myapp/app.py",
    type="simple",
    user="www-data",
    working_directory="/opt/myapp",
    restart="on-failure",
    restart_sec=5,
    environment={"PYTHONPATH": "/opt/myapp"},
    # facultatif : ligne ExecCondition= (0 = lancer, 1-254 = sauter sans échec, 255 = échec)
    exec_condition="/usr/local/bin/mon-outil verifier",
)

# Installer avec un nom spécifique
service_mgr.install_service_unit_with_name("myapp", config)

# Contrôler le service
service_mgr.enable_service("myapp")
service_mgr.start_service("myapp")

if service_mgr.is_service_active("myapp"):
    print("Service actif")

service_mgr.restart_service("myapp")
service_mgr.stop_service("myapp")
```

#### Unités Utilisateur (sans root)

Les unités utilisateur sont stockées dans `$XDG_CONFIG_HOME/systemd/user/` (`~/.config/systemd/user/` par défaut) et ne nécessitent pas de privilèges root.

##### Timers Utilisateur

```python
from linuxtools import (
    FileLogger,
    UserSystemdExecutor,
    LinuxUserTimerUnitManager,
    TimerConfig
)

logger = FileLogger("~/.local/log/timer.log")
executor = UserSystemdExecutor(logger)
timer_mgr = LinuxUserTimerUnitManager(logger, executor)

# Timer pour synchroniser des fichiers toutes les heures
config = TimerConfig(
    description="Sync fichiers",
    unit="sync.service",
    on_calendar="hourly",
    persistent=True
)

timer_mgr.install_timer_unit(config)
timer_mgr.enable_timer("sync")
```

##### Services Utilisateur

```python
from linuxtools import (
    FileLogger,
    UserSystemdExecutor,
    LinuxUserServiceUnitManager,
    ServiceConfig
)

logger = FileLogger("~/.local/log/service.log")
executor = UserSystemdExecutor(logger)
service_mgr = LinuxUserServiceUnitManager(logger, executor)

# Service de synchronisation
config = ServiceConfig(
    description="Synchronisation Dropbox",
    exec_start="/home/user/.local/bin/sync.sh",
    type="oneshot",
    working_directory="/home/user"
)

service_mgr.install_service_unit_with_name("sync", config)
service_mgr.enable_service("sync")
```

#### Export / Restauration génériques — `SystemdUnitExporter` et `SystemdUnitRestorer`

Portable une unité systemd entre machines **sans perte de champs INI**. Contrairement
aux `config_loaders` qui n'exposent qu'un sous-ensemble fixe de clés, ces deux classes
préservent **toutes** les sections INI verbatim (`[Unit]`, `[Service]`/`[Timer]`/`[Mount]`,
`[Install]`) ainsi que les clés multi-occurrences (ex : plusieurs `Environment=`).

Le fichier TOML produit suit la convention de nommage `{nom}-{type}.toml`
(ex : `thermal-monitor.service` → `thermal-monitor-service.toml`).

```python
from pathlib import Path
from linuxtools import FileLogger
from linuxtools.systemd import (
    SystemdExecutor,
    SystemdUnitExporter,
    SystemdUnitRestorer,
)

logger = FileLogger("/var/log/porter.log")

# --- Export ---
exporter = SystemdUnitExporter(logger=logger)

toml_str = exporter.export(
    Path("/etc/systemd/system/thermal-monitor.service"),
    enabled=True,                      # état systemctl is-enabled
    requires_exec="/usr/bin/thermal",  # binaire requis (vérifié à la restauration)
)
# toml_str contient [meta], [Unit], [Service], [Install] — aucun champ perdu

Path("thermal-monitor-service.toml").write_text(toml_str)

# Helpers statiques disponibles séparément :
data = SystemdUnitExporter.parse_ini(Path("mon.service"))
# → dict section → dict clé → list[valeur]  (clés dupliquées en liste)

toml_str = SystemdUnitExporter.to_toml(data, unit_type="service", enabled=False)

# --- Restauration ---
executor = SystemdExecutor(logger)          # ou UserSystemdExecutor pour --user
restorer = SystemdUnitRestorer(executor=executor, logger=logger)

ok, unit_name = restorer.restore(
    Path("thermal-monitor-service.toml"),
    Path("/etc/systemd/system"),            # dest_dir explicite
    dry_run=False,
)
# ok=True, unit_name="thermal-monitor.service"
# → écrit le fichier INI, systemctl enable si enabled=true, daemon-reload

# Restauration d'unités utilisateur (sans root) :
from linuxtools.systemd import UserSystemdExecutor
user_executor = UserSystemdExecutor(logger)
user_restorer = SystemdUnitRestorer(executor=user_executor, logger=logger)
ok, name = user_restorer.restore(
    Path("mon-service.toml"),
    Path("~/.config/systemd/user").expanduser(),
)

# Dossier des unités utilisateur : $XDG_CONFIG_HOME/systemd/user, ou
# ~/.config/systemd/user si la variable n'est pas définie. L'exemple ci-dessous
# suppose ce défaut ; sinon, passer manager.unit_path.
# Sans executor injecté : fallback subprocess direct, avec flag --user si besoin
restorer_bare = SystemdUnitRestorer(logger=logger)
ok, name = restorer_bare.restore(
    Path("mon-service.toml"),
    Path("~/.config/systemd/user").expanduser(),
    user=True,   # ajoute --user aux commandes systemctl subprocess
)
```

**Format TOML produit :**

```toml
[meta]
unit_type = "service"
enabled = true
requires_exec = "/usr/bin/thermal"

[Unit]
Description = "Thermal monitor"
After = "network.target"

[Service]
Type = "simple"
ExecStart = "/usr/bin/thermal --daemon"
Environment = ["FOO=bar", "BAZ=qux"]   # multi-occurrence → tableau TOML
Restart = "on-failure"

[Install]
WantedBy = "multi-user.target"
```

#### Module `systemd.config_loaders`

Chargeurs de configuration pour créer des dataclasses systemd depuis TOML ou JSON.
Le format est automatiquement détecté par l'extension du fichier.

```python
from linuxtools.systemd.config_loaders import (
    ServiceConfigLoader,
    TimerConfigLoader,
    MountConfigLoader,
    BashScriptConfigLoader,
)

# Charger un ServiceConfig depuis TOML ou JSON
service_loader = ServiceConfigLoader("config/app.toml")  # ou .json
service_config = service_loader.load()
print(service_config.description)

# Charger un TimerConfig pour un service spécifique
timer_loader = TimerConfigLoader("config/app.toml")
timer_config = timer_loader.load_for_service("my-service")
print(timer_config.unit)  # "my-service.service"

# Charger un BashScriptConfig avec notifications
script_loader = BashScriptConfigLoader("config/app.toml")
script_config = script_loader.load()
if script_config.notification:
    print("Notifications activées")

# Charger plusieurs montages depuis une liste TOML
mount_loader = MountConfigLoader("config/mounts.toml")
mounts = mount_loader.load_multiple("mounts")  # [[mounts]] dans TOML
for mount in mounts:
    print(f"{mount.what} → {mount.where}")
```

**Fichier TOML exemple :**

```toml
[service]
description = "Mon service"
exec_start = "/usr/bin/mon-app"
type = "oneshot"
exec_condition = "/usr/local/bin/mon-outil verifier"   # facultatif, rendu avant ExecStart=

[timer]
description = "Timer quotidien"
unit = "mon-service.service"
on_calendar = "daily"
persistent = true

[notification]
enabled = true
title = "Mon App"
message_success = "Succès!"
message_failure = "Échec!"
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| — | `SystemdExecutor` | Exécuteur systemctl (système) |
| — | `UserSystemdExecutor` | Exécuteur systemctl --user |
| `MountUnitManager` | `LinuxMountUnitManager` | Unités .mount/.automount |
| `TimerUnitManager` | `LinuxTimerUnitManager` | Unités .timer (système) |
| `ServiceUnitManager` | `LinuxServiceUnitManager` | Unités .service (système) |
| `UserTimerUnitManager` | `LinuxUserTimerUnitManager` | Unités .timer (utilisateur) |
| `UserServiceUnitManager` | `LinuxUserServiceUnitManager` | Unités .service (utilisateur) |
| `ScheduledTaskInstaller` | `SystemdScheduledTaskInstaller` | Installation tâche planifiée complète |
| — | `SystemdUnitExporter` | Export INI → TOML générique (toutes sections verbatim) |
| — | `SystemdUnitRestorer` | Restauration TOML → INI, enable, daemon-reload |

**`systemd.config_loaders`** :

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `ConfigFileLoader[T]` | — | Classe de base générique (TOML/JSON) |
| — | `ServiceConfigLoader` | Config → ServiceConfig |
| — | `TimerConfigLoader` | Config → TimerConfig |
| — | `MountConfigLoader` | Config → MountConfig |
| — | `BashScriptConfigLoader` | Config → BashScriptConfig |

**Dataclasses** :

| Classe | Description |
|--------|-------------|
| `MountConfig` | Configuration d'une unité .mount |
| `AutomountConfig` | Configuration d'une unité .automount |
| `TimerConfig` | Configuration d'une unité .timer |
| `ServiceConfig` | Configuration d'une unité .service |

### Architecture des Classes

```
                    ┌─────────────────────────────────────────────┐
                    │              SystemdExecutor                 │
                    │  - _run_systemctl(args)                     │
                    │  - reload_systemd()                         │
                    │  - enable_unit() / disable_unit()           │
                    │  - start_unit() / stop_unit()               │
                    │  - get_status() / is_active() / is_enabled()│
                    └─────────────────────┬───────────────────────┘
                                          │ hérite (surcharge _run_systemctl
                                          │ → ajoute --user)
                                          ▼
                    ┌─────────────────────────────────────────────┐
                    │            UserSystemdExecutor              │
                    └─────────────────────┬───────────────────────┘
                                          │ injection
        ┌─────────────────────────────────┴─────────────────────────────────┐
        ▼                                                                   ▼
┌───────────────────────────────┐                         ┌───────────────────────────────┐
│        UnitManager (ABC)       │                         │     UserUnitManager (ABC)      │
│  /etc/systemd/system            │                        │  ~/.config/systemd/user         │
│  - _write_unit_file (O_NOFOLLOW)│                        │  - _ensure_unit_directory       │
│  - _remove_unit_file (TOCTOU)   │                        │  - _write_unit_file/_remove_…   │
│  - reload/enable/disable/status │                        │  - reload/enable/disable/status │
└───────┬──────────┬──────────────┘                        └────────┬─────────────┬──────────┘
        │          │                                                │             │
        ▼          ▼                                               ▼             ▼
MountUnitManager  TimerUnitManager  ServiceUnitManager   UserTimerUnitManager  UserServiceUnitManager
        │                │                  │                      │                    │
        ▼                ▼                  ▼                      ▼                    ▼
LinuxMountUnitMgr  LinuxTimerUnitMgr  LinuxServiceUnitMgr  LinuxUserTimerUnitMgr  LinuxUserServiceUnitMgr

  Mixins de comportement partagé système ↔ utilisateur (composition par
  héritage multiple — évite de dupliquer la logique start/stop/enable/…
  entre les 4 implémentations Timer/Service système et utilisateur) :

  ┌────────────────────────────────────┐   ┌────────────────────────────────────┐
  │     _ServiceOperationsMixin         │   │      _TimerOperationsMixin          │
  │  start/stop/restart/enable/disable_ │   │  enable/disable/remove_timer_unit,  │
  │  service, get_service_status,       │   │  get_timer_status, list_timers      │
  │  remove_service_unit                │   │  (+ fallback texte si JSON absent)  │
  │  contrat : _ServiceOperationsHost   │   │  contrat : _TimerOperationsHost     │
  │  (Protocol + if TYPE_CHECKING:)     │   │  (Protocol + if TYPE_CHECKING:)     │
  └────────────────┬────────────────────┘   └────────────────┬────────────────────┘
                   │ hérité par                                │ hérité par
        LinuxServiceUnitManager                     LinuxTimerUnitManager
        LinuxUserServiceUnitManager                 LinuxUserTimerUnitManager

  Hiérarchie des configurations (dataclasses frozen, valident leurs
  invariants en __post_init__, génèrent l'INI via to_unit_file()) :

  ┌─────────────────────────────────────────────────────────────────────┐
  │                       BaseSystemdConfig                              │
  │           description: str · created_at: datetime (auto)            │
  └───────────────┬───────────────┬───────────────┬─────────────────────┘
                  ▼               ▼               ▼
           MountConfig    AutomountConfig    TimerConfig    ServiceConfig
           (what/where     (where +           (timer_name    (type/restart
            validés selon   timeout_idle_sec)  property)      whitelist,
            le fs_type)                                       env anti-injection)
           Toutes : to_unit_file() avec reject_control_chars() sur chaque champ

  ┌──────────────────────────────────────────────────────────────────┐
  │  Orchestration — ScheduledTaskInstaller (ABC)                     │
  │              → SystemdScheduledTaskInstaller                      │
  │                                                                    │
  │  install(task_name, script_path, script_config, service_config,   │
  │          timer_config) → bool                                     │
  │  Compose par injection : BashScriptInstaller + LinuxServiceUnitMgr│
  │  + LinuxTimerUnitManager — orchestre :                            │
  │  1. script  →  2. service  →  3. timer  →  4. enable_timer        │
  └──────────────────────────────────────────────────────────────────┘

  ┌────────────────────────────────────────────────────────────────┐
  │  Export / Restauration génériques (unit_porter.py)             │
  │                                                                │
  │  SystemdUnitExporter                                           │
  │  - logger: Logger (optionnel — défaut : ConsoleLogger)         │
  │  + export(unit_path, *, enabled, requires_exec) → str | None   │
  │  + parse_ini(path) → dict[section → dict[clé → list[str]]]     │  ← @staticmethod
  │  + to_toml(data, unit_type, *, enabled, requires_exec) → str   │  ← @staticmethod
  │                                                                │
  │  SystemdUnitRestorer                                           │
  │  - executor: SystemdExecutor | None                            │
  │  - logger: Logger (optionnel — défaut : ConsoleLogger)         │
  │  + restore(toml_path, dest_dir, *, dry_run, user)              │
  │    → tuple[bool, str]  (succès, nom_unit)                      │
  │  + to_ini(data, unit_type) → str                               │  ← @staticmethod
  │                                                                │
  │  Convention de nommage TOML :                                  │
  │  thermal-monitor.service → thermal-monitor-service.toml        │
  └────────────────────────────────────────────────────────────────┘

  ┌──────────────────────────────────────────────────────────────┐
  │  config_loaders/ — TOML/JSON → dataclass (ConfigFileLoader[T])│
  │  ServiceConfigLoader · TimerConfigLoader · MountConfigLoader  │
  │  · BashScriptConfigLoader (charge aussi NotificationConfig)   │
  └──────────────────────────────────────────────────────────────┘
```

---

## 📜 Module `scripts`

Génération de scripts bash et déploiement de scripts Python CLI sur le système de fichiers (FHS, scope système ou utilisateur, rapport d'installation).

### Utilisation

#### Scripts bash

```python
from linuxtools import (
    BashScriptConfig, BashScriptInstaller, LinuxFileManager,
)

config = BashScriptConfig(
    exec_command="rsync -av /src/ /dest/ && echo 'Done'",
    notification=None  # Ou NotificationConfig
)

# Générer le contenu du script
print(config.to_bash_script())

# Installer le script sur le système (chmod TOCTOU-safe via fd)
installer = BashScriptInstaller(logger, LinuxFileManager(logger))
installer.install("/usr/local/bin/backup.sh", config)
```

#### Déploiement de scripts Python CLI

Nécessite `pip install linuxtools[deploy]` (platformdirs) et `uv` installé sur le système.

```python
from linuxtools import (
    FileLogger,
    PythonCliConfig,
    LinuxCliInstaller,
    ScriptPaths,
    LinuxScriptChecker,
)
from linuxtools.commands import LinuxCommandExecutor
from pathlib import Path

logger = FileLogger("/var/log/deploy.log")

# Un seul CommandExecutor construit une fois (composition root) et
# injecté séparément dans checker et installer — local (comme ici)
# ou distant (SshCommandExecutor), sans notion de "target" propre à
# LinuxCliInstaller.
executor = LinuxCommandExecutor(logger=logger)

# Résolution des chemins FHS (nom de l'app + portée système/utilisateur)
# — toujours locale, même avec un exécuteur distant.
paths = ScriptPaths("mon-outil", "user")  # ou "system"
print(paths.data_dir)   # ~/.local/share/mon-outil
print(paths.bin_path)   # ~/.local/bin/mon-outil

# Configuration du déploiement
config = PythonCliConfig(
    name="mon-outil",
    deploy_type="user",   # "user" ou "system"
    source_dir=Path("/home/user/projects/mon-outil"),
)

# Vérifications pré-installation, étape par étape
checker = LinuxScriptChecker(executor, logger)
if checker.check_python(required_version="3.11"):
    pyproject_path = config.source_dir / "pyproject.toml"
    missing, installed, total, install_cmd = checker.check_dependencies(
        pyproject_path, config.venv_path, config.check_extras
    )
    for dep in missing:
        print(f"Manquant : {dep.package} {dep.required} ({dep.reason})")
    # Avec venv_path=None (déploiement `uv tool`), aucune sonde pip n'est
    # faite : missing et installed sont vides, les dépendances sont
    # résolues par uv à l'installation (total reste le nombre déclaré).

# Installation orchestrée : checks + wrapper bash + `uv tool install`
# confirm_wrapper=True demande confirmation interactive si stdin est un TTY ;
# en CI/cron (stdin non-TTY), la confirmation est automatiquement désactivée.
installer = LinuxCliInstaller(checker, executor, logger)
report = installer.install(config, confirm_wrapper=True)

print(report.success)            # True/False
print(report.install_path)       # Chemin d'installation (wrapper ou binaire)
print(report.format_summary())   # Résumé lisible (deps, avertissements...)
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `ScriptInstaller` | `BashScriptInstaller` | Installation de scripts bash |
| `CliInstaller` | `LinuxCliInstaller` | Déploiement CLI via `uv tool install` |
| `ScriptChecker` | `LinuxScriptChecker` | Vérifications pré-installation (python3, pyproject.toml, dépendances) |
| — | `ScriptPaths` | Résolution chemins FHS via platformdirs (système/utilisateur) |
| — | `PythonCliConfig` | Configuration de déploiement d'un script Python CLI |
| — | `InstallReport` | Rapport complet du déploiement |
| — | `MissingDependency` | Dépendance manquante avec commande de remédiation |

**Dataclasses** :

| Classe | Description |
|--------|-------------|
| `BashScriptConfig` | Configuration d'un script bash |
| `PythonCliConfig` | Configuration de déploiement d'un script Python CLI |
| `InstallReport` | Rapport de déploiement (succès, chemin, dépendances manquantes) |
| `MissingDependency` | Dépendance manquante avec commande de remédiation |

### Architecture des Classes

```
  ┌─────────────────────────────────────────┐
  │           ScriptInstaller (ABC)         │
  │  + install(path, config) [abstract]     │
  └───────────────┬─────────────────────────┘
                  │ hérite
       ┌──────────┴──────────┐
       ▼                     ▼
┌──────────────────┐  ┌────────────────────────────────────┐
│ BashScriptInstall│  │          CliInstaller (ABC)        │
│  - logger        │  │  + install(config) [abstract]      │
│  - file_manager  │  └──────────────────┬─────────────────┘
│  + install(path, │                     │ hérite
│    config)→ bool │                     ▼
└──────────────────┘  ┌────────────────────────────────────┐
                       │         LinuxCliInstaller          │
                       │  - checker: ScriptChecker          │
                       │  - executor: CommandExecutor       │
                       │  - logger: Logger                  │
                       │  + install(config) → InstallReport │
                       │  (FHS, uv, scope sys/user)         │
                       └────────────────────────────────────┘

  ┌──────────────────────────────────────────────┐
  │           ScriptChecker (ABC)                │
  │  + check_python(required_version) [abstract] │
  │  + check_script_syntax(path)      [abstract] │
  │  + check_venv(venv_path)          [abstract] │
  │  + read_pyproject(path)           [abstract] │
  │  + check_dependencies(path, venv_path,       │
  │      extras) [abstract]                      │
  │      → (missing, installed, total, cmd)      │
  └───────────────┬──────────────────────────────┘
                  │ hérite
                  ▼
  ┌──────────────────────────────────────────────┐
  │          LinuxScriptChecker                  │
  │  - executor: CommandExecutor                 │
  │  (CommandExecutor injecté + tomllib local)   │
  └──────────────────────────────────────────────┘

  BashScriptConfig (frozen dataclass)
  ┌──────────────────────────────────────────────┐
  │  - exec_command: str                         │
  │  - notification: NotificationConfig | None   │
  │  + to_bash_script() → str                    │
  └──────────────────────────────────────────────┘

  PythonCliConfig (frozen dataclass)
  ┌──────────────────────────────────────────────┐
  │  - name: str                                 │
  │  - deploy_type: "user" | "system"            │
  │  - source_dir: Path                          │
  │  - venv_path: Path | None = None             │
  │  - check_extras: list[str] = []              │
  │  - generate_wrapper: bool = True             │
  └──────────────────────────────────────────────┘

  InstallReport + MissingDependency + InstalledDependency
  (rapport d'installation — voir report.py)
  ScriptPaths   (utilitaires de chemins FHS, via platformdirs)
```

---

## 🚀 Module `deploy`

Déploiement/mise à jour d'un outil Python maison sur un hôte (poste ou serveur), en local ou à distance via SSH. Orchestre **4 phases** — transport du source → (ré)installation dans le venv cible → vérification post-install déclarative → **rollback automatique** si une vérification échoue. Le déployeur gère le **code** et peut créer les unités systemd ; il ne copie jamais de secret et ne réécrit pas une config existante.

### Utilisation

#### API Python — déploiement local

```python
from pathlib import Path
from linuxtools import (
    Deployer, DeployConfig, DeployTarget, VerificationSpec,
)

# Vérifications déclaratives : imports, sous-commandes, non-régression
verification = VerificationSpec(
    imports=("mon_outil", "mon_outil.core"),
    subcommands=("list", "run"),          # testées via `<cli_bin> <sub> --help`
    regression_command=("mon-outil", "list"),
)

config = DeployConfig(
    source_dir=None,                       # None → auto-détection (pyproject.toml)
    venv_path=Path("/opt/mon-outil/venv"),
    remote_source_dir=Path("/opt/mon-outil/src"),
    verification=verification,
    cli_bin="mon-outil",
)

# Fabrique tous les collaborateurs (executor local, rsync, installer, verifier)
deployer = Deployer.for_target(DeployTarget())   # cible locale
report = deployer.deploy(config)
print(report.format_summary())
```

#### API Python — déploiement distant (SSH)

```python
from linuxtools import Deployer, DeployTarget

target = DeployTarget(
    host="pve",                # hôte distant
    user="root",
    ssh_options=("-p", "2222"),
)

# En distant : rsync pousse le source, puis backup/pip/vérifs tournent
# sur l'hôte via SSH — le même code, cible transparente.
deployer = Deployer.for_target(target)
report = deployer.deploy(config)          # même DeployConfig que ci-dessus
if not report.success:
    print("Rollback effectué" if report.rolled_back else "Échec sans rollback")
```

#### En CLI — `DeployCommand` enregistrable

`linuxtools` n'expose pas de binaire propre : `DeployCommand` est une `CliCommand` prête à enregistrer dans le `CliApplication` d'un projet consommateur.

```python
from linuxtools import CliApplication, DeployCommand

app = CliApplication(
    prog="mon-outil",
    description="Mon outil CLI",
    commands=[DeployCommand()],           # ajoute la sous-commande `deploy`
)
app.run()
```

```bash
# Simulation (dry-run) d'une mise à jour distante
mon-outil deploy --host pve --user root --ssh-option -p --ssh-option 2222 \
    --venv /opt/mon-outil/venv --dest /opt/mon-outil/src \
    --cli-bin mon-outil --import mon_outil --subcommand list --dry-run
```

#### Vérifier la version d'une cible sans déployer

`check_target_version` compare la version du `pyproject.toml` source
local à celle effectivement installée dans le venv cible (locale ou
distante) — sans jamais déclencher de déploiement (la fonction
informe, elle ne décide pas).

```python
from pathlib import Path
from linuxtools import check_target_version, DeployTarget

result = check_target_version(
    source_dir=Path("/home/user/mon-outil"),
    venv_path=Path("/opt/mon-outil/venv"),
    target=DeployTarget(host="pve", user="root"),  # None = local
)
print(result.up_to_date, result.installed_version)
```

Sous-commande CLI dédiée `check-version` (même `CliCommand`
qu'au-dessus), qui sort en code 0 si la cible est à jour, 1 si elle
est obsolète, 2 en cas d'erreur (source introuvable, pyproject.toml
illisible) :

```bash
mon-outil check-version --host pve --user root \
    --venv /opt/mon-outil/venv
```

### Unités identiques, secrets en mode cible et journal

- **Unités** : `ServiceConfig` accepte `after`, `requires_mounts_for`, `nice`, `io_scheduling_class` et `syslog_identifier` ; `validate_dependency_unit_name` valide les dépendances (`network-online.target` compris).
- **Secrets en mode cible** : `SecretsSpec(values_from="target")` écrit `CLE=` sans valeur dans le fichier d'environnement du poste cible, ne lit aucun secret et n'appelle jamais la factory ; un fichier déjà présent est conservé (`WriteOutcome.kept`). Le mode `"source"` reste le défaut.
- **Retour de phase** : `SecretsProvisioner.provision` et `TimerDeployer.deploy` retournent `PhaseOutcome(success=..., messages=...)` (`success=` recommandé pour la lisibilité ; les champs restent positionnels), toujours vrai en test booléen : lire `.success`.
- **Linger** : sonde en lecture seule pour les unités utilisateur, jamais d'`enable-linger`.
- **Journal** : `open_deploy_journal(app_name, label, dry_run=False)` retourne un `DeployJournal(logger, path)` (console + fichier 0600, dossier 0700, aucun fichier en dry-run). À l'ouverture, il supprime les `deploy_*.log` du dossier `deploy/` de plus de 90 jours (`retention_days=90` ; `retention_days=None` désactive la purge ; jamais en dry-run ; le nouveau journal n'est jamais supprimé).

```python
from linuxtools.deploy import open_deploy_journal

journal = open_deploy_journal("mon-outil", "poste-salon", dry_run=False)
journal.logger.log_info("Déploiement démarré")
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `CommandExecutor` | `SshCommandExecutor` | Exécute à distance via `ssh` (wrap `shlex`-safe), délègue au `LinuxCommandExecutor` local |
| `Transport` | `RsyncTransport` | Achemine le source vers la cible via `rsync` (local ou `user@host:`) |
| `CliCommand` | `DeployCommand` | Sous-commande `deploy` enregistrable dans un `CliApplication` |
| `CliCommand` | `CheckVersionCommand` | Sous-commande `check-version` : compare source/cible sans déployer |
| — | `VenvInstaller` | Backup, (ré)install `pip`, restauration et purge du venv cible |
| — | `InstallVerifier` | Exécute les vérifications déclaratives (imports, sous-commandes, non-régression) |
| — | `VersionChecker` | Compare une version source à la version installée sur la cible (`importlib.metadata`) |
| — | `Deployer` | Orchestrateur des 4 phases + rollback (`Deployer.for_target(...)`) |

**Fonctions de découverte** (`source_dir` optionnel) :

| Fonction | Description |
|----------|-------------|
| `find_project_source(start=None)` | Remonte jusqu'au premier `pyproject.toml` (boucle robuste, sans profondeur fixe) |
| `find_editable_source(distribution)` | Localise le source d'une distribution installée en mode éditable (`direct_url.json`) |
| `read_source_version(source_dir)` | Lit `(package_name, version)` dans `[project]` du `pyproject.toml` source |
| `check_target_version(source_dir, venv_path, target=None, package=None, logger=None)` | Façade : compare version source et version installée sur la cible en un appel |

**Dataclasses / enum** :

| Classe | Description |
|--------|-------------|
| `DeployConfig` | Configuration complète (`source_dir` optionnel → auto-détection) |
| `DeployTarget` | Cible locale ou distante (`host`, `user`, `ssh_options`) |
| `VerificationSpec` | Vérifs déclaratives (imports, sous-commandes, commande de non-régression) |
| `DeployReport` | Compte rendu (`success`, `phase_reached`, `checks`, `rolled_back`, `format_summary()`) |
| `CheckResult` | Résultat d'une vérification unitaire (`label`, `ok`, `detail`) |
| `VersionCheckResult` | Résultat de comparaison de version (`package`, `source_version`, `installed_version`, `up_to_date`) |
| `DeployPhase` | Enum des phases : `TRANSPORT`, `BACKUP`, `INSTALL`, `VERIFY`, `ROLLBACK`, `DONE` |
| `DeployError` | Exception levée si le backup obligatoire échoue (pas d'install sans filet) |

### Architecture des Classes

```
  Deployer.for_target(target)  ─── fabrique ──────────────────────────┐
                                                                       │
  ┌────────────────────────────────────────────────────────────────┐  │
  │                          Deployer                              │◄─┘
  │  deploy(config) → DeployReport                                 │
  │  transport → backup → install → verify → [rollback auto]       │
  └───────┬───────────────┬────────────────────┬──────────────────┘
          │               │                    │  (collaborateurs injectés)
          ▼               ▼                    ▼
  ┌──────────────┐ ┌────────────────┐ ┌────────────────────┐
  │  Transport   │ │ VenvInstaller  │ │  InstallVerifier   │
  │  (ABC)       │ │  backup/install│ │  imports/subcmds/  │
  │  RsyncTrans. │ │  restore/prune │ │  régression        │
  └──────┬───────┘ └───────┬────────┘ └─────────┬──────────┘
         │ local exec       │ target exec         │ target exec
         ▼                  ▼                     ▼
   LinuxCommandExecutor   CommandExecutor cible (local OU SshCommandExecutor)
```

> **Sécurité** : toute valeur interpolée dans une commande `ssh`/`rsync` passe par `shlex.quote`/`shlex.join` ; l'installation n'utilise QUE le `pip` du venv cible (jamais `python3 -m pip` système → pas de heurt PEP 668) ; un backup du venv est pris **avant** toute installation, et restauré automatiquement si l'install ou une vérification échoue.

---

## 🔄 Module `updates`

Vérification de mise à jour disponible via les **releases Forgejo** du dépôt, pour une CLI **déjà installée** chez un utilisateur final. Distinct de `deploy.check_target_version` (qui compare le source local à une cible de déploiement) : `updates` compare la **version installée** (`importlib.metadata.version`) à la **dernière release publiée** sur `git.ricfasohel.fr`. N'installe jamais rien — informe seulement, au démarrage d'une CLI par exemple.

### Utilisation

```python
from linuxtools import check_for_update, format_update_notice
from linuxtools.credentials import CredentialManager
from linuxtools.webapi.apps.forgejo import ForgejoClient  # extra `http`

# Client Forgejo authentifié, construit par l'appelant (jamais par
# check_for_update, injection de dépendance).
manager = CredentialManager.default()
client = ForgejoClient.from_credentials(manager)

result = check_for_update(
    package="mon-outil",       # nom de distribution installée
    owner="fred",
    repo="mon-outil",
    client=client,
)

# N'affiche rien si aucune mise à jour, ou si la vérification a
# échoué (réseau injoignable, pas de release, etc.) — pas de bruit.
notice = format_update_notice(result)
if notice:
    print(notice)
```

`check_for_update` ne lève **jamais** d'exception pour un cas attendu (paquet non installé, Forgejo injoignable/quota/auth, aucune release publiée, format de version non reconnu) : le résultat `UpdateCheckResult` porte toujours l'information via `checked` et `detail`, exploitable sans `try/except` côté appelant.

| Fonction / Classe | Description |
|--------------------|-------------|
| `check_for_update(package, owner, repo, client, logger=None)` | Compare la version installée à la dernière release Forgejo ; ne lève jamais d'exception |
| `format_update_notice(result)` | Formate un message prêt à afficher, ou `None` si rien à signaler |
| `UpdateCheckResult` | Résultat (`package`, `current_version`, `latest_version`, `update_available`, `checked`, `detail`) |

### Lecture anonyme et vérification notifiée (5.1.0)

`check_for_update` accepte un client authentifié (jeton) ou anonyme. Pour une vérification sans secret, `ForgejoClient.anonymous(url)` (module `webapi`) construit un client **sans en-tête `Authorization`** (10 s par requête, une seule tentative) ; il lit les dépôts publics, les endpoints qui exigent des droits répondent 401 (`AuthError`). La session par défaut ignore l'environnement (`trust_env = False` : ni `~/.netrc`, ni variables proxy ou CA ambiantes) ; derrière un proxy, injecter sa propre `session`. `ForgejoClient.get_latest_tag(owner, repo)` rend le nom du dernier **tag** (ou `None`), utile quand le dépôt publie des tags sans release.

`check_and_notify_update` compare la version installée au dernier **tag**, écrit **une ligne de journal** et envoie **une notification** au bureau, sans jamais lever (sauf `ValueError` si `package` n'est pas un nom de distribution valide). Trois issues : nouvelle version, déjà à jour, vérification impossible. Un échec de notification (poste sans bureau) est journalisé en warning et le résultat est rendu quand même.

```python
from linuxtools import check_and_notify_update
from linuxtools.logging import ConsoleLogger
from linuxtools.notification import DesktopNotifier
from linuxtools.webapi.apps.forgejo import ForgejoClient  # extra `http`

result = check_and_notify_update(
    "mon-outil",
    "fred",
    "mon-outil",
    client=ForgejoClient.anonymous("https://git.ricfasohel.fr"),
    notifier=DesktopNotifier("mon-outil"),
    logger=ConsoleLogger(),
)
print(result.detail)
```

| Fonction | Description |
|----------|-------------|
| `ForgejoClient.anonymous(base_url, *, session=None, timeout=10.0, max_retries=1, logger=None)` | Client sans jeton pour la lecture publique |
| `ForgejoClient.get_latest_tag(owner, repo)` | Nom du dernier tag, ou `None` ; `ApiError` si la réponse est mal formée |
| `check_and_notify_update(package, owner, repo, *, client, notifier, logger)` | Vérifie, journalise et notifie ; rend toujours un `UpdateCheckResult` |

---

## 🌐 Module `network`

Scan, inventaire et gestion des périphériques d'un réseau local.

### Utilisation

```python
from linuxtools import (
    LinuxArpScanner,
    JsonDeviceRepository,
    ConsoleTableReporter,
    NetworkConfig,
)

config = NetworkConfig(cidr="192.168.1.0/24", interface="eth0")

# Scanner le réseau — la config est passée à scan(), pas au constructeur
scanner = LinuxArpScanner()  # logger/executor injectables en option
devices = scanner.scan(config)

# Persister l'inventaire (le chemin est une str, converti en Path en interne)
repo = JsonDeviceRepository("/var/lib/myapp/devices.json")
repo.save(devices)

# Afficher un tableau (report() retourne une str formatée)
reporter = ConsoleTableReporter()
print(reporter.report(devices))
```

Scanners disponibles : `LinuxArpScanner` (arp-scan), `LinuxNmapScanner` (nmap), `AsusRouterScanner` (API HTTP du routeur, sans root).
`AsusRouterScanner` rend aussi les clients hors ligne que le routeur garde en mémoire ;
`online_only=True` les écarte, et `offline_skipped` en donne le nombre.

Reporters disponibles : `ConsoleTableReporter`, `CsvReporter`, `JsonReporter`, `DiffReporter`.

DNS/DHCP : `LinuxHostsFileManager`, `LinuxDnsmasqConfigGenerator`, `LinuxDhcpReservationManager`.

Validateurs : `validate_ipv4`, `validate_mac`, `validate_cidr`, `validate_hostname`.

Clients LAN déclarés : `LanClient` et `load_lan_clients()` chargent une
liste de tables TOML `[[client]]` (intention, distincte des appareils
observés). Schéma **fermé** : clés admises `mac`, `name`, `ip`, `enabled`
(booléen strict, défaut `true`) et `note` (chaîne) ; toute autre clé lève
`ValueError`. Le chargeur **ne filtre jamais `enabled`** : les clients
désactivés sont rendus et comptent pour la dédup MAC/nom et pour
`require_non_empty` ; c'est à l'appelant de les écarter.

```python
import tomllib
from linuxtools.network import load_lan_clients

with open("lan-clients.toml", "rb") as f:
    data = tomllib.load(f)
clients = load_lan_clients(data.get("client", []), require_non_empty=True)
actifs = [c for c in clients if c.enabled]  # filtre côté appelant
```

Intention DHCP et dérive : `DhcpIntent.from_clients(clients, subnet)` sépare
les clients en `active` (réservations à poser), `disabled` (à purger si
présentes) et `ignored` (actifs sans IP ou hors sous-réseau IPv4).
`compare_reservations(intent, actual)` (fonction pure, sans E/S) confronte
l'intention aux réservations lues sur le routeur et rend un `DriftReport`
(`MISSING`, `IP_MISMATCH`, `STALE_DISABLED`, `UNDECLARED` ; `actionable` ignore
les `UNDECLARED`). `DhcpIntent.target(actual)` calcule la liste à écrire en
bloc : les actives **plus** les réservations non déclarées relues (jamais
supprimées). Une MAC en double (intention ou routeur), une IP en double entre
deux actives ou une collision d'IP entre une active et une réservation
conservée lève `ValueError` — refus d'écrire plutôt que deviner ; les messages
ne citent jamais de MAC. Un client désactivé ne compte pas dans le contrôle
d'IP (jamais poussé au routeur) : remplacer un appareil sur la même IP est
admis ; la réactivation, édition explicite, est refusée si l'IP est prise.

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `NetworkScanner` | `LinuxArpScanner` | Scan réseau via arp-scan |
| `NetworkScanner` | `LinuxNmapScanner` | Scan réseau via nmap |
| `NetworkScanner` | `AsusRouterScanner` | Scan via API HTTP du routeur ASUS (sans root ; `online_only` écarte les hors ligne) |
| `DeviceRepository` | `JsonDeviceRepository` | Persistance JSON de l'inventaire |
| `DhcpReservationManager` | `LinuxDhcpReservationManager` | Réservations DHCP (export config dnsmasq) |
| `RouterDhcpManager` (← `DhcpReservationManager`) | `AsusRouterDhcpManager` | **Déprécié depuis 2.8.0** (`DeprecationWarning` à l'instanciation, suppression en 3.0.0 : utiliser `webapitools router-dhcp` / `linuxtools.webapi.apps.router_actuator.AsusRouterActuator`). Réservations DHCP appliquées directement au routeur ASUS |
| `DnsManager` | `LinuxHostsFileManager` | Gestion `/etc/hosts` |
| `DnsManager` | `LinuxDnsmasqConfigGenerator` | Génération config dnsmasq |
| `DeviceReporter` | `ConsoleTableReporter` | Tableau ASCII |
| `DeviceReporter` | `CsvReporter` | Export CSV |
| `DeviceReporter` | `JsonReporter` | Export JSON |
| `DeviceReporter` | `DiffReporter` | Diff entre deux inventaires |
| — | `AsusRouterClient` | Client HTTP bas niveau pour l'API locale ASUS (login, hooks, NVRAM) |

### Architecture des Classes

```
  ┌──────────────────────────────────────┐
  │        NetworkScanner (ABC)          │
  │  + scan(config) → list[NetworkDevice]│
  │  + offline_skipped: int              │
  └──────────────┬───────────────────────┘
                 │ hérite
      ┌──────────┼───────────────────┐
      ▼          ▼                   ▼
┌──────────────┐ ┌───────────────┐ ┌─────────────────────┐
│LinuxArpScanner│ │LinuxNmapScanner│ │  AsusRouterScanner  │
│  (arp-scan)  │ │    (nmap)      │ │ (API HTTP routeur,  │
└──────────────┘ └───────────────┘ │  sans privilège root)│
                                    └──────────┬──────────┘
                                               │ utilise (composition)
                                               ▼
                                       AsusRouterClient

  ┌──────────────────────────────────────┐
  │       DeviceRepository (ABC)        │
  │  + load() → list[NetworkDevice]     │
  │  + save(devices)                    │
  │  + find_by_mac(mac)                 │
  │  + find_by_ip(ip)                   │
  └──────────────┬───────────────────────┘
                 │ hérite
                 ▼
  ┌──────────────────────────────────────────┐
  │         JsonDeviceRepository             │
  │  (persistance JSON, écriture atomique)   │
  │  + merge_scan_results(existing, scanned) │
  │    → (merged, nouveaux, disparus)        │
  └──────────────────────────────────────────┘

  ┌─────────────────────────────────┐
  │  DhcpReservationManager (ABC)   │
  │  + generate_reservations()      │
  │  + export_reservations()        │
  └────────────────┬────────────────┘
                   │ hérite
        ┌──────────┴───────────────────┐
        ▼                              ▼
┌──────────────────────────┐  ┌─────────────────────────────┐
│LinuxDhcpReservationManager│  │   RouterDhcpManager (ABC)   │
│ (export config dnsmasq   │  │  + apply_reservations()     │
│  dhcp-host=MAC,IP,host)  │  │  + read_reservations()      │
└──────────────────────────┘  └──────────────┬──────────────┘
                                              │ hérite
                                              ▼
                                   AsusRouterDhcpManager
                                  (push NVRAM via AsusRouterClient,
                                   relit la config DHCP avant écriture)

  ┌────────────────────────────────────────┐
  │            DnsManager (ABC)            │
  │  + generate_dns_names(devices)         │
  │  + generate_hosts_entries(devices)     │
  └─────────────────┬───────────────────────┘
                    │ hérite
                    ▼
  ┌────────────────────────────────────────┐
  │      _BaseDnsManager (ABC interne)     │
  │  factorise generate_dns_names() :      │
  │  hostname > vendor+octet > type+octet  │
  └─────────────────┬───────────────────────┘
                    │ hérite
        ┌───────────┴────────────┐
        ▼                        ▼
┌─────────────────────┐  ┌─────────────────────────┐
│LinuxHostsFileManager│  │LinuxDnsmasqConfigGen.   │
│   (/etc/hosts)      │  │ (address=/host/ip)      │
└─────────────────────┘  └─────────────────────────┘

  ┌─────────────────────────────────────────────────────┐
  │              DeviceReporter (ABC)                   │
  │  + report(devices) → str [abstract]                 │
  └───────────────────────────┬─────────────────────────┘
                              │ hérite
        ┌──────────┬──────────┼──────────┐
        ▼          ▼          ▼          ▼
ConsoleTable    Csv       Json        Diff
Reporter        Reporter  Reporter    Reporter
                                    (nouveaux / disparus
                                     / IP changée)

  NetworkDevice (frozen dataclass, validée au __post_init__)
  ┌──────────────────────────────────────────┐
  │  ip · mac · hostname · vendor            │
  │  device_type · is_known · fixed_ip       │
  │  dns_name · first_seen · last_seen       │
  │  notes                                   │
  │  + to_dict() / from_dict() [classmethod] │
  └──────────────────────────────────────────┘

  Configuration (frozen dataclasses, validées au __post_init__)
  NetworkConfig(cidr, interface, dhcp_range, dns,
                inventory_path, scan_timeout, scan_bandwidth)
  ├── DhcpRange(start, end)        — valide l'ordre start ≤ end
  └── DnsConfig(domain, hosts_file, dnsmasq_conf)

  Sous-package router/ — intégration routeur ASUS RT-AX88U
  ┌────────────────────────────────────────────────────┐
  │ RouterConfig(url, timeout, username, password)     │
  │   __post_init__ → _validate_router_url() (anti-SSRF,│
  │   accepte uniquement http(s) + IP/hostname LAN)    │
  │ RouterAuthError(RuntimeError)                      │
  │ AsusRouterClient — HTTP : login/logout/_hook/      │
  │   get_clients/get_dhcp_leases/get_nvram/           │
  │   set_static_reservations                          │
  │ _nvram.py — parseurs NVRAM (custom_clientlist,     │
  │   dhcp_staticlist ancien/nouveau firmware)         │
  └────────────────────────────────────────────────────┘
```

---

## 👤 Module `identity`

Gestion idempotente des groupes et utilisateurs Unix. Les opérations sont sans effet si l'état souhaité est déjà en place.

### Utilisation

```python
from linuxtools import (
    FileLogger,
    LinuxCommandExecutor,
    LinuxGroupManager,
    LinuxUserManager,
)

logger = FileLogger("/var/log/identity.log")
executor = LinuxCommandExecutor(logger)

# Groupes — crée ou corrige le GID
group_mgr = LinuxGroupManager(logger=logger, executor=executor)
group_mgr.ensure_group("appuser", gid=1500)
# → groupadd si absent, groupmod --gid si GID incorrect, skip sinon

# Utilisateurs — crée ou corrige l'UID
user_mgr = LinuxUserManager(logger=logger, executor=executor)
user_mgr.ensure_user(
    name="appuser",
    uid=1500,
    shell="/sbin/nologin",
    comment="Application service account",
    create_home=False,
)
# → useradd si absent, usermod --uid si UID incorrect, skip sinon

# Groupes secondaires — ajoute uniquement les manquants
user_mgr.ensure_user_groups(
    username="appuser",
    groups=["docker", "systemd-journal"],
)
# → usermod --append --groups docker,systemd-journal (uniquement les absents)
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `GroupManagerBase` | `LinuxGroupManager` | Création/correction idempotente de groupes Unix |
| `UserManagerBase` | `LinuxUserManager` | Création/correction idempotente d'utilisateurs Unix |

### Architecture des Classes

```
  ┌─────────────────────────────────────────┐
  │         GroupManagerBase (ABC)          │
  │  + ensure_group(name, gid) [abstract]   │
  │    (idempotent : crée ou corrige GID)   │
  └───────────────────┬─────────────────────┘
                      │ hérite
                      ▼
  ┌─────────────────────────────────────────┐
  │          LinuxGroupManager              │
  │  - logger: Logger                       │
  │  - executor: CommandExecutor            │
  │  + ensure_group(name, gid)              │
  │    (groupadd / groupmod)                │
  └─────────────────────────────────────────┘

  ┌─────────────────────────────────────────────────┐
  │           UserManagerBase (ABC)                 │
  │  + ensure_user(name, uid, shell,                │
  │      comment, *, create_home) [abstract]        │
  │  + ensure_user_groups(name, groups) [abstract]  │
  └────────────────────┬────────────────────────────┘
                       │ hérite
                       ▼
  ┌─────────────────────────────────────────────────┐
  │            LinuxUserManager                     │
  │  - logger: Logger                               │
  │  - executor: CommandExecutor                    │
  │  + ensure_user(name, uid, shell, ...)           │
  │    (useradd / usermod — idempotent)             │
  │  + ensure_user_groups(name, groups)             │
  │    (usermod --append --groups ...)              │
  └─────────────────────────────────────────────────┘
```

---

## 🖱️ Module `cli`

Framework CLI minimal basé sur le Command Pattern. Permet de structurer une application argparse en sous-commandes SOLID.

Inclut également un support dry-run réutilisable : `add_dry_run_argument` enregistre `--dry-run` / `-n` de façon standardisée, et `DryRunContext` affiche les actions simulées sans écrire sur le disque.

### Utilisation

```python
import argparse
from typing import Any
from linuxtools.cli import (
    CliCommand,
    CliApplication,
    DryRunContext,
    add_dry_run_argument,
)

class SyncCommand(CliCommand):
    @property
    def name(self) -> str:
        return "sync"

    def register(self, subparsers: Any) -> None:
        p = subparsers.add_parser(self.name, help="Synchronise les données")
        add_dry_run_argument(p)  # ajoute --dry-run / -n

    def execute(self, args: argparse.Namespace) -> None:
        ctx = DryRunContext(dry_run=args.dry_run)
        if ctx.dry_run:
            ctx.would_write("/etc/app/config", "key=value")
        else:
            print("sync exécuté")

class ListCommand(CliCommand):
    @property
    def name(self) -> str:
        return "list"

    def register(self, subparsers: Any) -> None:
        subparsers.add_parser(self.name, help="Liste les éléments")

    def execute(self, args: argparse.Namespace) -> None:
        print("list exécuté")

app = CliApplication(
    prog="mon-outil",
    description="Mon outil CLI",
    commands=[SyncCommand(), ListCommand()],
)
app.run()  # parse sys.argv et dispatche
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `CliCommand` | — (à implémenter) | Interface pour une sous-commande CLI |
| — | `CliApplication` | Orchestrateur CLI (Command Pattern + argparse) |
| — | `DryRunContext` | Contexte d'exécution simulée (affichage sans écriture disque) |
| — | `add_dry_run_argument` | Enregistre `--dry-run` / `-n` dans un ArgumentParser |

### Architecture des Classes

```
  ┌────────────────────────────────────────────────┐
  │               CliCommand (ABC)                 │
  │  + name: str              [property abstract]  │
  │  + register(subparsers)   [abstract]           │
  │  + execute(args: Namespace) [abstract]         │
  └────────────────────────────────────────────────┘
             ↑ implémentée par les commandes métier

  ┌────────────────────────────────────────────────┐
  │              CliApplication                    │
  │  - _prog: str                                  │
  │  - _description: str                           │
  │  - _commands: list[CliCommand]                 │
  │  - _logger: Logger | None                      │
  │  + run() → dispatch vers la commande choisie   │
  └────────────────────────────────────────────────┘

  ┌────────────────────────────────────────────────┐
  │              DryRunContext                     │
  │  + dry_run: bool                               │
  │  + would_write(path, content) → None           │  ← no-op si dry_run=False
  │  + would_create(path) → None                   │  ← no-op si dry_run=False
  │  + would_modify(path, line) → None             │  ← no-op si dry_run=False
  │  + would_delete(path) → None                   │  ← no-op si dry_run=False
  │  + would_run_command(cmd) → None               │  ← no-op si dry_run=False
  └────────────────────────────────────────────────┘

  add_dry_run_argument(parser)
  └── ajoute --dry-run à un ArgumentParser argparse
```

---

## 📋 Module `dotconf`

Gestion de fichiers de configuration INI (.conf) avec validation externe, et application déclarative de blocs de configuration depuis un fichier TOML.

### Utilisation

```python
from dataclasses import dataclass
from pathlib import Path
from linuxtools import (
    FileLogger,
    ValidatedSection,
    LinuxIniConfigManager,
)

# Définir une section avec validation
@dataclass(frozen=True)
class CommandsSection(ValidatedSection):
    upgrade_type: str = "default"
    download_updates: str = "yes"

    @staticmethod
    def section_name() -> str:
        return "commands"

# Injecter les validateurs depuis le TOML
CommandsSection.set_validators({
    "upgrade_type": ["default", "security"],
    "download_updates": ["yes", "no"],
})

# Créer et écrire une section
section = CommandsSection(
    upgrade_type="security", download_updates="yes"
)

logger = FileLogger("/var/log/config.log")
manager = LinuxIniConfigManager(logger)

# Écrire une section dans un fichier
manager.write_section(Path("/etc/myapp.conf"), section)

# Lire un fichier INI complet
config = manager.read(Path("/etc/myapp.conf"))
print(config["commands"]["upgrade_type"])  # "security"

# Mise à jour conditionnelle (n'écrit que si changé)
updated = manager.update_section(
    Path("/etc/myapp.conf"), section
)
print(f"Modifié: {updated}")
```

#### `SectionAwareEditor` — Édition ligne-à-ligne préservant les commentaires

Permet d'insérer ou décommenter des blocs dans un fichier `.conf` sans toucher aux commentaires ni à la mise en forme existante.

```python
from linuxtools import SectionAwareEditor

editor = SectionAwareEditor(Path("/etc/myapp.conf"))

# Vérifier qu'un bloc est déjà actif
if editor.is_block_present("fastestmirror = True", section="main"):
    print("Déjà présent")

# Vérifier qu'un bloc est commenté (ex: "# fastestmirror = True")
if editor.is_block_commented("fastestmirror = True", section="main"):
    print("Commenté, sera décommenté")

# Insérer, décommenter, ou remplacer un bloc (avec commentaire optionnel avant)
editor.ensure_block(
    "fastestmirror = True",
    section="main",
    comment="# Activer le miroir le plus rapide",
)
# Si "fastestmirror = False" est déjà actif ailleurs dans la section,
# la ligne est remplacée en place (formatage préservé) plutôt que
# dupliquée — prioritaire sur le décommentage d'une ligne commentée
# de même contenu.

# Lister les sections [section] présentes dans le fichier
sections = editor.list_sections()  # ['main', 'plugins']
```

#### `TomlSpecLoader` + `ConfigApplier` — Application déclarative depuis TOML

Décrit les blocs à appliquer dans un fichier TOML `[target]`, puis les applique de façon idempotente sur n'importe quel `.conf`.

**Format TOML attendu :**

```toml
[target]
file_path = "~/.config/yt-dlp/config"

[[target.content]]
comment = "# Meilleure qualité disponible"
content = '-f "bestvideo*+bestaudio/best"'

[[target.content]]
content = "--no-playlist"

# Pour un fichier INI avec sections (ex: /etc/dnf/dnf.conf)
[[target.content]]
section = "main"
comment = "# Miroir le plus rapide"
content = "fastestmirror = True"
```

**Utilisation :**

```python
from pathlib import Path
# Non ré-exportés au niveau racine (cf. Corrections du module dotconf) —
# import direct depuis le sous-module
from linuxtools.dotconf import TomlSpecLoader, ConfigApplier

# Charger la spec TOML → ConfigSpec
loader = TomlSpecLoader()
spec = loader.load(Path("my-app.toml"))
# spec.file_path → Path résolu (~, $VAR, ${VAR} développés)
# spec.blocks    → list[ConfigBlock]

# Appliquer sur le fichier cible (crée le fichier si absent)
applier = ConfigApplier()
actions = applier.apply(spec)
for action in actions:
    print(action)
# Created: /home/user/.config/yt-dlp/config (2 blocks)
# Appended: fastestmirror = True
# Uncommented: key = value

# Avec logger injectable
from linuxtools import FileLogger
logger = FileLogger("/var/log/myapp.log")
applier = ConfigApplier(logger=logger)
actions = applier.apply(spec)  # chaque action est aussi loggée

# Idempotent : un second appel sur un fichier déjà conforme renvoie []
assert applier.apply(spec) == []
```

**Comportements clés :**
- Crée le fichier (et les répertoires parents) s'il est absent, chmod 644
- Ajoute les blocs manquants en fin de fichier (ou dans la `[section]` INI cible)
- Décommente les lignes commentées (`# key = value` → `key = value`)
- Remplace en place une clé `clé=valeur` déjà active avec une autre
  valeur (`key = 1` → `key = 2`), au lieu de dupliquer la ligne
- Ne touche pas aux blocs déjà présents (idempotent)
- Retourne une liste d'actions décrivant ce qui a été modifié (vide si aucun changement)

#### `ConfTomlExporter` — Export d'un `.conf` existant vers une spec TOML

Sens inverse de `TomlSpecLoader`/`ConfigApplier` : lit un fichier `.conf` (plat ou INI) déjà configuré sur une machine et produit le TOML de spec correspondant — pour rejouer la même configuration ailleurs via `ConfigApplier`.

```python
from pathlib import Path
# Non ré-exporté au niveau racine — import direct depuis le sous-module
from linuxtools.dotconf import ConfTomlExporter

exporter = ConfTomlExporter()
exporter.export(
    source=Path("/etc/dnf/dnf.conf"),
    dest=Path("/tmp/dnf-spec.toml"),
)
# Produit un TOML [target] / [[target.content]] directement
# rechargeable par TomlSpecLoader().load(...)

# Sérialisation TOML générique d'un dict (tables imbriquées incluses)
toml_text = exporter.export_mapping({
    "main": {"fastestmirror": True, "max_parallel_downloads": 10},
})
```

> Les commentaires consécutifs précédant une ligne de configuration sont associés au bloc suivant ; la détection INI vs fichier plat se fait automatiquement (`_is_ini`, présence d'un en-tête `[section]`). `_toml_escape` échappe guillemets, antislashs et caractères de contrôle (`\uXXXX`) pour produire un TOML valide même à partir d'un contenu arbitraire.

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `IniSection` | `ValidatedSection` | Section INI avec validation externe |
| `IniConfig` | — | Fichier INI complet |
| `IniConfigManager` | `LinuxIniConfigManager` | Gestion lecture/écriture INI |
| — | `SectionAwareEditor` | Édition ligne-à-ligne préservant les commentaires |
| — | `parse_validator` | Convertit un validateur brut en callable/liste |
| — | `build_validators` | Construit un dictionnaire de validateurs |
| — | `ConfigBlock` | Bloc de configuration (content, comment, section) |
| — | `ConfigSpec` | Spec complète (file_path + liste de ConfigBlock) |
| — | `TomlSpecLoader` | Charge un TOML `[target]` → `ConfigSpec` |
| — | `ConfigApplier` | Applique un `ConfigSpec` sur un fichier `.conf` |

**Dataclasses** :

| Classe | Champs | Description |
|--------|--------|-------------|
| `ValidatedSection` | — | Section INI avec validation externe |
| `ConfigBlock` | `content`, `comment=""`, `section=None` | Bloc à appliquer dans le fichier cible |
| `ConfigSpec` | `file_path`, `blocks=[]` | Spec complète (chemin résolu + liste de blocs) |

### Architecture des Classes

```
  ┌─────────────────────────────────┐   ┌────────────────────────────────────┐
  │        IniSection (ABC)         │   │          IniConfig (ABC)           │
  │  + section_name() [static abs.] │   │  + sections() [abstract]           │
  │  + to_dict() → dict [abstract]  │   │  + to_ini() → str [abstract]       │
  │  + from_dict(d) [cls abstract]  │   │  + from_file(path) [cls abstract]  │
  └────────────┬────────────────────┘   └─────────────────────────────────── ┘
               │ hérite
               ▼
  ┌─────────────────────────────────┐
  │         ValidatedSection        │
  │  Dataclass avec validation      │
  │  __post_init__ des champs       │
  └─────────────────────────────────┘

  ┌──────────────────────────────────────────────────┐
  │            IniConfigManager (ABC)                │
  │  + read(path) → dict[str, dict] [abstract]       │
  │  + write(path, config: IniConfig)    [abstract]  │
  │  + update_section(path, section,                 │
  │      validators=None) → bool         [abstract]  │
  │  + is_section_configured(path, section) → bool   │
  │                                       [abstract]  │
  └────────────────────┬─────────────────────────────┘
                       │ hérite
                       ▼
  ┌──────────────────────────────────────────────────┐
  │           LinuxIniConfigManager                  │
  │  (configparser stdlib + chmod 0o644)             │
  │  + read / write / update_section /               │
  │      is_section_configured                       │
  │  + write_section(path, section)                  │
  │      (crée ou met à jour une seule section)      │
  │  + section_to_ini / config_to_ini → str          │
  │      (rendu sans écriture sur disque)            │
  └──────────────────────────────────────────────────┘

  ┌──────────────────────────────────────────────────┐
  │             SectionAwareEditor                   │
  │  Édition ligne-à-ligne préservant les            │
  │  commentaires et la structure du fichier         │
  │  + is_block_present(content, section) → bool     │
  │  + is_block_commented(content, section) → bool   │
  │  + ensure_block(content, section, comment)       │
  │      (remplace une clé active existante en place │
  │       si le bloc est un `clé=valeur` mono-ligne)  │
  │  + list_sections() → list[str]                   │
  └──────────────────────────────────────────────────┘

  ┌──────────────────────────────────┐
  │         ConfigBlock              │
  │  @dataclass                      │
  │  content: str                    │
  │  comment: str = ""               │
  │  section: str | None = None      │
  └──────────────────────────────────┘

  ┌──────────────────────────────────┐
  │         ConfigSpec               │
  │  @dataclass                      │
  │  file_path: Path                 │
  │  blocks: list[ConfigBlock] = []  │
  └──────────────────────────────────┘

  ┌──────────────────────────────────┐      ┌────────────────────────────┐
  │        TomlSpecLoader            │      │       ConfigApplier         │
  │  __init__(loader=FileConfigLoader│      │  __init__(logger=None)      │
  │  load(spec_path) → ConfigSpec    │      │  apply(spec) → list[str]   │
  │  _resolve_path(raw) → Path       │      │  (crée / ajoute / décomm.) │
  └──────────────────────────────────┘      └────────────────────────────┘
                                                         │ utilise
                                                         ▼
                                            ┌────────────────────────────┐
                                            │     SectionAwareEditor     │
                                            └────────────────────────────┘
```

---

## 🔐 Module `integrity`

Vérification d'intégrité par checksums, et ABC pour la vérification de sections INI.

### Utilisation

```python
from linuxtools import FileLogger, SHA256IntegrityChecker, calculate_checksum

# Fonction utilitaire rapide — whitelist d'algorithmes : sha256, sha384,
# sha512, blake2b uniquement (MD5/SHA1 rejetés : ValueError, faibles)
checksum = calculate_checksum("/path/to/file")  # SHA256 par défaut
checksum_512 = calculate_checksum("/path/to/file", algorithm="sha512")

# Vérificateur avec logging
logger = FileLogger("/var/log/backup.log")
checker = SHA256IntegrityChecker(logger)

# Vérifier un fichier unique
if checker.verify_file("/source/file.txt", "/dest/file.txt"):
    print("Fichier identique")

# Vérifier un répertoire complet (après rsync)
if checker.verify("/home/user/Documents", "/media/backup"):
    print("Sauvegarde vérifiée")
else:
    print("Erreur d'intégrité!")

# Obtenir le checksum avec logging
checksum = checker.get_checksum("/path/to/file")

# Variante stricte (fail-fast) — lève IntegrityError au lieu de retourner False
from linuxtools import IntegrityError

try:
    count = checker.verify_or_raise("/home/user/Documents", "/media/backup")
    print(f"{count} fichiers vérifiés")
except IntegrityError as e:
    print(f"Intégrité compromise : {e.path}")
    # e.expected / e.actual contiennent les checksums (None si fichier manquant)
```

#### `IniSectionIntegrityChecker` — ABC pour fichiers INI

Contrat abstrait pour implémenter la vérification d'intégrité d'une section INI après écriture.

```python
from pathlib import Path
from linuxtools.integrity import IniSectionIntegrityChecker

class MyIniChecker(IniSectionIntegrityChecker):
    def verify(self, file_path: Path, section: object) -> bool:
        """Vérifie que file_path contient les valeurs attendues de section."""
        # ... lecture du fichier et comparaison
        return True

checker = MyIniChecker()
if not checker.verify(Path("/etc/myapp.conf"), my_section):
    raise RuntimeError("Intégrité compromise!")
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `IntegrityChecker` | `SHA256IntegrityChecker` | Vérification checksums fichiers/répertoires |
| `ChecksumCalculator` | `HashLibChecksumCalculator` | Calcul checksums |
| `IniSectionIntegrityChecker` | — (ABC à implémenter) | Vérification post-écriture de sections INI |

### Architecture des Classes

```
  ┌────────────────────────────────────────────┐
  │         ChecksumCalculator (ABC)           │
  │  + calculate(file_path, algorithm='sha256')│
  │    → str (hex)  [abstract]                 │
  └───────────────────┬────────────────────────┘
                      │ hérite
                      ▼
  ┌────────────────────────────────────────────┐
  │       HashLibChecksumCalculator            │
  │  (hashlib — whitelist : sha256, sha384,    │
  │   sha512, blake2b — MD5/SHA1 rejetés)      │
  └────────────────────────────────────────────┘

  ┌────────────────────────────────────────────┐
  │          IntegrityChecker (ABC)            │
  │  + verify(source, destination) → bool      │
  │    [abstract]                              │
  └───────────────────┬────────────────────────┘
                      │ hérite
                      ▼
  ┌──────────────────────────────────────────────────┐
  │            SHA256IntegrityChecker                │
  │  - _calculator: ChecksumCalculator (injecté)     │
  │  + verify_file(source, dest) → bool              │
  │  + verify_file_or_raise(source, dest) → None     │  ← lève IntegrityError
  │  + verify(source, destination,                   │
  │      dest_subdir=None) → bool                    │
  │      (compare un répertoire entier, gère le      │
  │       sous-répertoire créé par rsync)            │
  │  + verify_or_raise(source, destination,          │
  │      dest_subdir=None) → int                     │  ← lève IntegrityError
  │  + get_checksum(file_path) → str  (avec log)     │
  │  + calculate_checksum(file_path, algorithm)      │
  │      [staticmethod — délègue à la fonction       │
  │       de module]                                 │
  └──────────────────────────────────────────────────┘

  ┌──────────────────────────────────────────────────┐
  │         IniSectionIntegrityChecker (ABC)         │
  │  + verify(file_path: Path,                       │
  │      section: object) → bool        [abstract]   │
  │    (compare un fichier à un modèle — section     │
  │     doit exposer section_name()/to_dict())       │
  │    aucune implémentation concrète dans le module │
  └──────────────────────────────────────────────────┘
```

---

## 🔑 Module `credentials`

Gestion des secrets via une chaîne de priorité : secrets systemd (`$CREDENTIALS_DIRECTORY`) → variables d'environnement → fichier `.env` → keyring système.

### Utilisation

```python
from linuxtools import CredentialManager, CredentialNotFoundError
from pathlib import Path

# Chaîne complète : systemd-creds → env → .env → keyring
manager = CredentialManager.from_dotenv(
    service="monapp",
    dotenv_path=Path("config/.env"),
)

# Lire un secret avec valeur par défaut (jamais d'exception)
password = manager.get("DB_PASSWORD", default="")

# Lire un secret obligatoire — lève si absent des trois sources
try:
    password = manager.require("DB_PASSWORD")
except CredentialNotFoundError:
    print("Secret introuvable dans les trois sources")

# Stocker dans le keyring
manager.store("DB_PASSWORD", "nouveau-mot-de-passe")
```

Secrets systemd : sous un service qui déclare `LoadCredentialEncrypted=borg_passphrase:...`
(ou `LoadCredential=`), `SystemdCredentialProvider` lit `$CREDENTIALS_DIRECTORY/<clé en
minuscules>` : `get("x", "BORG_PASSPHRASE")` lit le fichier `borg_passphrase`. Le provider est
en tête de chaîne et gagne sur une variable d'environnement de même nom ; hors service
systemd il est indisponible et la chaîne passe au suivant. Un nom qui sortirait du dossier
(`..`, `/`, lien symbolique sortant) est refusé (`None` et avertissement). Le contenu est
rendu tel quel, retour à la ligne final compris (comme `env`) : créer le secret sans `echo`
seul (`printf %s`).

Exemple : chiffrer le secret (lu sur stdin, sans retour à la ligne final), puis le déclarer
dans l'unité. `--name=` est obligatoire : sans lui, systemd-creds embarque le nom du fichier de
sortie (`borg_passphrase.cred`), qui ne correspond pas à `borg_passphrase` et fait échouer le
service (`status=243/CREDENTIALS`). Unité système : `sudo` (la clé de l'hôte n'est lisible que
par root) ; unité `systemctl --user` : `--user` à la place de `sudo`.

```bash
# Unité système
printf %s 'ma-passphrase' | sudo systemd-creds encrypt --name=borg_passphrase - /etc/credstore.encrypted/borg_passphrase.cred
# Unité utilisateur (systemctl --user)
printf %s 'ma-passphrase' | systemd-creds encrypt --user --name=borg_passphrase - borg_passphrase.cred
```

```ini
[Service]
LoadCredentialEncrypted=borg_passphrase:/etc/credstore.encrypted/borg_passphrase.cred
```

Compatibilité keyring : KWallet (KDE Plasma 6), KeePassXC (Secret Service activé), GNOME Keyring.

Dépendances optionnelles :
```bash
pip install python-dotenv  # pour DotEnvCredentialProvider
pip install keyring        # pour KeyringCredentialProvider
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `CredentialProvider` | `SystemdCredentialProvider` | Secrets déposés par systemd (`LoadCredential=`, `LoadCredentialEncrypted=`) |
| `CredentialProvider` | `EnvCredentialProvider` | Secrets depuis variables d'environnement |
| `CredentialProvider` | `DotEnvCredentialProvider` | Secrets depuis fichier `.env` |
| `CredentialProvider` | `KeyringCredentialProvider` | Secrets depuis keyring système |
| `CredentialStore` | — | Interface d'écriture de secrets |
| — | `CredentialChain` | Chaîne de priorité entre providers |
| — | `CredentialManager` | Façade (lecture + écriture) |

### Architecture des Classes

```
  ┌──────────────────────────────────────┐
  │       CredentialProvider (ABC)       │  ← lecture seule (ISP)
  │  + get(service, key) → str | None    │
  │  + is_available() → bool [abstract]  │
  │  + source_name: str   [property]     │
  └──────────────┬───────────────────────┘
                 │ hérite
     ┌───────────┼───────────────────────────────────┐
     ▼           ▼                    ▼               ▼
┌──────────┐ ┌───────────────┐ ┌──────────────┐ ┌──────────────────────┐
│   Env    │ │    DotEnv     │ │   Keyring    │ │   CredentialChain    │
│Credential│ │  Credential   │ │  Credential  │ │  (Chain of Resp.)    │
│ Provider │ │   Provider    │ │   Provider   │ │  - _providers: list  │
│ (environ)│ │  (.env file)  │ │ (KWallet...) │ │  + get(svc, key)     │
└──────────┘ └───────────────┘ └──────┬───────┘ │  + default()classm. │
                                       │         │    env→dotenv→keyring│
  CredentialStore (ABC)                │ aussi   └──────────────────────┘
  ┌─────────────────────────────┐      │ hérite
  │  étend CredentialProvider   │      │
  │  + set(svc, key, value)     │◄─────┘
  │  + delete(svc, key)         │
  └─────────────────────────────┘

  ┌─────────────────────────────────────────┐
  │           CredentialManager             │  ← Facade
  │  - _service: str                        │
  │  - _chain: CredentialChain              │
  │  - _store: CredentialStore | None       │
  │  + get(key, default="") → str           │
  │  + require(key) → str  [raises          │
  │      CredentialNotFoundError si absent] │
  │  + store(key, value)                    │
  │  + delete(key)                          │
  │  + from_dotenv(svc, path) [classmethod] │
  └─────────────────────────────────────────┘

  CredentialKey (frozen dc): service + key
  Credential   (frozen dc): service + key + value + source
```

---

## ✅ Module `validation`

Validation de chemins et données avec support optionnel Pydantic.

Cinq validateurs couvrent des besoins distincts :

| Classe | Vérifie | Usage typique |
|--------|---------|---------------|
| `PathChecker` | Répertoires parents existent | Log files, config files |
| `PathCheckerPermission` | Répertoires parents accessibles en écriture | Backup, sauvegardes |
| `PathCheckerWorldWritable` | Fichiers non modifiables par tous | Scripts exécutés en root |
| `PathCheckerGroupAccess` | Appartenance groupe + rwx + setgid | Montages NFS partagés |
| `SystemCommandValidator` | Présence d'exécutables dans le PATH | Scripts dépendant d'outils externes |

### Utilisation

```python
from linuxtools import PathChecker, PathCheckerPermission, PathCheckerWorldWritable

# Vérifie que les répertoires parents existent
checker = PathChecker([
    "/var/log/myapp.log",
    "/etc/myapp/config.toml",
])
checker.validate()  # Lève ValueError si répertoire absent

# Vérifie les droits d'écriture sur les répertoires parents
perm_checker = PathCheckerPermission([
    "/var/log/myapp.log",
    "/tmp/backup.tar.gz",
])
perm_checker.validate()  # Lève PermissionError si non accessible

# Vérifie qu'un fichier de config n'est pas world-writable
# (sécurité essentielle pour les scripts exécutés en root)
ww_checker = PathCheckerWorldWritable("/etc/myapp/config.toml")
ww_checker.validate()  # Lève PermissionError (bit S_IWOTH ou symlink)

# Vérifie la présence de commandes système requises (un quatrième
# validateur, distinct des trois ci-dessus : il ne porte pas sur des
# chemins mais sur la disponibilité d'exécutables dans le PATH)
from linuxtools import SystemCommandValidator

sys_checker = SystemCommandValidator({
    "borg": "sudo dnf install borgbackup",
    "rsync": "sudo dnf install rsync",
})
sys_checker.validate()  # Lève MissingDependencyError si absentes,
                        # message listant les instructions d'installation
manquantes = sys_checker.missing_commands()  # → list[str], sans lever

# Vérifie l'appartenance groupe + rwx + setgid (typique : montage NFS)
from linuxtools import PathCheckerGroupAccess

nfs_checker = PathCheckerGroupAccess(
    "/media/nas/keepass",
    "ff_home",
    require_setgid=True,   # héritage de groupe pour les nouveaux fichiers
)
nfs_checker.validate()
# Lève FileNotFoundError si le chemin n'existe pas
# Lève KeyError si le groupe 'ff_home' est inconnu du système
# Lève PermissionError avec commande corrective si :
#   - le répertoire n'appartient pas à 'ff_home'
#   - les bits rwx groupe sont incomplets
#   - le bit setgid est absent

# Validation de configuration avec Pydantic (optionnel)
# pip install linuxtools[validation]
from pydantic import BaseModel
from linuxtools import FileConfigLoader

class AppConfig(BaseModel):
    name: str
    debug: bool = False
    port: int = 8080

loader = FileConfigLoader()
config = loader.load("config.toml", schema=AppConfig)
print(config.name)  # Instance AppConfig validée
```

### Documentation API

| ABC (Interface) | Implémentation | Description |
|-----------------|----------------|-------------|
| `Validator` | `PathChecker` | Répertoires parents existent (`paths: list[str]`) |
| `Validator` | `PathCheckerPermission` | Répertoires parents accessibles en écriture (`paths: list[str]`) |
| `Validator` | `PathCheckerWorldWritable` | Fichier non world-writable, anti-symlink (`path: str \| Path`, unique) |
| `Validator` | `PathCheckerGroupAccess` | Appartenance groupe + rwx + setgid (`path`, `group: str`, `require_setgid: bool = True`) |
| `Validator` | `SystemCommandValidator` | Présence de commandes système dans le `PATH` (`requirements: dict[str, str]`) |

### Architecture des Classes

```
  ┌──────────────────────────────────────────────────────┐
  │                   Validator (ABC)                    │
  │  + validate() → None  [abstract]                     │
  │    raises: ValueError | PermissionError | ...        │
  │    (chaque implémentation documente ses propres      │
  │     exceptions concrètes — voir liste ci-dessous)    │
  └──┬───────────┬───────────┬────────────┬──────────────┘
     │ hérite    │ hérite    │ hérite     │ hérite    │ hérite
     ▼           ▼           ▼            ▼           ▼
  ┌───────────┐ ┌──────────────────┐ ┌───────────────┐ ┌─────────────────────┐ ┌──────────────────┐
  │PathChecker│ │PathCheckerPermis-│ │PathChecker-   │ │PathCheckerGroup-    │ │SystemCommand-    │
  │           │ │sion              │ │WorldWritable  │ │Access               │ │Validator         │
  │ - _paths: │ │ - _paths:        │ │ - _path: Path │ │ - _path: Path       │ │ - _requirements: │
  │  list[str]│ │   list[str]      │ │  (non résolu) │ │ - _group: str       │ │   dict[str, str] │
  │ + validate│ │ + validate()     │ │ + validate()  │ │ - _require_setgid   │ │ + validate()     │
  │   (.resolve│ │  (existence AVANT│ │  (os.lstat — │ │ + validate()        │ │  [MissingDep-    │
  │   anti     │ │  permission,     │ │  TOCTOU-safe, │ │  1. groupe correct? │ │  endencyError]   │
  │   traversal│ │  message précis) │ │  rejette les  │ │  2. rwx groupe?     │ │ + missing_       │
  │   [Value-  │ │  [ValueError |   │ │  symlinks)    │ │  3. setgid? (opt.)  │ │   commands()     │
  │   Error]   │ │  PermissionError]│ │  [FileNotFound│ │  (os.stat — suit    │ │   → list[str]    │
  │            │ │                  │ │  PermissionEr]│ │  les liens, NFS OK) │ │                  │
  │            │ │                  │ │               │ │  [FileNotFound |    │ │                  │
  │            │ │                  │ │               │ │  KeyError |         │ │                  │
  │            │ │                  │ │               │ │  PermissionError]   │ │                  │
  └───────────┘ └──────────────────┘ └───────────────┘ └─────────────────────┘ └──────────────────┘
```

> Les cinq implémentations héritent **directement** de `Validator` — il
> n'existe pas de hiérarchie intermédiaire entre elles. Ce sont cinq
> stratégies sœurs, chacune avec sa propre forme de constructeur et son
> propre jeu d'exceptions.

---

## 🔔 Module `notification`

Deux volets complémentaires :

1. **API Python multi-canaux** — envoi de notifications et de comptes rendus de
   fin d'exécution de scripts (backup, post-install…) via desktop (`notify-send`),
   Gotify (push), Telegram, email (SMTP) et journald. **stdlib uniquement**, injection de
   dépendances systématique, chaîne `NotifierChain` best-effort.
2. **Générateur bash `NotificationConfig`** — génère la fonction `send_notification`
   diffusée à tous les utilisateurs ayant une session graphique active (bus D-Bus
   détecté via `loginctl`), compatible freedesktop.org (GNOME, KDE Plasma, XFCE...).

### Utilisation — API Python multi-canaux

```python
from linuxtools import (
    ExecutionReport,
    GotifyNotifier,
    JournaldNotifier,
    NotifierChain,
)

# Compte rendu : step() chronomètre et absorbe les exceptions par défaut
report = ExecutionReport(script_name="backup-nas")
with report.step("rsync documents"):
    executor.run([...])
report.finish()

# Diffusion best-effort : l'échec d'un canal n'empêche pas les suivants
chain = NotifierChain(logger=logger)
chain.add_notifier(GotifyNotifier(
    base_url="https://gotify.lan", token=token))  # token via CredentialChain
chain.add_notifier(JournaldNotifier(app_name="backup-nas"))
chain.send_report(report)
```

> Le token Gotify et le mot de passe SMTP se chargent via `CredentialChain`
> (module `credentials`) — jamais en dur.

### Notifier Telegram (multi-destinataires)

`TelegramNotifier` envoie chaque notification à N personnes via **un seul
bot** Telegram (`POST https://api.telegram.org/bot<token>/sendMessage`,
stdlib uniquement). Les destinataires sont un `Mapping` libellé → `chat_id`.

**1. Créer le bot.** Ouvrir une conversation avec
[@BotFather](https://t.me/BotFather), envoyer `/newbot`, suivre les
questions : BotFather renvoie le **token** (`123456:ABC-DEF...`). Le stocker
comme secret (variable d'environnement, `.env` ou keyring), jamais en dur.

**2. Amorcer chaque destinataire.** Un bot ne peut pas écrire le premier :
chaque destinataire doit ouvrir `https://t.me/<nom_du_bot>` et appuyer sur
**Démarrer** (ou envoyer `/start`). Sans cela, l'envoi échoue en 403 ou 400.

**3. Lire le `chat_id` (une seule fois par destinataire).** Après son
`/start`, appeler `getUpdates` et relever `message.chat.id` :

```bash
# Le token est lu depuis l'environnement (jamais écrit dans la commande)
export TELEGRAM_BOT_TOKEN="..."   # via un gestionnaire de secrets, pas en clair
curl -s "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/getUpdates"
```

> ⚠️ Le token fait partie de l'URL : saisi directement dans la commande, il
> se retrouve dans l'**historique du shell** et dans la ligne de commande
> visible par **`ps`**. Le lire depuis une variable d'environnement (ne pas
> le coller dans la commande) et vider l'historique si une fuite a eu lieu
> (puis révoquer le token via `/revoke` auprès de @BotFather).

**4. Utilisation.** Le token se charge via `CredentialManager`, les
`chat_id` viennent de la configuration :

```python
from pathlib import Path

from linuxtools import (
    CredentialManager,
    GotifyNotifier,
    Notification,
    NotifierChain,
    TelegramNotifier,
)

manager = CredentialManager.from_dotenv(
    service="backup-nas", dotenv_path=Path("config/.env"))

chain = NotifierChain(logger=logger)
chain.add_notifier(GotifyNotifier(
    base_url="https://gotify.lan", token=manager.require("GOTIFY_TOKEN")))
chain.add_notifier(TelegramNotifier(
    token=manager.require("TELEGRAM_BOT_TOKEN"),
    recipients={"alice": 111111111, "bob": 222222222},
    logger=logger,
))
chain.send(Notification(title="✗ backup-nas — échec", message="rsync: code 23"))
```

Gotify et Telegram sont deux canaux indépendants : si l'un tombe, l'autre
envoie quand même (`NotifierChain` est best-effort).

> ⚠️ **Confidentialité.** Par défaut (`include_message=False`), **seul le
> titre** part chez Telegram (ex. `✗ backup-nas — échec`) ; le détail
> (machine, chemins, messages d'erreur) reste sur les autres canaux. Avec
> `include_message=True`, le détail est envoyé à un **tiers**, et les messages
> d'un bot ne sont **pas chiffrés de bout en bout**.

**Comportement et limites**

- **Échec isolé** : si un destinataire échoue, les autres sont tout de même
  servis ; une seule `NotificationSendError` agrégée est ensuite levée.
  Format : `Échec Telegram : alice (bot bloqué ou jamais démarré par le
  destinataire)`. Elle ne cite que les libellés et des raisons fixes, jamais
  le token, l'URL ni le `chat_id`. `NotifierChain` compte alors le canal en
  échec dès qu'un destinataire échoue, même si les autres ont reçu.
- **Aucun nouvel essai**, y compris sur un 429 (limite de débit).
- **Envois séquentiels** : durée maximale d'un `send` = N × `timeout`
  (10 s par défaut), hors résolution DNS non bornée par le `timeout`.
- **Limite de débit** : Telegram tolère environ 1 message par seconde et par
  chat ; au-delà, il répond 429.
- **Taille** : un message est limité à 4096 unités UTF-16 ; au-delà, le texte
  est tronqué et terminé par `…` (sans couper une paire de substitution ;
  un substitut isolé est toléré et compté pour 1 unité).
- **Texte brut** (pas de `parse_mode`) et aperçu des liens désactivé.
- **Validations strictes** : `timeout` (`int` ou `float`, pas un booléen) doit
  être dans `]0, 3600]` secondes, et `include_message` doit être un vrai
  `bool` (`"false"` ou `0` d'un `.env` lèvent `ValueError` : le détail ne
  part jamais par erreur de type).
- **Limite** : chaque destinataire doit avoir démarré le bot.

### Utilisation — générateur bash

```python
from linuxtools import NotificationConfig

# Configuration de notification (champs texte validés : non vides,
# sans caractère de contrôle — voir __post_init__)
notif = NotificationConfig(
    title="Sauvegarde",
    message_success="Sauvegarde terminée avec succès",
    message_failure="Échec de la sauvegarde",
    app_name="MonScript",  # injecté via shlex.quote — voir Corrections
)

# Générer le code bash à intégrer dans un script de sauvegarde
bash_function = notif.to_bash_function()      # définition de send_notification()
appel_succes = notif.to_bash_call_success()   # appel en cas de succès
appel_echec = notif.to_bash_call_failure()    # appel en cas d'échec
```

### Documentation API

| Classe | Description |
|--------|-------------|
| `Notifier` (ABC) | Interface d'un canal de diffusion : `send(notification)` |
| `NotifierChain` | Diffuse une notification/un rapport à tous les notifiers en best-effort (`add_notifier`, `send`, `send_report`) |
| `Notification` | Message immuable validé (`title`, `message`, `urgency`, `icon`) |
| `Urgency` | Énumération `LOW` / `NORMAL` / `CRITICAL` |
| `StepResult` | Résultat d'une étape (`name`, `success`, `duration`, `message`) |
| `ExecutionReport` | Compte rendu : accumulation d'étapes, context manager `step()`, `format_summary()`, `to_notification()` |
| `DesktopNotifier` | `notify-send`, session courante ou `all_users=True` (root, timers systemd) |
| `GotifyNotifier` | Push vers un serveur Gotify auto-hébergé (`urllib`) |
| `TelegramNotifier` | Bot Telegram vers N destinataires (`urllib`) : titre seul par défaut, échecs isolés par destinataire, token jamais exposé |
| `SmtpEmailNotifier` | Email SMTP avec STARTTLS par défaut (`smtplib`) |
| `JournaldNotifier` | Écriture sur le socket natif journald (`journalctl -t <app_name>`) |
| `NotificationError` / `NotificationSendError` | Exceptions, rattachées à `ApplicationError` |
| `NotificationConfig` | Dataclass de configuration des notifications desktop, génère du code bash (`to_bash_function`/`to_bash_call_success`/`to_bash_call_failure`) |

---

## 🗄️ Module `vaults`

Catalogue des vaults Obsidian par **rôle** (`perso`, `pro`, `foyer`…), commun aux
outils qui manipulent plusieurs vaults. Aucun nom ni chemin de vault n'est écrit dans
la bibliothèque : tout vient d'un fichier de configuration du poste, et les
emplacements et domaines sont lus dans les notes de conventions de l'utilisateur.

### Configuration

Copier l'exemple empaqueté (`src/linuxtools/vaults/vaults.example.toml`) dans
`~/.config/vault-tools/vaults.toml` (règle XDG, `XDG_CONFIG_HOME` respecté, aucune
cascade `/etc` ni `XDG_CONFIG_DIRS`) :

```toml
[sources]
emplacements = "~/.claude/CLAUDE.md"
conventions  = "~/.claude/references/conventions-vault.md"

[emplacements]
section = "## Emplacements"
roles = { perso = "vault perso", pro = "vault pro", foyer = "vault foyer" }

[conventions]
table_header = "| Vault | Valeurs |"
```

### Utilisation

```python
from pathlib import Path

from linuxtools import VaultCatalog, VaultCatalogError

try:
    catalog = VaultCatalog.load()
    catalog.roles                      # ('perso', 'pro', 'foyer')
    catalog.root("pro")                # Path absolu d'un dossier existant
    catalog.role_of(Path.cwd())        # rôle dont la racine est exactement ce chemin, ou None
    catalog.domaines("pro")            # frozenset des domaines du rôle (lu à la demande)
except VaultCatalogError as exc:
    print(exc)                         # nomme le fichier et, le cas échéant, la clé
```

- **Échec fermé** : fichier absent, TOML ou UTF-8 invalide, clé manquante ou mal typée,
  chemin relatif, `~utilisateur` inconnu, dossier introuvable, boucle de liens : toujours
  une `VaultCatalogError` (sous-classe de `ConfigurationError`), jamais une exception
  brute.
- **Tableaux Markdown** : un tableau placé dans un bloc de code (clôtures ``` et `~~~`
  selon CommonMark) est ignoré ; un segment vide entre backticks est refusé.
- `load()` lit le TOML puis le fichier des emplacements ; le fichier des conventions
  n'est lu qu'à la première demande de `domaines`, dont le résultat est mis en cache.
- Si deux rôles pointent vers le même dossier, `role_of` rend le premier dans l'ordre
  du TOML.

### Documentation API

| Élément | Rôle |
|---|---|
| `VaultCatalog.load(*, logger=None)` | Lit le TOML XDG et les sources d'emplacements |
| `VaultCatalog.roles` | Rôles déclarés, dans l'ordre du TOML |
| `VaultCatalog.root(role)` | Racine absolue et existante du rôle |
| `VaultCatalog.role_of(path)` | Rôle dont la racine est exactement `path` (égalité stricte, un sous-dossier rend `None`), ou `None` |
| `VaultCatalog.domaines(role)` | Domaines autorisés du rôle (paresseux, en cache) |
| `VaultCatalogError` | Erreur unique du module (`source`, `key`) |

---

## 🔔 Module `jobnotify`

Brique générique « job systemd notifié » : un service systemd (mise à jour, sauvegarde…)
qui prévient les sessions graphiques **au début**, **à la fin** (selon l'issue) et, à la
reconnexion, d'une notification manquée. Le job est décrit par des **données**
(`NotifiedJob`), jamais par du code : `NotifiedJobInstaller` amène le poste à l'état voulu.

### Utilisation

```python
from linuxtools import (
    ConsoleLogger,
    FingerprintProbe,
    NotifiedJob,
    NotifiedJobInstaller,
    Outcome,
    SystemdExecutor,
)

job = NotifiedJob(
    name="flatpak-auto",             # ^[a-z0-9][a-z0-9-]{0,63}$
    owner="mon-appli",               # même motif ; sert de dossier et de préfixe
    watched_unit="flatpak-update.service",
    scope="system",                  # ou "user"
    start_texts=("Mise à jour", "Flatpak démarre."),
    end_texts={                      # toutes les issues atteignables par la sonde
        Outcome.SUCCESS: ("Mise à jour", "Terminée."),
        Outcome.NOTHING: ("Mise à jour", "Rien à mettre à jour."),
        Outcome.DONE_NO_DETAIL: ("Mise à jour", "Terminée."),
        Outcome.FAILURE: ("Mise à jour", "Échec."),
        Outcome.INTERRUPTED: ("Mise à jour", "Interrompue."),
    },
    lock=True,                       # verrou d'arrêt/veille pendant le run (défaut False)
    probe=FingerprintProbe(
        argv=("/usr/bin/flatpak", "list", "--system", "--columns=ref,active:f"),
    ),
)

logger = ConsoleLogger()
installer = NotifiedJobInstaller(job, SystemdExecutor(logger), logger)
installer.sync(enabled=True, dry_run=True)    # liste les actions `[dry-run] …`
installer.sync(enabled=True, dry_run=False)   # écrit, puis un seul daemon-reload
installer.run_in_progress()                   # unité activating/active/deactivating
installer.sync(enabled=False, dry_run=False)  # retire (chemins constants seulement)
```

- **Descripteur** : `job.to_descriptor()` rend un JSON strict (clés triées, schéma fermé,
  `version: 1`). L'installeur le valide avant toute écriture et le pose à côté du runtime
  (`<job>-notify.json`) ; le runtime l'ouvre en `O_NOFOLLOW`, exige un fichier régulier
  appartenant à root (ou à l'utilisateur en scope `user`) et non inscriptible par le
  groupe ou les autres, sinon il n'agit pas.
- **Runtime copié, stdlib seule** : `runtime.py` n'est **pas** importé : l'installeur le
  copie tel quel (`usr/local/libexec/<owner>/<job>-notify`) et le poste le lance par
  `/usr/bin/python3 -I`, hors de tout venv. Il n'importe jamais `linuxtools` (test de
  contrat). Il rend toujours 0 : une notification en échec ne fait pas échouer le job.
- **Verrou** : `lock=False` (défaut) n'ajoute ni compagnon ni inhibiteur ; `lock=True`
  ajoute une unité compagnon `systemd-inhibit` (arrêt, veille, capot).
- **Sonde** (issue d'un run réussi) : `NoProbe` (toujours `SUCCESS`),
  `FingerprintProbe` (instantané avant/après d'une commande) ou `Dnf5Probe` (historique
  dnf5 et `needs-restarting`). Le runtime n'exécute que les commandes du catalogue fermé
  `PROBE_COMMANDS` : aujourd'hui `/usr/bin/flatpak list` avec les options `--system`,
  `--user`, `--app`, `--runtime` et `--columns=<col>[:<fmt>],…`. Toute autre commande est
  refusée par `NotifiedJob` (`ValueError`) comme par le runtime ; l'étendre demande un
  amendement du catalogue, pas un argument libre.
- **Dry-run** : `sync(dry_run=True)` n'écrit rien et ne recharge pas systemd ; il
  l'interroge en lecture seule (statut des unités pour le report et, en scope `user`,
  environnement et `UnitPath` du gestionnaire, dès la construction de l'installeur).
- **Report** : si l'unité surveillée tourne, la réécriture des unités est différée.

### Scopes

| | `system` | `user` |
|---|---|---|
| Exécuteur | `SystemdExecutor` | `UserSystemdExecutor` (sinon `ValueError`) |
| Runtime | `/usr/local/libexec/<owner>/<job>-notify` (0644) | `$XDG_DATA_HOME/<owner>/<job>-notify` (0700) |
| État | `/var/lib/<owner>/<job>/` | `$XDG_STATE_HOME/<owner>/<job>/` |
| Verrou et ID | `/run/<owner>/<job>/` | `$XDG_RUNTIME_DIR/<owner>/<job>/` |
| Unités | `/etc/systemd/system/` | dossier tiré de `UnitPath` (repli `~/.config/systemd/user`) |
| Autostart | `/etc/xdg/autostart/` | `$XDG_CONFIG_HOME/autostart/` |
| Destinataires | chaque session graphique (`loginctl`) | le seul propriétaire |

L'installeur en scope `user` refuse de tourner en root.

### Cas rares

- **XDG personnalisés (scope user)** : les `XDG_DATA_HOME`, `XDG_CONFIG_HOME` et
  `XDG_STATE_HOME` sont lus dans l'environnement du gestionnaire `systemd --user`
  (`systemctl --user show-environment`), jamais dans celui de l'installeur ni de la
  session. Pour les personnaliser, les poser dans cet environnement
  (`systemctl --user set-environment`, `environment.d`) puis relancer `sync`. La racine
  d'état résolue est fixée dans `Environment=` des unités et dans l'`Exec` de
  l'autostart : `start`, `end` et `login` écrivent au même endroit. Une valeur vide ou
  relative est ignorée ; une valeur citée par systemd (`$'…'`) ou hors du home lève
  `ValueError`.
- **Liens symboliques et stow (scope user)** : un lien dans le home est suivi tant que
  la cible résolue reste sous le home, et l'écriture remplace la cible sans la suivre.
  En scope système, tout lien sur le chemin est refusé (`RuntimeError`). Au retrait, un
  lien orphelin est toléré ; à l'installation, il est refusé.
- **`ids/<uid>`** (scope système) : le runtime écrit un fichier d'ID de notification par
  utilisateur sous `/run/<owner>/<job>/ids/` ; le retrait supprime les noms décimaux
  réguliers (jamais de `rmtree`, jamais un lien) et les dossiers devenus vides. `ids`
  lui-même en lien symbolique est refusé. En scope `user`, le retrait ne touche pas
  `$XDG_RUNTIME_DIR` (tmpfs de session).
- **Post-condition (scope user)** : après chaque installation réelle
  (`sync(enabled=True, dry_run=False)`, même sans rien écrire), l'installeur vérifie que
  le dossier des unités figure dans `UnitPath` et, pour une unité `LoadState=loaded`,
  que `DropInPaths` (unité surveillée) et `FragmentPath` (compagnon) désignent les
  fichiers écrits ; sinon `RuntimeError`. Elle ne tourne ni au retrait ni en dry-run.
  Une unité surveillée `not-found` ou masquée, ou un compagnon masqué, donne un
  avertissement journalisé ; tout autre état non chargé (compagnon `not-found`,
  `error`, `bad-setting`…) lève `RuntimeError`.

### Documentation API

| Élément | Rôle |
|---|---|
| `NotifiedJob` | Description (dataclass figée, validée) ; `to_descriptor()` |
| `NoProbe`, `FingerprintProbe`, `Dnf5Probe` | Sondes d'issue |
| `Outcome` | `SUCCESS`, `SUCCESS_RESTART`, `NOTHING`, `DONE_NO_DETAIL`, `FAILURE`, `INTERRUPTED` |
| `NotifiedJobInstaller(job, systemd, logger, root_dir=…, home=None)` | `sync(*, enabled, dry_run)`, `run_in_progress()` |
| `SystemdExecutor.show_environment()` | Environnement du gestionnaire (`systemctl show-environment`) ; `RuntimeError` si l'appel échoue |
| `SystemdExecutor.show_property(property_name, unit_name=None)` | Propriété du gestionnaire ou d'une unité (`show -p … --value`) ; `ValueError` si nom invalide, `RuntimeError` si l'appel échoue |

`show_environment` et `show_property` sont publiques (héritées par
`UserSystemdExecutor`) : elles servent l'installeur mais restent utilisables seules.

---

## ⛓️ Module `chain`

Enchaîne des services systemd existants (« étapes ») derrière **un seul timer**, décrit en
TOML : vérifier puis appliquer une mise à jour, sauvegardes dans un ordre fixe… Le module
génère 3 unités par chaîne (`<nom>-chain.timer`, `<nom>-chain.service`,
`<nom>-chain-run.service`) et un runtime stdlib seule copié sur la cible ; les unités
d'étape ne sont jamais modifiées. Local ou SSH, scope système ou utilisateur.

Commande `linuxtools-chain` (voir *Commandes en ligne*), équivalente à
`python -m linuxtools.chain`.

```toml
name = "maj-stacks"             # ^[a-z0-9][a-z0-9-]{0,40}$
scope = "system"                # system | user
on_calendar = "*-*-* 04:30:00"  # contrôlé par systemd-analyze calendar sur la cible
persistent = true               # facultatif, défaut true
policy = "stop"                 # continue | stop
notify_success = true           # facultatif, défaut false : une notification si tout a réussi

[notify]                        # gotify, ou desktop (scope user seul)
channel = "gotify"
url = "http://192.168.50.103:8070"
token_env = "NAS_DIY_TOOLS_GOTIFY_TOKEN"
environment_file = "/etc/nas-diy-tools/env"

[[step]]
unit = "stacks-check.service"
nothing_to_do = true            # facultatif : l'unité porte un ExecCondition= (voir ci-dessous)

[[step]]
unit = "stacks-apply.service"
```

```bash
linuxtools-chain install maj-stacks.toml --dry-run          # simule, sondes en lecture seule
linuxtools-chain install maj-stacks.toml --host pve         # installe sur un hôte SSH
linuxtools-chain uninstall maj-stacks.toml                  # retire les unités de la chaîne
```

| Élément | Comportement |
|---|---|
| Étape « rien à faire » | `nothing_to_do = true` : l'unité porte sa vérification en `ExecCondition=` ; la suite est sautée sans alerte (voir la convention ci-dessous) |
| Échec d'étape | `policy = "continue"` poursuit, `"stop"` saute la suite ; une notification en fin de run |
| Succès | `notify_success = true` : une seule notification (priorité Gotify 5, texte sans extrait de journal) quand toutes les étapes ont réussi ; ni échec ni étape « rien à faire » ne la déclenche ; faux par défaut |
| Double exécution | le déclencheur saute et notifie si la chaîne tourne encore |
| Jeton Gotify | lu par son nom dans l'environnement (`environment_file`), jamais dans le TOML, l'argv ni les unités |
| Installation | refusée si une étape n'est pas `oneshot`, ou si une étape `nothing_to_do` n'a pas de ligne `ExecCondition=` (ou la porte avec `-`, `ignore_errors=yes`) ; SSH × scope user refusé |
| Timers individuels | désactivés ; supprimés seulement sous le dossier admin, non restaurés à la désinstallation |
| API | `Chain`, `ChainStep`, `GotifyChannel`, `DesktopChannel`, `load_chain`, `ChainInstaller` |

**Convention `ExecCondition=`** (étape marquée `nothing_to_do = true`) : le code de sortie
de la condition décide. `0` : il y a quelque chose à faire, l'étape s'exécute ;
`1` à `254` : rien à faire, l'étape est sautée par systemd et la chaîne s'arrête sans
alerte (code 0) ; `255` : échec de la vérification, étape en échec et notification. Un saut
par `Condition*=` compte comme un succès. Le runtime lit la fin du job dans le journal
(filtre sur des champs de confiance : `_PID=1` en scope système, `_UID` en scope user) ;
journal illisible ou délai de 4,5 s (10 lectures) dépassé : échec notifié, jamais un « rien à faire »
silencieux. Une étape non marquée n'est pas lue dans le journal : si son `ExecCondition=`
saute malgré tout, l'étape compte comme un succès et la suite est lancée. `nothing_exit` n'existe
plus : la clé est refusée comme toute clé inconnue.

```bash
linuxtools-chain --help          # install | uninstall
linuxtools-chain install --help  # toml, --host, --user, --ssh-option, --dry-run
```

---

## 🔓 Module `keepass`

Lecture et écriture des bases KeePass **KDBX 4** (licence MIT, écrit depuis la
spécification du format, sans reprise de code tiers).

```bash
pip install 'linuxtools[keepass]'   # pycryptodomex + argon2-cffi
```

Importer `linuxtools.keepass` sans l'extra lève `ModuleNotFoundError` avec cette
commande d'installation.

**Périmètre** : AES-256 et ChaCha20 ; AES-KDF, Argon2d et Argon2id ; mot de passe
et/ou fichier-clé. KDBX 3 et Twofish sont refusés (`UnsupportedFormatError`). Les
paramètres KDF hostiles sont refusés avant toute dérivation (Argon2 : 10 000 passes,
4 Gio, 256 voies ; AES-KDF : 10^9 tours).

**Utilisation** :

```python
from pathlib import Path
from linuxtools.keepass import Database

base = Database.create(password="secret", name="Ma base")
site = base.root.add_group("Web").add_entry(
    "exemple", username="alice", password="x", custom={"service": "api"}
)   # `custom` : champs personnalisés posés à la création (0 version d'historique)
site.set_custom_property("api", "jeton", protect=True)
base.save(Path("base.kdbx"))        # atomique, mode conservé (sinon 0600)

base = Database.open(Path("base.kdbx"), password="secret")
trouvees = base.root.find_entries(title="exemple")   # égalité ou re.Pattern, sans XPath

trouvees[0].update(password="y")        # une mutation = une version d'historique
base.deref("{REF:P@T:exemple}")         # résout une référence : mot de passe de « exemple »
base.name = "Autre nom"                 # métadonnées : name, description, recycle_bin_enabled
trouvees[0].update(attachments={"cle.txt": b"..."})  # pièce jointe créée ou remplacée
trouvees[0].attachments                 # {"cle.txt": b"..."} (octets exacts)
trouvees[0].delete_attachment("cle.txt")  # KeyError si absente
trouvees[0].trash()                     # vers la corbeille (créée à la demande)
```

API publique : `Database` (`create`, `open`, `from_bytes`, `to_bytes`, `save`, `root`,
`recycle_bin`, `empty_recycle_bin`, `deref`, `name`, `description`,
`recycle_bin_enabled`, `cipher` et `kdf` en lecture seule), `Group`, `Entry`,
`AutoType`, `Cipher`, `KdfAlgorithm`, `KdfSettings`, les `TypedDict` des signatures
(`CreateOptions`, `EntryFields`, `EntryUpdate`, `EntryCriteria`, `GroupFields`,
`GroupUpdate`, `GroupCriteria`) et les exceptions `KeePassError`, `CredentialsError`, `CorruptedDatabaseError`,
`UnsupportedFormatError`. Tout texte écrit doit respecter XML 1.0 : sinon `ValueError`
(sans la valeur) et la base d'origine reste intacte. `tags` et `group_at` attendent une
collection, pas une `str` (`TypeError`). Une vue détachée par `delete()` lève `ValueError`.
`trash()` d'un nœud déjà dans la corbeille lève `ValueError`, comme un tag bordé d'espaces
ou un booléen mal typé (icône, `AutoType.enabled`, `recycle_bin_enabled`).
Interopérabilité vérifiée avec `keepassxc-cli` (`tests/integration/`).
Acceptation A-11 (relecture et réécriture sans perte de **copies** de vos bases réelles) :
`tests/integration/test_keepass_acceptation.py`, **à lancer à la main** avant publication
(mode d'emploi en tête du fichier) ; elle n'a pas encore été exécutée.

**Limites** :

- KDBX 4 seulement.
- `save()` ne conserve pas le propriétaire ni le groupe du fichier remplacé.
- `deref` cherche aussi dans la corbeille (comme KeePassXC) ; une référence non résolue
  reste telle quelle. Travail borné : 1000 résolutions par appel, sortie d'au plus 1 Mio,
  au-delà la référence en cours est laissée telle quelle.
- `HistoryMaxItems` borne l'historique, `HistoryMaxSize` n'est pas appliqué ; chiffrement
  et KDF sont fixés à la création.
- Argon2id et le fichier-clé XML v2 ne sont prouvés que par aller-retour interne
  (aucune base de référence produite par KeePassXC).
- Pièces jointes : à l'écriture, le nom est contrôlé comme une clé `custom` — vide,
  réservé (`Title`, `UserName`, `Password`, `URL`, `Notes`) ou hors XML 1.0 →
  `ValueError` ; une pièce de ce nom créée par KeePassXC reste lisible et supprimable.
  Le contenu doit être en `bytes` (`TypeError` sinon). Une référence au pool absente,
  invalide ou hors du pool lève `CorruptedDatabaseError`, de même qu'un `<Value>`
  portant son contenu en ligne (sans `Ref`) : valide en KDBX mais non produit par
  KeePassXC, il n'est pas pris en charge. Un binaire remplacé ou supprimé reste dans
  le fichier (historique, pas de ramasse-miettes) jusqu'à une sauvegarde par KeePassXC.
- Fixtures et couverture : `tests/fixtures/keepass/README.md`.

---

## 🔏 Module `keepassxc`

Coffre de secrets pour les **scripts** : inscrire un jeton, le remplacer, puis le
restituer à une commande sans qu'il apparaisse à l'écran, dans un journal ou dans `ps`.
Le module travaille sur une base KeePassXC **dédiée aux scripts**, jamais sur votre
base personnelle : toute base dont la description ne contient pas le mot
`linuxtools-keepassxc:scripts` est refusée avant la moindre recherche ou écriture.

Commande `linuxtools-keepassxc` (voir *Commandes en ligne*), équivalente à
`python -m linuxtools.keepassxc`.

### Prérequis

```bash
pip install 'linuxtools[keepass]'    # même extra que le module keepass
sudo dnf install wl-clipboard        # seulement pour `clip` (Wayland)
```

Chaque appel relit la base (aucun état gardé). Le fichier-clé et le fichier de mot de
passe sont lus sans suivre de lien symbolique et doivent appartenir à l'utilisateur, en
mode `0600` ; leur contenu n'apparaît dans aucun message.

### Configuration

Fichier `~/.config/keepassxc-tools/keepassxc.toml` (`$XDG_CONFIG_HOME` respecté, pas de
cascade `/etc`). Schéma fermé : une clé inconnue est refusée. Absent, le message d'erreur
cite le chemin de l'exemple empaqueté `keepassxc.example.toml` :

```toml
# Chemins absolus ; « ~ » accepté. Jamais le mot de passe lui-même.
database = "~/secrets/scripts.kdbx"

# Au moins un de key_file et password_file (les deux sont permis).
key_file      = "~/secrets/scripts.keyx"
# password_file = "~/secrets/scripts.pass"   # une ligne, mode 0600

# Durée avant effacement du presse-papiers, en secondes (1 à 300).
clipboard_delay = 10
```

Sans `password_file`, le mot de passe de la base est demandé par `getpass` si stdin est
un terminal (saisie vide : fichier-clé seul). Quand stdin porte le secret (`add`,
`update` alimentés par un tube), rien n'est demandé : prévoir `password_file` ou une
base à fichier-clé seul.

### Créer la base

```bash
linuxtools-keepassxc init   # écrit le chemin de la base sur stdout
linuxtools-keepassxc init --generate-key-file --generate-password
```

`init` (ou `KeePassXC.create(config, logger=None, *, password=None,
generate_key_file=False, generate_password=False)`) crée une base vide nommée
« Scripts », marqueur posé, en `0600`, avec les identifiants de la configuration.
Sans option, aucun secret n'est généré : les fichiers `key_file` et `password_file`
doivent exister (au terminal, mot de passe demandé deux fois).

- `--generate-key-file` crée `key_file` : 32 octets aléatoires, en `0600`.
- `--generate-password` crée `password_file` : 32 caractères aléatoires et un saut de
  ligne, en `0600` ; plus aucune saisie au terminal.
- Les deux se combinent. Le fichier à générer doit être déclaré dans la configuration
  (son dossier doit exister) et ne doit pas exister : il n'est **jamais écrasé** (fichier,
  lien, lien cassé). `stdout` reste le chemin de la base ; un rappel de sauvegarde sort
  sur `stderr`, sans aucun secret.
- Si la création de la base échoue ensuite, les fichiers générés par cet appel sont
  retirés ; un fichier préexistant n'est jamais supprimé. Après une coupure brutale
  (`SIGKILL`, courant), un fichier orphelin peut subsister : `init` refuse de l'écraser,
  le supprimer à la main.
- Si `init` échoue après la création de la base (erreur d'E/S au `fsync` du dossier), la
  base et les fichiers générés sont conservés et valides : vérifier leur présence avant de
  relancer ; la relance est refusée (« existe déjà »).
- Un signal reçu à l'instant précis du lien peut laisser une base sans ses fichiers
  générés : supprimer la base, puis relancer `init`.

> ⚠️ **Le fichier-clé généré est irremplaçable** : sans lui, la base est perdue.
> Sauvegardez-le hors du nœud (`init` ne le copie ni ne l'affiche).

Refus : chemin existant (fichier, lien, lien cassé : jamais écrasé), dossier parent
absent (jamais créé), système de fichiers sans liens physiques (vfat, certains FUSE).
Pour une base existante, poser le marqueur dans sa description depuis KeePassXC.

`add` ne crée jamais de dossier : le créer d'abord par `mkdir` (niveaux intermédiaires
compris, une seule écriture, sans effet si tout existe). Les noms sont sensibles à la
casse (`Infra` et `infra` sont deux dossiers) et le module ne sait pas supprimer ni
renommer un dossier (pas de `rmdir`) : vérifier le nom avant de créer.

### API

Le paquet n'exporte rien : importer depuis ses sous-modules.

```python
from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import load_config
from linuxtools.keepassxc.models import EntryQuery, NewEntry
from linuxtools.logging import StderrLogger

# Logger par défaut : ConsoleLogger, sur stdout ; StderrLogger garde stdout libre.
client = KeePassXC(load_config(), StderrLogger())   # password=… si pas de password_file

# Dossier (et niveaux intermédiaires) : True si créé, False si tout existait.
client.mkdir(("Infra",))

# Inscription : dossier existant, libellé neuf (EntryExistsError sinon).
# secret=None : 32 caractères générés (length dans [16, 256]).
client.add(NewEntry(folder=("Infra",), label="forgejo", username="ci",
                    attributes={"tag": "ci"}))

requete = EntryQuery(word="forgejo")         # mot entier du titre, sans casse
requete = EntryQuery(attributes={"tag": "ci"})   # ou attributs, égalité exacte

code = client.pipe_secret(requete, ["systemd-creds", "encrypt", "--user",
                                    "--name=forgejo", "-", "forgejo.cred"])
client.copy_to_clipboard(requete, delay=20)  # wl-copy, effacé après 20 s
client.update_secret(requete, nouveau_jeton) # nouveau_jeton : str de l'appelant
secret = client.get_secret(requete)          # str en mémoire : voir plus bas
```

| Méthode | Effet |
|---|---|
| `add(entry)` | Inscrit une entrée ; n'écrase jamais (`EntryExistsError`), refuse un dossier absent, ambigu ou dans la corbeille |
| `mkdir(folder)` | Crée un dossier (`tuple` de noms, jamais `str`) et ses niveaux absents en une écriture ; idempotent (`True` si créé, `False` si présent) ; refuse chemin vide, nom invalide, niveau ambigu, corbeille |
| `update_secret(query, secret)` | Remplace le mot de passe seul (titre, utilisateur, attributs inchangés) ; secret vide : `ValueError` |
| `get_secret(query)` | Rend le mot de passe ; secret vide : `KeePassXCError` |
| `list_attributes(attributes)` | Rend les `EntryView` (libellé, attributs non protégés) des entrées qui portent tous ces attributs, triées, corbeille exclue ; critère vide ou nom invalide : `ValueError` |
| `update_attributes(query, attributes, *, expected=None)` | Écrit des attributs, les autres restent ; refuse le préfixe `linuxtools:`, un attribut protégé (`KeePassXCError`) et, avec `expected` (les `EntryView.attributes` lus), une entrée changée depuis (`DatabaseChangedError`) |
| `copy_to_clipboard(query, delay=None, *, waiting=None)` | Copie, attend `delay` s (défaut `clipboard_delay`), efface |
| `pipe_secret(query, command)` | Écrit le secret sur le stdin de `command` (liste, jamais `str`) ; rend son code, 127 si introuvable |
| `ssh_add(query, *, lifetime=None)` | Restitue la clé SSH de l'entrée à l'agent par `ssh-add -`, en mode champ ou pièce jointe (voir *Clé SSH*) ; rend son code, 127 si introuvable |
| `KeePassXC.create(config, …, generate_key_file=, generate_password=)` | Crée la base dédiée, et au besoin son fichier-clé et son mot de passe (voir ci-dessus) |

Fonction du même module : `ssh_key_attachments(path)` rend les pièces jointes d'une clé
SSH au format de l'agent de KeePassXC, à passer à `NewEntry(attachments=…)` (voir *Clé
SSH*). `NewEntry.attachments` (nom → octets) est exclu du `repr`.

La requête désigne **une seule** entrée, corbeille exclue : aucune correspondance lève
`EntryNotFoundError`, plusieurs lèvent `AmbiguousEntryError` (chemins dans `.paths`).
Une écriture refuse un fichier modifié depuis sa lecture (`DatabaseChangedError`). Toutes
les exceptions dérivent de `KeePassXCError` (`ApplicationError`) ; des identifiants faux
lèvent `CredentialsError` du module `keepass`.

### CLI

```bash
linuxtools-keepassxc init
linuxtools-keepassxc mkdir Infra/CI                              # crée aussi Infra ; code 0 si présent
linuxtools-keepassxc add Infra/forgejo --user ci --attr tag=ci   # secret : stdin ou getpass
linuxtools-keepassxc add Infra/sauvegarde --user borg --generate --length 40
linuxtools-keepassxc update forgejo                             # nouveau secret : stdin ou getpass
linuxtools-keepassxc clip --delay 20 forgejo
linuxtools-keepassxc pipe forgejo tag=ci -- COMMANDE ARG…
linuxtools-keepassxc add Infra/deploy --user fred --attach-key id_deploy  # phrase : stdin ou getpass
linuxtools-keepassxc ssh-add --lifetime 3600 deploy
```

Une requête CLI est un mot au plus, plus des `NOM=VALEUR` (attributs). Le secret n'est
**jamais** une option : il est lu sur stdin (fin de ligne retirée), ou par `getpass` si
stdin est un terminal. Aucune sous-commande n'écrit de secret sur stdout ; le journal va
sur stderr.

| Code | Signification |
|---|---|
| 0 | Succès |
| 1 | Erreur : configuration, base, identifiants, entrée absente ou ambiguë, dossier absent, ambigu ou dans la corbeille, `wl-copy` en échec, fichier `--attach-key` refusé, entrée refusée par la sous-commande `ssh-add` (marqueur, en-tête, plus d'une pièce jointe), aide askpass absente, phrase de plus de 1023 octets |
| 2 | Usage : arguments, dossier de `mkdir` vide ou à nom vide (`A//B`, `A/`) ou contenant `"`, requête de plus d'un mot, secret vide ou non UTF-8, délai ou longueur hors borne, `--lifetime` < 1 |
| code de la commande | `pipe`, `ssh-add` (127 : commande introuvable) |
| 130 / 129 / 143 | `clip` interrompu par SIGINT / SIGHUP / SIGTERM (128 + numéro ; le premier signal reçu fixe le code), presse-papiers effacé |

### Restituer un secret

Un secret ne doit passer que par des canaux que seul son destinataire lit. D'où l'ordre
de préférence : **`pipe` (stdin d'une commande) d'abord**, `clip` pour une saisie à la
main, `get_secret` pour un code Python qui le consomme aussitôt.

**Pourquoi jamais stdout, une variable d'environnement ou argv** :

- **stdout** finit dans l'historique du terminal, une redirection, un journal de CI ou
  un `| tee` oublié ;
- **une variable d'environnement** se lit dans `/proc/<pid>/environ` (même utilisateur,
  root) et passe à **tous** les processus fils ;
- **argv** est visible de **tous** les utilisateurs (`ps`, `/proc/<pid>/cmdline`) et
  reste dans l'historique du shell.

#### `pipe` : vers un outil de chiffrement (recommandé)

`pipe REQUÊTE… -- COMMANDE…` lance la commande sans shell et écrit le secret sur son
stdin, en octets UTF-8, sans fin de ligne ajoutée. Ni argv, ni environnement, ni fichier
temporaire ; stdout et stderr de la commande restent ceux du terminal. Le code de sortie
est celui de la commande.

```bash
# systemd-creds : chiffre pour une unité utilisateur (« - » = lire stdin)
linuxtools-keepassxc pipe forgejo -- \
    systemd-creds encrypt --user --name=forgejo - forgejo.cred
# Unité système : « sudo systemd-creds encrypt --name=forgejo - /etc/credstore.encrypted/forgejo.cred »
# (sudo demande son mot de passe sur le terminal, pas sur stdin ; variante non exécutée ici).

# age : sans fichier d'entrée, age chiffre son stdin.
# Syntaxe non vérifiée (age absent du poste de rédaction) : contrôler avec `age --help`.
linuxtools-keepassxc pipe forgejo -- \
    age -r age1exempledestinataire -o forgejo.age

# sops : un secret brut n'est pas un document YAML/JSON, d'où le type binary.
# Syntaxe non vérifiée (sops absent du poste de rédaction) : contrôler avec
# `sops encrypt --help` de votre version (sous-commande `encrypt` : sops >= 3.9).
linuxtools-keepassxc pipe forgejo -- \
    sops encrypt --input-type binary --output-type binary \
    --age age1exempledestinataire --output forgejo.enc /dev/stdin
```

Le fichier `.cred` se relit ensuite côté service par `LoadCredentialEncrypted=` et
`SystemdCredentialProvider` (module `credentials`).

#### `clip` : presse-papiers, pour une saisie à la main

`clip` copie le secret par `wl-copy --sensitive` (indice pour les gestionnaires
d'historique du presse-papiers), attend `--delay` secondes (défaut `clipboard_delay`,
1 à 300), puis efface **seulement si le presse-papiers contient encore le secret** (ou
s'il est illisible) : un texte ou une image copiés entre-temps restent en place.
Ctrl-C, la fermeture du terminal (SIGHUP) ou SIGTERM interrompent l'attente, effacent,
puis rendent 130, 129 ou 143 ; reçus pendant la lecture de la base, rien n'est copié.
Wayland seul.

#### `get_secret` : en Python

`get_secret` rend une `str` : elle reste en mémoire tant que l'objet vit, et l'appelant
répond de ne la journaliser, ni l'afficher, ni la passer en argv ou en environnement.
Pour la confier à un programme, préférer `pipe_secret`.

#### Rotation d'un jeton

`add` inscrit le jeton neuf (refuse un libellé existant) ; `update` remplace celui d'une
entrée existante en gardant l'ancien dans l'historique. Le nouveau jeton arrive sur
stdin, jamais en option :

```bash
# « emettre-jeton » : la commande de l'appelant qui produit le jeton sur stdout
emettre-jeton | linuxtools-keepassxc update forgejo
linuxtools-keepassxc update forgejo   # au terminal : saisie par getpass
```

`printf 'jeton' | …` met le jeton dans l'historique du shell : à éviter.

#### Clé SSH : stocker et restituer à l'agent

Une clé privée SSH (OpenSSH ou PEM) se stocke de deux façons, toujours dans une entrée
marquée `linuxtools:kind=ssh-key` (constantes `SSH_KEY_ATTRIBUTE`, `SSH_KEY_KIND` de
`linuxtools.keepassxc.client`) ; `ssh-add` refuse toute entrée sans ce marqueur.

**Mode champ** : la clé (texte multiligne) est le mot de passe de l'entrée ; la clé
publique peut aller dans un attribut. `getpass` ne lit qu'une ligne : la clé arrive par
redirection de stdin.

```bash
linuxtools-keepassxc add Infra/deploy --user fred \
    --attr linuxtools:kind=ssh-key --attr "ssh_public_key=$(cat id_deploy.pub)" \
    < id_deploy
linuxtools-keepassxc update deploy < id_deploy_neuve   # rotation, ancienne en historique
```

**Mode pièce jointe** (convention de l'agent SSH de KeePassXC) : la clé est jointe à
l'entrée avec des réglages `KeeAgent.settings`, le mot de passe est sa phrase secrète.

```bash
linuxtools-keepassxc add Infra/deploy --user fred --attach-key ~/cles/id_deploy
# phrase lue sur stdin (fin de ligne retirée), ou par getpass au terminal
linuxtools-keepassxc add Infra/outil --user fred --attach-key ~/cles/id_outil --generate
# clé sans phrase : --generate remplit le mot de passe, ssh-add ne le demande pas
```

`--attach-key CHEMIN` lit le fichier sans suivre de lien (propriétaire = utilisateur,
mode `0600`, fichier régulier), exige un en-tête de clé privée et refuse un fichier
nommé `KeeAgent.settings`, **avant** de lire la phrase ; le marqueur est posé d'office. En
Python, `ssh_key_attachments(path)` rend `{path.name: clé, "KeeAgent.settings": XML}` :

```python
from pathlib import Path
from linuxtools.keepassxc.client import SSH_KEY_ATTRIBUTE, SSH_KEY_KIND, ssh_key_attachments

client.add(NewEntry(folder=("Infra",), label="deploy", username="fred",
                    attributes={SSH_KEY_ATTRIBUTE: SSH_KEY_KIND},
                    secret=phrase,   # str de l'appelant ; None : générée
                    attachments=ssh_key_attachments(Path("/home/fred/cles/id_deploy"))))
```

Les réglages écrits proposent la clé à l'agent de KeePassXC sur demande seulement
(`AllowUseOfSshKey=true`, `AddAtDatabaseOpen=false`, `RemoveAtDatabaseClose=true`,
pièce jointe sans fichier temporaire).

**Restituer** : `ssh-add [--lifetime N] REQUÊTE…` (ou `KeePassXC.ssh_add(query, *,
lifetime=None)`) lance `ssh-add [-t N] -` sans shell, vers l'agent de
`$SSH_AUTH_SOCK`, et écrit la clé sur son stdin, terminée par un seul saut de ligne
(exigé par `ssh-add` pour une clé OpenSSH) : ni argv, ni environnement, ni fichier
temporaire. `--lifetime` : entier ≥ 1 ; à défaut, la durée de l'agent.

```bash
linuxtools-keepassxc ssh-add --lifetime 3600 deploy
```

- Le mode se lit dans l'entrée : aucune pièce jointe hors `KeeAgent.settings` → mode
  champ ; une → mode pièce jointe (cette pièce est la clé, le mot de passe sa phrase).
- Refus sans rien lancer (code 1, message constant, sans contenu) : marqueur absent,
  plus d'une pièce jointe hors `KeeAgent.settings`, ou clé qui ne commence pas par un
  en-tête `-----BEGIN … PRIVATE KEY-----` suivi d'un saut de ligne (clé publique,
  certificat, `.ppk`, clé en fins de ligne CRLF, contenu vide…).
- Mode champ : une clé chiffrée fait demander sa phrase par `ssh-add` lui-même
  (terminal ou `SSH_ASKPASS`) ; elle ne passe jamais par linuxtools.
- Mode pièce jointe : la phrase est fournie à `ssh-add` par `SSH_ASKPASS_REQUIRE=force`
  et l'aide `linuxtools-keepassxc-askpass`. La phrase est écrite dans un tube, fermé en
  écriture avant le lancement et hérité par `ssh-add` seul (`pass_fds`) ; l'aide la
  recopie sur sa sortie, lue par `ssh-add`. L'environnement ne porte que le chemin de
  l'aide (`SSH_ASKPASS`) et le numéro du descripteur (`LINUXTOOLS_ASKPASS_FD`), jamais
  la phrase. OpenSSH lit au plus 1023 octets de la sortie de l'aide : une phrase plus
  longue (`ASKPASS_MAX_BYTES`) est refusée avant le lancement plutôt que tronquée.
  L'aide est cherchée dans le dossier des scripts de l'interpréteur qui exécute
  linuxtools (`bin/` du venv ou de l'outil `uv tool`) ; absente ou non exécutable :
  refus sans rien lancer. Lancée sans descripteur valide, elle écrit une ligne sur
  stderr et rend 1.

`get_secret`, `pipe` et `clip` rendent le mot de passe tel que stocké : la clé en mode
champ (la CLI retire la fin de ligne finale de stdin), **la phrase** en mode pièce
jointe.

Côté module `keepass`, les pièces jointes se lisent et s'écrivent par
`Entry.attachments`, `update(attachments=…)`, `add_entry(…, attachments=…)` et
`Entry.delete_attachment(name)` (voir *Module keepass*).

#### Limites

- **SIGKILL pendant `clip`** : rien ne peut effacer, le secret reste au presse-papiers.
- **Fenêtre entre lecture et `wl-copy`** : un signal reçu juste après la lecture de la
  base est seulement noté ; la copie a lieu, puis l'effacement est immédiat. Pendant la
  dérivation de clé (Argon2, en C), le signal n'est traité qu'à son retour.
- **`wl-copy` hérité** : il reste en arrière-plan pour servir le presse-papiers, dans son
  propre groupe de processus (Ctrl-C ne le tue pas) ; la CLI ne modifie jamais le masque
  de signaux, qu'il hériterait. `clip` hors du thread principal rend 2.
- **Pièces jointes** : seul `add --attach-key` (ou `NewEntry.attachments`) en écrit ;
  la CLI ne joint pas d'autre fichier. Une entrée en mode champ à laquelle on joint un
  fichier quelconque (depuis KeePassXC par exemple) bascule en mode pièce jointe :
  `ssh-add` la refuse alors (fichier qui n'est pas une clé privée, ou plus d'une pièce
  hors `KeeAgent.settings`).
- **Rotation d'une clé jointe** : hors périmètre de la CLI (`update` ne remplace que le
  mot de passe, c'est-à-dire la phrase) ; remplacer la pièce jointe depuis KeePassXC ou
  par le module `keepass`.
- **`<Value>` en ligne** : une pièce jointe dont le contenu est écrit dans l'entrée
  (sans référence au pool, non produit par KeePassXC) n'est pas prise en charge
  (`CorruptedDatabaseError`, voir *Module keepass*).
- **Agent SSH de KeePassXC** : la reconnaissance de la clé jointe par KeePassXC
  graphique, avec `AddAtDatabaseOpen=false` et `RemoveAtDatabaseClose=true`
  (acceptation A-27), est à valider à la main sur une copie de la base ; elle n'a pas
  encore été exécutée.
- La CLI retire la fin de ligne finale de stdin.
- Interopérabilité : bases créées par `KeePassXC.create` relues et réécrites par
  `keepassxc-cli` (`tests/integration/`).

---

## 🗝️ Module `gpgkeys`

Clés GPG avec une clé maître gardée hors ligne. **État actuel : seul l'import des
sous-clés sur le poste est livré.** La création de la clé et des coffres depuis une
session live n'a pas encore de commande.

### Prérequis

`/usr/bin/gpg`, `/usr/bin/gpgconf`, `/usr/bin/keepassxc-cli` (2.7 ou plus) et un
`XDG_RUNTIME_DIR` en tmpfs. La phrase de passe est saisie dans la fenêtre de GnuPG :
l'outil ne la reçoit jamais.

### Coffres attendus

Un coffre KeePass dédié par type, sur une clé USB chiffrée, avec une seule entrée nommée
d'après l'empreinte complète.

| Fichier | Pièces jointes |
|---|---|
| `gpg-<empreinte>-sous-cles.kdbx` | `secret_subkeys.asc`, `public_key.asc` |
| `gpg-<empreinte>-maitre.kdbx` | `secret_key.asc`, `secret_key.gpg`, `public_key.asc`, `revocation.rev` |

Le mot de passe du coffre est différent de la phrase de passe de la clé. Le noter hors
des clés USB qui portent les coffres : sans lui, la sauvegarde est perdue.

### Importer les sous-clés

```bash
linuxtools-gpgkeys import /run/media/$USER/<clé>/gpg-<empreinte>-sous-cles.kdbx --dry-run
linuxtools-gpgkeys import /run/media/$USER/<clé>/gpg-<empreinte>-sous-cles.kdbx
```

Le coffre est contrôlé avant tout import : un coffre qui porte la clé maître est refusé,
comme un trousseau qui l'a déjà. Après confirmation : import, confiance ultime, contrôle
(`sec#`), preuve de signature et de chiffrement, puis proposition de `gpg.conf` (un
fichier présent n'est jamais modifié). Le trousseau est `$GNUPGHOME`, sinon `~/.gnupg`.
Codes de retour : 0 succès, 1 refus ou échec, 2 usage.

La simulation lit et inspecte le coffre (le mot de passe est demandé) sans rien écrire
dans le trousseau. Relancer un import interrompu est sans danger.

### Restaurer la clé maître

À faire hors ligne, dans une session live, dans un dossier en mémoire. Ne jamais sortir
ces pièces sur un disque.

```bash
umask 077
export GNUPGHOME="$(mktemp -d -p "$XDG_RUNTIME_DIR")"
COFFRE=/run/media/$USER/<clé>/gpg-<empreinte>-maitre.kdbx
keepassxc-cli attachment-export "$COFFRE" <empreinte> secret_key.asc "$GNUPGHOME/secret_key.asc"
gpg --import "$GNUPGHOME/secret_key.asc"
```

Pour révoquer la clé, sortir `revocation.rev` de la même façon. GnuPG le protège par un
`:` devant `-----BEGIN`, à retirer à l'import :

```bash
sed 's/^:-----BEGIN/-----BEGIN/' "$GNUPGHOME/revocation.rev" | gpg --import
```

La révocation est définitive une fois la clé publique diffusée.

---

## 🪪 Module `pki`

Dit si un certificat est le bon (nom, autorité, usage, dates) et dépose une clé avec son
certificat sans jamais laisser une paire dépareillée. Obtient et renouvelle un certificat
auprès d'une CA privée `step-ca`, par deux commandes (`enroll`, `renew`) ou depuis Python.
Exige l'extra `pki`, `/usr/bin/openssl` pour interroger un service, et `step`
pour parler à la CA seulement.

### En ligne de commande

```bash
# Certificat servi par un service, signé par une autorité publique
linuxtools-pki check --connect git.exemple.fr:443 --name git.exemple.fr --usage server --public

# Certificat client dans un fichier, signé par la CA privée
linuxtools-pki check --file npm.pem --name npm --usage client --root racine.crt
```

Un refus donne toutes ses causes :

```
refusé : mauvais nom (attendu : autre.exemple.fr ; trouvé : *.exemple.fr, exemple.fr)
```

Codes de retour de `check` : 0 accepté, 1 refusé ou contrôle impossible, 2 usage.

### Enrôler et renouveler un composant

Chaque composant a son fichier TOML :

```toml
name = "npm"                          # nom certifié
pem = "/etc/npm-client/npm.pem"       # clé et chaîne, dans un seul fichier
owner = "root"                        # compte qui lit ce fichier
ca_url = "https://ca.exemple.fr"
root = "/etc/npm-client/racine.crt"   # racine de la CA

# Facultatif (valeurs par défaut, sauf « reload », vide)
duration = "168h"                     # durée demandée à l'enrôlement, 1h à 9999h
renew_after = 0.5                     # part de la durée écoulée avant de renouveler
reload = ["/usr/bin/systemctl", "reload", "npm"]
step = "/usr/bin/step"
```

```bash
# Premier certificat : jeton lu dans un fichier, ou sur l'entrée standard avec « - »
linuxtools-pki enroll /etc/npm-client/pki.toml --token-file /root/jeton
# Renouvellement, à lancer régulièrement : n'agit que dans la marge
linuxtools-pki renew /etc/npm-client/pki.toml
```

| Code | `enroll` et `renew` |
|---|---|
| 0 | paire déposée, rien à faire ou simulation réussie |
| 1 | échec, rechargement échoué, configuration ou jeton refusé |
| 2 | mauvais usage, dont un jeton donné en argument |
| 3 | paire en place absente ou refusée : `enroll --replace` |

- **Alerte** : surveiller **tout code non nul**, pas seulement 1 et 3.
- **Jeton** : jamais en argument. Un argument qui en contient un est refusé sans être recopié.
  Son fichier est en `0600` et appartient au compte qui lance la commande.
- **`enroll`** refuse d'écraser une paire sans `--replace`. Si le certificat est refusé ou le
  dépôt échoue après l'émission, le jeton est consommé : en créer un autre.
- **`renew`** garde la durée du certificat en place : après un changement de `duration`,
  refaire `enroll --replace`. Un certificat reçu avec la même clé publique, ou expirant avant
  celui en place, est refusé : la paire reste.
- **Maximum de la CA** : l'abaisser ne raccourcit pas les certificats que `renew` obtient ;
  il faut baisser `duration`, puis lancer `enroll --replace`.
- **`--dry-run`** contrôle et interroge la CA sans rien demander ni écrire ; le jeton reste
  utilisable.
- **Rechargement** : la commande (chemin absolu, sans shell) doit rendre la main sous 30 s.
  Une réussite est notée dans `.<nom du fichier>.reloaded`, à côté de la paire ; tant qu'elle
  ne l'est pas, `renew` la relance. Elle doit donc pouvoir être rejouée sans dommage. Le début
  de sa sortie d'erreur est journalisé : elle ne doit pas y écrire de secret.
- **Fichiers** : le TOML et la racine appartiennent à root ou au compte courant, sans écriture
  pour les autres, dossiers parents compris.

### Si une clé est compromise

La révocation n'est pas utilisée : c'est le **provisionneur** qui a émis le certificat
qu'on retire.

1. Chez la CA : retirer ce provisionneur, en créer un autre, recharger `step-ca`. Tout
   renouvellement d'un certificat qu'il a émis est alors refusé, voleur compris.
2. Sur chaque composant qu'il servait : créer un jeton avec le nouveau provisionneur,
   puis `linuxtools-pki enroll /etc/npm-client/pki.toml --token-file /root/jeton --replace`.

Le certificat volé reste accepté **jusqu'à son expiration** : 7 jours au plus avec une
durée maximale de `168h` sur la CA.

### Depuis Python

Préférer `enroll` et `renew`, qui contrôlent la clé et la durée avant de déposer :

```python
from pathlib import Path

from linuxtools.commands import LinuxCommandExecutor
from linuxtools.logging import StderrLogger
from linuxtools.pki import Token, enroll, load_config, renew

config = load_config(Path("/etc/npm-client/pki.toml"))
executor = LinuxCommandExecutor()

# Premier certificat ; « replace=True » pour remplacer la paire en place
token = Token.load(Path("/root/jeton"), config.name)
outcome = enroll(config, token, executor, StderrLogger())

# Ensuite, régulièrement
outcome = renew(config, executor, StderrLogger())
if not outcome:  # « outcome.status » dit l'issue, « outcome.message » la cause
    raise SystemExit(1)
```

Un exécuteur en simulation (`dry_run=True`) exige aussi `dry_run=True` à `enroll` et `renew`.

Contrôler un certificat :

```python
from pathlib import Path

from linuxtools.commands import LinuxCommandExecutor
from linuxtools.pki import Authority, Expected, Usage, check, fetch_presented

pem = fetch_presented(
    "192.168.1.10", 443, server_name="git.exemple.fr", executor=LinuxCommandExecutor()
)
verdict = check(pem, Expected("git.exemple.fr", Usage.SERVER, Authority.public()))
if not verdict:
    for refusal in verdict.refusals:
        print(refusal.cause, refusal.expected, refusal.found)

# CA privée, désignée par sa racine
expected = Expected("npm", Usage.CLIENT, Authority.private(Path("racine.crt")))
verdict = check(Path("npm.pem").read_bytes(), expected)
```

### Règles

- **Serveur** : un nom DNS du certificat couvre le nom attendu ; un joker ne couvre qu'un
  niveau. Le `CN` seul ne suffit pas.
- **Client** : un seul nom, de type DNS, identique au `CN` ; usage client et aucun autre.
- **Autorité** : toujours précisée, publique ou privée, jamais les deux.
- **Service interrogé** : il doit prouver qu'il possède la clé de son certificat, sinon
  rien n'est jugé. `--name` est aussi le nom demandé au service (SNI).

### Limites

- La révocation et l'extension `KeyUsage` du certificat contrôlé ne sont pas vérifiées.
- `--connect` ne prend en charge ni l'échange de clé RSA de TLS 1.2, ni une adresse IPv6
  avec zone (`%eth0`).

### Déposer une clé et son certificat

`Slot` range la clé puis sa chaîne dans **un seul fichier PEM**, remplacé d'un coup : même
après une coupure, il contient l'ancienne paire ou la nouvelle.

```python
from pathlib import Path

from linuxtools.pki import Slot

with Slot.open(Path("/etc/npm-client/npm.pem"), "root") as slot:
    current = slot.read()  # None si l'emplacement est libre
    work = slot.work_dir()  # dossier 0700, retiré à la sortie
    slot.replace(key, chain)  # octets PEM ; fichier en 0600, donné au compte
```

- **Dossier** : il doit exister, et chaque niveau du chemin appartenir à root ou au compte
  courant, sans lien ni écriture pour le groupe ou les autres (parent de root avec le bit
  « sticky » admis, comme `/tmp`). Lancé en root, un dossier du compte du service est refusé.
- **Compte** : seul root peut donner le fichier à un autre compte que le sien.
- **Un dossier par composant** : le verrou porte sur le dossier. S'il est déjà pris,
  `SlotBusyError`, sans attendre.
- **Nom du fichier** : 235 octets au plus.
- `replace` ne vérifie pas que la clé et le certificat vont ensemble : les contrôler avant.
- Ouvrir un emplacement n'écrit rien. Refermé, l'objet refuse tout usage.
- Toute erreur est une `SlotError`. Si le dossier de travail ne peut pas être retiré alors
  qu'une autre erreur est en cours, celle-ci remonte et l'avertissement est dans ses notes
  (`__notes__`) : les afficher, car une clé peut rester dans ce dossier.

### Obtenir et renouveler un certificat

`StepCa` lance `step` et rend une `Pair` (clé et chaîne) **non jugée** : la contrôler
avant de la déposer. La clé est créée sur place.

```python
from datetime import timedelta
from pathlib import Path

from linuxtools.commands import LinuxCommandExecutor
from linuxtools.pki import Authority, Expected, Slot, StepCa, Token, Usage, check

root = Path("/etc/npm-client/racine.crt")
ca = StepCa(
    "https://ca.exemple.fr", root, LinuxCommandExecutor(), step=Path("/usr/bin/step")
)
ca.health()  # la CA répond, et c'est la bonne
token = Token.load(Path("/root/jeton"), "npm")

with Slot.open(Path("/etc/npm-client/npm.pem"), "root") as slot:
    pair = ca.enroll(token, timedelta(hours=168), slot.work_dir())
    # Plus tard : pair = ca.rekey(pair, slot.work_dir()), nouvelle clé comprise
    if check(pair.chain, Expected("npm", Usage.CLIENT, Authority.private(root))):
        slot.replace(pair.key, pair.chain)
```

- **Jeton** : créé sur la CA pour ce seul nom, en minuscules. Son fichier est en `0600` et
  appartient au compte qui lance la commande. Il ne sert qu'une fois, même si la CA refuse.
  Le module ne supprime pas ce fichier.
- **Durée** : 1 s au moins. Au-delà du maximum de la CA (24 h par défaut pour `step-ca`),
  la demande est refusée et le jeton perdu. `rekey` garde la durée du certificat en cours.
- **CA** : `https` seulement. Un jeton prévu pour une autre racine est refusé avant tout
  envoi.
- **`step`** : chemin absolu, sans `=`. Il ne reçoit aucune variable d'environnement
  héritée, et le jeton n'apparaît ni dans ses arguments, ni dans les erreurs.
- **Simulation** : appeler `check_token` et `health`, jamais `enroll`.
- Erreurs : `TokenError` (jeton) et `StepError` (refus, CA injoignable ou muette, `step`
  absent), dérivées de `PkiError`.

---

## 🎯 Exemple Complet

Script de sauvegarde utilisant plusieurs modules ensemble :

```python
#!/usr/bin/env python3
from linuxtools import (
    FileLogger,
    ConfigurationManager,
    LinuxFileBackup,
    SHA256IntegrityChecker,
    UserSystemdExecutor,
    LinuxUserTimerUnitManager,
    LinuxUserServiceUnitManager,
    TimerConfig,
    ServiceConfig
)

# Configuration
DEFAULT_CONFIG = {
    "logging": {"level": "INFO"},
    "profiles": {
        "documents": {
            "source": "~/Documents",
            "destination": "/media/backup/docs"
        }
    }
}

config = ConfigurationManager(
    config_path="~/.config/backup/config.toml",
    default_config=DEFAULT_CONFIG
)

# Initialisation
logger = FileLogger("~/.local/log/backup.log", config=config, console_output=True)
executor = UserSystemdExecutor(logger)

# Créer le service de backup
service_mgr = LinuxUserServiceUnitManager(logger, executor)
service_config = ServiceConfig(
    description="Sauvegarde documents",
    exec_start="/home/user/scripts/backup.sh",
    type="oneshot"
)
service_mgr.install_service_unit_with_name("backup", service_config)

# Créer le timer (tous les jours à 6h)
timer_mgr = LinuxUserTimerUnitManager(logger, executor)
timer_config = TimerConfig(
    description="Timer backup quotidien",
    unit="backup.service",
    on_calendar="*-*-* 06:00:00",
    persistent=True
)
timer_mgr.install_timer_unit(timer_config)
timer_mgr.enable_timer("backup")

logger.log_info("Backup automatique configuré")
```

---

## 🧪 Tests

### Lancer les Tests

```bash
# Afficher les commandes disponibles
make help

# Lancer tous les tests
make test

# Lancer les tests en mode verbose
make test-verbose

# Lancer un test spécifique
pytest tests/test_logging.py::TestFileLogger::test_log_info -v

# Vérifier ruff, le format, bandit et mypy
make lint

# Corriger le style (ruff check --fix) et reformater (ruff format)
make format

# Tout lancer (lint + tests + build)
make all
```

### Tests du module `pki` avec les vrais `step` et `step-ca`

`tests/integration/test_pki_step_ca.py` lance une CA jetable sur `127.0.0.1`. Les outils
(versions et sommes fixées, Linux amd64) se téléchargent hors du dépôt :

```bash
tests/integration/fetch_step.sh ~/.cache/linuxtools-step
LINUXTOOLS_STEP_DIR=~/.cache/linuxtools-step make test-integration
```

Sans la variable, ces tests sont sautés sur le poste et échouent en CI.

### Résumé des Tests

| Module | Tests | Description |
|--------|-------|-------------|
| `test_logging.py` | 8 | FileLogger, UTF-8, configuration |
| `test_filesystem.py` | 22 | CRUD TOCTOU-safe, backup/restore, rejet symlinks (src + dst) |
| `test_config.py` | 24 | Chargement TOML/JSON, profils, fusion, deep_merge, cascade search_paths |
| `test_config_validation.py` | 14 | Validation Pydantic FileConfigLoader, ConfigurationManager.validate() |
| `test_integrity.py` | 27 | Checksums, vérification fichiers/répertoires, verify_or_raise |
| `test_systemd_mount.py` | 48 | Génération .mount/.automount, validation, enable/disable |
| `test_systemd_timer.py` | 23 | TimerConfig, to_unit_file(), list_timers JSON/texte |
| `test_systemd_service.py` | 126 | ServiceConfig, validation type/restart/env, TOCTOU, LSP |
| `test_systemd_executor.py` | 69 | Validation noms d'unités dans SystemdExecutor |
| `test_systemd_validators.py` | 92 | validate_unit_name(), validate_service_name() |
| `test_systemd_scheduled_task.py` | 12 | SystemdScheduledTaskInstaller |
| `test_systemd_config_loaders.py` | 30 | Tous les loaders (TOML/JSON) |
| `test_systemd_unit_porter.py` | 45 | SystemdUnitExporter, SystemdUnitRestorer (parse_ini, to_toml, export, to_ini, restore) |
| `test_dotconf.py` | 20 | Sections INI, validation, lecture/écriture |
| `test_dotconf_line_editor.py` | — | SectionAwareEditor, édition préservant commentaires |
| `test_dotconf_spec.py` | 11 | ConfigBlock, ConfigSpec — dataclasses, champs par défaut, indépendance instances |
| `test_dotconf_toml_spec_loader.py` | 9 | TomlSpecLoader : chargement TOML, résolution `~`/`$VAR`, erreurs |
| `test_dotconf_applier.py` | 16 | ConfigApplier : création, ajout, décommentage, section INI, chmod, idempotence, logger |
| `test_commands.py` | 74 | CommandBuilder, formatters, exécution, streaming, dry-run, root/user |
| `test_scripts.py` | 123 | BashScriptConfig, installation scripts, wrapper templates, TTY detection, TOCTOU, edge cases checker/installer |
| `test_notification.py` | 22 | NotificationConfig, génération bash, validation tous champs |
| `test_notification_models.py` | 20 | Notification, ExecutionReport, step(), format_summary, to_notification |
| `test_notification_chain.py` | 5 | NotifierChain best-effort, send_report |
| `test_notification_notifiers.py` | 21 | DesktopNotifier, GotifyNotifier, SmtpEmailNotifier, JournaldNotifier |
| `test_notification_telegram.py` | 93 | TelegramNotifier : construction, formatage/troncature UTF-16, envoi, isolation par destinataire, anti-fuite du token, NotifierChain |
| `test_validation.py` | 11 | PathChecker, PathCheckerPermission, PathCheckerWorldWritable |
| `test_validation_system.py` | 7 | SystemCommandValidator (validate, missing_commands) |
| `test_validation_group_access.py` | 15 | PathCheckerGroupAccess (groupe, rwx, setgid, messages d'erreur) |
| `test_identity_group.py` | — | LinuxGroupManager, ensure_group (create/correct/skip) |
| `test_identity_user.py` | — | LinuxUserManager, ensure_user, ensure_user_groups |
| `test_cli.py` | 15 | CliCommand (ABC, register, execute, sous-classes partielles), CliApplication (dispatch, flags, args, edge cases) |
| `test_cli_dry_run.py` | 16 | DryRunContext (would_write/create/modify/delete/run_command), add_dry_run_argument (--dry-run, -n) |
| **Total** | **1312+** | |

### Tests Paramétrés

```python
@pytest.mark.parametrize("path,expected", [
    ("/media/nas", "media-nas"),
    ("/media/nas/backup/daily", "media-nas-backup-daily"),
    ("/mnt", "mnt"),
])
def test_path_conversion(path, expected):
    assert mount_mgr.path_to_unit_name(path) == expected
```

## 🐛 Troubleshooting

<details>
<summary><b>❌ ModuleNotFoundError: No module named 'linuxtools'</b></summary>

**Cause :** Package non installé ou environnement virtuel non activé.

**Solution :**
```bash
# Vérifier l'environnement virtuel
which python

# Réinstaller
pip install -e .
```
</details>

<details>
<summary><b>❌ ModuleNotFoundError: No module named 'tomllib'</b></summary>

**Cause :** Version Python < 3.12.

**Solution :**
```bash
# Vérifier la version
python --version

# Installer Python 3.12+
# Ubuntu/Debian
sudo apt install python3.12

# Fedora
sudo dnf install python3.12
```
</details>

<details>
<summary><b>❌ PermissionError lors de l'écriture des fichiers .mount/.timer/.service</b></summary>

**Cause :** Les fichiers systemd système nécessitent des droits root.

**Solution :**
```bash
# Exécuter avec sudo pour les unités système
sudo python mon_script.py

# Ou utiliser les classes User* pour les unités utilisateur (sans root)
from linuxtools import UserSystemdExecutor, LinuxUserTimerUnitManager
```
</details>

<details>
<summary><b>❌ Failed to connect to bus: No such file or directory (systemctl --user)</b></summary>

**Cause :** Le bus D-Bus utilisateur n'est pas disponible (session non graphique).

**Solution :**
```bash
# Activer le lingering pour l'utilisateur
sudo loginctl enable-linger $USER

# Ou définir XDG_RUNTIME_DIR
export XDG_RUNTIME_DIR=/run/user/$(id -u)
```
</details>

<details>
<summary><b>❌ FileNotFoundError pour le fichier de configuration</b></summary>

**Cause :** Le fichier de configuration n'existe pas aux chemins spécifiés.

**Solution :**
```python
# Utiliser search_paths avec un fallback
config = ConfigurationManager(
    default_config=DEFAULT_CONFIG,  # Toujours fournir des défauts
    search_paths=["~/.config/app/config.toml"]
)

# Ou créer le fichier par défaut
config.create_default_config("~/.config/app/config.toml")
```
</details>

<details>
<summary><b>❌ uv tool install — error: Executable already exists</b></summary>

**Cause :** Un précédent `uv tool install` a échoué ou a été supprimé partiellement, laissant un symlink cassé dans `~/.local/bin/`.

```
error: Executable already exists: mon-outil (use `--force` to overwrite)
```

**Diagnostic :**
```bash
ls -la ~/.local/bin/mon-outil
# → lrwxrwxrwx ... ~/.local/bin/mon-outil -> ~/.local/share/uv/tools/mon-outil/bin/mon-outil
#   (cible inexistante = symlink cassé)
```

**Solution :**
```bash
# Supprimer le symlink cassé
rm ~/.local/bin/mon-outil

# Relancer l'installation
mon-outil install
```

> `LinuxCliInstaller` (v1.7+) ajoute automatiquement `--force` à `uv tool install`
> pour les déploiements utilisateur, rendant la commande idempotente.

</details>

## 🤝 Contribution

Les contributions sont les bienvenues !

### Processus

1. **Fork** le projet
2. **Créer** une branche (`git checkout -b feature/amazing-feature`)
3. **Commiter** (`git commit -m 'Add amazing feature'`)
4. **Pusher** (`git push origin feature/amazing-feature`)
5. **Ouvrir** une Pull Request

### Guidelines

- Suivre PEP 8 (max 88 caractères par ligne)
- Docstrings en français (PEP 257)
- Type hints requis (PEP 484)
- Respecter l'architecture SOLID existante
- Ajouter des tests pour les nouvelles fonctionnalités

### Monter le pin des consommateurs (`bump-consumers`)

Outil de mainteneur du package `linuxtools.devtools` (hors API publique, sans
point d'entrée) : après un tag `vX.Y.Z`, il monte le pin
`linuxtools @ git+https://git.ricfasohel.fr/fred/linuxtools.git@vX.Y.Z` des
projets de `~/PycharmProjects` qui l'utilisent.

```bash
# Simulation : sondes seules, rien n'est écrit (aucun fetch)
make bump-consumers TAG=v2.11.1 ARGS="--dry-run"

# Un seul projet, sans pousser
make bump-consumers TAG=v2.11.1 ARGS="--only claudetools --no-push"

# Équivalent sans make
uv run python -m linuxtools.devtools bump-consumers v2.11.1 --dry-run
```

| Option | Rôle |
|---|---|
| `tag` | Tag cible `vX.Y.Z` (doit exister sur Forgejo) |
| `--root DIR` | Dossier des dépôts (défaut `~/PycharmProjects`) |
| `--only NOM` / `--exclude NOM` | Sélection répétable, mutuellement exclusives |
| `--dry-run`, `-n` | Simule et rend le plan, sans écrire ni fetch |
| `--no-push` | Commit sans push (statut COMMITÉ) |
| `--open-prs` | Ouvre aussi la PR (push AGit vers `refs/for/<base>` en SSH, sans jeton) ; **vaut merge si la CI est verte** ; incompatible avec `--no-push` |
| `--assisted-by` | Trailer `Assisted-by` du commit |

**Contrat consommateur** : chaque projet déclare dans son `pyproject.toml`
(lu sur `origin/<branche par défaut>`) ce qu'il faut synchroniser et vérifier.
Sans lui, le projet est REFUSÉ (`ci.yml` n'est jamais interprété).

```toml
[tool.linuxtools.consumer]
sync-args = ["--extra", "dev"]
checks = [["pytest"], ["mypy", "src/mon_projet/"]]
```

- `sync-args` (facultatif) : ajoutés à `uv sync --no-sources`. Liste blanche :
  `--all-extras`, `--all-groups`, `--extra NOM`, `--group NOM` (et `--extra=NOM`,
  `--group=NOM`).
- `checks` (obligatoire, non vide) : liste d'argv, exécutés depuis le venv
  temporaire (le premier mot est un nom d'outil simple, pas un chemin).
- Le hook `pre-commit` d'un consommateur ne doit pas utiliser `--locked` ni `--no-frozen` : le
  commit tourne avec `UV_FROZEN=1` (sans `UV_NO_SOURCES`), ce qui couvre
  `uv run` (avec ou sans `--frozen` / `--no-sync`), mais uv ignore `UV_FROZEN`
  devant un `--locked` explicite (même effet attendu pour `--no-frozen`), relit alors `[tool.uv.sources]` et échoue sur
  une source relative absente du worktree.

**Statuts** : succès (code 0) = À JOUR, EN ATTENTE (branche de bump déjà poussée
et vérifiée sur toute sa longueur), SIMULÉ, POUSSÉ, COMMITÉ ; échec (code 1) =
REFUSÉ (contrat absent, origin hors Forgejo, rétrogradation, dépôt frère
absent…), BLOQUÉ (une dépendance maison épingle une autre version de
linuxtools), ÉCHEC (contrôle ou commande en erreur, montée annulée), PUSH
ÉCHOUÉ (branche conservée). Code 2 : usage ou environnement invalide.

**Garde-fous** :

- jamais de tag ni de force-push ; la PR n'est ouverte que sur `--open-prs` (base lue
  depuis `origin/HEAD`, URL de la PR rendue dans le rapport) ;
- push vers `origin` seul, dont toutes les URL (fetch et push) doivent être sur
  `git.ricfasohel.fr`, avec refspec explicite et SHA vérifié par `ls-remote` ;
- travail dans un worktree temporaire (`mkdtemp` 0700) basé sur
  `origin/<défaut>` : le checkout de l'utilisateur n'est jamais modifié ;
- refus en root, et si `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`,
  `UV_FROZEN`, `UV_LOCKED`, `UV_NO_SOURCES`, `UV_NO_SYNC`, `UV_PROJECT` ou
  `UV_PROJECT_ENVIRONMENT` est défini ;
- le tag est vérifié par `git ls-remote` sur l'URL Forgejo de linuxtools,
  depuis un dossier neutre ; `git` >= 2.32 et `uv` requis ;
- les hooks du consommateur tournent (jamais `--no-verify`) ; un commit qui
  touche d'autres fichiers que `pyproject.toml`, `CHANGELOG.md`, `uv.lock`
  est un ÉCHEC.

Un vert local ne garantit pas la CI du consommateur : la CI Forgejo reste juge.

### Contrôler la conformité des projets (`check-conformity`)

Autre sous-commande de `linuxtools.devtools` (outil de mainteneur, hors API publique,
lecture seule) : compare les projets de `~/PycharmProjects` à la base commune décrite
par une politique TOML (règles R-00 à R-23 : `pyproject.toml`, `ci.yml`, Makefile,
hook, `py.typed`…). R-00 signale un fichier de projet absent ou illisible.

```bash
# Tous les projets de la politique
make check-conformity

# Un seul projet
make check-conformity ARGS="--only claudetools"

# Équivalent sans make
uv run python -m linuxtools.devtools check-conformity --policy base-commune.toml
```

| Option | Rôle |
|---|---|
| `--root DIR` | Dossier des dépôts (défaut `~/PycharmProjects`) |
| `--policy FICHIER` | Politique (défaut `<root>/python-base/base-commune.toml`) |
| `--only NOM` / `--exclude NOM` | Sélection répétable, mutuellement exclusives |

Le nom du dépôt de la politique par défaut (`python-base`) est **provisoire** : tant
qu'il n'est pas arrêté, passer `--policy`.

**Politique** (`schema = 1`, schéma fermé : toute clé inconnue, manquante ou mal typée
est refusée) : tables `python`, `outils` (`ruff`, `mypy`, `uv`, versions `X.Y.Z`),
`build`, `ruff`, `couverture`, `ci`, `makefile`, `maison` et liste `[[projet]]` (périmètre
contrôlé). Un projet peut porter des `[[projet.derogation]]` (`regle` = `R-NN`, `motif`
non vide, sans doublon) : l'écart est alors écarté du verdict mais listé avec son motif.
**R-00 n'est pas dérogeable** (fichier absent ou illisible, contrôle interrompu) : une
dérogation qui le vise rend la politique invalide (sortie 2).

**Sortie** : le tableau Markdown `| Projet | Règle | Écart |` (suivi des règles non
évaluées, des dérogations appliquées et d'une ligne de bilan) va sur stdout ; le
journal va sur stderr. Un projet n'est « OK » que sans écart **et** sans règle non
évaluée (sinon la ligne dit `non évalué : R-xx…`, suivie du motif d'un `src` ou d'un
`.git` illisible : `(src illisible)`). **Codes de sortie de la commande** :
0 aucun écart ET toutes les règles évaluées, 1 au moins un écart ou une règle non
évaluée (ce que le contrôle n'a pas pu prouver n'est jamais « conforme »), 2 usage,
politique invalide, extra absent ou aucun projet à contrôler (`--exclude` de tous ; alors
rien sur stdout). Via `make
check-conformity`, make remplace tout échec de la recette par son propre code 2 : seuls
0 et 2 sont visibles (le code réel figure dans le message « Error 1 » ou « Error 2 » de
make, et le code 1 ajoute une ligne lisible sur stderr). **La CI et les scripts
appellent donc directement** `uv run python -m linuxtools.devtools check-conformity`
pour distinguer « écarts » (1) de « erreur » (2).

**Sens des verdicts R-12, R-13 et R-22** : on énumère les formes reconnues, tout le reste
est douteux et donne un écart. R-13 et R-22 exigent un
lancement **bloquant** de forme reconnue : une commande ou une chaîne de `&&`, sans `|`,
`||`, `;`, `&`, antislash final ni préfixe `-` de make, sans `if:`, `continue-on-error`
ni `set +e` / `set +o errexit`, sans `.IGNORE`, `-i`/`-k`/`--ignore-errors` ni
`MAKEFLAGS` équivalent (y compris `export` / `override`) ; les lignes continuées d'une
recette sont jointes. Pour R-22, l'échec doit **arrêter le hook** : `set -e`, `set -eu`
ou `-o errexit` avant le lancement (annulé par `set +e`), OU `|| exit N` (N non nul)
sur la ligne. Dans une chaîne de `&&`, `&&` n'est pas une garde : seule la **dernière**
commande compte bloquante (toute la chaîne avec `|| exit N`), pour R-13 comme R-22 ;
`make lint && make test` seul donne donc un écart pour `lint`. Un `exit` non nul littéral (garde `command -v uv
|| exit 1`, `if …; then exit 1; fi`) ne coupe pas l'analyse ; `exit 0`, `exit $VAR` ou
`exit` seul la coupent.
R-12 exige l'inverse (pip-audit **advisory**) et ne reconnaît que `continue-on-error:
true` ou `${{ true }}`, ou une fin `|| true` / `|| :` sans autre séparateur ; toute autre
expression `${{ … }}` n'est pas reconnue. Un lancement abandonné (ligne trop longue,
budget d'analyse) est signalé une fois par projet, par R-12.

**Limites connues** (non détectées : le verdict peut être « conforme » à tort) :
`false && mypy`, `.ONESHELL`, un shell sans `-e` configuré par `defaults.run.shell` ou
`shell:`, `env: MAKEFLAGS`, `exec make` suivi d'autre chose, `make -C sous-dossier`
(analysé avec le Makefile racine), un `on:` sans `push`, `bandit -ll || true`,
`if: false`, `if true; then exit 0; fi` (sortie inconditionnelle déguisée).

**Fichiers illisibles et règles non évaluées** : un fichier illisible (lien symbolique,
trop gros, syntaxe invalide, valeur hors limites…) donne un écart R-00 et rend non
évaluables les règles qui en dépendent. Un `ci.yml` qui contient un **alias YAML**
(`*x`) est refusé pour la même raison (l'alias permet d'amplifier un petit fichier) :
il est illisible (R-00). Un `src/` illisible (droits, lien symbolique) rend R-05 et
R-14 non évaluables ; un `.git` illisible rend R-23 non évaluable. Un défaut inattendu
sur un projet donne un écart R-00 « contrôle interrompu : <type> » sans recopier son
message ; les autres projets sont contrôlés normalement.

**Extra `conformity`** : la lecture des `ci.yml` exige PyYAML, absent par défaut ; sans
lui la commande sort en 2 plutôt que de rendre un faux vert.

```bash
pip install -e ".[conformity]"   # avec uv : uv sync --extra conformity
```

### Mettre à niveau les outils installés sur pve (`upgrade-pve`)

Autre sous-commande de `linuxtools.devtools` (outil de mainteneur, hors API publique) :
depuis le poste, met chaque outil installé dans son venv sur pve à la dernière version
publiée de son dépôt, avec le `linuxtools` que cette version épingle. Elle lit la forge,
puis agit sur pve par SSH.

```bash
# Aperçu : ce qui serait fait, sans rien modifier
make upgrade-pve ARGS="--dry-run"

# Une seule installation
make upgrade-pve ARGS="--only mon-outil"

# Toutes, dans l'ordre de l'inventaire
make upgrade-pve

# Équivalent sans make
uv run python -m linuxtools.devtools upgrade-pve --dry-run
```

| Option | Rôle |
|---|---|
| `--only NOM` | Ne traiter que cette installation (une seule fois) |
| `--dry-run` | Lire et annoncer les étapes, sans rien modifier ni simuler |
| `--inventory FICHIER` | Inventaire (défaut `~/homelab/config-nas/outils-pve.toml`) |

**Inventaire** (schéma fermé : une clé inconnue ou manquante est refusée) :

```toml
host = "pve"                          # alias SSH

[[installation]]
name = "mon-outil"                    # nom donné à --only
venv = "/opt/mon-outil/venv"          # sous /opt
repo = "mon-outil"                    # dépôt sur la forge
package = "mon-outil"                 # paquet construit par le dépôt
extras = []                           # extras à installer
bin = "mon-outil"                     # commande dans <venv>/bin
units = ["mon-outil"]                 # services et timers, sans suffixe

[[installation.simulations]]          # facultatif, répétable
unit = "mon-outil"                    # une des `units` : compte, dossier, environnement
args = ["run", "--dry-run"]           # commande SANS effet
env_files = ["-/etc/mon-outil.env"]   # en plus de ceux de l'unité ; « - » : facultatif
codes = [0]                           # codes de retour admis (défaut [0])
```

`args` doit être sans effet : la commande refuse `--apply`, `--notify` et leurs
abréviations, mais ne devine pas le reste. Une commande `run` sans `--dry-run`
exécuterait pour de bon le travail de l'outil.

**Déroulé d'une installation** : déjà au commit et aux versions publiés, extras
présents, et démarrage réussi (`--help`) → « déjà conforme ». Sinon : simulations avec
la version en service, construction d'une version à côté, contrôle des versions, des
extras et du démarrage, mêmes simulations avec la version neuve, attente qu'aucun
service ne tourne ni ne parte dans les 30 s (6 minutes au plus), bascule atomique du
lien, puis relecture (versions, démarrage, unités). Un contrôle en échec après la
bascule remet la version précédente. Deux versions sont conservées.

**Avant toute action**, tout l'inventaire est confronté à pve : installation
introuvable, unité inconnue ou unité non déclarée qui cite le venv → refus. Les
installations trouvées sous `/opt` et non déclarées sont signalées à la fin.

**Compte rendu** : une issue par installation (« à niveau », « déjà conforme », « à
mettre à niveau », « non traitée », « restaurée », « restauration échouée »), les
versions avant et après, les écarts entre simulations (dates et heures ignorées), les
timers inactifs. Le premier échec arrête la commande : les installations suivantes ne
sont pas touchées. **Codes de sortie** : 0 tout est à niveau, conforme ou prévu, 1
arrêt sur une installation, 2 refus avant toute action. Via `make`, tout échec sort en 2.

Sans simulation, l'installation est annoncée « non simulé ». Si sa version en service
ne démarre déjà pas, la mise à niveau se fait sans purge des anciennes versions.

**Limites** :

- Un changement d'unité, de configuration ou de secret n'est pas fait par la commande.
- La simulation reprend de l'unité `User`, `WorkingDirectory`, `EnvironmentFile` et
  `Environment` ; `LoadCredential`, `SetCredential`, `PassEnvironment` et
  `UnsetEnvironment` ne sont pas reproduits. Elle est coupée au bout de 300 s.
- Les valeurs d'environnement sont masquées sur pve. Ne sont pas reconnues : une valeur
  transformée par l'outil (base64, hachage), les éléments d'une valeur en liste, un mot
  de passe d'URL contenant `/`, `?` ou `#` non encodés, un jeton en paramètre d'URL. Une
  valeur de moins de 4 caractères (hors `0`, `1`, `yes`, `no`, `true`, `false`, `on`,
  `off`) fait retenir toute la sortie.
- La recherche des unités qui citent un venv ne voit ni un `ExecStart` relatif, ni un
  lien hors de `/usr/local/bin`, ni un script intermédiaire.
- Un extra ajouté à l'inventaire est installé s'il manque ; seule sa présence est
  contrôlée, pas les contraintes de version. S'il manque à la version en service et que
  la simulation en a besoin, l'installer à la main dans le venv puis relancer.
- Une coupure SSH pendant le contrôle de démarrage se lit comme « ne démarre pas ».
- Un outil ainsi mis à niveau a son venv sous forme de lien : un `deploy` qui ne pose
  pas `atomic_swap=True` refusera ensuite de s'exécuter sur lui.

### Développement Local

```bash
# Installer les dépendances de dev
make install-dev

# Vérifier le style
make lint

# Lancer les tests
make test

# Build complet
make all
```

### Flux CI / Forges

Le dépôt est poussé sur deux forges avec des rôles distincts (modèle **Forgejo-first**) :

- **[Forgejo](https://git.ricfasohel.fr/fred/linuxtools)** est la forge de référence :
  `origin` y pointe (fetch + push), le hook `post-commit` (`make hooks`) y pousse chaque
  commit, et `.forgejo/workflows/ci.yml` y exécute la CI complète — lint (PEP 8), mypy
  strict, tests (matrice Python 3.12-3.14), build + artefacts.
- **[GitHub](https://github.com/fredrun14/linuxtools)** est un miroir : il ne reçoit un
  commit que si la CI Forgejo est **verte**. Un job `promote` déclenche alors la synchro
  d'un miroir de push Forgejo→GitHub. Côté GitHub, `.github/workflows/release.yml` ne fait
  que publier une **GitHub Release** (wheel + sdist) sur un tag `v*` — pas de publication
  PyPI.

Conséquence pratique : les **Pull Requests se créent et se mergent sur Forgejo**, pas sur
GitHub — c'est le passage par sa CI qui conditionne la promotion.

La branche `master` a une règle de protection Forgejo exigeant 6 status checks
(`lint`, `test` × 4 versions Python, `build`). Ni `automerge` ni `promote` n'y figurent :
leur statut est encore `pending` (ou absent) au moment où la protection est évaluée, les
y inclure bloquerait tout merge définitivement.

Le cycle est **entièrement automatique** : ouvrir une PR sur Forgejo suffit. Le job
`automerge` merge la PR et supprime la branche source dès que les trois jobs gardiens
sont verts ; le push sur `master` relance la CI, et `promote` propage vers GitHub.
Échappatoire : un titre de PR contenant `WIP` désactive le merge automatique.

⚠ Les gardes `if:` de ces deux jobs doivent rester sur **une seule ligne**. Enveloppée
dans un bloc replié (`if: >`), une expression `${{ … }}` est lue comme une chaîne
littérale non vide — donc toujours vraie. Une régression de ce type a fait tourner
`promote` sur les PR : sa synchro de miroir, concurrente d'un merge, a rembobiné
`master` (le remote du miroir a un refspec `fetch = +refs/*:refs/*`, si bien qu'un push
sortant réécrit la branche locale). Chaque job porte donc aussi un garde-fou runtime.

## 🔧 Améliorations connues

| # | Description | Impact |
|---|---|---|
| 1 | **Streaming temps réel des commandes longues** — `LinuxCommandExecutor` utilise `capture_output=True` : la sortie de `dnf5`, `flatpak`, `uv`… n'est visible qu'à la fin. Implémenter un mode streaming via `subprocess.Popen` + lecture ligne par ligne avec comportement "tee" : affichage console en temps réel **et** écriture simultanée dans le fichier de log. | UX sur transactions longues |
| 2 | **Centralisation des logs dans `/var/log/`** — `FileLogger` écrit dans `~/.local/share/<app>/`. Objectif : `/var/log/<app>/$USER/` (mode user) et `/var/log/<app>/` (mode root), répertoire créé avec les bonnes permissions lors de l'initialisation. | Cohérence et visibilité des logs système |

---

## 📄 Licence

Ce projet est sous licence MIT. Voir le fichier [LICENSE](LICENSE) pour plus de détails.

---

<p align="center">
  <b>linuxtools</b> — Conçu avec les principes SOLID pour une extensibilité maximale
</p>
