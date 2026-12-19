"""Point d'entrée ``python -m linuxtools.keepassxc``."""

import sys

from linuxtools.keepassxc.cli import main

if __name__ == "__main__":
    sys.exit(main())
