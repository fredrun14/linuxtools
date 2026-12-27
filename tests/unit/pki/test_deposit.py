"""Dépôt d'une clé et de son certificat dans un emplacement protégé."""

import errno
import fcntl
import os
import pwd
import shutil
import stat
import traceback
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path

import pytest

from linuxtools.pki import deposit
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
        (_nom_trop_long, "nom de fichier trop long"),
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
    vise = cible.stat()

    def fstat(fd: int) -> os.stat_result:
        info = reel(fd)
        # Périphérique compris : `/` et le dossier temporaire sont deux volumes.
        if (info.st_dev, info.st_ino) != (vise.st_dev, vise.st_ino):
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


# Contenus factices : le dépôt ne juge ni la clé ni le certificat.
CLE = b"-----BEGIN PRIVATE KEY-----\nnouvelle\n-----END PRIVATE KEY-----\n"
CHAINE = b"-----BEGIN CERTIFICATE-----\nneuf\n-----END CERTIFICATE-----\n"
ANCIENNE = b"ancienne paire\n"


@pytest.mark.parametrize("saut_final", [True, False], ids=["avec_saut", "sans_saut"])
@pytest.mark.parametrize("ancien", [None, ANCIENNE], ids=["libre", "occupe"])
def test_replace_pose_la_cle_puis_la_chaine(
    dossier: Path, ancien: bytes | None, *, saut_final: bool
) -> None:
    """Un seul fichier : la clé, puis la chaîne, chacune sur ses lignes."""
    chemin = dossier / "paire.pem"
    if ancien is not None:
        chemin.write_bytes(ancien)
    cle, chaine = (CLE, CHAINE) if saut_final else (CLE[:-1], CHAINE[:-1])

    with Slot.open(chemin, MOI) as slot:
        slot.replace(cle, chaine)

    assert chemin.read_bytes() == CLE + CHAINE
    assert list(dossier.iterdir()) == [chemin]


def _droits(dossier: Path) -> dict[str, int]:
    """Droits de chaque fichier qui porte la nouvelle clé."""
    return {
        str(entree.relative_to(dossier)): stat.S_IMODE(entree.stat().st_mode)
        for entree in dossier.rglob("*")
        if entree.is_file() and b"nouvelle" in entree.read_bytes()
    }


@pytest.mark.usefixtures("sans_umask")
def test_replace_n_ouvre_jamais_la_cle(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La clé n'est jamais lisible par un autre compte, même un instant (A-18)."""
    chemin = dossier / "paire.pem"
    chemin.write_bytes(ANCIENNE)
    chemin.chmod(0o644)
    releves: list[int] = []

    def observer(reel: Callable[..., object]) -> Callable[..., object]:
        def appel(*args: object) -> object:
            releves.extend(_droits(dossier).values())
            resultat = reel(*args)
            releves.extend(_droits(dossier).values())
            return resultat

        return appel

    for module, nom in [(os, "fsync"), (os, "fchown"), (Path, "replace")]:
        monkeypatch.setattr(module, nom, observer(getattr(module, nom)))

    with Slot.open(chemin, MOI) as slot:
        slot.replace(CLE, CHAINE)

    assert set(releves) == {0o600}
    assert stat.S_IMODE(chemin.stat().st_mode) == 0o600


def test_replace_donne_le_fichier_au_compte(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compte et groupe principal sont posés avant que le fichier soit en place."""
    chemin = dossier / "paire.pem"
    chemin.write_bytes(ANCIENNE)
    compte = pwd.getpwnam(MOI)
    appels: list[tuple[int, int, bytes, bytes]] = []

    def fchown(fd: int, uid: int, gid: int) -> None:
        appels.append((uid, gid, os.pread(fd, 1000, 0), chemin.read_bytes()))

    monkeypatch.setattr(os, "fchown", fchown)

    with Slot.open(chemin, MOI) as slot:
        slot.replace(CLE, CHAINE)

    assert appels == [(compte.pw_uid, compte.pw_gid, CLE + CHAINE, ANCIENNE)]


class Coupure(BaseException):
    """Arrêt simulé : aucun `except OSError` ne doit l'intercepter."""


def _interrompre(
    monkeypatch: pytest.MonkeyPatch,
    cible: tuple[object, str, int],
    *,
    apres: bool,
) -> None:
    """Coupe au n-ième appel de `cible`, avant ou après son effet."""
    module, nom, rang = cible
    reel = getattr(module, nom)
    vus = 0

    def appel(*args: object) -> object:
        nonlocal vus
        vus += 1
        if vus != rang:
            return reel(*args)
        if apres:
            reel(*args)
        raise Coupure

    monkeypatch.setattr(module, nom, appel)


# Rangs : os.fsync 1 et 2 dans l'écriture, 3 sur le fichier, 4 sur le dossier ;
# Path.replace 1 dans l'écriture, 2 vers l'emplacement.
@pytest.mark.parametrize(
    ("cible", "apres", "attendu"),
    [
        pytest.param((deposit, "write_bytes_atomic", 1), False, ANCIENNE, id="e-av"),
        pytest.param((deposit, "write_bytes_atomic", 1), True, ANCIENNE, id="e-ap"),
        pytest.param((os, "fchown", 1), False, ANCIENNE, id="fchown-av"),
        pytest.param((os, "fchown", 1), True, ANCIENNE, id="fchown-ap"),
        pytest.param((os, "fsync", 3), False, ANCIENNE, id="fsync-av"),
        pytest.param((os, "fsync", 3), True, ANCIENNE, id="fsync-ap"),
        pytest.param((Path, "replace", 2), False, ANCIENNE, id="replace-av"),
        pytest.param((Path, "replace", 2), True, CLE + CHAINE, id="replace-ap"),
        pytest.param((os, "fsync", 4), False, CLE + CHAINE, id="dossier-av"),
        pytest.param((os, "fsync", 4), True, CLE + CHAINE, id="dossier-ap"),
    ],
)
def test_replace_interrompu_laisse_une_paire_entiere(
    dossier: Path,
    monkeypatch: pytest.MonkeyPatch,
    cible: tuple[object, str, int],
    attendu: bytes,
    *,
    apres: bool,
) -> None:
    """Coupé n'importe où : l'ancienne paire ou la nouvelle, jamais autre chose."""
    chemin = dossier / "paire.pem"
    chemin.write_bytes(ANCIENNE)
    avant = _descripteurs()
    _interrompre(monkeypatch, cible, apres=apres)

    with pytest.raises(Coupure), Slot.open(chemin, MOI) as slot:
        slot.replace(CLE, CHAINE)

    assert chemin.read_bytes() == attendu
    assert list(dossier.iterdir()) == [chemin]
    assert _descripteurs() == avant


def _panne(
    monkeypatch: pytest.MonkeyPatch, module: object, nom: str, rang: int
) -> None:
    """Fait échouer le n-ième appel en `OSError`, comme un disque plein."""
    reel = getattr(module, nom)
    vus = 0

    def appel(*args: object, **kwargs: object) -> object:
        nonlocal vus
        vus += 1
        if vus == rang:
            raise OSError(errno.ENOSPC, "Plus de place")
        return reel(*args, **kwargs)

    monkeypatch.setattr(module, nom, appel)


INCHANGE = "l'emplacement est inchangé"
NOUVELLE_EN_PLACE = (
    "la nouvelle paire est en place, mais une coupure pourrait la faire perdre"
)


@pytest.mark.parametrize("ancien", [None, ANCIENNE], ids=["libre", "occupe"])
@pytest.mark.parametrize(
    ("module", "nom", "rang", "message", "pose"),
    [
        (Path, "mkdir", 1, INCHANGE, False),
        (deposit, "write_bytes_atomic", 1, INCHANGE, False),
        (os, "fchown", 1, INCHANGE, False),
        (os, "fsync", 3, INCHANGE, False),
        (Path, "replace", 2, INCHANGE, False),
        (os, "fsync", 4, NOUVELLE_EN_PLACE, True),
    ],
)
def test_replace_en_echec_dit_quelle_paire_est_en_place(
    dossier: Path,
    monkeypatch: pytest.MonkeyPatch,
    module: object,
    nom: str,
    rang: int,
    message: str,
    *,
    pose: bool,
    ancien: bytes | None,
) -> None:
    """L'appelant sait si l'emplacement a changé, qu'il ait été libre ou occupé."""
    chemin = dossier / "paire.pem"
    if ancien is not None:
        chemin.write_bytes(ancien)
    _panne(monkeypatch, module, nom, rang)

    with pytest.raises(SlotError) as info, Slot.open(chemin, MOI) as slot:
        slot.replace(CLE, CHAINE)

    assert str(chemin) in str(info.value)
    assert "Plus de place" in str(info.value)
    assert message in str(info.value)
    contenu = chemin.read_bytes() if chemin.exists() else None
    assert contenu == (CLE + CHAINE if pose else ancien)


@pytest.mark.parametrize(
    ("module", "nom", "rang"),
    [
        (deposit, "write_bytes_atomic", 1),
        (os, "fchown", 1),
        (Path, "replace", 2),
        (os, "fsync", 4),
    ],
)
def test_replace_en_echec_ne_montre_pas_la_cle(
    dossier: Path,
    monkeypatch: pytest.MonkeyPatch,
    module: object,
    nom: str,
    rang: int,
) -> None:
    """Ni l'erreur ni ses causes, traceback compris, ne portent la clé (A-23)."""
    sentinelle = "SENTINELLE-DE-CLE-PRIVEE"
    _panne(monkeypatch, module, nom, rang)

    with (
        pytest.raises(SlotError) as info,
        Slot.open(dossier / "paire.pem", MOI) as slot,
    ):
        slot.replace(sentinelle.encode(), CHAINE)

    maillons: list[BaseException] = []
    erreur: BaseException | None = info.value
    while erreur is not None:
        maillons.append(erreur)
        erreur = erreur.__cause__ or erreur.__context__
    visible = "".join(traceback.format_exception(info.value)) + repr(
        [(str(maillon), maillon.args) for maillon in maillons]
    )
    assert sentinelle not in visible


@pytest.mark.parametrize("forme", ["fichier_ouvert", "lien"])
def test_replace_n_herite_pas_d_un_fichier_du_dossier_de_travail(
    dossier: Path, forme: str
) -> None:
    """Un homonyme laissé par l'appelant ne prête ni ses droits ni sa cible (A-18)."""
    chemin = dossier / "paire.pem"
    cible = dossier / "cible"
    cible.write_bytes(b"intact")
    cible.chmod(0o644)

    with Slot.open(chemin, MOI) as slot:
        homonyme = slot.work_dir() / "paire.pem"
        if forme == "lien":
            homonyme.symlink_to(cible)
        else:
            homonyme.write_bytes(b"sortie d'un outil")
            homonyme.chmod(0o644)
        slot.replace(CLE, CHAINE)

    assert not chemin.is_symlink()
    assert stat.S_IMODE(chemin.stat().st_mode) == 0o600
    assert chemin.read_bytes() == CLE + CHAINE
    assert cible.read_bytes() == b"intact"


@pytest.mark.parametrize(
    "usage",
    [
        pytest.param(lambda slot: slot.read(), id="read"),
        pytest.param(lambda slot: slot.work_dir(), id="work_dir"),
        pytest.param(lambda slot: slot.replace(CLE, CHAINE), id="replace"),
    ],
)
def test_slot_refuse_tout_usage_apres_la_sortie(
    dossier: Path, usage: Callable[[Slot], object]
) -> None:
    """Sans verrou, ni lecture ni écriture : l'emplacement est peut-être à un autre."""
    chemin = dossier / "paire.pem"
    with Slot.open(chemin, MOI) as ancien:
        ancien.work_dir()

    with Slot.open(chemin, MOI) as suivant:
        travail = suivant.work_dir()
        (travail / "nouvelle.key").write_bytes(b"clef")

        with pytest.raises(SlotError, match="emplacement refermé"):
            usage(ancien)

        assert (travail / "nouvelle.key").read_bytes() == b"clef"
        assert not chemin.exists()


def test_slot_refuse_tout_usage_meme_si_le_nettoyage_echoue(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L'état fermé est posé aussi quand le dossier de travail reste en place."""

    def refus(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(errno.EACCES, "Permission non accordée")

    contexte = Slot.open(dossier / "paire.pem", MOI)
    slot = contexte.__enter__()
    slot.work_dir()
    monkeypatch.setattr(shutil, "rmtree", refus)
    with pytest.raises(SlotError, match="à retirer à la main"):
        contexte.__exit__(None, None, None)

    with pytest.raises(SlotError, match="emplacement refermé"):
        slot.read()


def _rmtree_refuse(*_args: object, **_kwargs: object) -> None:
    raise PermissionError(errno.EACCES, "Permission non accordée")


def test_nettoyage_en_echec_apres_un_depot_dit_que_la_nouvelle_paire_est_en_place(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le dépôt a réussi : l'erreur de nettoyage ne laisse pas croire l'inverse."""

    def deposer() -> None:
        with Slot.open(dossier / "paire.pem", MOI) as slot:
            slot.replace(CLE, CHAINE)
            monkeypatch.setattr(shutil, "rmtree", _rmtree_refuse)

    with pytest.raises(SlotError) as info:
        deposer()

    assert "la nouvelle paire est en place" in str(info.value)
    assert f"à retirer à la main : {dossier / '.paire.pem.work'}" in str(info.value)


def test_nettoyage_en_echec_laisse_remonter_l_erreur_du_depot(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L'échec du dépôt prime ; le dossier resté est ajouté en note."""
    chemin = dossier / "paire.pem"
    chemin.write_bytes(ANCIENNE)
    _panne(monkeypatch, os, "fchown", 1)

    def deposer() -> None:
        with Slot.open(chemin, MOI) as slot:
            slot.work_dir()
            monkeypatch.setattr(shutil, "rmtree", _rmtree_refuse)
            slot.replace(CLE, CHAINE)

    with pytest.raises(SlotError) as info:
        deposer()

    assert "dépôt impossible (Plus de place)" in str(info.value)
    notes = "\n".join(info.value.__notes__)
    assert str(dossier / ".paire.pem.work") in notes
    assert "nouvelle paire" not in str(info.value) + notes


def test_nettoyage_en_echec_laisse_remonter_une_interruption(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl-C reste un Ctrl-C, avec le dossier resté en note."""
    interruption = KeyboardInterrupt("arrêt demandé")

    def interrompre() -> None:
        with Slot.open(dossier / "paire.pem", MOI) as slot:
            slot.work_dir()
            monkeypatch.setattr(shutil, "rmtree", _rmtree_refuse)
            raise interruption

    with pytest.raises(KeyboardInterrupt) as info:
        interrompre()

    assert info.value is interruption
    assert str(info.value) == "arrêt demandé"
    assert str(dossier / ".paire.pem.work") in "\n".join(info.value.__notes__)


def test_work_dir_deja_retire_n_est_pas_signale(dossier: Path) -> None:
    """Rien ne reste : aucune alerte."""
    with Slot.open(dossier / "paire.pem", MOI) as slot:
        shutil.rmtree(slot.work_dir())

    assert list(dossier.iterdir()) == []


def test_work_dir_present_malgre_un_fichier_introuvable_est_signale(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """« Introuvable » n'est ignoré que si c'est le dossier lui-même."""

    def introuvable(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError(errno.ENOENT, "Fichier absent")

    def quitter() -> None:
        with Slot.open(dossier / "paire.pem", MOI) as slot:
            slot.work_dir()
            monkeypatch.setattr(shutil, "rmtree", introuvable)

    with pytest.raises(SlotError, match="à retirer à la main") as info:
        quitter()

    assert "nouvelle paire" not in str(info.value)


def test_open_verrou_impossible(dossier: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Un verrou refusé par le système n'est pas un emplacement occupé."""

    def sans_verrou(*_args: object) -> None:
        raise OSError(errno.ENOLCK, "Plus de verrou disponible")

    monkeypatch.setattr(fcntl, "flock", sans_verrou)
    avant = _descripteurs()

    with (
        pytest.raises(SlotError, match=r"verrou impossible \(Plus de verrou") as info,
        Slot.open(dossier / "paire.pem", MOI),
    ):
        pass

    assert not isinstance(info.value, SlotBusyError)
    assert _descripteurs() == avant


def test_open_refuse_un_dossier_final_sticky_de_root(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L'exception `1777` de root ne vaut que pour un parent, jamais au bout."""
    monkeypatch.setattr(os, "fstat", _fstat_simule(dossier, 0, 0o1777))

    with (
        pytest.raises(SlotError, match="composant : ouvert en écriture"),
        Slot.open(dossier / "paire.pem", MOI),
    ):
        pass


def test_open_refuse_un_parent_sticky_d_un_autre_que_root(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le propriétaire d'un dossier sticky peut y renommer les entrées d'autrui."""
    # Joué comme un compte ordinaire, y compris quand la suite tourne en root :
    # le compte servi est alors lui aussi simulé, pour passer son contrôle.
    euid = os.geteuid() or 1000
    compte = pwd.struct_passwd((MOI, "x", euid, euid, "", "/", "/bin/sh"))
    monkeypatch.setattr(pwd, "getpwnam", lambda _nom: compte)
    monkeypatch.setattr(os, "geteuid", lambda: euid)
    monkeypatch.setattr(os, "fstat", _fstat_simule(dossier.parent, euid, 0o1777))

    with (
        pytest.raises(SlotError, match=f"{dossier.parent.name} : ouvert en écriture"),
        Slot.open(dossier / "paire.pem", MOI),
    ):
        pass


def test_open_controle_aussi_la_racine(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`/` est un niveau comme les autres."""
    monkeypatch.setattr(os, "fstat", _fstat_simule(Path("/"), os.geteuid() + 1))

    with (
        pytest.raises(SlotError, match=r"^/ : appartient à un autre compte"),
        Slot.open(dossier / "paire.pem", MOI),
    ):
        pass


def test_replace_en_root_donne_le_fichier_au_compte_demande(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Root dépose pour un autre compte : c'est à lui qu'ira le fichier."""
    service = pwd.getpwnam("nobody")
    moi = os.geteuid()
    reel = os.fstat
    donnes: list[tuple[int, int]] = []

    def fstat(fd: int) -> os.stat_result:
        """Présente comme appartenant à root ce que possède le compte courant."""
        champs = list(reel(fd))
        if champs[stat.ST_UID] == moi:
            champs[stat.ST_UID] = 0
        return os.stat_result(champs)

    monkeypatch.setattr(os, "fstat", fstat)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "fchown", lambda _fd, uid, gid: donnes.append((uid, gid)))

    with Slot.open(dossier / "paire.pem", "nobody") as slot:
        slot.replace(CLE, CHAINE)

    assert donnes == [(service.pw_uid, service.pw_gid)]


@pytest.mark.parametrize("fin", [None, KeyError], ids=["normale", "exception"])
def test_work_dir_est_retire_sous_le_verrou(
    dossier: Path, monkeypatch: pytest.MonkeyPatch, fin: type[Exception] | None
) -> None:
    """Le nettoyage précède la remise du verrou : nul autre n'entre pendant."""
    chemin = dossier / "paire.pem"
    reel = shutil.rmtree
    essais: list[str] = []

    def rmtree_observe(cible: Path) -> None:
        try:
            with Slot.open(chemin, MOI):
                essais.append("ouvert")
        except SlotBusyError:
            essais.append("occupé")
        reel(cible)

    attente = pytest.raises(fin) if fin else nullcontext()

    with attente, Slot.open(chemin, MOI) as slot:
        slot.work_dir()
        monkeypatch.setattr(shutil, "rmtree", rmtree_observe)
        if fin:
            raise fin

    assert essais == ["occupé"]


@pytest.mark.parametrize(
    ("fichier", "compte"),
    [
        pytest.param("pa\0ire.pem", MOI, id="fichier"),
        pytest.param("com\0posant/paire.pem", MOI, id="dossier"),
        pytest.param("paire.pem", "no\0body", id="compte"),
    ],
)
def test_open_refuse_un_octet_nul(dossier: Path, fichier: str, compte: str) -> None:
    """Un octet NUL est un refus comme un autre, pas une `ValueError`."""
    with (
        pytest.raises(SlotError, match="octet NUL"),
        Slot.open(dossier / fichier, compte),
    ):
        pass


# 255 octets par nom, moins les 20 du témoin « .<nom>.reloaded » et de son temporaire.
@pytest.mark.parametrize(
    "nom",
    [
        pytest.param("a" * 232 + ".pem", id="ascii-236"),
        pytest.param("é" * 116 + ".pem", id="accents-236"),
    ],
)
def test_open_refuse_un_nom_trop_long(dossier: Path, nom: str) -> None:
    """Un nom que le dépôt ne pourrait pas servir est refusé dès l'ouverture."""
    assert len(nom.encode()) == 236

    with (
        pytest.raises(SlotError, match="nom de fichier trop long"),
        Slot.open(dossier / nom, MOI),
    ):
        pass


@pytest.mark.parametrize(
    "nom",
    [
        pytest.param("a" * 231 + ".pem", id="ascii-235"),
        pytest.param("é" * 115 + "a.pem", id="accents-235"),
    ],
)
def test_replace_depose_le_plus_long_nom_admis(dossier: Path, nom: str) -> None:
    """À la borne, le dossier de travail et le temporaire tiennent encore."""
    assert len(nom.encode()) == 235

    with Slot.open(dossier / nom, MOI) as slot:
        slot.replace(CLE, CHAINE)

    assert (dossier / nom).read_bytes() == CLE + CHAINE


def test_open_fichier_impossible_a_examiner(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un fichier qu'on ne peut pas examiner n'est pas un emplacement libre."""

    def refus(*_args: object, **_kwargs: object) -> os.stat_result:
        raise PermissionError(errno.EACCES, "Permission non accordée")

    monkeypatch.setattr(os, "lstat", refus)

    with (
        pytest.raises(SlotError, match="fichier impossible à examiner"),
        Slot.open(dossier / "paire.pem", MOI),
    ):
        pass


def _illisible(*_args: object, **_kwargs: object) -> bool:
    """Volume en panne : ni retrait, ni examen (avant 3.14, `exists` le relance)."""
    raise OSError(errno.EIO, "Erreur d'entrée/sortie")


def _tomber_en_panne(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "rmtree", _illisible)
    monkeypatch.setattr(Path, "exists", _illisible)


def test_nettoyage_sur_volume_en_panne_laisse_remonter_une_interruption(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl-C garde son type, avec la note, même si le dossier est inexaminable."""

    def interrompre() -> None:
        with Slot.open(dossier / "paire.pem", MOI) as slot:
            slot.work_dir()
            _tomber_en_panne(monkeypatch)
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt) as info:
        interrompre()

    assert str(dossier / ".paire.pem.work") in "\n".join(info.value.__notes__)


def test_nettoyage_sur_volume_en_panne_dit_que_la_nouvelle_paire_est_en_place(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Après un dépôt réussi : une `SlotError` complète, pas une `OSError` brute."""

    def deposer() -> None:
        with Slot.open(dossier / "paire.pem", MOI) as slot:
            slot.replace(CLE, CHAINE)
            _tomber_en_panne(monkeypatch)

    with pytest.raises(SlotError, match="la nouvelle paire est en place"):
        deposer()


def test_nettoyage_en_echec_apres_un_second_depot_rate_ne_dit_pas_nouvelle_paire(
    dossier: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La note suit le dernier dépôt tenté, pas un succès antérieur."""

    def deposer_deux_fois() -> None:
        with Slot.open(dossier / "paire.pem", MOI) as slot:
            slot.replace(CLE, CHAINE)
            _panne(monkeypatch, os, "fchown", 1)
            with pytest.raises(SlotError, match="dépôt impossible"):
                slot.replace(CLE, CHAINE)
            monkeypatch.setattr(shutil, "rmtree", _rmtree_refuse)

    with pytest.raises(SlotError, match="à retirer à la main") as info:
        deposer_deux_fois()

    assert "nouvelle paire" not in str(info.value)
