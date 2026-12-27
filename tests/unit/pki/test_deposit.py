"""Dépôt d'une clé et de son certificat dans un emplacement protégé."""

import errno
import os
import pwd
import shutil
import stat
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path

import pytest

from linuxtools.pki.certificate import MAX_PEM_BYTES
from linuxtools.pki.deposit import Slot
from linuxtools.pki.exceptions import SlotBusyError, SlotError

# Compte courant : le seul qu'un test sans root peut servir.
MOI = pwd.getpwuid(os.geteuid()).pw_name


@pytest.fixture
def dossier(tmp_path: Path) -> Path:
    """Dossier protégé : droits posés à la main, l'umask du poste n'y joue pas."""
    chemin = tmp_path / "composant"
    chemin.mkdir()
    chemin.chmod(0o755)
    return chemin


def _relatif(_dossier: Path) -> Path:
    return Path("composant/paire.pem")


def _points(dossier: Path) -> Path:
    return dossier / ".." / dossier.name / "paire.pem"


def _lien_sur_un_parent(dossier: Path) -> Path:
    interne = dossier / "interne"
    interne.mkdir()
    interne.chmod(0o755)
    lien = dossier.parent / "lien"
    lien.symlink_to(dossier)
    return lien / "interne" / "paire.pem"


def _lien_sur_le_dossier(dossier: Path) -> Path:
    lien = dossier.parent / "lien"
    lien.symlink_to(dossier)
    return lien / "paire.pem"


def _lien_sur_le_fichier(dossier: Path) -> Path:
    (dossier / "ailleurs.pem").write_bytes(b"x")
    (dossier / "paire.pem").symlink_to(dossier / "ailleurs.pem")
    return dossier / "paire.pem"


def _ouvert(mode: int) -> Callable[[Path], Path]:
    def preparer(dossier: Path) -> Path:
        dossier.chmod(mode)
        return dossier / "paire.pem"

    return preparer


def _parent_ouvert(dossier: Path) -> Path:
    interne = dossier / "interne"
    interne.mkdir()
    interne.chmod(0o755)
    dossier.chmod(0o775)
    return interne / "paire.pem"


def _dossier_absent(dossier: Path) -> Path:
    return dossier / "absent" / "paire.pem"


def _fichier_dossier(dossier: Path) -> Path:
    (dossier / "paire.pem").mkdir()
    return dossier / "paire.pem"


def _fichier_tube(dossier: Path) -> Path:
    os.mkfifo(dossier / "paire.pem")
    return dossier / "paire.pem"


def _nom_trop_long(dossier: Path) -> Path:
    return dossier / ("a" * 300)


def _sans_nom(_dossier: Path) -> Path:
    return Path("/")


@pytest.mark.parametrize(
    ("preparer", "raison"),
    [
        (_relatif, "absolu"),
        (_points, "absolu"),
        (_sans_nom, "absolu"),
        (_lien_sur_un_parent, "lien"),
        (_lien_sur_le_dossier, "lien"),
        (_lien_sur_le_fichier, "paire.pem : pas un fichier ordinaire"),
        (_ouvert(0o775), "composant : ouvert en écriture"),
        (_ouvert(0o757), "composant : ouvert en écriture"),
        (_ouvert(0o1777), "composant : ouvert en écriture"),
        (_parent_ouvert, "composant : ouvert en écriture"),
        (_dossier_absent, "absent"),
        (_fichier_dossier, "paire.pem : pas un fichier ordinaire"),
        (_fichier_tube, "paire.pem : pas un fichier ordinaire"),
        (_nom_trop_long, "fichier impossible à examiner"),
    ],
)
def test_open_refuse_un_chemin_non_protege(
    dossier: Path, preparer: Callable[[Path], Path], raison: str
) -> None:
    """Un emplacement détournable est refusé, avec le niveau et la raison."""
    chemin = preparer(dossier)

    with pytest.raises(SlotError, match=raison), Slot.open(chemin, MOI):
        pass


def _fstat_simule(
    cible: Path, uid: int, mode: int | None = None
) -> Callable[[int], os.stat_result]:
    """`os.fstat` qui prête au dossier `cible` le compte `uid` et le `mode`."""
    reel = os.fstat
    inode = cible.stat().st_ino

    def fstat(fd: int) -> os.stat_result:
        info = reel(fd)
        if info.st_ino != inode:
            return info
        champs = list(info)
        champs[stat.ST_UID] = uid
        if mode is not None:
            champs[stat.ST_MODE] = stat.S_IFDIR | mode
        return os.stat_result(champs)

    return fstat


@pytest.mark.parametrize("niveau", ["final", "parent"])
def test_open_refuse_le_dossier_d_un_autre_compte(
    dossier: Path, monkeypatch: pytest.MonkeyPatch, niveau: str
) -> None:
    """Un dossier d'un compte ni root ni courant est refusé, à tout niveau."""
    cible = dossier if niveau == "final" else dossier.parent
    monkeypatch.setattr(os, "fstat", _fstat_simule(cible, os.geteuid() + 1))

    with (
        pytest.raises(SlotError, match=f"{cible.name} : appartient à un autre"),
        Slot.open(dossier / "paire.pem", MOI),
    ):
        pass


def test_open_admet_un_parent_sticky_de_root(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un parent de root en `1777`, comme /tmp, ne rend pas le chemin détournable."""
    monkeypatch.setattr(os, "fstat", _fstat_simule(dossier.parent, 0, 0o1777))

    with Slot.open(dossier / "paire.pem", MOI) as slot:
        assert isinstance(slot, Slot)


@pytest.mark.parametrize(
    ("compte", "raison"),
    [("compte-inexistant-pki", "compte inconnu"), ("root", "seul root")],
)
def test_open_refuse_un_compte_impossible_a_servir(
    dossier: Path, monkeypatch: pytest.MonkeyPatch, compte: str, raison: str
) -> None:
    """Refus dès l'ouverture : après l'usage du jeton il serait trop tard."""
    # Joué comme un compte ordinaire, y compris quand la suite tourne en root.
    euid = os.geteuid() or 1000
    monkeypatch.setattr(os, "geteuid", lambda: euid)

    with (
        pytest.raises(SlotError, match=raison),
        Slot.open(dossier / "paire.pem", compte),
    ):
        pass


def test_open_refuse_un_emplacement_occupe(dossier: Path) -> None:
    """Une seconde opération, même dans le même processus, est refusée."""
    chemin = dossier / "paire.pem"

    with (
        Slot.open(chemin, MOI),
        pytest.raises(SlotBusyError, match="autre opération"),
        Slot.open(chemin, MOI),
    ):
        pass


def test_open_libere_le_verrou_a_la_sortie(dossier: Path) -> None:
    """Sortie normale ou par exception : l'emplacement se rouvre."""
    chemin = dossier / "paire.pem"

    with Slot.open(chemin, MOI):
        pass
    with pytest.raises(KeyError), Slot.open(chemin, MOI):
        raise KeyError
    with Slot.open(chemin, MOI) as slot:
        assert isinstance(slot, Slot)


def _releve(dossier: Path) -> dict[str, tuple[bytes, int, int]]:
    """Contenu et dates de tout ce que porte le dossier, lui compris."""
    return {
        str(entree.relative_to(dossier)): (
            entree.read_bytes() if entree.is_file() else b"",
            entree.stat().st_mtime_ns,
            entree.stat().st_ctime_ns,
        )
        for entree in [dossier, *dossier.rglob("*")]
    }


def test_open_seul_n_ecrit_rien(dossier: Path) -> None:
    """Ouvrir ne touche à rien, pas même au reste d'un arrêt brutal (A-22)."""
    reste = dossier / ".paire.pem.work"
    reste.mkdir(mode=0o700)
    (reste / "paire.pem").write_bytes(b"reste")
    (dossier / "paire.pem").write_bytes(b"ancienne")
    avant = _releve(dossier)

    with Slot.open(dossier / "paire.pem", MOI):
        pass

    assert _releve(dossier) == avant


def test_read_rend_le_contenu_ou_none(dossier: Path) -> None:
    """Emplacement libre : None ; occupé : le contenu, sans jugement."""
    chemin = dossier / "paire.pem"

    with Slot.open(chemin, MOI) as slot:
        assert slot.read() is None
        chemin.write_bytes(b"pas un PEM")
        assert slot.read() == b"pas un PEM"


def test_read_borne_la_lecture(dossier: Path) -> None:
    """Un octet de plus que la limite : de quoi refuser, sans tout charger."""
    chemin = dossier / "paire.pem"
    chemin.write_bytes(b"a" * (MAX_PEM_BYTES + 100))

    with Slot.open(chemin, MOI) as slot:
        contenu = slot.read()

    assert contenu == b"a" * (256 * 1024 + 1)


def test_read_illisible_est_une_erreur_d_emplacement(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un fichier en place mais illisible n'est pas un emplacement libre."""
    chemin = dossier / "paire.pem"
    chemin.write_bytes(b"ancienne")

    def refus(*_args: object, **_kwargs: object) -> int:
        raise PermissionError(errno.EACCES, "Permission non accordée")

    with Slot.open(chemin, MOI) as slot:
        monkeypatch.setattr(os, "open", refus)
        with pytest.raises(SlotError, match="lecture impossible"):
            slot.read()


def _descripteurs() -> int:
    return len(list(Path("/proc/self/fd").iterdir()))


@pytest.mark.parametrize(
    "preparer",
    [_lien_sur_le_dossier, _ouvert(0o775), _parent_ouvert, _fichier_dossier],
)
def test_open_refuse_sans_laisser_de_descripteur(
    dossier: Path, preparer: Callable[[Path], Path]
) -> None:
    """Un refus, à n'importe quelle étape, ne laisse aucun descripteur ouvert."""
    chemin = preparer(dossier)
    avant = _descripteurs()

    with pytest.raises(SlotError), Slot.open(chemin, MOI):
        pass

    assert _descripteurs() == avant


@pytest.fixture
def sans_umask() -> Iterator[None]:
    """Umask nul : seuls les droits demandés par le code protègent les fichiers."""
    ancien = os.umask(0)
    try:
        yield
    finally:
        os.umask(ancien)


@pytest.mark.usefixtures("sans_umask")
def test_work_dir_cree_un_dossier_prive(dossier: Path) -> None:
    """Voisin du fichier, donc sur le même système de fichiers, et en `0700`."""
    with Slot.open(dossier / "paire.pem", MOI) as slot:
        travail = slot.work_dir()

        assert travail == dossier / ".paire.pem.work"
        assert stat.S_IMODE(travail.stat().st_mode) == 0o700


def _reste(dossier: Path) -> Path:
    """Dossier de travail laissé par un arrêt brutal, avec une clé dedans."""
    reste = dossier / ".paire.pem.work"
    reste.mkdir()
    reste.chmod(0o755)
    (reste / "ancienne.key").write_bytes(b"reste")
    return reste


def test_work_dir_remplace_un_reste(dossier: Path) -> None:
    """Un reste est vidé avant réemploi, droits compris."""
    reste = _reste(dossier)

    with Slot.open(dossier / "paire.pem", MOI) as slot:
        travail = slot.work_dir()

        assert travail == reste
        assert list(travail.iterdir()) == []
        assert stat.S_IMODE(travail.stat().st_mode) == 0o700


def test_work_dir_rend_le_meme_dossier(dossier: Path) -> None:
    """Un second appel ne vide pas ce que le premier a reçu."""
    with Slot.open(dossier / "paire.pem", MOI) as slot:
        (slot.work_dir() / "nouvelle.key").write_bytes(b"clef")

        assert (slot.work_dir() / "nouvelle.key").read_bytes() == b"clef"


@pytest.mark.parametrize("fin", [None, KeyError], ids=["normale", "exception"])
def test_work_dir_retire_a_la_sortie(
    dossier: Path, fin: type[Exception] | None
) -> None:
    """Le dossier de travail ne survit pas au contexte, quelle qu'en soit l'issue."""
    attente = pytest.raises(fin) if fin else nullcontext()

    with attente, Slot.open(dossier / "paire.pem", MOI) as slot:
        (slot.work_dir() / "nouvelle.key").write_bytes(b"clef")
        if fin:
            raise fin

    assert list(dossier.iterdir()) == []


def test_work_dir_refuse_un_lien(dossier: Path) -> None:
    """Un lien à la place du dossier est refusé ; sa cible reste intacte."""
    cible = dossier / "cible"
    cible.mkdir()
    (cible / "precieux").write_bytes(b"intact")
    lien = dossier / ".paire.pem.work"
    lien.symlink_to(cible)

    with (
        Slot.open(dossier / "paire.pem", MOI) as slot,
        pytest.raises(SlotError, match="dossier de travail impossible"),
    ):
        slot.work_dir()

    assert (cible / "precieux").read_bytes() == b"intact"
    assert lien.is_symlink()


def test_work_dir_non_retire_est_signale(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un dossier non retiré est nommé ; le verrou est rendu quand même."""
    chemin = dossier / "paire.pem"

    def refus(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(errno.EACCES, "Permission non accordée")

    def deposer_sans_pouvoir_nettoyer() -> None:
        with Slot.open(chemin, MOI) as slot:
            slot.work_dir()
            monkeypatch.setattr(shutil, "rmtree", refus)

    with pytest.raises(SlotError, match=r"à retirer à la main : .*\.paire\.pem\.work"):
        deposer_sans_pouvoir_nettoyer()

    monkeypatch.undo()
    with Slot.open(chemin, MOI) as libre:
        assert libre.read() is None
