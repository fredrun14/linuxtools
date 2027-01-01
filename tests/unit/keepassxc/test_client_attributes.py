"""Lecture et mise à jour des attributs d'entrées (inventaire identitools)."""

from pathlib import Path

import pytest

from linuxtools.keepass import Database
from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import (
    AmbiguousEntryError,
    DatabaseChangedError,
    KeePassXCError,
)
from linuxtools.keepassxc.models import EntryQuery, EntryView

from .conftest import SECRET_FORGEJO, JournalEspion, creer_base, modifier_base

_FORGEJO = EntryQuery(word="forgejo")


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


def test_list_attributes_rend_les_entrees_triees(config: KeePassXCConfig) -> None:

    def ajouter(base: Database) -> None:
        base.root.add_entry("alpha", custom={"service": "ci"})

    modifier_base(config, ajouter)

    vues = KeePassXC(config).list_attributes({"service": "ci"})

    assert vues == (
        EntryView("alpha", {"service": "ci"}),
        EntryView("forgejo token", {"tag": "forge", "service": "ci"}),
    )


def test_list_attributes_vide_si_aucune(config: KeePassXCConfig) -> None:
    assert KeePassXC(config).list_attributes({"service": "inconnu"}) == ()


def test_list_attributes_leve_sans_critere(config: KeePassXCConfig) -> None:
    journal = JournalEspion()
    config.database.unlink()  # toute ouverture échouerait autrement

    with pytest.raises(ValueError, match="attribut"):
        KeePassXC(config, journal).list_attributes({})


def test_list_attributes_exclut_la_corbeille(config: KeePassXCConfig) -> None:
    # « vieux secret » (tag archive) est à la corbeille
    assert KeePassXC(config).list_attributes({"tag": "archive"}) == ()


def test_list_attributes_refuse_base_non_marquee(tmp_path: Path) -> None:
    config = creer_base(tmp_path, marqueur=False)

    with pytest.raises(KeePassXCError, match="non dédiée"):
        KeePassXC(config).list_attributes({"tag": "forge"})


def test_list_attributes_ne_rend_aucun_secret(config: KeePassXCConfig) -> None:
    journal = JournalEspion()

    def ajouter(base: Database) -> None:
        base.root.add_entry(
            "avec piece",
            password="mdp-entree-sentinelle",
            custom={"service": "ci"},
            attachments={"cle": b"piece-sentinelle"},
        )

    modifier_base(config, ajouter)

    vues = KeePassXC(config, journal).list_attributes({"service": "ci"})

    textes = [repr(vues), *journal.messages]
    sentinelles = ("mdp-entree-sentinelle", "piece-sentinelle", SECRET_FORGEJO)
    assert not any(s in t for t in textes for s in sentinelles)


def test_update_attributes_ecrit_et_conserve_les_autres(
    config: KeePassXCConfig,
) -> None:
    client = KeePassXC(config)

    client.update_attributes(_FORGEJO, {"service": "forge", "uid": "1050"})

    assert EntryView(
        "forgejo token", {"tag": "forge", "service": "forge", "uid": "1050"}
    ) in client.list_attributes({"tag": "forge"})
    assert client.get_secret(_FORGEJO) == SECRET_FORGEJO


@pytest.mark.parametrize("nom", ["linuxtools:kind", "linuxtools:autre"])
def test_update_attributes_refuse_prefixe_reserve(
    config: KeePassXCConfig, nom: str
) -> None:
    config.database.unlink()  # toute ouverture échouerait autrement

    with pytest.raises(ValueError, match="réservé"):
        KeePassXC(config).update_attributes(_FORGEJO, {nom: "ssh-key"})


@pytest.mark.parametrize(
    ("attributs", "motif"), [({}, "aucun attribut"), ({"a/b": "x"}, "invalide")]
)
def test_update_attributes_leve_si_vide(
    config: KeePassXCConfig, attributs: dict[str, str], motif: str
) -> None:
    config.database.unlink()

    with pytest.raises(ValueError, match=motif):
        KeePassXC(config).update_attributes(_FORGEJO, attributs)


def test_update_attributes_ambigu_n_ecrit_rien(config: KeePassXCConfig) -> None:
    avant = config.database.read_bytes()

    with pytest.raises(AmbiguousEntryError):
        KeePassXC(config).update_attributes(EntryQuery(word="token"), {"uid": "1"})

    assert config.database.read_bytes() == avant


def test_update_attributes_fichier_modifie_n_ecrit_rien(
    config: KeePassXCConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    serialiser = Database.to_bytes

    def serialiser_puis_modifier(self: Database) -> bytes:
        data = serialiser(self)
        config.database.write_bytes(b"modifie par ailleurs")
        return data

    monkeypatch.setattr(Database, "to_bytes", serialiser_puis_modifier)

    with pytest.raises(DatabaseChangedError):
        KeePassXC(config).update_attributes(_FORGEJO, {"uid": "1"})

    assert config.database.read_bytes() == b"modifie par ailleurs"


def test_update_attributes_ne_journalise_aucune_valeur(
    config: KeePassXCConfig,
) -> None:
    journal = JournalEspion()

    KeePassXC(config, journal).update_attributes(_FORGEJO, {"uid": "valeur-sentinelle"})

    assert any("Scripts/forgejo token" in m for m in journal.messages)
    assert not any("valeur-sentinelle" in m for m in journal.messages)


def _ajouter_graine(base: Database) -> None:
    """Ajoute une entrée portant une graine OTP protégée et un attribut en clair."""
    entree = base.root.add_entry("otp", custom={"service": "otp"})
    entree.set_custom_property("graine", "graine-sentinelle", protect=True)


def test_list_attributes_ne_rend_pas_un_attribut_protege(
    config: KeePassXCConfig,
) -> None:
    journal = JournalEspion()
    modifier_base(config, _ajouter_graine)

    vues = KeePassXC(config, journal).list_attributes({"service": "otp"})

    assert vues == (EntryView("otp", {"service": "otp"}),)
    assert not any("graine-sentinelle" in t for t in [repr(vues), *journal.messages])


def test_list_attributes_ignore_la_casse_du_drapeau_protege(
    config: KeePassXCConfig,
) -> None:
    def ajouter(base: Database) -> None:
        _ajouter_graine(base)
        (entree,) = base.root.find_entries(title="otp")
        (graine,) = entree._element.findall("String/Value[@Protected='True']")
        graine.set("Protected", "true")

    modifier_base(config, ajouter)

    vues = KeePassXC(config).list_attributes({"service": "otp"})

    assert vues == (EntryView("otp", {"service": "otp"}),)


def test_update_attributes_refuse_un_attribut_protege(
    config: KeePassXCConfig,
) -> None:
    modifier_base(config, _ajouter_graine)
    avant = config.database.read_bytes()

    with pytest.raises(KeePassXCError, match="protégé") as refus:
        KeePassXC(config).update_attributes(
            EntryQuery(word="otp"), {"graine": "nouvelle-sentinelle"}
        )

    assert "sentinelle" not in str(refus.value)
    assert config.database.read_bytes() == avant


def test_update_attributes_conserve_la_protection_des_autres(
    config: KeePassXCConfig,
) -> None:
    modifier_base(config, _ajouter_graine)

    KeePassXC(config).update_attributes(EntryQuery(word="otp"), {"uid": "1"})

    base, _, _ = KeePassXC(config)._open()
    (entree,) = base.root.find_entries(title="otp")
    assert entree.protected_properties == {"graine"}
    assert entree.custom_properties["graine"] == "graine-sentinelle"


@pytest.mark.parametrize("nom", ["Password", "Title"])
def test_update_attributes_refuse_un_nom_reserve_keepass(
    config: KeePassXCConfig, nom: str
) -> None:
    avant = config.database.read_bytes()

    with pytest.raises(ValueError, match="réservée"):
        KeePassXC(config).update_attributes(_FORGEJO, {nom: "valeur-sentinelle"})

    assert config.database.read_bytes() == avant


def test_list_attributes_leve_si_nom_invalide(config: KeePassXCConfig) -> None:
    config.database.unlink()  # toute ouverture échouerait autrement

    with pytest.raises(ValueError, match="invalide"):
        KeePassXC(config).list_attributes({"a/b": "x"})


def test_update_attributes_refuse_une_valeur_changee_depuis_la_lecture(
    config: KeePassXCConfig,
) -> None:
    client = KeePassXC(config)
    (lue,) = client.list_attributes({"service": "ci"})
    client.update_attributes(_FORGEJO, {"tag": "tag-sentinelle"})
    avant = config.database.read_bytes()

    with pytest.raises(DatabaseChangedError) as refus:
        client.update_attributes(_FORGEJO, {"uid": "1"}, expected=lue.attributes)

    assert "sentinelle" not in str(refus.value)
    assert config.database.read_bytes() == avant


def test_update_attributes_refuse_un_attribut_ajoute_depuis_la_lecture(
    config: KeePassXCConfig,
) -> None:
    client = KeePassXC(config)
    (lue,) = client.list_attributes({"service": "ci"})
    client.update_attributes(_FORGEJO, {"ajout": "1"})
    avant = config.database.read_bytes()

    with pytest.raises(DatabaseChangedError):
        client.update_attributes(_FORGEJO, {"uid": "1"}, expected=lue.attributes)

    assert config.database.read_bytes() == avant


def test_update_attributes_accepte_une_lecture_a_jour(
    config: KeePassXCConfig,
) -> None:
    modifier_base(config, _ajouter_graine)
    client = KeePassXC(config)
    (lue,) = client.list_attributes({"service": "otp"})

    client.update_attributes(
        EntryQuery(word="otp"), {"uid": "1"}, expected=lue.attributes
    )

    assert client.list_attributes({"service": "otp"}) == (
        EntryView("otp", {"service": "otp", "uid": "1"}),
    )


def test_update_attributes_refuse_un_attribut_retire_depuis_la_lecture(
    config: KeePassXCConfig,
) -> None:
    client = KeePassXC(config)
    (lue,) = client.list_attributes({"service": "ci"})

    def retirer(base: Database) -> None:
        (entree,) = base.root.find_entries(title="forgejo token")
        entree.delete_custom_property("tag")

    modifier_base(config, retirer)
    avant = config.database.read_bytes()

    with pytest.raises(DatabaseChangedError):
        client.update_attributes(_FORGEJO, {"uid": "1"}, expected=lue.attributes)

    assert config.database.read_bytes() == avant
