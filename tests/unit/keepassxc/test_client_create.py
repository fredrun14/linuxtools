"""Création de la base dédiée : marqueur, 0600, refus d'écraser (T11bis, avenant 7)."""

import base64
import dataclasses
import errno
import os
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from linuxtools.keepass import Database, KeePassError
from linuxtools.keepassxc.client import _ALPHABET, SCRIPTS_DB_MARKER, KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.exceptions import KeePassXCError
from linuxtools.keepassxc.models import EntryQuery, NewEntry

from .conftest import (
    CLE,
    MOT_DE_PASSE,
    JournalEspion,
    _prive,
    fichiers,
    ouvrir_par_api_publique,
)

_SENTINELLE = "SENTINELLE-PW"


def _config(
    dossier: Path, *, mot_de_passe: bool = True, cle: bool = True
) -> KeePassXCConfig:
    """Identifiants prêts (0600), base absente."""
    return KeePassXCConfig(
        database=dossier / "neuve.kdbx",
        key_file=_prive(dossier / "cle.key", CLE) if cle else None,
        password_file=(
            _prive(dossier / "mdp.txt", f"{MOT_DE_PASSE}\n".encode())
            if mot_de_passe
            else None
        ),
    )


@pytest.mark.parametrize(
    ("mot_de_passe", "cle"), [(True, False), (False, True), (True, True)]
)
def test_create_base_ouvrable_avec_marqueur(
    tmp_path: Path, mot_de_passe: bool, cle: bool
) -> None:
    config = _config(tmp_path, mot_de_passe=mot_de_passe, cle=cle)

    KeePassXC.create(config, JournalEspion())
    base, _, _ = KeePassXC(config)._open()

    assert SCRIPTS_DB_MARKER in base.description.split()
    assert stat.S_IMODE(config.database.stat().st_mode) == 0o600
    client = KeePassXC(config)
    client.add(NewEntry(folder=(), label="jeton", username="fred", secret="s3cr3t!"))
    assert client.get_secret(EntryQuery(word="jeton")) == "s3cr3t!"


def test_create_mot_de_passe_fourni_prime_sur_password_file(tmp_path: Path) -> None:
    config = _config(tmp_path, cle=False)

    KeePassXC.create(config, password="autre")

    KeePassXC(config, password="autre")._open()


def test_create_ne_genere_aucun_secret(tmp_path: Path) -> None:
    config = _config(tmp_path)

    KeePassXC.create(config)

    assert fichiers(tmp_path) == {"cle.key", "mdp.txt", "neuve.kdbx"}
    base, _, _ = KeePassXC(config)._open()
    assert base.root.find_entries() == []


def _lien_casse(dossier: Path) -> None:
    (dossier / "neuve.kdbx").symlink_to(dossier / "cible-absente")


def _lien_vers_fichier(dossier: Path) -> None:
    (dossier / "cible").write_bytes(b"intact")
    (dossier / "neuve.kdbx").symlink_to(dossier / "cible")


def _fichier(dossier: Path) -> None:
    (dossier / "neuve.kdbx").write_bytes(b"intact")


@pytest.mark.parametrize("preparer", [_fichier, _lien_casse, _lien_vers_fichier])
def test_create_refuse_chemin_existant(
    tmp_path: Path, preparer: Callable[[Path], None]
) -> None:
    config = _config(tmp_path)
    preparer(tmp_path)
    avant = {n: (tmp_path / n).is_symlink() for n in fichiers(tmp_path)}

    with pytest.raises(KeePassXCError, match=r"neuve\.kdbx"):
        KeePassXC.create(config)

    # Ni nouveau fichier, ni lien suivi, ni contenu remplacé
    assert {n: (tmp_path / n).is_symlink() for n in fichiers(tmp_path)} == avant
    for nom in ("neuve.kdbx", "cible"):
        if (tmp_path / nom).exists():
            assert (tmp_path / nom).read_bytes() == b"intact"


def test_create_refuse_un_lien_pose_pendant_la_derivation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    cible = tmp_path / "cible"
    cible.write_bytes(b"intact")
    cible.chmod(0o644)
    to_bytes = Database.to_bytes

    def to_bytes_avec_course(self: Database) -> bytes:
        # Le lien apparaît dans la fenêtre de la dérivation de clé (F24)
        config.database.symlink_to(cible)
        return to_bytes(self)

    monkeypatch.setattr(Database, "to_bytes", to_bytes_avec_course)

    with pytest.raises(KeePassXCError, match=r"neuve\.kdbx"):
        KeePassXC.create(config)

    assert cible.read_bytes() == b"intact"
    assert stat.S_IMODE(cible.stat().st_mode) == 0o644
    assert config.database.is_symlink()
    assert fichiers(tmp_path) == {"cle.key", "mdp.txt", "cible", "neuve.kdbx"}


@pytest.mark.parametrize("code", [errno.EPERM, errno.EOPNOTSUPP])
def test_create_liens_physiques_non_pris_en_charge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    config = _config(tmp_path)
    avant = fichiers(tmp_path)

    def link_refuse(*_: object, **__: object) -> None:
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(os, "link", link_refuse)

    with pytest.raises(KeePassXCError, match="liens physiques non pris en charge") as e:
        KeePassXC.create(config)

    assert ".neuve.kdbx." not in str(e.value)
    assert e.value.__cause__ is None
    assert e.value.__suppress_context__
    assert fichiers(tmp_path) == avant


def test_create_synchronise_le_dossier_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    synchronises: list[bool] = []
    fsync_reel = os.fsync

    def fsync_espion(fd: int) -> None:
        synchronises.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        fsync_reel(fd)

    monkeypatch.setattr(os, "fsync", fsync_espion)

    KeePassXC.create(config)

    assert True in synchronises


def test_create_autre_erreur_de_lien_propagee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)

    def link_refuse(*_: object, **__: object) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(os, "link", link_refuse)

    with pytest.raises(OSError, match="Input/output"):
        KeePassXC.create(config)

    assert not config.database.exists()


def test_create_refuse_parent_absent(tmp_path: Path) -> None:
    config = dataclasses.replace(
        _config(tmp_path), database=tmp_path / "absent" / "neuve.kdbx"
    )

    with pytest.raises(KeePassXCError, match="absent"):
        KeePassXC.create(config)

    assert not (tmp_path / "absent").exists()


def test_create_refuse_identifiants_absents_sans_ecrire(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert config.key_file is not None
    config.key_file.unlink()

    with pytest.raises(KeePassXCError, match=r"cle\.key"):
        KeePassXC.create(config)

    assert not config.database.exists()


def test_create_refuse_cle_lien_symbolique(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert config.key_file is not None
    lien = tmp_path / "lien.key"
    lien.symlink_to(config.key_file)

    with pytest.raises(KeePassXCError, match=r"lien\.key"):
        KeePassXC.create(dataclasses.replace(config, key_file=lien))

    assert not config.database.exists()


def test_create_refuse_mot_de_passe_mode_trop_ouvert(tmp_path: Path) -> None:
    config = _config(tmp_path, cle=False)
    assert config.password_file is not None
    config.password_file.chmod(0o640)

    with pytest.raises(KeePassXCError, match=r"mdp\.txt"):
        KeePassXC.create(config)

    assert not config.database.exists()


def test_create_refuse_mot_de_passe_vide(tmp_path: Path) -> None:
    config = _config(tmp_path, cle=False)

    with pytest.raises(KeePassXCError, match="mot de passe vide"):
        KeePassXC.create(config, password="")

    assert not config.database.exists()


def test_create_mot_de_passe_non_utf8_ne_fuit_pas(tmp_path: Path) -> None:
    config = _config(tmp_path, cle=False)
    assert config.password_file is not None
    config.password_file.write_bytes(f"mdp-\xff{_SENTINELLE}\n".encode("latin-1"))
    journal = JournalEspion()

    with pytest.raises(KeePassXCError, match="UTF-8") as info:
        KeePassXC.create(config, journal)

    erreur = info.value
    assert erreur.__cause__ is None
    assert _SENTINELLE not in str(erreur) + repr(erreur) + " ".join(journal.messages)
    assert not config.database.exists()


def test_create_cle_non_reguliere_refusee(tmp_path: Path) -> None:
    config = _config(tmp_path)
    fifo = tmp_path / "fifo.key"
    os.mkfifo(fifo, 0o600)

    with pytest.raises(KeePassXCError, match=r"fifo\.key"):
        KeePassXC.create(dataclasses.replace(config, key_file=fifo))

    assert not config.database.exists()


def test_create_journal_sans_mot_de_passe(tmp_path: Path) -> None:
    config = _config(tmp_path, cle=False)
    journal = JournalEspion()

    KeePassXC.create(config, journal, password=_SENTINELLE)

    assert any("neuve.kdbx" in m for m in journal.messages)
    assert _SENTINELLE not in " ".join(journal.messages)
    assert Database.from_bytes(config.database.read_bytes(), password=_SENTINELLE)


def _config_generation(dossier: Path) -> KeePassXCConfig:
    """Fichier-clé et mot de passe à générer : absents du disque."""
    return KeePassXCConfig(
        database=dossier / "neuve.kdbx",
        key_file=dossier / "cle.key",
        password_file=dossier / "mdp.txt",
    )


def test_create_echec_retire_les_fichiers_generes(tmp_path: Path) -> None:
    config = _config_generation(tmp_path)
    config.database.write_bytes(b"intact")

    with pytest.raises(KeePassXCError, match=r"neuve\.kdbx"):
        KeePassXC.create(config, generate_key_file=True, generate_password=True)

    assert fichiers(tmp_path) == {"neuve.kdbx"}
    assert config.database.read_bytes() == b"intact"


def test_create_echec_garde_le_fichier_preexistant(tmp_path: Path) -> None:
    config = _config_generation(tmp_path)
    _prive(tmp_path / "mdp.txt", b"preexistant\n")
    config.database.write_bytes(b"intact")

    with pytest.raises(KeePassXCError, match=r"mdp\.txt"):
        KeePassXC.create(config, generate_key_file=True, generate_password=True)

    assert fichiers(tmp_path) == {"neuve.kdbx", "mdp.txt"}
    assert (tmp_path / "mdp.txt").read_bytes() == b"preexistant\n"


def test_create_echec_sur_interruption_retire_les_fichiers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_generation(tmp_path)

    def interrompu(*_: object, **__: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(Database, "create", interrompu)

    with pytest.raises(KeyboardInterrupt):
        KeePassXC.create(config, generate_key_file=True, generate_password=True)

    assert fichiers(tmp_path) == set()


def _fsync_dossier_echoue(monkeypatch: pytest.MonkeyPatch, rang: int) -> None:
    """Fait lever `OSError` au `rang`-ième `fsync` de dossier (1 = clé, 3 = base)."""
    fsync_reel = os.fsync
    vus: list[int] = []

    def fsync_piege(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            vus.append(fd)
            if len(vus) == rang:
                raise OSError(errno.EIO, "fsync")
        fsync_reel(fd)

    monkeypatch.setattr(os, "fsync", fsync_piege)


def test_create_echec_fsync_apres_lien_retire_la_cle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_generation(tmp_path)
    _fsync_dossier_echoue(monkeypatch, 1)

    with pytest.raises(OSError, match="fsync"):
        KeePassXC.create(config, generate_key_file=True, generate_password=True)

    assert fichiers(tmp_path) == set()


def test_create_echec_fsync_de_la_base_ne_retire_rien(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_generation(tmp_path)
    _fsync_dossier_echoue(monkeypatch, 3)

    with pytest.raises(OSError, match="fsync"):
        KeePassXC.create(config, generate_key_file=True, generate_password=True)

    assert fichiers(tmp_path) == {"neuve.kdbx", "cle.key", "mdp.txt"}


def test_create_echec_du_menage_ne_masque_rien_et_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_generation(tmp_path)
    unlink_reel = Path.unlink

    def unlink_piege(self: Path, missing_ok: bool = False) -> None:
        if self.name == "cle.key":
            raise OSError(errno.EACCES, "retrait")
        unlink_reel(self, missing_ok=missing_ok)

    def echoue(*_: object, **__: object) -> None:
        raise RuntimeError("origine")

    monkeypatch.setattr(Database, "create", echoue)
    monkeypatch.setattr(Path, "unlink", unlink_piege)
    journal = JournalEspion()

    with pytest.raises(RuntimeError, match="origine"):
        KeePassXC.create(
            config, journal, generate_key_file=True, generate_password=True
        )

    assert fichiers(tmp_path) == {"cle.key"}
    # Le retrait raté est journalisé (chemin seul) ; le suivant est journalisé aussi
    assert f"Retrait impossible : {tmp_path / 'cle.key'}" in journal.messages
    assert f"Fichier retiré après échec : {tmp_path / 'mdp.txt'}" in journal.messages


def test_create_echec_liens_physiques_apres_generation_retire_tout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "cles").mkdir()
    config = dataclasses.replace(
        _config_generation(tmp_path),
        key_file=tmp_path / "cles" / "cle.key",
        password_file=tmp_path / "cles" / "mdp.txt",
    )
    link_reel = os.link

    def link_base_refuse(src: Path, dst: Path) -> None:
        if Path(dst).name == "neuve.kdbx":
            raise OSError(errno.EPERM, "liens")
        link_reel(src, dst)

    monkeypatch.setattr(os, "link", link_base_refuse)

    with pytest.raises(KeePassXCError, match="liens physiques non pris en charge"):
        KeePassXC.create(config, generate_key_file=True, generate_password=True)

    assert fichiers(tmp_path / "cles") == set()
    assert fichiers(tmp_path) == {"cles"}


def test_create_echec_journalise_le_retrait_sans_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, secrets_generes: list[str]
) -> None:
    config = _config_generation(tmp_path)
    journal = JournalEspion()
    _fsync_dossier_echoue(monkeypatch, 1)

    with pytest.raises(OSError, match="fsync") as info:
        KeePassXC.create(config, journal, generate_key_file=True)

    assert f"Fichier retiré après échec : {tmp_path / 'cle.key'}" in journal.messages
    sortie = " ".join([*journal.messages, str(info.value), repr(info.value)])
    assert secrets_generes  # la clé a bien été tirée
    assert not any(secret in sortie for secret in secrets_generes)


def test_create_genere_cle_32_octets_0600_base_ouvrable(tmp_path: Path) -> None:
    config = dataclasses.replace(
        _config(tmp_path, mot_de_passe=False), key_file=tmp_path / "gen.key"
    )

    KeePassXC.create(config, generate_key_file=True)

    assert len((tmp_path / "gen.key").read_bytes()) == 32
    assert stat.S_IMODE((tmp_path / "gen.key").stat().st_mode) == 0o600
    KeePassXC(config)._open()


def test_create_deux_generations_donnent_deux_cles(tmp_path: Path) -> None:
    cles = []
    for nom in ("a", "b"):
        (tmp_path / nom).mkdir()
        config = _config_generation(tmp_path / nom)
        KeePassXC.create(config, generate_key_file=True, password="pw")
        assert config.key_file is not None
        cles.append(config.key_file.read_bytes())

    assert cles[0] != cles[1]


def test_create_genere_mot_de_passe_une_ligne_0600(tmp_path: Path) -> None:
    config = _config_generation(tmp_path)

    KeePassXC.create(config, generate_key_file=True, generate_password=True)

    contenu = (tmp_path / "mdp.txt").read_text(encoding="utf-8")
    assert len(contenu) == 33
    assert contenu.endswith("\n")
    assert set(contenu[:-1]) <= set(_ALPHABET)
    assert stat.S_IMODE((tmp_path / "mdp.txt").stat().st_mode) == 0o600
    assert ouvrir_par_api_publique(config) == "secret-de-sonde"
    # Ni la clé seule, ni le mot de passe seul, ni une autre clé n'ouvrent la base
    _prive(tmp_path / "autre.key", b"x" * 32)
    for faux in (
        dataclasses.replace(config, password_file=None),
        dataclasses.replace(config, key_file=None),
        dataclasses.replace(config, key_file=tmp_path / "autre.key"),
    ):
        with pytest.raises(KeePassError):
            KeePassXC(faux).get_secret(EntryQuery(word="sonde"))


def _cle_lien_casse(dossier: Path) -> None:
    (dossier / "cle.key").symlink_to(dossier / "cible-absente")


def _cle_lien_vers_fichier(dossier: Path) -> None:
    (dossier / "cible").write_bytes(b"intact")
    (dossier / "cle.key").symlink_to(dossier / "cible")


def _cle_fichier(dossier: Path) -> None:
    (dossier / "cle.key").write_bytes(b"intact")


@pytest.mark.parametrize(
    "preparer", [_cle_fichier, _cle_lien_casse, _cle_lien_vers_fichier]
)
def test_create_generation_refuse_cle_existante(
    tmp_path: Path, preparer: Callable[[Path], None]
) -> None:
    config = _config_generation(tmp_path)
    preparer(tmp_path)
    avant = fichiers(tmp_path)

    with pytest.raises(KeePassXCError, match=r"cle\.key"):
        KeePassXC.create(config, generate_key_file=True, password="pw")

    assert fichiers(tmp_path) == avant
    assert not config.database.exists()
    for nom in ("cle.key", "cible"):
        if (tmp_path / nom).exists():
            assert (tmp_path / nom).read_bytes() == b"intact"


def test_create_generation_cle_refuse_parent_absent(tmp_path: Path) -> None:
    config = dataclasses.replace(
        _config_generation(tmp_path), key_file=tmp_path / "absent" / "cle.key"
    )

    with pytest.raises(KeePassXCError, match="absent"):
        KeePassXC.create(config, generate_key_file=True, password="pw")

    assert fichiers(tmp_path) == set()


def test_create_generation_exige_key_file_configure(tmp_path: Path) -> None:
    config = dataclasses.replace(_config_generation(tmp_path), key_file=None)

    with pytest.raises(KeePassXCError, match="key_file non configuré"):
        KeePassXC.create(config, generate_key_file=True, password="pw")

    assert fichiers(tmp_path) == set()


@pytest.mark.parametrize("sans_fichier", [True, False])
def test_create_generation_mot_de_passe_refuse_sans_password_file_ou_avec_password(
    tmp_path: Path, *, sans_fichier: bool
) -> None:
    config = _config_generation(tmp_path)
    if sans_fichier:
        config = dataclasses.replace(config, password_file=None)

    with pytest.raises(KeePassXCError, match="génération impossible"):
        KeePassXC.create(
            config,
            generate_password=True,
            password=None if sans_fichier else "pw",
        )

    assert fichiers(tmp_path) == set()


def test_secrets_generes_capture_la_cle_et_le_mot_de_passe_reels(
    tmp_path: Path, secrets_generes: list[str]
) -> None:
    """Preuve que l'espion voit les vraies valeurs : sinon la non-fuite est vide."""
    config = _config_generation(tmp_path)

    KeePassXC.create(config, generate_key_file=True, generate_password=True)

    assert config.key_file is not None
    assert config.password_file is not None
    cle = config.key_file.read_bytes()
    mot_de_passe = config.password_file.read_text(encoding="utf-8").rstrip("\n")
    formes_cle = {cle.decode("latin-1"), cle.hex(), base64.b64encode(cle).decode()}
    assert formes_cle <= set(secrets_generes)
    assert mot_de_passe in secrets_generes


def test_create_generation_ne_fuit_pas(
    tmp_path: Path, secrets_generes: list[str]
) -> None:
    config = _config_generation(tmp_path)
    config.database.write_bytes(b"intact")  # l'appel génère puis échoue
    journal = JournalEspion()

    with pytest.raises(KeePassXCError) as info:
        KeePassXC.create(
            config, journal, generate_key_file=True, generate_password=True
        )

    sortie = " ".join([*journal.messages, str(info.value), repr(info.value)])
    for secret in secrets_generes:
        assert secret not in sortie
