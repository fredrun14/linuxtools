"""`Database` : cycle de vie, sauvegarde atomique, journal sans secret."""

import base64
import os
import stat
from collections.abc import Callable
from io import BufferedWriter
from pathlib import Path
from typing import Self

import pytest

from linuxtools.keepass._crypto import Cipher, KdfAlgorithm, KdfSettings
from linuxtools.keepass._kdbx import composite_key
from linuxtools.keepass.database import Database
from linuxtools.keepass.exceptions import CorruptedDatabaseError, CredentialsError
from linuxtools.logging.base import Logger

from .conftest import forge_kdbx4, inner

_RAPIDE = KdfSettings(
    algorithm=KdfAlgorithm.ARGON2ID, iterations=1, memory_kib=64, parallelism=1
)


class _Plein:
    """Faux fichier dont l'écriture échoue (disque plein)."""

    def __init__(self, reel: BufferedWriter) -> None:
        self._reel = reel

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._reel.close()

    def write(self, _: bytes) -> int:
        raise OSError("disque plein")


def _enregistre(tmp_path: Path) -> tuple[Database, Path, bytes]:
    """Base enregistrée dans `tmp_path`, puis modifiée en mémoire."""
    chemin = tmp_path / "base.kdbx"
    base = Database.create(password="pw", kdf=_RAPIDE)
    base.save(chemin)
    original = chemin.read_bytes()
    base.root.add_entry("nouvelle")
    return base, chemin, original


def test_save_panne_ecriture_laisse_la_base_intacte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base, chemin, original = _enregistre(tmp_path)
    reel = os.fdopen
    monkeypatch.setattr(os, "fdopen", lambda fd, _mode: _Plein(reel(fd, "wb")))

    with pytest.raises(OSError, match="disque plein"):
        base.save()

    assert chemin.read_bytes() == original
    assert list(tmp_path.iterdir()) == [chemin]


def test_save_panne_fsync_laisse_la_base_intacte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base, chemin, original = _enregistre(tmp_path)

    def echec(_: int) -> None:
        raise OSError("fsync")

    monkeypatch.setattr(os, "fsync", echec)

    with pytest.raises(OSError, match="fsync"):
        base.save()

    assert chemin.read_bytes() == original
    assert list(tmp_path.iterdir()) == [chemin]


def test_save_panne_replace_laisse_la_base_intacte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base, chemin, original = _enregistre(tmp_path)

    def echec(*_: object) -> None:
        raise OSError("replace")

    monkeypatch.setattr(os, "replace", echec)

    with pytest.raises(OSError, match="replace"):
        base.save()

    assert chemin.read_bytes() == original
    assert list(tmp_path.iterdir()) == [chemin]


def test_save_panne_serialisation_ne_cree_aucun_fichier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)

    def echec(_: Database) -> bytes:
        raise OSError("panne")

    monkeypatch.setattr(Database, "to_bytes", echec)

    with pytest.raises(OSError, match="panne"):
        base.save(tmp_path / "base.kdbx")

    assert list(tmp_path.iterdir()) == []


def test_save_conserve_mode_et_lien(tmp_path: Path) -> None:
    base, chemin, _ = _enregistre(tmp_path)
    chemin.chmod(0o640)
    lien = tmp_path / "lien.kdbx"
    lien.symlink_to(chemin)

    base.save(lien)

    assert lien.is_symlink()
    assert stat.S_IMODE(chemin.stat().st_mode) == 0o640
    relue = Database.open(lien, password="pw")
    assert [e.title for e in relue.root.entries] == ["nouvelle"]
    assert len(list(tmp_path.iterdir())) == 2


def test_save_nouveau_fichier_0600(tmp_path: Path) -> None:
    chemin = tmp_path / "neuve.kdbx"

    Database.create(password="pw", kdf=_RAPIDE).save(chemin)

    assert stat.S_IMODE(chemin.stat().st_mode) == 0o600


def test_save_sans_chemin_leve_valueerror(tmp_path: Path) -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)

    with pytest.raises(ValueError, match="chemin"):
        base.save()


def test_save_retient_le_dernier_chemin(tmp_path: Path) -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)
    base.save(tmp_path / "a.kdbx")
    base.root.add_entry("ajout")

    base.save()

    assert Database.open(tmp_path / "a.kdbx", password="pw").root.find_entries(
        title="ajout"
    )


def test_create_defaults_kdbx4_aes_argon2id() -> None:
    base = Database.create(password="pw", name="Ma base")

    assert base.cipher is Cipher.AES256
    assert base.kdf == KdfSettings(
        algorithm=KdfAlgorithm.ARGON2ID, iterations=10, memory_kib=65_536, parallelism=2
    )
    assert base.to_bytes()[8:12] == b"\x00\x00\x04\x00"  # version 4.0
    assert base.root.entries == []
    assert base.recycle_bin is None


def test_create_option_inconnue_leve_typeerror() -> None:
    creer: Callable[..., Database] = Database.create

    with pytest.raises(TypeError, match="inconnu"):
        creer(password="pw", nom="x")


def test_create_sans_identifiant_leve_valueerror() -> None:
    with pytest.raises(ValueError, match="identifiant"):
        Database.create()


@pytest.mark.parametrize(
    ("password", "keyfile"),
    [("pw", None), (None, b"contenu du fichier-cle"), ("pw", b"contenu")],
)
def test_open_mot_de_passe_fichier_cle_ou_les_deux(
    tmp_path: Path, password: str | None, keyfile: bytes | None
) -> None:
    chemin = tmp_path / "b.kdbx"
    base = Database.create(
        password=password, keyfile=keyfile, kdf=_RAPIDE, cipher=Cipher.CHACHA20
    )
    base.root.add_entry("e", password="secret")
    base.save(chemin)

    relue = Database.open(chemin, password=password, keyfile=keyfile)

    assert relue.cipher is Cipher.CHACHA20
    assert [e.password for e in relue.root.entries] == ["secret"]


def test_open_fixture_keepassxc_chacha20_argon2d_fichier_cle(
    dossier_fixtures: Path,
) -> None:
    cle = (dossier_fixtures / "fichier_cle_binaire.key").read_bytes()

    base = Database.open(
        dossier_fixtures / "kdbx4_riche_chacha20_argon2d_cle.kdbx", keyfile=cle
    )

    site = base.root.group_at(["Web"])
    assert site is not None
    entree = site.find_entries(title="autre")[0]
    assert (entree.username, entree.url) == ("bob", "https://example.org/b")
    assert base.cipher is Cipher.CHACHA20
    assert base.kdf.algorithm is KdfAlgorithm.ARGON2D


def test_from_bytes_to_bytes_aller_retour() -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)
    base.root.add_group("G").add_entry("e", username="u")

    relue = Database.from_bytes(base.to_bytes(), password="pw")

    assert relue.root.find_entries(title="e")[0].username == "u"
    assert repr(relue) == "Database(<mémoire>)"


def test_from_bytes_sans_groupe_racine_leve() -> None:
    cle = composite_key(password="pw", keyfile=None)
    donnees = forge_kdbx4(inner(b"<KeePassFile><Root/></KeePassFile>"), cle)

    with pytest.raises(CorruptedDatabaseError, match="racine"):
        Database.from_bytes(donnees, password="pw")


def test_recycle_bin_retrouve_le_groupe_designe() -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)
    corbeille = base.root.add_group("Corbeille")
    balise = base._kdbx.tree.find("Meta/RecycleBinUUID")
    assert balise is not None
    balise.text = base64.b64encode(corbeille.uuid.bytes).decode()

    assert base.recycle_bin == corbeille


class _Espion(Logger):
    """Journal qui garde les messages."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def log_info(self, message: str) -> None:
        self.messages.append(message)

    def log_warning(self, message: str) -> None:
        self.messages.append(message)

    def log_error(self, message: str) -> None:
        self.messages.append(message)


def test_open_mauvais_mot_de_passe_journalise_le_chemin_seul(tmp_path: Path) -> None:
    chemin = tmp_path / "b.kdbx"
    Database.create(password="pw", kdf=_RAPIDE).save(chemin)
    journal = _Espion()

    with pytest.raises(CredentialsError):
        Database.open(chemin, password="faux", logger=journal)

    assert journal.messages == [f"Ouverture refusée (CredentialsError) : {chemin}"]


def test_journal_sans_secret(tmp_path: Path) -> None:
    sentinelles = ["S-MDP", "S-CLE", "S-TITRE", "S-VAL"]
    mdp, cle, titre, valeur = sentinelles
    journal, chemin = _Espion(), tmp_path / "b.kdbx"
    textes: list[str] = []

    base = Database.create(
        password=mdp, keyfile=cle.encode(), name=titre, kdf=_RAPIDE, logger=journal
    )
    entree = base.root.add_entry(titre, username=valeur, password=valeur)
    entree.set_custom_property(titre, valeur, protect=True)
    entree.update(notes=valeur)
    base.root.find_entries(title=titre, custom={titre: valeur})
    base.save(chemin)
    relue = Database.open(chemin, password=mdp, keyfile=cle.encode(), logger=journal)
    with pytest.raises(CredentialsError) as erreur:
        Database.open(chemin, password=titre, keyfile=cle.encode(), logger=journal)
    textes += [*journal.messages, repr(base), repr(relue), repr(entree)]
    textes.append(str(erreur.value))

    assert len(journal.messages) == 4
    for sentinelle in sentinelles:
        assert all(sentinelle not in t for t in textes)


def test_api_publique_exportee_par_le_paquet() -> None:
    from linuxtools import keepass

    assert keepass.Database is Database
    assert {"EntryCriteria", "EntryUpdate", "CreateOptions"} <= set(keepass.__all__)
    assert sorted(keepass.__all__) == keepass.__all__
    assert all(hasattr(keepass, nom) for nom in keepass.__all__)


def test_create_nom_hors_xml_leve_valueerror_sans_valeur() -> None:
    with pytest.raises(ValueError, match=r"XML 1\.0") as erreur:
        Database.create(password="pw", name="S-SECRET\x01")

    assert "S-SECRET" not in str(erreur.value)


def test_create_nom_avec_caracteres_speciaux_conserve() -> None:
    nom = "A&B <\"x\"> 'y'"

    base = Database.create(password="pw", name=nom, kdf=_RAPIDE)

    relue = Database.from_bytes(base.to_bytes(), password="pw")
    assert relue._kdbx.tree.findtext("Meta/DatabaseName") == nom


def test_save_apres_ecriture_refusee_ne_remplace_pas_une_base_saine(
    tmp_path: Path,
) -> None:
    chemin = tmp_path / "base.kdbx"
    base = Database.create(password="pw", kdf=_RAPIDE)
    base.root.add_entry("saine")
    base.save(chemin)
    with pytest.raises(ValueError, match=r"XML 1\.0"):
        base.root.add_entry("mauvaise\x01")
    with pytest.raises(ValueError, match=r"XML 1\.0"):
        base.root.find_entries(title="saine")[0].set_custom_property("k\x02", "v")

    base.save()

    relue = Database.open(chemin, password="pw")
    assert [e.title for e in relue.root.entries] == ["saine"]


def test_save_synchronise_le_dossier_apres_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = Database.create(password="pw", kdf=_RAPIDE)
    fsync_reel = os.fsync
    cibles_dossier: list[int] = []

    def espion(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            cibles_dossier.append(fd)
        fsync_reel(fd)

    monkeypatch.setattr(os, "fsync", espion)

    base.save(tmp_path / "b.kdbx")

    assert len(cibles_dossier) == 1


def test_create_valeurs_par_defaut_historique_et_corbeille() -> None:
    meta = Database.create(password="pw", kdf=_RAPIDE)._kdbx.tree

    assert meta.findtext("Meta/HistoryMaxItems") == "10"
    assert meta.findtext("Meta/HistoryMaxSize") == "6291456"
    assert meta.findtext("Meta/RecycleBinEnabled") == "True"


def test_save_chemin_relatif_retenu_en_absolu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ailleurs = tmp_path / "ailleurs"
    ailleurs.mkdir()
    monkeypatch.chdir(tmp_path)
    base = Database.create(password="pw", kdf=_RAPIDE)
    base.save(Path("rel.kdbx"))
    monkeypatch.chdir(ailleurs)
    base.root.add_entry("apres")

    base.save()

    assert [
        e.title
        for e in Database.open(tmp_path / "rel.kdbx", password="pw").root.entries
    ] == ["apres"]
    assert list(ailleurs.iterdir()) == []


def test_corbeille_et_deref_ne_journalisent_aucun_secret() -> None:
    journal = _Espion()
    base = Database.create(password="S-MDP", kdf=_RAPIDE, logger=journal)
    base.root.add_entry("S-TITRE", username="S-USER", password="S-VAL")
    base.root.add_entry("S-AUTRE").trash()
    journal.messages.clear()

    resolu = base.deref("{REF:P@T:S-TITRE}")
    base.root.find_entries(title="S-TITRE")[0].trash()
    base.empty_recycle_bin()

    assert resolu == "S-VAL"
    # Ni `deref` ni `trash` ne journalisent ; la corbeille vidée, son nombre seul
    assert journal.messages == ["Corbeille vidée : 2 élément(s)"]
