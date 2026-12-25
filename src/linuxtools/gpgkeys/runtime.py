"""Session live et briques communes de l'automatisation des clés GPG.

Ce fichier est copié sur une clé USB puis lancé par ``/usr/bin/python3 -I`` :
stdlib seule, aucun import de ``linuxtools``, syntaxe lisible par Python 3.11,
binaires en chemins absolus. Aucun journal.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

GPG = "/usr/bin/gpg"
GPGCONF = "/usr/bin/gpgconf"
KEEPASSXC_CLI = "/usr/bin/keepassxc-cli"


class GpgKeysError(Exception):
    """Refus ou échec, avec un message destiné à l'utilisateur."""


Runner = Callable[
    [Sequence[str], bytes | None, Mapping[str, str], tuple[int, ...]],
    subprocess.CompletedProcess[bytes],
]


@dataclass(frozen=True)
class Ctx:
    """Accès système, injectés pour les tests."""

    run: Runner
    ask: Callable[[str], str]
    ask_secret: Callable[[str], str]
    say: Callable[[str], None]
    root: Path  # racine de /sys et /proc
    environ: Mapping[str, str]


@dataclass(frozen=True)
class Subkey:
    """Sous-clé lue dans un trousseau."""

    fingerprint: str
    capabilities: str  # lettres minuscules : "s", "e", "a"
    algorithm: str  # "ed25519", "cv25519"
    expires: int | None  # secondes depuis 1970
    has_secret: bool


@dataclass(frozen=True)
class Key:
    """Clé maître lue dans un trousseau, avec ses sous-clés."""

    fingerprint: str
    uid: str
    capabilities: str
    algorithm: str
    expires: int | None
    has_secret: bool
    subkeys: tuple[Subkey, ...]


def default_run(
    argv: Sequence[str],
    data: bytes | None,
    env: Mapping[str, str],
    pass_fds: tuple[int, ...],
) -> subprocess.CompletedProcess[bytes]:
    """Lance la commande sans shell et capture les deux sorties.

    Aucun délai maximal : ``gpg`` attend la saisie de la phrase.

    Args:
        argv: Commande et arguments (chemin absolu en tête).
        data: Octets transmis sur l'entrée standard.
        env: Environnement complet du processus.
        pass_fds: Descripteurs laissés ouverts pour le processus.

    Returns:
        Le processus terminé.

    Raises:
        OSError: Si le programme est introuvable ou non exécutable.
    """
    # S603 : argv en liste, sans shell, binaire en chemin absolu (jamais de $PATH).
    return subprocess.run(  # noqa: S603
        list(argv),
        input=data,
        env=dict(env),
        pass_fds=pass_fds,
        capture_output=True,
        check=False,
    )


def parse_keys(colons: str) -> list[Key]:
    """Lit la sortie ``--with-colons`` de gpg.

    Args:
        colons: Sortie de ``--list-keys`` ou ``--list-secret-keys``.

    Returns:
        Les clés dans l'ordre de la sortie.
    """
    # Chaque clé : [enregistrement maître, enregistrements de ses sous-clés].
    records: list[tuple[dict[str, str], list[dict[str, str]]]] = []
    current: dict[str, str] = {}
    for line in colons.splitlines():
        fields = line.split(":")
        kind = fields[0]
        if kind in {"sec", "pub", "ssb", "sub"}:
            current = {
                "capabilities": "".join(c for c in fields[11] if c.islower()),
                "algorithm": fields[16],
                "expires": fields[6],
                "presence": fields[14],  # champ 15 : "+" ou "#"
            }
            if kind in {"sec", "pub"}:
                records.append((current, []))
            else:
                records[-1][1].append(current)
        elif kind == "fpr":
            current["fingerprint"] = fields[9]
        elif kind == "uid":
            records[-1][0].setdefault("uid", fields[9])
    return [_key(primary, subkeys) for primary, subkeys in records]


def _key(primary: dict[str, str], subkeys: list[dict[str, str]]) -> Key:
    """Fige les champs lus d'une clé et de ses sous-clés."""
    return Key(
        fingerprint=primary["fingerprint"],
        uid=primary.get("uid", ""),
        capabilities=primary["capabilities"],
        algorithm=primary["algorithm"],
        expires=int(primary["expires"]) if primary["expires"] else None,
        has_secret=primary["presence"] == "+",
        subkeys=tuple(
            Subkey(
                fingerprint=sub["fingerprint"],
                capabilities=sub["capabilities"],
                algorithm=sub["algorithm"],
                expires=int(sub["expires"]) if sub["expires"] else None,
                has_secret=sub["presence"] == "+",
            )
            for sub in subkeys
        ),
    )
