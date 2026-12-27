"""Attente, contrôle et lecture de certificats X.509."""

import ipaddress
import re
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Self

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.utils import CryptographyDeprecationWarning
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from cryptography.x509.verification import (
    Criticality,
    ExtensionPolicy,
    Policy,
    PolicyBuilder,
    Store,
    VerificationError,
)

from linuxtools.commands.base import CommandExecutor
from linuxtools.pki.exceptions import AuthorityError, FetchError

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DNS_NAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")
_MAX_NAME = 253
_MAX_SHOWN = 200
MAX_PEM_BYTES = 256 * 1024
OPENSSL = "/usr/bin/openssl"
FETCH_TIMEOUT_S = 10
_MAX_PORT = 65535
# Ligne de ``s_client -state`` écrite seulement après que le service a prouvé
# posséder la clé. La ligne doit être entière : la sortie d'erreur porte aussi les
# noms des certificats.
_KEY_PROOF = "SSL_connect:SSLv3/TLS write finished"
# Bloc PEM dont les marqueurs occupent une ligne entière. ``s_client`` affiche
# aussi les noms des certificats, que le service choisit et où le lecteur PEM
# trouverait un bloc au milieu d'une ligne. ``re.MULTILINE`` ne coupe que sur ``\n``.
_PEM_BLOCK = re.compile(
    r"^-----BEGIN CERTIFICATE-----$.*?^-----END CERTIFICATE-----$",
    re.MULTILINE | re.DOTALL,
)
PUBLIC_BUNDLES = (
    Path("/etc/ssl/certs/ca-certificates.crt"),  # Debian, Fedora récente
    Path("/etc/ssl/certs/ca-bundle.crt"),  # Fedora
)
# Erreurs de ``cryptography`` sur un contenu mal formé : toutes ne dérivent pas
# de ``ValueError``.
_PARSE_ERRORS = (
    ValueError,
    TypeError,  # ``CN`` typé BIT STRING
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


def _extension[T: x509.ExtensionType](
    certificate: x509.Certificate, kind: type[T]
) -> T | None:
    """Valeur d'une extension, None si elle est absente."""
    try:
        return certificate.extensions.get_extension_for_class(kind).value
    except x509.ExtensionNotFound:
        return None


def _is_ca(certificate: x509.Certificate) -> bool:
    """Vrai si ``BasicConstraints.ca`` est déclaré."""
    constraints = _extension(certificate, x509.BasicConstraints)
    return constraints is not None and constraints.ca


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


class Cause(StrEnum):
    """Raison d'un refus."""

    UNREADABLE = "certificat illisible"
    EXPIRED = "expiré"
    NOT_YET_VALID = "pas encore valide"
    NAME = "mauvais nom"
    AUTHORITY = "autre autorité"
    USAGE = "mauvais usage"


@dataclass(frozen=True)
class Refusal:
    """Une cause de refus, avec la valeur attendue et la valeur trouvée."""

    cause: Cause
    expected: str
    found: str


@dataclass(frozen=True)
class Verdict:
    """Résultat d'un contrôle ; ``bool(verdict)`` vaut ``accepted``.

    Attributes:
        refusals: Toutes les causes de refus ; vide si accepté.
        serial: Numéro de série en hexadécimal, None si illisible.
        expires: Fin de validité, None si illisible.
    """

    refusals: tuple[Refusal, ...]
    serial: str | None = None
    expires: datetime | None = None

    @property
    def accepted(self) -> bool:
        """Vrai si aucune cause de refus."""
        return not self.refusals

    def __bool__(self) -> bool:
        """``accepted`` : ``if verdict:`` n'accepte jamais un refus."""
        return self.accepted


_USAGES = {
    Usage.CLIENT: ExtendedKeyUsageOID.CLIENT_AUTH,
    Usage.SERVER: ExtendedKeyUsageOID.SERVER_AUTH,
}

_Check = Callable[
    [x509.Certificate, Sequence[x509.Certificate], Expected, datetime],
    Refusal | None,
]


def _moment(instant: datetime) -> str:
    """Date et heure UTC affichées dans un refus."""
    return f"{instant:%Y-%m-%d %H:%M} UTC"


def _check_dates(
    leaf: x509.Certificate,
    _chain: Sequence[x509.Certificate],
    _expected: Expected,
    now: datetime,
) -> Refusal | None:
    wanted = f"valide au {_moment(now)}"
    if now < leaf.not_valid_before_utc:
        found = f"début de validité le {_moment(leaf.not_valid_before_utc)}"
        return Refusal(Cause.NOT_YET_VALID, wanted, found)
    if now > leaf.not_valid_after_utc:
        found = f"fin de validité le {_moment(leaf.not_valid_after_utc)}"
        return Refusal(Cause.EXPIRED, wanted, found)
    return None


def _covers(pattern: str, name: str) -> bool:
    """Vrai si le nom DNS d'un certificat serveur couvre le nom attendu.

    Un joker ``*.x.fr`` couvre ``a.x.fr``, ni ``x.fr`` ni ``a.b.x.fr``.
    """
    if not pattern.isascii():
        return False
    pattern = pattern.lower()
    if pattern.startswith("*."):
        # Suffixe non vide : « *. » couvrirait tout nom d'un seul mot.
        suffix = pattern.removeprefix("*.")
        return suffix != "" and name.partition(".")[2] == suffix
    return pattern == name


def _common_names(leaf: x509.Certificate) -> list[str]:
    """Valeurs des ``CN`` du sujet."""
    return [
        str(item.value)
        for item in leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    ]


def _same(value: str, name: str) -> bool:
    """Égalité sans tenir compte de la casse, limitée à l'ASCII."""
    return value.isascii() and value.lower() == name


def _check_server_name(leaf: x509.Certificate, name: str) -> Refusal | None:
    """Un nom DNS du certificat doit couvrir le nom ; le ``CN`` ne compte pas."""
    alternative = _extension(leaf, x509.SubjectAlternativeName)
    names = alternative.get_values_for_type(x509.DNSName) if alternative else []
    if any(_covers(pattern, name) for pattern in names):
        return None
    found = _printable(", ".join(names)) if names else "aucun nom DNS"
    return Refusal(Cause.NAME, name, found)


def _check_client_name(leaf: x509.Certificate, name: str) -> Refusal | None:
    """Un seul nom, de type DNS, et un ``CN`` unique, tous deux égaux au nom."""
    names = list(_extension(leaf, x509.SubjectAlternativeName) or [])
    common = _common_names(leaf)
    if (
        len(names) == 1
        and isinstance(names[0], x509.DNSName)
        and _same(names[0].value, name)
        and len(common) == 1
        and _same(common[0], name)
    ):
        return None
    shown = [
        item.value
        if isinstance(item, x509.DNSName)
        else f"{type(item).__name__} {item.value}"
        for item in names
    ]
    found = (
        f"noms : {', '.join(shown) or 'aucun'} ; CN : {', '.join(common) or 'aucun'}"
    )
    return Refusal(Cause.NAME, f"le seul nom {name}, et le même CN", _printable(found))


def _check_name(
    leaf: x509.Certificate,
    _chain: Sequence[x509.Certificate],
    expected: Expected,
    _now: datetime,
) -> Refusal | None:
    judge = _check_client_name if expected.usage is Usage.CLIENT else _check_server_name
    return judge(leaf, expected.name)


def _ca_policy(usage: Usage) -> ExtensionPolicy:
    """Règles des CA : un usage restreint doit permettre l'usage attendu.

    Par défaut, le vérificateur « client » exige ``clientAuth`` de toute CA
    restreinte : un intermédiaire public « serveur seulement » serait refusé, et
    une CA « client seulement » accepterait un certificat serveur.
    """

    def permits(
        _policy: Policy,
        _certificate: x509.Certificate,
        usages: x509.ExtendedKeyUsage | None,
    ) -> None:
        allowed = {_USAGES[usage], ExtendedKeyUsageOID.ANY_EXTENDED_KEY_USAGE}
        if usages is not None and not allowed.intersection(usages):
            msg = "la CA ne permet pas cet usage"
            raise ValueError(msg)

    return ExtensionPolicy.webpki_defaults_ca().may_be_present(
        x509.ExtendedKeyUsage, Criticality.AGNOSTIC, permits
    )


def _check_authority(
    leaf: x509.Certificate,
    chain: Sequence[x509.Certificate],
    expected: Expected,
    now: datetime,
) -> Refusal | None:
    # La chaîne est jugée à la date valide la plus proche : un certificat expiré
    # ne doit pas masquer une mauvaise autorité.
    when = min(max(now, leaf.not_valid_before_utc), leaf.not_valid_after_utc)
    builder = (
        PolicyBuilder()
        .store(Store(list(expected.authority.roots)))
        .time(when)
        # ``permit_all`` pour la feuille : son nom et son usage sont jugés par
        # les autres contrôles, pour donner toutes les causes.
        .extension_policies(
            ca_policy=_ca_policy(expected.usage),
            ee_policy=ExtensionPolicy.permit_all(),
        )
    )
    try:
        builder.build_client_verifier().verify(leaf, list(chain))
    # Capture défensive : les erreurs de lecture, attendues de la seule étape de
    # décodage, sont aussi rattrapées ici. Un intermédiaire hostile n'a produit
    # que des ``VerificationError`` aux essais ; toute autre erreur sur son
    # contenu vaudrait refus, jamais acceptation.
    except (VerificationError, *_PARSE_ERRORS):
        found = f"émetteur {_printable(leaf.issuer.rfc4514_string())}"
        return Refusal(Cause.AUTHORITY, expected.authority.label, found)
    return None


def _check_usage(
    leaf: x509.Certificate,
    _chain: Sequence[x509.Certificate],
    expected: Expected,
    _now: datetime,
) -> Refusal | None:
    wanted = _USAGE_NAMES[expected.usage]
    # Le vérificateur de chaîne accepte une CA comme feuille : refus explicite.
    if _is_ca(leaf):
        return Refusal(Cause.USAGE, wanted, "certificat d'autorité")
    declared = list(_extension(leaf, x509.ExtendedKeyUsage) or [])
    wanted_oid = _USAGES[expected.usage]
    # Client : cet usage et rien d'autre (Q-14). Serveur : au moins celui-ci.
    if expected.usage is Usage.CLIENT:
        allowed = set(declared) == {wanted_oid}
    else:
        allowed = wanted_oid in declared
    if allowed:
        return None
    found = ", ".join(_usage_name(usage) for usage in declared)
    return Refusal(Cause.USAGE, wanted, _printable(found) or "aucun usage déclaré")


_USAGE_NAMES = {Usage.CLIENT: "client", Usage.SERVER: "serveur"}


def _usage_name(oid: x509.ObjectIdentifier) -> str:
    """Nom d'un usage déclaré ; son OID s'il n'est ni client ni serveur."""
    return next(
        (_USAGE_NAMES[usage] for usage, known in _USAGES.items() if known == oid),
        oid.dotted_string,
    )


_CHECKS: tuple[_Check, ...] = (
    _check_dates,
    _check_name,
    _check_authority,
    _check_usage,
)


_UNREADABLE = Verdict(
    (
        Refusal(
            Cause.UNREADABLE,
            f"un certificat PEM de {MAX_PEM_BYTES // 1024} Kio au plus",
            "contenu illisible",
        ),
    )
)


def check(pem: bytes, expected: Expected, *, now: datetime | None = None) -> Verdict:
    """Juge le premier certificat d'un PEM ; les suivants servent d'intermédiaires.

    Ne dit rien d'une éventuelle révocation. L'extension ``KeyUsage`` de la
    feuille n'est pas jugée.

    Args:
        pem: Contenu PEM, non fiable.
        expected: Nom, usage et autorité attendus.
        now: Instant du contrôle, avec fuseau ; maintenant par défaut.

    Returns:
        Le verdict ; un contenu illisible est un refus, pas une exception.
    """
    if now is not None and now.utcoffset() is None:
        msg = "l'instant du contrôle doit avoir un fuseau"
        raise ValueError(msg)
    # En UTC : les dates affichées dans un refus le sont toutes.
    instant = (now or datetime.now(UTC)).astimezone(UTC)
    if len(pem) > MAX_PEM_BYTES:
        return _UNREADABLE
    try:
        leaf, *chain = x509.load_pem_x509_certificates(pem)
        # Lecture immédiate de tout ce que les contrôles liront : un champ mal
        # formé n'est décodé qu'au premier accès.
        leaf.extensions  # noqa: B018 - force le décodage
        leaf.subject.rfc4514_string()
        leaf.issuer.rfc4514_string()
        serial = format(leaf.serial_number, "x")
        expires = leaf.not_valid_after_utc
    except _PARSE_ERRORS:
        # Texte fixe : ni le contenu ni le message de la bibliothèque, le fichier
        # peut aussi contenir une clé.
        return _UNREADABLE
    found = (test(leaf, chain, expected, instant) for test in _CHECKS)
    return Verdict(tuple(item for item in found if item), serial, expires)


def _connect_host(host: str) -> str:
    """Écrit l'hôte pour ``-connect`` : adresse IP ou nom DNS.

    Raises:
        ValueError: Hôte invalide ; une adresse à zone (``%``) est refusée.
    """
    if "%" not in host:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return _dns_name(host)
        return f"[{address}]" if isinstance(address, ipaddress.IPv6Address) else host
    msg = f"hôte invalide : {host!r}"
    raise ValueError(msg)


def fetch_presented(
    host: str, port: int, *, server_name: str, executor: CommandExecutor
) -> bytes:
    """Récupère la chaîne présentée par un service TLS, sans la juger.

    Args:
        host: Nom DNS ou adresse IP à joindre.
        port: Port TCP, de 1 à 65535.
        server_name: Nom demandé au service (SNI) ; NPM choisit son certificat avec.
        executor: Lance ``openssl``.

    Returns:
        Blocs PEM présentés, non fiables, à passer à ``check``.

    Raises:
        ValueError: Hôte, port ou nom invalide.
        FetchError: Service injoignable, muet, sans certificat, ou qui ne prouve
            pas posséder la clé du certificat qu'il montre.
    """
    target = _connect_host(host)
    if not 1 <= port <= _MAX_PORT:
        msg = f"port invalide : {port}"
        raise ValueError(msg)
    command = [
        OPENSSL,
        "s_client",
        "-connect",
        f"{target}:{port}",
        "-servername",
        _dns_name(server_name),
        "-showcerts",
        "-state",
        # Sans l'échange de clé RSA (TLS 1.2), où le service ne signe rien.
        "-cipher",
        "DEFAULT:!kRSA",
    ]
    failure = f"aucun certificat reçu de {target}:{port}"
    try:
        # ``probe`` : une lecture, faite aussi quand l'exécuteur simule.
        result = executor.run(command, stdin="", timeout=FETCH_TIMEOUT_S, probe=True)
    except UnicodeDecodeError as exc:
        raise FetchError(failure) from exc
    # Code retour ignoré : un service mTLS rend 1 en montrant son certificat.
    blocks = _PEM_BLOCK.findall(result.stdout)
    if not blocks:
        if not Path(OPENSSL).is_file():
            msg = f"openssl introuvable : {OPENSSL}"
            raise FetchError(msg)
        raise FetchError(failure)
    # ``split("\n")`` : ``splitlines`` couperait aussi sur d'autres caractères,
    # qu'un nom hostile peut contenir.
    if _KEY_PROOF not in result.stderr.split("\n"):
        msg = (
            "le service n'a pas prouvé posséder la clé de son certificat : "
            f"{target}:{port}"
        )
        raise FetchError(msg)
    return "".join(f"{block}\n" for block in blocks).encode()
