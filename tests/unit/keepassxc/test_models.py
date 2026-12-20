"""Modèles et exceptions de `linuxtools.keepassxc` : validation à la construction."""

import pytest

from linuxtools.errors.exceptions import ApplicationError
from linuxtools.keepassxc.exceptions import (
    AmbiguousEntryError,
    DatabaseChangedError,
    EntryExistsError,
    EntryNotFoundError,
    KeePassXCError,
)
from linuxtools.keepassxc.models import EntryQuery, NewEntry

_SENTINELLE = "s3cr3t-sentinelle"


@pytest.mark.parametrize(
    "mauvais", ['a"b', "a/b", "a\x00b", "a\nb", "a\x7fb", "a\x9fb", ""]
)
def test_models_refusent_guillemet_slash_controle(mauvais: str) -> None:
    constructions = (
        lambda: NewEntry(folder=("S",), label=mauvais, username="u"),
        lambda: NewEntry(folder=(mauvais,), label="l", username="u"),
        lambda: NewEntry(
            folder=("S",), label="l", username="u", attributes={mauvais: "v"}
        ),
        lambda: EntryQuery(attributes={mauvais: "v"}),
    )
    for construire in constructions:
        with pytest.raises(ValueError, match="invalide") as info:
            construire()
        assert mauvais == "" or mauvais not in str(info.value)


def test_models_requete_sans_critere_refusee() -> None:
    with pytest.raises(ValueError, match="critère"):
        EntryQuery()


def test_models_secret_fourni_vide_refuse() -> None:
    with pytest.raises(ValueError, match="secret"):
        NewEntry(folder=(), label="l", username="u", secret="")


@pytest.mark.parametrize("longueur", [15, 257])
def test_models_longueur_hors_borne(longueur: int) -> None:
    with pytest.raises(ValueError, match="longueur"):
        NewEntry(folder=(), label="l", username="u", length=longueur)


def test_models_repr_sans_secret() -> None:
    entree = NewEntry(folder=(), label="l", username="u", secret=_SENTINELLE)

    assert _SENTINELLE not in repr(entree)


def test_exceptions_ambigu_porte_les_chemins() -> None:
    erreur = AmbiguousEntryError("ambigu", ("a/x", "b/x"))

    assert erreur.paths == ("a/x", "b/x")
    assert isinstance(erreur, KeePassXCError)
    assert isinstance(erreur, ApplicationError)
    for sous_classe in (EntryNotFoundError, EntryExistsError, DatabaseChangedError):
        assert issubclass(sous_classe, KeePassXCError)


def test_newentry_repr_sans_pieces_jointes() -> None:
    entree = NewEntry(
        folder=(), label="l", username="u", attachments={"id": _SENTINELLE.encode()}
    )

    assert entree.attachments == {"id": _SENTINELLE.encode()}
    assert _SENTINELLE not in repr(entree)
