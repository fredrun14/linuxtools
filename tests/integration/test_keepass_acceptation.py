"""A-11 : relecture et réécriture sans perte de COPIES de bases réelles (manuel).

Test lancé À LA MAIN, jamais par `make test` ni par la CI : il est sauté sauf si
`LINUXTOOLS_KEEPASS_ACCEPTANCE` désigne un dossier de fichiers `*.kdbx`.

    LINUXTOOLS_KEEPASS_ACCEPTANCE=<dossier de copies> \\
    [LINUXTOOLS_KEEPASS_ACCEPTANCE_KEYFILE=<fichier-clé>] \\
    uv run pytest tests/integration/test_keepass_acceptation.py -s --no-cov

Le mot de passe maître est demandé par `getpass` pour chaque base (vide si
fichier-clé seul) : `-s` est donc obligatoire ; il n'est jamais lu d'ailleurs.
Chaque base est recopiée dans `tmp_path`, seule la copie est réécrite, et le
fichier désigné est vérifié inchangé (SHA-256). Seules des empreintes SHA-256 et
des compteurs sont affichés, jamais un titre, un nom ni une valeur.
"""

from __future__ import annotations

import getpass
import hashlib
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from linuxtools.keepass import Database
from linuxtools.keepass._kdbx import _read_variant
from linuxtools.keepass.exceptions import KeePassError

_DOSSIER = os.environ.get("LINUXTOOLS_KEEPASS_ACCEPTANCE")
_CLEF = os.environ.get("LINUXTOOLS_KEEPASS_ACCEPTANCE_KEYFILE")
_CLI = shutil.which("keepassxc-cli")
# En-tête : graine (4), IV (7) et KDF (11) sont renouvelés à chaque écriture.
_RENOUVELES = (4, 7, 11)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def empreintes(database: Database) -> dict[str, str]:
    """Empreintes SHA-256 du contenu décodé : XML canonique, binaires, en-tête."""
    kdbx = database._kdbx
    fixes = sorted((k, v) for k, v in kdbx.header.items() if k not in _RENOUVELES)
    # Le sel de la KDF (« S ») change à chaque écriture, le reste doit rester.
    kdf = [e for e in _read_variant(kdbx.header[11]) if e[1] != b"S"]
    canonique = ET.canonicalize(ET.tostring(kdbx.tree, encoding="unicode"))
    return {
        "xml": _sha(canonique.encode()),
        "binaires": _sha("".join(_sha(b) for b in kdbx.binaries).encode()),
        "en-tete": _sha(repr((fixes, kdf, kdbx.version, kdbx.stream_id)).encode()),
    }


def divergences(avant: dict[str, str], apres: dict[str, str]) -> list[str]:
    """Noms des empreintes qui diffèrent (jamais leur contenu)."""
    return [nom for nom, valeur in avant.items() if apres[nom] != valeur]


def reecrire_copie(
    source: Path, copie: Path, *, password: str | None, keyfile: bytes | None
) -> str:
    """Recopie `source` en `copie`, la réécrit et compare les empreintes.

    Args:
        source: base à protéger, jamais ouverte en écriture.
        copie: destination, doit différer de `source` (liens suivis).
        password: mot de passe maître, ou `None`.
        keyfile: contenu du fichier-clé, ou `None`.

    Returns:
        Un résumé sans clair : chiffrement, compteurs et empreintes tronquées.

    Raises:
        ValueError: `copie` désigne `source`.
        AssertionError: écriture de `source` ou empreintes divergentes.
    """
    if copie.resolve() == source.resolve():
        msg = "la copie de travail est l'original : écriture refusée"
        raise ValueError(msg)
    avant_fichier = _sha(source.read_bytes())
    shutil.copyfile(source, copie)
    base = Database.open(copie, password=password, keyfile=keyfile)
    avant = empreintes(base)
    base.save(copie)
    relue = Database.open(copie, password=password, keyfile=keyfile)
    arbre = relue._kdbx.tree
    assert _sha(source.read_bytes()) == avant_fichier, "original modifié"
    assert not (diff := divergences(avant, empreintes(relue))), f"perte : {diff}"
    return (
        f"{relue.cipher} {relue.kdf.algorithm}"
        f" entrées={len(list(arbre.iter('Entry')))}"
        f" groupes={len(list(arbre.iter('Group')))}"
        f" binaires={len(relue._kdbx.binaries)}"
        f" xml={avant['xml'][:16]} binaires-sha={avant['binaires'][:16]}"
        f" en-tete={avant['en-tete'][:16]}"
    )


def _ouvrable_par_keepassxc(copie: Path, password: str | None) -> bool:
    """`keepassxc-cli ls` réussit sur la copie réécrite (sortie jamais affichée)."""
    assert _CLI is not None
    options = ["-k", _CLEF] if _CLEF else []
    if password is None:
        options.append("--no-password")
    done = subprocess.run(  # noqa: S603 - argv fixe, copie dans tmp_path
        [_CLI, "ls", "-q", "-R", *options, str(copie)],
        input=f"{password or ''}\n",
        capture_output=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )
    return done.returncode == 0


@pytest.mark.skipif(
    not _DOSSIER,
    reason="manuel : définir LINUXTOOLS_KEEPASS_ACCEPTANCE (voir docstring)",
)
def test_acceptation_copies_reelles(tmp_path: Path) -> None:
    """A-11 : copies relues et réécrites sans perte, ouvrables par KeePassXC."""
    sources = sorted(Path(str(_DOSSIER)).glob("*.kdbx"))
    assert sources, "aucun fichier .kdbx dans le dossier désigné"
    keyfile = Path(_CLEF).read_bytes() if _CLEF else None
    echecs: list[str] = []
    for numero, source in enumerate(sources, start=1):
        saisie = getpass.getpass(
            f"Mot de passe maître, base n°{numero} (vide = aucun) : "
        )
        password = saisie or None
        copie = tmp_path / f"copie-{numero}.kdbx"
        try:
            resume = reecrire_copie(source, copie, password=password, keyfile=keyfile)
            ouvrable = _CLI is None or _ouvrable_par_keepassxc(copie, password)
        except (KeePassError, AssertionError) as exc:
            echecs.append(f"n°{numero} : {type(exc).__name__}")
            continue
        sys.stdout.write(
            f"\nn°{numero} {resume} keepassxc={'ok' if ouvrable else 'KO'}"
        )
        if not ouvrable:
            echecs.append(f"n°{numero} : keepassxc-cli refuse la copie réécrite")
    sys.stdout.write("\n")
    assert not echecs, echecs
