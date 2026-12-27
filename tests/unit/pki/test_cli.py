"""Commande ``linuxtools-pki check``."""

import io
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from linuxtools.pki.certificate import MAX_PEM_BYTES
from linuxtools.pki.cli import main
from tests.unit.scripted_executor import ScriptedExecutor

from .conftest import CLIENT, Issued, make_ca, make_leaf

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
