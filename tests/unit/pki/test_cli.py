"""Commande ``linuxtools-pki``."""

import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from linuxtools.commands.base import CommandResult
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.pki.certificate import MAX_PEM_BYTES
from linuxtools.pki.cli import main
from tests.unit.scripted_executor import ScriptedExecutor

from .conftest import (
    CLIENT,
    MOI,
    FakeStep,
    Issued,
    _folder,
    _leaf,
    _settings,
    _token,
    _toml,
    _write,
    make_ca,
    make_leaf,
)

# La commande juge à l'instant présent : certificats valides autour de lui.
_DEBUT = datetime.now(UTC).replace(microsecond=0) - timedelta(days=1)
_FIN = _DEBUT + timedelta(days=30)


@dataclass(frozen=True)
class Fichiers:
    """Racine, certificat conforme (serveur ``npm``) et certificat à refuser."""

    racine: Path
    bon: Path
    mauvais: Path
    feuille: Issued


@pytest.fixture
def fichiers(tmp_path: Path) -> Fichiers:
    racine = make_ca(not_before=_DEBUT, not_after=_FIN)
    bonne = make_leaf(racine, "npm", not_before=_DEBUT, not_after=_FIN)
    fausse = make_leaf(
        racine, "autre", usages=(CLIENT,), not_before=_DEBUT, not_after=_FIN
    )
    chemins = [tmp_path / nom for nom in ("racine.pem", "bon.pem", "mauvais.pem")]
    for chemin, emis in zip(chemins, (racine, bonne, fausse), strict=True):
        chemin.write_bytes(emis.pem)
    ca, bon, mauvais = chemins
    return Fichiers(ca, bon, mauvais, bonne)


def _arguments(source: list[str], racine: Path, nom: str = "npm") -> list[str]:
    return [
        "check",
        *source,
        "--name",
        nom,
        "--usage",
        "server",
        "--root",
        str(racine),
    ]


def test_main_code_retour_et_sortie(
    fichiers: Fichiers, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    serie = format(fichiers.feuille.cert.serial_number, "x")
    expiration = f"{_FIN:%Y-%m-%d %H:%M} UTC"

    # Act
    accepte = main(_arguments(["--file", str(fichiers.bon)], fichiers.racine, "NPM"))
    sortie_acceptee = capsys.readouterr()
    refuse = main(_arguments(["--file", str(fichiers.mauvais)], fichiers.racine))
    sortie_refusee = capsys.readouterr()

    # Assert
    assert accepte == 0
    assert sortie_acceptee.out == (
        f"accepté : npm, série {serie}, expire le {expiration}\n"
    )
    assert sortie_acceptee.err == ""
    assert refuse == 1
    lignes = sortie_refusee.out.splitlines()
    assert lignes[:2] == [
        "refusé : mauvais nom (attendu : npm ; trouvé : autre)",
        "refusé : mauvais usage (attendu : serveur ; trouvé : client)",
    ]
    assert len(lignes) == 3
    assert lignes[2].startswith("série ")
    assert lignes[2].endswith(f", expire le {expiration}")


@pytest.mark.parametrize(
    "autorite",
    [[], ["--public", "--root", "racine.pem"]],
    ids=["aucune", "les-deux"],
)
def test_main_exige_une_seule_autorite(
    fichiers: Fichiers, capsys: pytest.CaptureFixture[str], autorite: list[str]
) -> None:
    # Arrange
    arguments = ["check", "--file", str(fichiers.bon), "--name", "npm"]

    # Act
    code = main([*arguments, "--usage", "server", *autorite])

    # Assert
    sortie = capsys.readouterr()
    assert code == 2
    assert sortie.out == ""
    assert "--root" in sortie.err


@pytest.mark.parametrize(
    "source",
    [[], ["--file", "c.pem", "--connect", "npm:443"]],
    ids=["aucune", "les-deux"],
)
def test_main_exige_une_seule_source(
    fichiers: Fichiers, capsys: pytest.CaptureFixture[str], source: list[str]
) -> None:
    # Act
    code = main(_arguments(source, fichiers.racine))

    # Assert
    sortie = capsys.readouterr()
    assert code == 2
    assert sortie.out == ""
    assert "--connect" in sortie.err


@pytest.mark.parametrize(
    ("source", "nom"),
    [
        (["--connect", "npm"], "npm"),
        (["--connect", "npm:https"], "npm"),
        (["--connect", "npm:0"], "npm"),
        (["--connect", "npm:65536"], "npm"),
        (["--connect=-help:443"], "npm"),
        (["--connect", "npm:443"], "*.x.fr"),
    ],
)
def test_main_mauvais_usage_code_2(
    fichiers: Fichiers,
    capsys: pytest.CaptureFixture[str],
    source: list[str],
    nom: str,
) -> None:
    # Arrange : toute commande lancée ferait échouer le double
    executor = ScriptedExecutor()

    # Act
    code = main(_arguments(source, fichiers.racine, nom), executor)

    # Assert
    sortie = capsys.readouterr()
    assert code == 2
    assert sortie.out == ""
    assert "invalide" in sortie.err or "HÔTE:PORT attendu" in sortie.err
    assert executor.calls == []


@pytest.mark.parametrize(
    ("point", "cible"),
    [("10.0.0.5:8443", "10.0.0.5:8443"), ("[::1]:443", "[::1]:443")],
)
def test_main_connect_transmet_le_nom_au_service(
    fichiers: Fichiers,
    capsys: pytest.CaptureFixture[str],
    point: str,
    cible: str,
) -> None:
    # Arrange
    executor = ScriptedExecutor().on(
        "/usr/bin/openssl",
        stdout=fichiers.bon.read_text(),
        stderr="SSL_connect:SSLv3/TLS write finished\n",
        rc=1,
    )

    # Act
    code = main(_arguments(["--connect", point], fichiers.racine, "NPM"), executor)

    # Assert
    assert code == 0
    assert capsys.readouterr().out.startswith("accepté : npm, ")
    assert executor.calls[0].argv[2:6] == ("-connect", cible, "-servername", "npm")


@pytest.mark.parametrize("cas", ["fichier absent", "racine absente", "service muet"])
def test_main_controle_impossible_code_1(
    fichiers: Fichiers,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    cas: str,
) -> None:
    # Arrange
    absent = tmp_path / "absent.pem"
    source, racine, message = {
        "fichier absent": (["--file", str(absent)], fichiers.racine, str(absent)),
        "racine absente": (["--file", str(fichiers.bon)], absent, str(absent)),
        "service muet": (
            ["--connect", "npm:443"],
            fichiers.racine,
            "aucun certificat reçu de npm:443",
        ),
    }[cas]
    executor = ScriptedExecutor().on(
        "/usr/bin/openssl", stdout="secret-du-service", stderr="secret-d-openssl", rc=1
    )

    # Act
    code = main(_arguments(source, racine), executor)

    # Assert
    sortie = capsys.readouterr()
    assert code == 1
    assert sortie.out == ""
    assert sortie.err.startswith("ERROR: ")
    assert message in sortie.err
    assert "secret" not in sortie.err


def test_main_lit_au_plus_la_borne_plus_un_octet(
    fichiers: Fichiers,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Arrange : un certificat conforme suivi de trop d'octets, lectures notées
    fichiers.bon.write_bytes(fichiers.feuille.pem + b"#" * (2 * MAX_PEM_BYTES))
    tailles: list[int | None] = []
    ouvrir = Path.open

    class Flux(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            tailles.append(size)
            return super().read(size)

    def noter(chemin: Path, *args: Any, **kwargs: Any) -> Any:
        if chemin != fichiers.bon:
            return ouvrir(chemin, *args, **kwargs)
        with ouvrir(chemin, "rb") as vrai:
            return Flux(vrai.read())

    monkeypatch.setattr(Path, "open", noter)

    # Act
    code = main(_arguments(["--file", str(fichiers.bon)], fichiers.racine))

    # Assert
    assert code == 1
    assert capsys.readouterr().out.startswith("refusé : certificat illisible ")
    assert tailles == [MAX_PEM_BYTES + 1]


@pytest.mark.parametrize(
    ("cas", "attendu"), [("accepté", 0), ("refusé", 1), ("illisible", 1)]
)
def test_main_n_affiche_jamais_la_cle(
    fichiers: Fichiers,
    capsys: pytest.CaptureFixture[str],
    cas: str,
    attendu: int,
) -> None:
    # Arrange : un fichier qui porte la clé privée et le certificat
    cle = fichiers.feuille.key_pem
    certificat = fichiers.feuille.pem
    if cas == "illisible":
        certificat = certificat[: len(certificat) // 2]
    fichiers.bon.write_bytes(cle + certificat)
    nom = "autre" if cas == "refusé" else "npm"

    # Act
    code = main(_arguments(["--file", str(fichiers.bon)], fichiers.racine, nom))

    # Assert
    sortie = capsys.readouterr()
    assert code == attendu
    assert "PRIVATE KEY" not in sortie.out + sortie.err
    for ligne in cle.decode().splitlines()[1:-1]:
        assert ligne not in sortie.out + sortie.err


@dataclass(frozen=True)
class Composant:
    """Composant ``npm`` prêt à enrôler : TOML, racine, jeton."""

    toml: Path
    pem: Path
    jeton: Path
    valeur: str


@pytest.fixture
def composant(tmp_path: Path, root: Issued) -> Composant:
    """Dossiers protégés ; le rechargement déclaré est joué par le double."""
    site = _folder(tmp_path / "site")
    for nom in ("conf", "ca", "npm"):
        _folder(site / nom)
    _write(site / "ca" / "root.pem", root.pem)
    toml = _toml(site, _settings(site, owner=f'"{MOI}"', reload='["/bin/true"]'))
    valeur = _token(root).value
    jeton = _write(site / "conf" / "jeton", f"{valeur}\n".encode(), 0o600)
    return Composant(toml, site / "npm" / "npm.pem", jeton, valeur)


def _en_place(composant: Composant, emis: Issued) -> None:
    """Pose une paire comme le dépôt : clé puis chaîne, en 0600."""
    _write(composant.pem, emis.key_pem + emis.pem, 0o600)


def _enroler(composant: Composant, *options: str) -> list[str]:
    jeton = ["--token-file", str(composant.jeton)]
    return ["enroll", str(composant.toml), *jeton, *options]


@pytest.mark.parametrize(
    ("cas", "attendu", "issue"),
    [
        ("déposé", 0, "pki npm : déposé"),
        ("remplacé", 0, "pki npm : déposé"),
        ("rien à faire", 0, "pki npm : rien à faire"),
        ("simulation", 0, "pki npm : simulation"),
        ("échec", 1, "ERROR: pki npm : échec"),
        ("rechargement", 1, "ERROR: pki npm : rechargement échoué"),
        ("réenrôlement", 3, "ERROR: pki npm : réenrôlement nécessaire"),
    ],
)
def test_main_enroll_et_renew_codes_retour(
    composant: Composant,
    root: Issued,
    capsys: pytest.CaptureFixture[str],
    cas: str,
    attendu: int,
    issue: str,
) -> None:
    # Arrange
    emis = _leaf(root)
    executor = FakeStep(emis, reload_code=1 if cas == "rechargement" else 0)
    if cas in ("remplacé", "rien à faire", "échec"):
        _en_place(composant, emis)
    arguments = {
        "déposé": _enroler(composant),
        "remplacé": _enroler(composant, "--replace"),
        "rien à faire": ["renew", str(composant.toml)],
        "simulation": _enroler(composant, "--dry-run"),
        # Paire déjà en place, sans ``--replace``.
        "échec": _enroler(composant),
        "rechargement": _enroler(composant),
        "réenrôlement": ["renew", str(composant.toml)],
    }[cas]

    # Act
    code = main(arguments, executor)

    # Assert : une seule ligne, écrite par le déroulé et non par la commande
    sortie = capsys.readouterr()
    assert code == attendu
    assert sortie.out == ""
    lignes = sortie.err.splitlines()
    assert len(lignes) == 1
    assert lignes[0].startswith(f"{issue} ; ")


class Entree:
    """Entrée standard factice : seule la lecture binaire est offerte."""

    def __init__(self, contenu: bytes) -> None:
        self.buffer = io.BytesIO(contenu)


class Coupee(io.BytesIO):
    """Flux dont la lecture échoue."""

    def read(self, size: int | None = -1) -> bytes:
        raise OSError(5, "Input/output error")


@pytest.mark.parametrize(
    ("contenu", "attendu", "message"),
    [
        pytest.param("valide", 0, "pki npm : déposé", id="valide"),
        pytest.param("non-ascii", 1, "jeton illisible", id="non-ascii"),
        pytest.param("trop-gros", 1, "jeton trop gros", id="trop-gros"),
        pytest.param(None, 1, "entrée standard illisible", id="fermee"),
        pytest.param("coupee", 1, "(Input/output error)", id="lecture-impossible"),
    ],
)
def test_main_enroll_lit_le_jeton_sur_l_entree_standard(
    composant: Composant,
    root: Issued,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    contenu: str | None,
    attendu: int,
    message: str,
) -> None:
    # Arrange : ``None`` est l'entrée standard fermée (``<&-``)
    octets = {
        "valide": f"{composant.valeur}\n".encode(),
        "non-ascii": composant.valeur.encode() + b"\xff",
        "trop-gros": composant.valeur.encode() + b"a" * (16 * 1024),
    }
    entree = None if contenu is None else Entree(octets.get(contenu, b""))
    if entree is not None and contenu == "coupee":
        entree.buffer = Coupee()
    monkeypatch.setattr("sys.stdin", entree)
    executor = FakeStep(_leaf(root))
    arguments = ["enroll", str(composant.toml), "--token-file", "-"]

    # Act
    code = main(arguments, executor)

    # Assert : une ligne, sans trace d'exception ni contenu lu
    sortie = capsys.readouterr()
    assert code == attendu
    assert message in sortie.err
    assert len(sortie.err.splitlines()) == 1
    assert composant.valeur not in sortie.out + sortie.err
    # Lecture bornée à 8 Kio + 1.
    if entree is not None:
        assert entree.buffer.tell() <= 8 * 1024 + 1


@pytest.mark.parametrize("verbe", ["enroll", "renew"])
def test_main_configuration_refusee_rend_1(
    composant: Composant, capsys: pytest.CaptureFixture[str], verbe: str
) -> None:
    # Arrange : TOML modifiable par le groupe
    composant.toml.chmod(0o620)
    executor = ScriptedExecutor()
    jeton = ["--token-file", str(composant.jeton)] if verbe == "enroll" else []

    # Act
    code = main([verbe, str(composant.toml), *jeton], executor)

    # Assert
    sortie = capsys.readouterr()
    assert code == 1
    assert sortie.out == ""
    assert sortie.err.startswith(f"ERROR: {composant.toml} : ")
    assert len(sortie.err.splitlines()) == 1
    assert executor.calls == []


@pytest.mark.parametrize("verbe", ["enroll", "renew"])
def test_main_simulation_ne_lance_que_health(
    composant: Composant,
    root: Issued,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    verbe: str,
) -> None:
    # Arrange : l'exécuteur par défaut, dont on note les processus lancés
    lances: list[list[str]] = []
    simule: list[bool] = []

    class Executeur(LinuxCommandExecutor):
        def run(
            self,
            command: list[str],
            env: dict[str, str] | None = None,
            cwd: str | None = None,
            timeout: int | None = None,
            *,
            probe: bool = False,
            stdin: str | None = None,
        ) -> CommandResult:
            simule.append(self._dry_run)
            lances.append(command)
            return CommandResult(tuple(command), 0, "", "", True, 0.0)

    monkeypatch.setattr("linuxtools.pki.cli.LinuxCommandExecutor", Executeur)
    if verbe == "renew":
        # Paire entrée dans sa marge.
        _en_place(composant, _leaf(root, age=timedelta(hours=100)))
    arguments = {
        "enroll": _enroler(composant, "--dry-run"),
        "renew": ["renew", str(composant.toml), "-n"],
    }[verbe]

    # Act
    code = main(arguments)

    # Assert : second filet, l'exécuteur lui-même simule
    assert code == 0
    assert capsys.readouterr().err.startswith("pki npm : simulation ; ")
    assert [commande[6] for commande in lances] == ["health"]
    assert simule == [True]


@pytest.mark.parametrize(
    ("cas", "attendu"),
    [
        ("déposé", 0),
        ("step répète le jeton", 1),
        ("jeton à la place du fichier", 2),
        ("jeton abrégé en --token", 2),
    ],
)
def test_ni_jeton_ni_cle_dans_les_sorties(
    composant: Composant,
    root: Issued,
    capsys: pytest.CaptureFixture[str],
    cas: str,
    attendu: int,
) -> None:
    # Arrange
    emis = _leaf(root)
    echec = cas == "step répète le jeton"
    executor = FakeStep(
        emis, code=1 if echec else 0, stderr=f"refus de {composant.valeur}"
    )
    arguments = {
        "déposé": _enroler(composant),
        "step répète le jeton": _enroler(composant),
        "jeton à la place du fichier": [
            "enroll",
            str(composant.toml),
            "--token-file",
            composant.valeur,
        ],
        "jeton abrégé en --token": [
            "enroll",
            str(composant.toml),
            f"--token= {composant.valeur}",
        ],
    }[cas]

    # Act
    code = main(arguments, executor)

    # Assert : ni le jeton, ni une de ses parties, ni une ligne de la clé
    sortie = capsys.readouterr()
    tout = sortie.out + sortie.err
    assert code == attendu
    assert sortie.err != ""
    for secret in (
        *composant.valeur.split("."),
        *emis.key_pem.decode().splitlines()[1:-1],
    ):
        assert secret not in tout


@pytest.mark.parametrize(
    "placement",
    [
        pytest.param(lambda t, v: ["enroll", t, "--token-file", v], id="token-file"),
        pytest.param(lambda t, v: ["enroll", t, f"--token-file={v}"], id="colle"),
        pytest.param(lambda t, v: ["enroll", t, f"--token= {v}"], id="abrege"),
        pytest.param(
            lambda t, v: ["enroll", t, "--token-file", f"/tmp/{v}"], id="dans-un-chemin"
        ),
        pytest.param(lambda t, v: ["enroll", v, "--token-file", t], id="config"),
        pytest.param(lambda _t, v: ["renew", v], id="renew"),
        pytest.param(lambda t, v: ["renew", t, v], id="en-trop"),
        pytest.param(lambda _t, v: [v], id="seul"),
        pytest.param(lambda t, v: ["check", "--file", t, "--name", v], id="check"),
        pytest.param(lambda _t, v: ["check", "--connect", v], id="connect"),
    ],
)
def test_main_refuse_un_jeton_en_argument_sans_le_citer(
    composant: Composant,
    capsys: pytest.CaptureFixture[str],
    placement: Callable[[str, str], list[str]],
) -> None:
    """Où qu'il soit placé, un jeton donne le code 2 et n'est pas recopié."""
    # Arrange
    executor = ScriptedExecutor()
    arguments = placement(str(composant.toml), composant.valeur)

    # Act
    code = main(arguments, executor)

    # Assert
    sortie = capsys.readouterr()
    assert code == 2
    assert sortie.out == ""
    assert "jeton" in sortie.err
    assert len(sortie.err.splitlines()) == 1
    for partie in composant.valeur.split("."):
        assert partie not in sortie.err
    assert executor.calls == []


@pytest.mark.parametrize(
    "nom",
    [
        "eyJ",
        "eyJeton-npm.toml",
        "eyJhbGciOiJFUzI1NiJ9",
        "eyJournal.production.toml",
        "npm.eyJhbGciOiJFUzI1NiJ9.toml",
    ],
)
def test_main_accepte_un_chemin_qui_ressemble_a_un_jeton(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], nom: str
) -> None:
    """Un nom légitime est lu comme un chemin : ici absent, donc code 1."""
    chemin = tmp_path / nom

    code = main(["renew", str(chemin)], ScriptedExecutor())

    assert code == 1
    assert str(chemin) in capsys.readouterr().err


def test_main_lit_les_arguments_du_processus(
    composant: Composant,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Sans ``argv``, ``sys.argv`` est contrôlé de la même façon."""
    monkeypatch.setattr("sys.argv", ["linuxtools-pki", "renew", composant.valeur])

    code = main()

    sortie = capsys.readouterr()
    assert code == 2
    assert "jeton interdit en argument" in sortie.err
    assert composant.valeur not in sortie.err


def test_main_enroll_exige_un_jeton(
    composant: Composant, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    executor = ScriptedExecutor()

    # Act
    code = main(["enroll", str(composant.toml)], executor)

    # Assert
    assert code == 2
    assert "--token-file" in capsys.readouterr().err
    assert executor.calls == []
