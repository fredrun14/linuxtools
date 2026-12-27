"""Attente, contrôle et lecture de certificats X.509."""

import re
import warnings
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Self

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.utils import CryptographyDeprecationWarning

from linuxtools.pki.exceptions import AuthorityError

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DNS_NAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")
_MAX_NAME = 253
_MAX_SHOWN = 200
PUBLIC_BUNDLES = (
    Path("/etc/ssl/certs/ca-certificates.crt"),  # Debian, Fedora récente
    Path("/etc/ssl/certs/ca-bundle.crt"),  # Fedora
)
# Erreurs de ``cryptography`` sur un contenu mal formé : toutes ne dérivent pas
# de ``ValueError``.
_PARSE_ERRORS = (
    ValueError,
    UnsupportedAlgorithm,
    x509.DuplicateExtension,
    x509.InvalidVersion,
    x509.UnsupportedGeneralNameType,
)


class Usage(StrEnum):
    """Rôle attendu du certificat."""

    CLIENT = "client"
    SERVER = "server"


def _printable(text: str) -> str:
    """Rend affichable un texte tiré d'un certificat : borné, sans contrôle."""
    return "".join(c if c.isprintable() else "?" for c in text)[:_MAX_SHOWN]


def _is_ca(certificate: x509.Certificate) -> bool:
    """Vrai si ``BasicConstraints.ca`` est déclaré."""
    try:
        constraints = certificate.extensions.get_extension_for_class(
            x509.BasicConstraints
        )
    except x509.ExtensionNotFound:
        return False
    return constraints.value.ca


@dataclass(frozen=True)
class Authority:
    """Autorité attendue : ``Authority.public()`` ou ``Authority.private(racine)``.

    Attributes:
        label: Nom affiché dans un refus.
        roots: Certificats racine de confiance.
    """

    label: str
    roots: tuple[x509.Certificate, ...]

    @classmethod
    def public(cls) -> Self:
        """Autorités publiques installées sur la machine.

        Raises:
            AuthorityError: Aucun fichier d'autorités, ou fichier illisible.
        """
        bundle = next((path for path in PUBLIC_BUNDLES if path.is_file()), None)
        if bundle is None:
            msg = "aucun fichier d'autorités publiques sur cette machine"
            raise AuthorityError(msg)
        try:
            # Une autorité publique livrée par la distribution a un numéro de
            # série non positif : ``cryptography`` l'accepte encore mais alerte.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", CryptographyDeprecationWarning)
                roots = x509.load_pem_x509_certificates(bundle.read_bytes())
        except (OSError, *_PARSE_ERRORS) as exc:
            msg = f"autorités publiques illisibles : {bundle}"
            raise AuthorityError(msg) from exc
        return cls("autorités publiques", tuple(roots))

    @classmethod
    def private(cls, root: Path) -> Self:
        """CA privée désignée par son certificat racine.

        Raises:
            AuthorityError: Fichier illisible, qui ne contient pas exactement un
                certificat, ou dont le certificat n'est pas une CA.
        """
        try:
            certificates = x509.load_pem_x509_certificates(root.read_bytes())
            is_ca = _is_ca(certificates[0])
            subject = certificates[0].subject.rfc4514_string()
        except (OSError, *_PARSE_ERRORS) as exc:
            msg = f"racine illisible : {root}"
            raise AuthorityError(msg) from exc
        if len(certificates) != 1:
            msg = f"la racine doit contenir un seul certificat : {root}"
            raise AuthorityError(msg)
        if not is_ca:
            msg = f"le certificat n'est pas une autorité (CA) : {root}"
            raise AuthorityError(msg)
        return cls(f"CA privée « {_printable(subject)} »", (certificates[0],))


def _dns_name(value: str) -> str:
    """Rend le nom en minuscules.

    Raises:
        ValueError: Nom vide, joker ou mal formé.
    """
    # ``isascii`` avant ``lower`` : le signe Kelvin deviendrait la lettre « k ».
    name = value.lower() if value.isascii() else ""
    if len(name) > _MAX_NAME or not _DNS_NAME.fullmatch(name):
        msg = f"nom DNS invalide : {value!r}"
        raise ValueError(msg)
    return name


@dataclass(frozen=True)
class Expected:
    """Ce que le certificat doit prouver ; les trois champs sont obligatoires.

    Raises:
        ValueError: Nom vide, joker ou mal formé.
    """

    name: str
    usage: Usage
    authority: Authority

    def __post_init__(self) -> None:
        """Valide le nom et le met en minuscules."""
        object.__setattr__(self, "name", _dns_name(self.name))
