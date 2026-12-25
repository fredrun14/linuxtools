"""``gpgkeys.workstation`` : import des sous-clés sur le poste (T9, T11, [SEC])."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime, workstation

from .conftest import Call, FakeSystem, Reply

PASSWORD = "sentinelle-mot-de-passe"
FPR = "A" * 40
OTHER = "B" * 40
ARMORED = b"SOUS-CLES"
VAULT = f"gpg-{FPR}-sous-cles.kdbx"


def _listing(fingerprint: str, *, master: str = "#", subkey: str = "+") -> bytes:
    """Sortie ``--with-colons`` d'une maître et de sa sous-clé de signature."""
    return (
        f"sec:-:255:22:0000:1::::::cESC:::{master}::ed25519:::0:\n"
        f"fpr:::::::::{fingerprint}:\n"
        f"ssb:-:255:22:0001:1::::::s:::{subkey}::ed25519::\n"
        f"fpr:::::::::{'C' * 40}:\n"
    ).encode()


def _system(
    listing: bytes, pieces: dict[str, bytes] | None = None
) -> tuple[FakeSystem, list[bytes]]:
    """Coffre portant ``pieces`` et trousseau jetable qui liste ``listing``.

    Rend aussi les octets reçus par ``gpg --import``.
    """
    held = {"secret_subkeys.asc": ARMORED} if pieces is None else pieces
    imported: list[bytes] = []

    def reply(call: Call) -> Reply:
        if "attachment-export" in call.argv:
            name = call.argv[-2]
            if name not in held:
                return 1, b""
            os.write(call.pass_fds[0], held[name])
        elif "--import" in call.argv:
            imported.append(call.data or b"")
        elif "--with-colons" in call.argv:
            return 0, listing
        return 0, b""

    return FakeSystem(reply=reply), imported


def _read(
    tmp_path: Path, system: FakeSystem, name: str = VAULT
) -> tuple[bytes, runtime.Key]:
    return workstation.read_subkeys(
        tmp_path / name, PASSWORD, tmp_path, system.ctx(tmp_path)
    )


def test_read_subkeys_refuse_maitre_secrete(tmp_path: Path) -> None:
    system, _ = _system(_listing(FPR, master="+"))

    with pytest.raises(runtime.GpgKeysError, match="maître secrète"):
        _read(tmp_path, system)


def test_read_subkeys_refuse_coffre_maitre(tmp_path: Path) -> None:
    pieces = {"secret_subkeys.asc": ARMORED, "secret_key.asc": b"MAITRE"}
    system, _ = _system(_listing(FPR), pieces)

    with pytest.raises(runtime.GpgKeysError, match=r"secret_key\.asc"):
        _read(tmp_path, system)


@pytest.mark.parametrize("piece", ["secret_key.asc", "secret_key.gpg"])
def test_read_subkeys_refuse_piece_maitre_trop_grosse(
    tmp_path: Path, piece: str
) -> None:
    """Une pièce au-delà de la borne de lecture reste une pièce présente."""
    pieces = {"secret_subkeys.asc": ARMORED, piece: b"x" * 1_000_001}
    system, _ = _system(_listing(FPR), pieces)

    with pytest.raises(runtime.GpgKeysError, match=piece):
        _read(tmp_path, system)


def test_read_subkeys_refuse_empreinte_differente(tmp_path: Path) -> None:
    system, _ = _system(_listing(OTHER))

    with pytest.raises(runtime.GpgKeysError, match="empreinte"):
        _read(tmp_path, system)


def test_read_subkeys_refuse_sans_sous_cle_secrete(tmp_path: Path) -> None:
    system, _ = _system(_listing(FPR, subkey="#"))

    with pytest.raises(runtime.GpgKeysError, match="aucune sous-clé secrète"):
        _read(tmp_path, system)


@pytest.mark.parametrize(
    "name",
    [
        f"gpg-{FPR}-maitre.kdbx",
        f"gpg-{FPR[:-1]}-sous-cles.kdbx",
        f"copie-gpg-{FPR}-sous-cles.kdbx",
        f"gpg-{FPR}-sous-cles.kdbx.bak",
        "coffre.kdbx",
    ],
)
def test_read_subkeys_refuse_nom_inattendu(tmp_path: Path, name: str) -> None:
    system, _ = _system(_listing(FPR))

    with pytest.raises(runtime.GpgKeysError, match="nom attendu"):
        _read(tmp_path, system, name)

    assert system.calls == []


def test_read_subkeys_rend_les_octets_inspectes(tmp_path: Path) -> None:
    system, imported = _system(_listing(FPR))

    data, key = _read(tmp_path, system)

    assert (data, key.fingerprint, key.has_secret) == (b"SOUS-CLES", FPR, False)
    assert imported == [b"SOUS-CLES"]
    exports = [c.argv[-2] for c in system.calls if "attachment-export" in c.argv]
    assert exports.count("secret_subkeys.asc") == 1
