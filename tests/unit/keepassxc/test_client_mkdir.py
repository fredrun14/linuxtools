"""Création d'un dossier : niveaux implicites, idempotence, refus sans écriture."""

from pathlib import Path

import pytest

from linuxtools.filesystem import write_bytes_atomic
from linuxtools.keepass import Database
from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import DatabaseChangedError, KeePassXCError
from linuxtools.keepassxc.models import NewEntry

from .conftest import JournalEspion, creer_base, fichiers, modifier_base


@pytest.fixture
def config(tmp_path: Path) -> KeePassXCConfig:
    return creer_base(tmp_path)


def _chemins(config: KeePassXCConfig) -> list[list[str]]:
    """Chemins de tous les groupes de la base relue (corbeille comprise)."""
    base = KeePassXC(config)._open()[0]
    return [g.path for g in base.root.find_groups()]


@pytest.mark.parametrize(
    ("dossier", "erreur"),
    [
        ("Infra", TypeError),
        ((), ValueError),
        (("A", ""), ValueError),
        (("A", 'a"b'), ValueError),
        (("A/B",), ValueError),
        (("A", "x\ny"), ValueError),
    ],
)
def test_mkdir_refuse_str_vide_et_noms_invalides_avant_ouverture(
    config: KeePassXCConfig,
    monkeypatch: pytest.MonkeyPatch,
    dossier: tuple[str, ...],
    erreur: type[Exception],
) -> None:
    def interdit(_self: KeePassXC) -> None:
        pytest.fail("la base ne doit pas être ouverte")

    monkeypatch.setattr(KeePassXC, "_open", interdit)

    with pytest.raises(erreur):
        KeePassXC(config).mkdir(dossier)


def test_mkdir_cree_les_niveaux_absents(config: KeePassXCConfig) -> None:
    client = KeePassXC(config)

    assert client.mkdir(("A", "B", "C")) is True

    client.add(NewEntry(folder=("A", "B", "C"), label="jeton", username="u"))
    base = client._open()[0]
    assert base.root.group_at(["A", "B", "C"]) is not None


def test_mkdir_niveau_existant_ne_cree_que_le_reste(config: KeePassXCConfig) -> None:
    client = KeePassXC(config)
    client.mkdir(("A",))

    assert client.mkdir(("A", "B", "C")) is True

    chemins = _chemins(config)
    assert chemins.count(["A"]) == 1
    assert ["A", "B", "C"] in chemins


def test_mkdir_deuxieme_appel_octets_identiques(
    config: KeePassXCConfig, tmp_path: Path
) -> None:
    client = KeePassXC(config)
    client.mkdir(("A", "B"))
    avant, noms = config.database.read_bytes(), fichiers(tmp_path)

    assert client.mkdir(("A", "B")) is False

    assert config.database.read_bytes() == avant
    assert fichiers(tmp_path) == noms


def _deux_dossiers_homonymes(base: Database) -> None:
    base.root.add_group("Dup")
    base.root.add_group("Dup")


def _sous_groupe_de_corbeille(base: Database) -> None:
    corbeille = base.recycle_bin
    assert corbeille is not None
    corbeille.add_group("Sous")


@pytest.mark.parametrize(
    "dossier", [("Dup",), ("Dup", "X"), ("Corbeille",), ("Corbeille", "Neuf")]
)
def test_mkdir_refus_laisse_octets_inchanges(
    config: KeePassXCConfig, tmp_path: Path, dossier: tuple[str, ...]
) -> None:
    modifier_base(config, _deux_dossiers_homonymes)
    modifier_base(config, _sous_groupe_de_corbeille)
    avant, noms = config.database.read_bytes(), fichiers(tmp_path)

    with pytest.raises(KeePassXCError):
        KeePassXC(config).mkdir(dossier)

    assert config.database.read_bytes() == avant
    assert fichiers(tmp_path) == noms


def test_mkdir_refuse_base_sans_marqueur(tmp_path: Path) -> None:
    config = creer_base(tmp_path, marqueur=False)
    avant = config.database.read_bytes()

    with pytest.raises(KeePassXCError, match="non dédiée"):
        KeePassXC(config).mkdir(("A",))

    assert config.database.read_bytes() == avant


def test_mkdir_refuse_si_fichier_modifie(
    config: KeePassXCConfig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serialiser = Database.to_bytes
    noms = fichiers(tmp_path)

    def serialiser_puis_modifier(self: Database) -> bytes:
        data = serialiser(self)
        config.database.write_bytes(b"modifie par ailleurs")
        return data

    monkeypatch.setattr(Database, "to_bytes", serialiser_puis_modifier)

    with pytest.raises(DatabaseChangedError):
        KeePassXC(config).mkdir(("A",))

    assert config.database.read_bytes() == b"modifie par ailleurs"
    assert fichiers(tmp_path) == noms


def test_mkdir_une_seule_ecriture(
    config: KeePassXCConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    ecritures: list[Path] = []

    def espionner(path: Path, data: bytes) -> None:
        ecritures.append(path)
        write_bytes_atomic(path, data)

    monkeypatch.setattr("linuxtools.keepassxc.client.write_bytes_atomic", espionner)

    KeePassXC(config).mkdir(("A", "B", "C"))

    assert ecritures == [config.database]


def test_mkdir_journal_une_ligne_chemin_seul(config: KeePassXCConfig) -> None:
    journal = JournalEspion()
    client = KeePassXC(config, journal)

    client.mkdir(("A", "B"))
    client.mkdir(("A", "B"))

    # Le module `keepass` journalise aussi ses ouvertures : seuls nos messages
    messages = [m for m in journal.messages if m.startswith("Dossier")]
    assert messages == ["Dossier créé : A/B", "Dossier déjà présent : A/B"]
