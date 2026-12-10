"""Module de logging.

Fournit une interface Logger unique injectée dans tout le package
(``Logger`` = point d'extension DIP), ses implémentations fichier/
console, une factory de construction depuis une section TOML, et un
logger de sécurité qui masque les clés sensibles avant journalisation.

Interface et implémentations:
- Logger: Interface abstraite (log_info, log_warning, log_error, ...)
- FileLogger: Écrit dans un fichier
- RotatingFileLogger: Écrit dans un fichier avec rotation par taille
- ConsoleLogger: Écrit sur stdout/stderr, coloration ANSI optionnelle
- StderrLogger: Écrit sur stderr, sans couleur (stdout réservé au résultat)
- build_logger: Factory — instancie le Logger depuis une section ``[logging]``

Utilitaires:
- AnsiColors: Codes couleur ANSI utilisés par ConsoleLogger
- TeeStream: Duplique un flux texte vers un fichier de log en parallèle
- default_log_dir: Dossier de logs par défaut d'une application
  (``/var/log/<app>`` sous root, sinon ``$XDG_STATE_HOME/<app>``) ;
  le dossier n'est pas créé, ``FileLogger`` crée son dossier parent
- purge_old_logs: Supprime les anciens fichiers de logs d'un dossier
  (rétention par âge, 90 jours par défaut)

Journalisation d'événements de sécurité:
- SecurityLogger: Formate un SecurityEvent en JSON, masque les clés
  sensibles (mot de passe, token, ...) avant transmission au Logger
- SecurityEvent, SecurityEventType: Structure et typologie d'un événement

Exemple d'utilisation:
    from linuxtools.logging import (
        FileLogger, RotatingFileLogger, default_log_dir, purge_old_logs,
    )

    logger = FileLogger("/var/log/app.log")
    logger.log_info("Démarrage")

    logger = RotatingFileLogger(
        "/var/log/app.log", max_bytes=10_485_760, backup_count=5,
        console_output=True, colored_console=True,
    )

    logger = FileLogger(default_log_dir("mon-app") / "app.log")

    log_path = default_log_dir("mon-app") / "run_x.log"
    purge_old_logs(default_log_dir("mon-app"), "run_*.log", keep=log_path)

Exemple d'utilisation (événement de sécurité):
    from linuxtools.logging import (
        SecurityLogger, SecurityEvent, SecurityEventType,
    )

    sec_logger = SecurityLogger(logger)
    sec_logger.log_event(SecurityEvent(
        event_type=SecurityEventType.CONFIG_CHANGE,
        resource="/etc/dnf/dnf.conf",
        details={"section": "main", "keys": ["fastestmirror"]},
        severity="warning",
    ))
"""

from linuxtools.logging.ansi_colors import AnsiColors
from linuxtools.logging.base import Logger
from linuxtools.logging.console_logger import ConsoleLogger
from linuxtools.logging.factory import build_logger
from linuxtools.logging.file_logger import FileLogger
from linuxtools.logging.paths import default_log_dir
from linuxtools.logging.retention import DEFAULT_RETENTION_DAYS, purge_old_logs
from linuxtools.logging.rotating_file_logger import RotatingFileLogger
from linuxtools.logging.security_logger import (
    SecurityEvent,
    SecurityEventType,
    SecurityLogger,
)
from linuxtools.logging.stderr_logger import StderrLogger
from linuxtools.logging.tee_stream import TeeStream

__all__ = [
    "DEFAULT_RETENTION_DAYS",
    "AnsiColors",
    "ConsoleLogger",
    "FileLogger",
    "Logger",
    "RotatingFileLogger",
    "SecurityEvent",
    "SecurityEventType",
    "SecurityLogger",
    "StderrLogger",
    "TeeStream",
    "build_logger",
    "default_log_dir",
    "purge_old_logs",
]
