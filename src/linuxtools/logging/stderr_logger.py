"""Journal sur stderr, sans couleur."""

import sys

from linuxtools.logging.base import Logger


class StderrLogger(Logger):
    """Journal sur stderr, sans couleur (stdout reste réservé au résultat)."""

    def log_info(self, message: str) -> None:
        """Écrit ``message`` sur stderr."""
        print(message, file=sys.stderr)

    def log_warning(self, message: str) -> None:
        """Écrit un avertissement sur stderr."""
        self.log_info(f"WARNING: {message}")

    def log_error(self, message: str) -> None:
        """Écrit une erreur sur stderr."""
        self.log_info(f"ERROR: {message}")
