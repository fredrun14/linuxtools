"""Fixtures et en-têtes forgés du module keepass (aucun code amont)."""

import base64
import gzip
import hashlib
import hmac
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from uuid import UUID

import pytest
from Cryptodome.Cipher import AES
from Cryptodome.Util.Padding import pad

from linuxtools.keepass._kdbx import parse_xml

_DOSSIER = Path(__file__).resolve().parents[2] / "fixtures" / "keepass"
_SIG1 = bytes.fromhex("03d9a29a")
_SIG2_KDBX = bytes.fromhex("67fb4bb5")
_SIG2_KDB = bytes.fromhex("65fb4bb5")
_UUID_TWOFISH = bytes.fromhex("ad68f29f576f4bb9a36ad47af965346c")
_UUID_AES = bytes.fromhex("31c1f2e6bf714350be5805216afc5aff")
_UUID_AESKDF = bytes.fromhex("7c02bb8279a74ac0927d114a00648238")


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


def variant(
    entrees: list[tuple[int, bytes, bytes]], *, version: bytes = b"\x00\x01"
) -> bytes:
    """Encode un VariantDictionary (type, nom, valeur) écrit depuis la spécification."""
    corps = b"".join(
        bytes([t]) + struct.pack("<I", len(n)) + n + struct.pack("<I", len(v)) + v
        for t, n, v in entrees
    )
    return version + corps + b"\x00"


def kdf_aes(
    *, tours: int = 1, sel: bytes = bytes(32)
) -> list[tuple[int, bytes, bytes]]:
    """Paramètres AES-KDF d'un en-tête KDBX 4."""
    return [
        (0x42, b"$UUID", _UUID_AESKDF),
        (0x05, b"R", struct.pack("<Q", tours)),
        (0x42, b"S", sel),
    ]


def inner(xml: bytes, *champs: tuple[int, bytes], flux: int = 3) -> bytes:
    """Assemble l'en-tête interne (flux, clé de flux nulle, `champs`) et le XML."""
    tous = [(1, struct.pack("<I", flux)), (2, bytes(64)), *champs]
    corps = b"".join(_champ_tlv(i, v, taille_longueur=4) for i, v in tous)
    return corps + _champ_tlv(0, b"", taille_longueur=4) + xml


def forge_kdbx4(
    contenu: bytes,
    cle: bytes,
    *,
    champs: dict[int, bytes | None] | None = None,
    kdf: list[tuple[int, bytes, bytes]] | None = None,
    chiffre: bytes | None = None,
    gzip_actif: bool = True,
) -> bytes:
    """Forge une base KDBX 4.0 valide (AES-256, AES-KDF 1 tour) depuis la spécification.

    Graine et IV sont fixes (déterministe), le contenu est coupé en blocs de 64 octets.

    Args:
        contenu: en-tête interne et XML en clair (voir `inner`).
        cle: clé composite.
        champs: champs d'en-tête à remplacer ; `None` supprime le champ.
        kdf: paramètres KDF de l'en-tête (défaut : AES-KDF 1 tour).
        chiffre: octets chiffrés à mettre tels quels à la place du contenu.
        gzip_actif: compresse le contenu et l'annonce (sinon : annonce sans gzip).
    """
    graine, iv = bytes(range(32)), bytes(range(16))
    entete = {
        2: _UUID_AES,
        3: struct.pack("<I", 1),
        4: graine,
        7: iv,
        11: variant(kdf or kdf_aes()),
    }
    for ident, valeur in (champs or {}).items():
        if valeur is None:
            del entete[ident]
        else:
            entete[ident] = valeur
    octets = _SIG1 + _SIG2_KDBX + struct.pack("<HH", 0, 4)
    octets += b"".join(_champ_tlv(i, v, taille_longueur=4) for i, v in entete.items())
    octets += _champ_tlv(0, b"\r\n\r\n", taille_longueur=4)
    # Dérivation : AES-KDF 1 tour (clé = sel nul), SHA-256, puis clés de la norme
    transformee = hashlib.sha256(AES.new(bytes(32), AES.MODE_ECB).encrypt(cle)).digest()
    base = graine + transformee
    cle_aes, base_hmac = hashlib.sha256(base).digest(), hashlib.sha512(base + b"\x01")
    cle_hmac = hashlib.sha512(b"\xff" * 8 + base_hmac.digest()).digest()
    en_tete = octets
    octets += hashlib.sha256(en_tete).digest()
    octets += hmac.new(cle_hmac, en_tete, "sha256").digest()
    clair = gzip.compress(contenu) if gzip_actif else contenu
    chiffre = chiffre or AES.new(cle_aes, AES.MODE_CBC, iv).encrypt(pad(clair, 16))
    blocs = [chiffre[i : i + 64] for i in range(0, len(chiffre), 64)] + [b""]
    for i, bloc in enumerate(blocs):
        tete = struct.pack("<QI", i, len(bloc))
        cle_bloc = hashlib.sha512(struct.pack("<Q", i) + base_hmac.digest()).digest()
        octets += hmac.new(cle_bloc, tete + bloc, "sha256").digest()
        octets += struct.pack("<I", len(bloc)) + bloc
    return octets


@pytest.fixture
def dossier_fixtures() -> Path:
    """Dossier des bases KeePassXC factices (mdp `test` ; clé seule pour B)."""
    return _DOSSIER


def uuid_b64(n: int) -> str:
    """UUID factice numéro `n`, tel qu'écrit dans le XML (base64 de 16 octets)."""
    return base64.b64encode(UUID(int=n).bytes).decode()


def _string(cle: str, valeur: str, *, protege: bool = False) -> str:
    """Un `String` d'entrée KeePass."""
    attr = ' Protected="True"' if protege else ""
    return f"<String><Key>{cle}</Key><Value{attr}>{valeur}</Value></String>"


_ARBRE = f"""<KeePassFile>
<Meta>
 <MemoryProtection><ProtectTitle>False</ProtectTitle>
  <ProtectUserName>False</ProtectUserName><ProtectPassword>True</ProtectPassword>
  <ProtectURL>False</ProtectURL><ProtectNotes>False</ProtectNotes></MemoryProtection>
 <RecycleBinEnabled>True</RecycleBinEnabled>
 <RecycleBinUUID>{uuid_b64(4)}</RecycleBinUUID>
 <HistoryMaxItems>10</HistoryMaxItems>
</Meta>
<Root>
 <Group><UUID>{uuid_b64(1)}</UUID><Name>Racine</Name><Notes>n-racine</Notes>
  <IconID>48</IconID>
  <Entry><UUID>{uuid_b64(10)}</UUID><IconID>3</IconID><Tags>a;b</Tags>
   {_string("Title", "site")}{_string("UserName", "alice")}
   {_string("Password", "s3cret", protege=True)}
   {_string("URL", "https://example.org")}{_string("Notes", "une note")}
   {_string("Perso", "valeur")}
   <AutoType><Enabled>True</Enabled><DefaultSequence>{{USERNAME}}</DefaultSequence>
    <Association><Window>w1</Window><KeystrokeSequence>k1</KeystrokeSequence>
    </Association></AutoType>
   <History><Entry><UUID>{uuid_b64(10)}</UUID>{_string("Title", "ancien")}</Entry>
   </History>
  </Entry>
  <Group><UUID>{uuid_b64(2)}</UUID><Name>Web</Name><Notes/><IconID>1</IconID>
   <Entry><UUID>{uuid_b64(11)}</UUID>{_string("Title", "autre")}
    {_string("UserName", "bob")}</Entry>
   <Group><UUID>{uuid_b64(3)}</UUID><Name>Profond</Name>
    <Entry><UUID>{uuid_b64(13)}</UUID>{_string("Title", "fond")}</Entry>
   </Group>
  </Group>
  <Group><UUID>{uuid_b64(4)}</UUID><Name>Corbeille</Name>
   <Entry><UUID>{uuid_b64(12)}</UUID>{_string("Title", "vieux")}</Entry>
  </Group>
 </Group>
</Root>
</KeePassFile>"""


@pytest.fixture
def arbre() -> ET.Element:
    """Petit document KeePass en mémoire : 4 groupes, 4 entrées, un historique."""
    return parse_xml(_ARBRE.encode())
