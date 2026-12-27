"""Jugement d'un certificat : `check`."""

import base64
from datetime import UTC, datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from linuxtools.pki import (
    Authority,
    Cause,
    Expected,
    Refusal,
    Usage,
    Verdict,
    check,
)
from linuxtools.pki.certificate import MAX_PEM_BYTES

from .conftest import CLIENT, NOW, SERVER, Issued, make_ca, make_leaf

_JOUR = timedelta(days=1)


def _attendu(racine: Issued, nom: str = "npm", usage: Usage = Usage.SERVER) -> Expected:
    return Expected(nom, usage, Authority("test", (racine.cert,)))


def _causes(verdict: Verdict) -> list[Cause]:
    return [refus.cause for refus in verdict.refusals]


@pytest.mark.parametrize(
    ("cas", "refus"),
    [
        (
            "expiré",
            Refusal(
                Cause.EXPIRED,
                "valide au 2026-06-15 12:00 UTC",
                "fin de validité le 2026-06-14 12:00 UTC",
            ),
        ),
        (
            "futur",
            Refusal(
                Cause.NOT_YET_VALID,
                "valide au 2026-06-15 12:00 UTC",
                "début de validité le 2026-06-16 12:00 UTC",
            ),
        ),
        ("nom", Refusal(Cause.NAME, "npm", "autre")),
        ("autorité", Refusal(Cause.AUTHORITY, "test", "émetteur CN=Autre racine")),
        ("usage", Refusal(Cause.USAGE, "serveur", "client")),
    ],
)
def test_check_refuse_avec_sa_cause(root: Issued, cas: str, refus: Refusal) -> None:
    # Arrange
    feuilles = {
        "expiré": lambda: make_leaf(root, not_after=NOW - _JOUR),
        "futur": lambda: make_leaf(root, not_before=NOW + _JOUR),
        "nom": lambda: make_leaf(root, "autre"),
        "autorité": lambda: make_leaf(make_ca("Autre racine")),
        "usage": lambda: make_leaf(root, usages=(CLIENT,)),
    }
    feuille = feuilles[cas]()

    # Act
    verdict = check(feuille.pem, _attendu(root), now=NOW)

    # Assert
    assert not verdict.accepted
    assert verdict.refusals == (refus,)
    assert verdict.serial == format(feuille.cert.serial_number, "x")
    assert verdict.expires == feuille.cert.not_valid_after_utc


@pytest.mark.parametrize("cas", ["client", "serveur", "joker", "casse"])
def test_check_accepte_un_certificat_conforme(root: Issued, cas: str) -> None:
    # Arrange
    nom, usage, feuille = {
        "client": ("npm", Usage.CLIENT, make_leaf(root, usages=(CLIENT,))),
        "serveur": ("npm", Usage.SERVER, make_leaf(root)),
        "joker": (
            "llm.ricfasohel.fr",
            Usage.SERVER,
            make_leaf(root, "*.ricfasohel.fr"),
        ),
        "casse": ("npm", Usage.SERVER, make_leaf(root, "NPM")),
    }[cas]

    # Act
    verdict = check(feuille.pem, _attendu(root, nom, usage), now=NOW)

    # Assert
    assert verdict.refusals == ()
    assert verdict.accepted


@pytest.mark.parametrize(
    ("usages_ca", "usage", "accepte"),
    [
        # Intermédiaire public « serveur seulement »
        ((SERVER,), Usage.SERVER, True),
        ((CLIENT,), Usage.CLIENT, True),
        ((SERVER,), Usage.CLIENT, False),
        ((CLIENT,), Usage.SERVER, False),
    ],
)
def test_check_juge_l_usage_permis_a_l_intermediaire(
    root: Issued,
    usages_ca: tuple[x509.ObjectIdentifier],
    usage: Usage,
    accepte: bool,
) -> None:
    # Arrange : la feuille a toujours le bon usage, seul celui de la CA varie
    inter = make_ca("Intermédiaire", issuer=root, usages=usages_ca)
    propre = CLIENT if usage is Usage.CLIENT else SERVER
    feuille = make_leaf(inter, usages=(propre,))

    # Act
    verdict = check(feuille.pem + inter.pem, _attendu(root, usage=usage), now=NOW)

    # Assert
    assert _causes(verdict) == ([] if accepte else [Cause.AUTHORITY])


@pytest.mark.parametrize(
    ("cas", "causes"),
    [
        ("nom", [Cause.EXPIRED, Cause.NAME]),
        ("autorité", [Cause.EXPIRED, Cause.AUTHORITY]),
        ("tout", [Cause.EXPIRED, Cause.NAME, Cause.AUTHORITY, Cause.USAGE]),
    ],
)
def test_check_donne_toutes_les_causes(
    root: Issued, cas: str, causes: list[Cause]
) -> None:
    # Arrange
    emetteur = root if cas == "nom" else make_ca("Autre racine")
    feuille = make_leaf(
        emetteur,
        "npm" if cas == "autorité" else "autre",
        usages=(CLIENT,) if cas == "tout" else (SERVER,),
        not_after=NOW - _JOUR,
    )

    # Act
    verdict = check(feuille.pem, _attendu(root), now=NOW)

    # Assert
    assert _causes(verdict) == causes


@pytest.mark.parametrize("sens", ["privée attendue", "publique attendue"])
def test_check_refuse_l_autre_autorite(root: Issued, sens: str) -> None:
    # Arrange : deux autorités sans lien entre elles
    publique = make_ca("Publique imitée")
    emetteur, racine = (
        (publique, root) if sens == "privée attendue" else (root, publique)
    )

    # Act
    verdict = check(make_leaf(emetteur).pem, _attendu(racine), now=NOW)

    # Assert
    assert _causes(verdict) == [Cause.AUTHORITY]


@pytest.mark.parametrize("nom", ["ricfasohel.fr", "a.b.ricfasohel.fr"])
def test_check_joker_ne_couvre_qu_un_niveau(root: Issued, nom: str) -> None:
    # Arrange
    feuille = make_leaf(root, "*.ricfasohel.fr")

    # Act
    verdict = check(feuille.pem, _attendu(root, nom), now=NOW)

    # Assert
    assert _causes(verdict) == [Cause.NAME]


def test_check_serveur_refuse_le_cn_seul(root: Issued) -> None:
    # Arrange : aucun nom alternatif
    feuille = make_leaf(root, "npm", names=())

    # Act
    verdict = check(feuille.pem, _attendu(root), now=NOW)

    # Assert
    assert verdict.refusals == (Refusal(Cause.NAME, "npm", "aucun nom DNS"),)


@pytest.mark.parametrize(
    "names",
    [
        [x509.DNSName("npm"), x509.DNSName("autre")],
        [x509.DNSName("npm"), x509.RFC822Name("a@b.fr")],
        [x509.DNSName("*.ricfasohel.fr")],
        [x509.RFC822Name("a@b.fr")],
        [],
    ],
    ids=["deux-dns", "dns-et-mail", "joker", "mail-seul", "aucun"],
)
def test_check_client_refuse_un_nom_supplementaire(
    root: Issued, names: list[x509.GeneralName]
) -> None:
    # Arrange
    feuille = make_leaf(root, names=names, usages=(CLIENT,))

    # Act
    verdict = check(feuille.pem, _attendu(root, usage=Usage.CLIENT), now=NOW)

    # Assert
    assert _causes(verdict) == [Cause.NAME]


@pytest.mark.parametrize(
    "cns",
    [["autre"], [], ["npm", "autre"], ["npm", "npm"]],
    ids=["autre", "absent", "deux", "double"],
)
def test_check_client_refuse_un_cn_different(root: Issued, cns: list[str]) -> None:
    # Arrange
    feuille = make_leaf(root, cns=cns, names=[x509.DNSName("npm")], usages=(CLIENT,))

    # Act
    verdict = check(feuille.pem, _attendu(root, usage=Usage.CLIENT), now=NOW)

    # Assert
    assert _causes(verdict) == [Cause.NAME]


@pytest.mark.parametrize(
    "usages",
    [
        (CLIENT, SERVER),
        (CLIENT, x509.ObjectIdentifier("2.5.29.37.0")),
        (SERVER,),
        None,
    ],
    ids=["et-serveur", "et-tout-usage", "serveur-seul", "non-declare"],
)
def test_check_client_refuse_l_usage_serveur_en_plus(
    root: Issued, usages: tuple[x509.ObjectIdentifier, ...] | None
) -> None:
    # Arrange
    feuille = make_leaf(root, usages=usages)

    # Act
    verdict = check(feuille.pem, _attendu(root, usage=Usage.CLIENT), now=NOW)

    # Assert
    assert _causes(verdict) == [Cause.USAGE]


def test_check_refuse_un_usage_non_declare(root: Issued) -> None:
    # Arrange
    feuille = make_leaf(root, usages=None)

    # Act
    verdict = check(feuille.pem, _attendu(root), now=NOW)

    # Assert
    assert verdict.refusals == (Refusal(Cause.USAGE, "serveur", "aucun usage déclaré"),)


@pytest.mark.parametrize("cas", ["intermédiaire", "racine"])
def test_check_refuse_un_certificat_d_autorite(root: Issued, cas: str) -> None:
    # Arrange : une CA au bon nom et au bon usage, présentée comme composant
    autorite = make_ca("npm", issuer=root, usages=(SERVER,))
    presente, nom = (autorite, "npm") if cas == "intermédiaire" else (root, "npm")

    # Act
    verdict = check(presente.pem, _attendu(root, nom), now=NOW)

    # Assert
    assert not verdict.accepted
    assert Refusal(Cause.USAGE, "serveur", "certificat d'autorité") in (
        verdict.refusals
    )


def test_check_refuse_une_chaine_sans_intermediaire(root: Issued) -> None:
    # Arrange
    inter = make_ca("Intermédiaire", issuer=root)
    feuille = make_leaf(inter)

    # Act
    sans = check(feuille.pem, _attendu(root), now=NOW)
    avec = check(feuille.pem + inter.pem, _attendu(root), now=NOW)

    # Assert
    assert _causes(sans) == [Cause.AUTHORITY]
    assert avec.accepted


def _corrompu(pem: bytes) -> bytes:
    lignes = pem.splitlines()
    lignes[1] = b"A" * len(lignes[1])
    return b"\n".join(lignes)


@pytest.mark.parametrize(
    "cas",
    [
        "vide",
        "texte",
        "tronqué",
        "corrompu",
        "trop gros",
        "extension double",
        "version inconnue",
        "nom non géré",
    ],
)
def test_check_contenu_illisible_est_un_refus(root: Issued, cas: str) -> None:
    # Arrange
    bon = make_leaf(root)
    contenus = {
        "vide": b"",
        "texte": b"ceci n'est pas un certificat",
        "tronqué": bon.pem[: len(bon.pem) // 2],
        "corrompu": _corrompu(bon.pem),
        # Certificat valide, mais contenu au-delà de la borne
        "trop gros": bon.pem + b"#" * MAX_PEM_BYTES,
        "extension double": _extension_double(bon),
        # Version X.509 v3 (2) remplacée par 8
        "version inconnue": _reecrit(bon, b"\xa0\x03\x02\x01\x02", b"\x02\x01\x07"),
        # Nom DNS (0x82) devenu une adresse X.400 (0xa3)
        "nom non géré": _reecrit(bon, b"\x82\x03npm", b"\xa3\x03npm"),
    }

    # Act
    verdict = check(contenus[cas], _attendu(root), now=NOW)

    # Assert
    assert verdict == Verdict(
        (
            Refusal(
                Cause.UNREADABLE,
                "un certificat PEM de 256 Kio au plus",
                "contenu illisible",
            ),
        )
    )


def _reecrit(issued: Issued, avant: bytes, apres: bytes) -> bytes:
    """Réécrit une seule suite d'octets du DER ; ``apres`` peut n'en être que la fin."""
    der = issued.cert.public_bytes(serialization.Encoding.DER)
    assert der.count(avant) == 1
    return _pem(der.replace(avant, avant[: len(avant) - len(apres)] + apres))


def _extension_double(issued: Issued) -> bytes:
    """Certificat dont une extension est répétée."""
    # 2.5.29.37 (usage étendu) devient 2.5.29.19 (contraintes de base).
    return _reecrit(issued, b"\x06\x03\x55\x1d\x25", b"\x06\x03\x55\x1d\x13")


def _pem(der: bytes) -> bytes:
    corps = base64.encodebytes(der)
    return b"-----BEGIN CERTIFICATE-----\n" + corps + b"-----END CERTIFICATE-----\n"


def test_check_neutralise_les_caracteres_de_controle(root: Issued) -> None:
    # Arrange : séquence d'effacement d'écran dans les textes du certificat
    autre = make_ca("CA \x1b[2J")
    feuille = make_leaf(
        autre, cns=["x\x1b[2J" + "y" * 50], names=[x509.DNSName("a" * 250)]
    )

    # Act
    verdict = check(feuille.pem, _attendu(root, usage=Usage.CLIENT), now=NOW)

    # Assert
    textes = [refus.found for refus in verdict.refusals]
    assert len(textes) == 3
    assert all(texte.isprintable() and len(texte) <= 200 for texte in textes)
    assert "émetteur CN=CA ?[2J" in textes


def test_check_lit_l_instant_avec_son_fuseau(root: Issued) -> None:
    # Arrange : 13 h à UTC+2 = 11 h UTC, avant le début à 11 h 30 UTC
    feuille = make_leaf(root, not_before=NOW - timedelta(minutes=30))
    instant = datetime(2026, 6, 15, 13, 0, tzinfo=timezone(timedelta(hours=2)))

    # Act
    verdict = check(feuille.pem, _attendu(root), now=instant)

    # Assert : l'instant affiché est en UTC
    assert verdict.refusals == (
        Refusal(
            Cause.NOT_YET_VALID,
            "valide au 2026-06-15 11:00 UTC",
            "début de validité le 2026-06-15 11:30 UTC",
        ),
    )


def test_check_refuse_un_instant_sans_fuseau(root: Issued) -> None:
    # Arrange
    feuille = make_leaf(root)

    # Act / Assert
    with pytest.raises(ValueError, match="fuseau"):
        check(feuille.pem, _attendu(root), now=datetime(2026, 6, 15, 12, 0))


def test_check_juge_a_l_instant_present_par_defaut(root: Issued) -> None:
    # Arrange : certificat mort depuis longtemps
    feuille = make_leaf(
        root,
        not_before=datetime(2020, 1, 1, tzinfo=UTC),
        not_after=datetime(2020, 2, 1, tzinfo=UTC),
    )

    # Act
    verdict = check(feuille.pem, _attendu(root))

    # Assert
    assert _causes(verdict) == [Cause.EXPIRED]


@pytest.mark.parametrize("usage", [Usage.SERVER, Usage.CLIENT])
def test_check_refuse_un_nom_hors_ascii(root: Issued, usage: Usage) -> None:
    # Arrange : signe Kelvin, qui devient « k » une fois mis en minuscules
    der = make_leaf(root, "abc", usages=(CLIENT,)).cert.public_bytes(
        serialization.Encoding.DER
    )
    # Le nom alternatif (étiquette 0x82) : 3 octets remplacés par 3 octets
    assert der.count(b"\x82\x03abc") == 1
    der = der.replace(b"\x82\x03abc", b"\x82\x03" + "\u212a".encode())

    # Act
    verdict = check(_pem(der), _attendu(root, "k", usage), now=NOW)

    # Assert
    assert Cause.NAME in _causes(verdict)


@pytest.mark.parametrize("cas", ["extension double", "nom non géré"])
def test_check_refuse_un_intermediaire_mal_forme(root: Issued, cas: str) -> None:
    # Arrange : la feuille est saine, l'intermédiaire fourni ne l'est pas
    inter = make_ca("Intermédiaire", issuer=root, usages=(SERVER,))
    feuille = make_leaf(inter)
    if cas == "extension double":
        hostile = _extension_double(inter)
    else:
        hostile = _reecrit(inter, b"\x06\x03\x55\x1d\x25", b"\x06\x03\x55\x1d\x11")

    # Act
    verdict = check(feuille.pem + hostile, _attendu(root), now=NOW)

    # Assert
    assert _causes(verdict) == [Cause.AUTHORITY]


def test_check_refuse_un_joker_sans_suffixe(root: Issued) -> None:
    # Arrange : « *. » couvrirait tout nom d'un seul mot
    feuille = make_leaf(root, names=[x509.DNSName("*.")])

    # Act
    verdict = check(feuille.pem, _attendu(root), now=NOW)

    # Assert
    assert _causes(verdict) == [Cause.NAME]


def _cn_en_bit_string(issued: Issued) -> bytes:
    """Premier ``CN`` du DER (l'émetteur) typé BIT STRING au lieu d'UTF8String."""
    der = issued.cert.public_bytes(serialization.Encoding.DER)
    cn = b"\x06\x03\x55\x04\x03"
    assert cn + b"\x0c" in der
    return _pem(der.replace(cn + b"\x0c", cn + b"\x03", 1))


def test_check_cn_d_emetteur_en_bit_string_est_illisible(root: Issued) -> None:
    # Arrange
    hostile = _cn_en_bit_string(make_leaf(root))

    # Act
    verdict = check(hostile, _attendu(root), now=NOW)

    # Assert
    assert _causes(verdict) == [Cause.UNREADABLE]


def test_check_un_refus_vaut_faux(root: Issued) -> None:
    # Arrange
    feuille = make_leaf(root)

    # Act
    accepte = check(feuille.pem, _attendu(root), now=NOW)
    refuse = check(feuille.pem, _attendu(root, "autre"), now=NOW)

    # Assert : ``if verdict:`` n'accepte jamais un refus
    assert bool(accepte) is True
    assert bool(refuse) is False


def _chaine(racine: Issued, defaut: str) -> list[Issued]:
    """Feuille ``npm`` puis ses intermédiaires, avec au plus un défaut chez eux."""
    contraintes = x509.NameConstraints(
        [x509.DNSName("autre.fr" if defaut == "nom hors contrainte" else "npm")],
        None,
    )
    haut = make_ca(
        "Haute",
        issuer=racine,
        path_length=0 if defaut == "chaîne trop longue" else 1,
    )
    bas = make_ca(
        "Basse",
        issuer=haut,
        ca=defaut != "non CA",
        key_cert_sign=defaut != "sans keyCertSign",
        extra=[(contraintes, True)],
    )
    return [make_leaf(bas), bas, haut]


@pytest.mark.parametrize(
    ("defaut", "causes"),
    [
        ("aucun", []),
        ("sans keyCertSign", [Cause.AUTHORITY]),
        ("non CA", [Cause.AUTHORITY]),
        ("chaîne trop longue", [Cause.AUTHORITY]),
        ("nom hors contrainte", [Cause.AUTHORITY]),
    ],
)
def test_check_applique_les_regles_des_autorites(
    root: Issued, defaut: str, causes: list[Cause]
) -> None:
    # Arrange
    pem = b"".join(emis.pem for emis in _chaine(root, defaut))

    # Act
    verdict = check(pem, _attendu(root), now=NOW)

    # Assert
    assert _causes(verdict) == causes


def test_check_accepte_une_ca_a_tout_usage(root: Issued) -> None:
    # Arrange : intermédiaire ``anyExtendedKeyUsage`` seulement
    tout = x509.ObjectIdentifier("2.5.29.37.0")
    inter = make_ca("Intermédiaire", issuer=root, usages=(tout,))
    feuille = make_leaf(inter)

    # Act
    verdict = check(feuille.pem + inter.pem, _attendu(root), now=NOW)

    # Assert
    assert verdict.refusals == ()


@pytest.mark.parametrize(
    ("decalage", "causes"),
    [(timedelta(0), []), (timedelta(seconds=1), [Cause.EXPIRED])],
    ids=["à la fin", "une seconde après"],
)
def test_check_borne_la_fin_de_validite(
    root: Issued, decalage: timedelta, causes: list[Cause]
) -> None:
    # Arrange
    feuille = make_leaf(root, not_after=NOW)

    # Act
    verdict = check(feuille.pem, _attendu(root), now=NOW + decalage)

    # Assert
    assert _causes(verdict) == causes
