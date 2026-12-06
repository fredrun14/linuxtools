"""Fixtures et en-têtes forgés du module keepass (aucun code amont)."""

import struct
from pathlib import Path

import pytest

_DOSSIER = Path(__file__).resolve().parents[2] / "fixtures" / "keepass"
_SIG1 = bytes.fromhex("03d9a29a")
_SIG2_KDBX = bytes.fromhex("67fb4bb5")
_SIG2_KDB = bytes.fromhex("65fb4bb5")
_UUID_TWOFISH = bytes.fromhex("ad68f29f576f4bb9a36ad47af965346c")
_UUID_AES = bytes.fromhex("31c1f2e6bf714350be5805216afc5aff")


def _champ_tlv(ident: int, valeur: bytes, *, taille_longueur: int) -> bytes:
    """Encode un champ d'en-tête (id, longueur 2 ou 4 octets, valeur)."""
    fmt = "<H" if taille_longueur == 2 else "<I"
    return bytes([ident]) + struct.pack(fmt, len(valeur)) + valeur


def forge_kdbx3_header() -> bytes:
    """Forge un en-tête KDBX 3.1 minimal (version 3.1, champs TLV 16 bits)."""
    corps = _champ_tlv(2, _UUID_AES, taille_longueur=2)
    corps += _champ_tlv(0, b"\r\n\r\n", taille_longueur=2)
    return _SIG1 + _SIG2_KDBX + struct.pack("<HH", 1, 3) + corps


def forge_kdb1_header() -> bytes:
    """Forge un en-tête KDB 1.x (signature 0xB54BFB65, drapeaux, version)."""
    return _SIG1 + _SIG2_KDB + struct.pack("<II", 2, 0x00030002) + bytes(100)


def forge_twofish_header() -> bytes:
    """Forge un en-tête KDBX 4.0 dont le chiffrement est Twofish."""
    corps = _champ_tlv(2, _UUID_TWOFISH, taille_longueur=4)
    corps += _champ_tlv(0, b"\r\n\r\n", taille_longueur=4)
    return _SIG1 + _SIG2_KDBX + struct.pack("<HH", 0, 4) + corps


@pytest.fixture
def dossier_fixtures() -> Path:
    """Dossier des bases KeePassXC factices (mdp `test` ; clé seule pour B)."""
    return _DOSSIER
