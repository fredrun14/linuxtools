"""Enrôlement et renouvellement de ``pki`` face à de vrais ``step`` et ``step-ca``.

Chaque test lance sa propre CA jetable sur ``127.0.0.1``, clés et journal dans
``tmp_path``, processus arrêté à la sortie de la fixture. Les outils viennent de
``LINUXTOOLS_STEP_DIR`` (``tests/integration/fetch_step.sh``).
"""

import base64
import json
import os
import pwd
import re
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509

from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.logging.base import Logger
from linuxtools.logging.stderr_logger import StderrLogger
from linuxtools.pki import (
    Authority,
    Expected,
    Outcome,
    PkiConfig,
    Status,
    Token,
    Usage,
    check,
    enroll,
    renew,
    step,
)
from linuxtools.pki.cli import main

_DIR = Path(os.environ.get("LINUXTOOLS_STEP_DIR", "/nonexistent"))
STEP, STEP_CA = _DIR / "step", _DIR / "step-ca"

pytestmark = [
    pytest.mark.integration,
    # Hors CI les outils peuvent manquer (saut) ; en CI leur absence doit échouer.
    pytest.mark.skipif(
        not (STEP.exists() and STEP_CA.exists()) and not os.environ.get("CI"),
        reason="step absent : fetch_step.sh, puis LINUXTOOLS_STEP_DIR",
    ),
]

# Modèle « client seul » : sans lui la CA émet un certificat serveur et client.
_CLIENT_TEMPLATE = """{"subject": {{ toJson .Subject }}, "sans": {{ toJson .SANs }},
 "keyUsage": ["digitalSignature"], "extKeyUsage": ["clientAuth"]}
"""
_CERTIFICATE = b"-----BEGIN CERTIFICATE-----"


@dataclass
class StepServer:
    """CA jetable : ses réglages, son processus et son journal dans ``home``."""

    home: Path
    port: int
    process: subprocess.Popen[bytes] | None = field(default=None)

    @property
    def url(self) -> str:
        return f"https://127.0.0.1:{self.port}"

    @property
    def root(self) -> Path:
        return self.home / "certs/root_ca.crt"

    def _run(
        self, *arguments: str, timeout: float = 30
    ) -> "subprocess.CompletedProcess[str]":
        """Lance ``step`` avec pour seul environnement le dossier de la CA."""
        return subprocess.run(  # noqa: S603 - binaire vérifié, arguments du test
            [str(STEP), *arguments],
            env={"STEPPATH": str(self.home), "HOME": str(self.home)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def init(self) -> None:
        """Crée la CA, puis limite le provisionneur ``npm`` au rôle de client."""
        self.home.mkdir(mode=0o700)
        password = self.home / "pw"
        password.write_text("mot-de-passe-jetable\n", encoding="utf-8")
        password.chmod(0o600)
        result = self._run(
            "ca",
            "init",
            "--deployment-type",
            "standalone",
            "--name",
            self.home.name,
            "--dns",
            "127.0.0.1",
            "--address",
            f"127.0.0.1:{self.port}",
            "--provisioner",
            "npm",
            "--password-file",
            str(password),
            "--provisioner-password-file",
            str(password),
        )
        assert result.returncode == 0, result.stderr
        template = self.home / "client.tpl"
        template.write_text(_CLIENT_TEMPLATE, encoding="utf-8")
        self.set_provisioner(
            claims={"maxTLSCertDuration": "168h"},
            options={"x509": {"templateFile": str(template)}},
        )

    def set_provisioner(self, **settings: object) -> None:
        """Change le provisionneur dans ``ca.json`` ; lu au prochain ``start``."""
        path = self.home / "config/ca.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        config["authority"]["provisioners"][0].update(settings)
        path.write_text(json.dumps(config), encoding="utf-8")

    def start(self) -> None:
        """Lance ``step-ca`` et attend 10 s au plus qu'elle réponde."""
        # En ajout : une relance garde les requêtes déjà journalisées.
        with (self.home / "ca.log").open("ab") as log:
            self.process = subprocess.Popen(  # noqa: S603 - binaire vérifié
                [
                    str(STEP_CA),
                    str(self.home / "config/ca.json"),
                    "--password-file",
                    str(self.home / "pw"),
                ],
                env={"STEPPATH": str(self.home), "HOME": str(self.home)},
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        deadline = time.monotonic() + 10
        while (left := deadline - time.monotonic()) > 0 and self.process.poll() is None:
            # Sonde bornée : une CA muette ne doit ni dépasser l'échéance ni
            # lever TimeoutExpired à la place de l'échec avec le journal.
            with suppress(subprocess.TimeoutExpired):
                health = self._run(
                    "ca",
                    "health",
                    "--ca-url",
                    self.url,
                    "--root",
                    str(self.root),
                    timeout=min(2, left),
                )
                if health.returncode == 0:
                    return
            time.sleep(0.1)
        self.stop()
        pytest.fail(f"step-ca ne répond pas : {self.requests()}")

    def stop(self) -> None:
        """Arrête le processus, s'il y en a un."""
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(10)
        self.process = None

    def token(self, name: str = "npm", *options: str) -> str:
        """Jeton d'enrôlement de cette CA."""
        result = self._run(
            "ca",
            "token",
            name,
            "--ca-url",
            self.url,
            "--root",
            str(self.root),
            "--provisioner",
            "npm",
            "--provisioner-password-file",
            str(self.home / "pw"),
            *options,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def requests(self) -> str:
        """Journal de la CA : démarrage et requêtes reçues."""
        return (self.home / "ca.log").read_text(encoding="utf-8", errors="replace")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@contextmanager
def _running_ca(home: Path) -> Iterator[StepServer]:
    server = StepServer(home, _free_port())
    server.init()
    try:
        server.start()
        yield server
    finally:
        server.stop()


# Portée fonction : un test change les réglages de la CA ou l'arrête.
@pytest.fixture
def ca(tmp_path: Path) -> Iterator[StepServer]:
    with _running_ca(tmp_path / "ca") as server:
        yield server


def _config(folder: Path, ca: StepServer, *, url: str = "") -> PkiConfig:
    """Emplacement d'un poste, réglé sur ``ca`` (ou sur ``url``, avec sa racine)."""
    folder.mkdir(mode=0o700, exist_ok=True)
    owner = pwd.getpwuid(os.geteuid()).pw_name
    return PkiConfig(
        "npm", folder / "npm.pem", owner, url or ca.url, ca.root, step=STEP
    )


@pytest.fixture
def site(tmp_path: Path, ca: StepServer) -> PkiConfig:
    return _config(tmp_path / "site", ca)


def _enroll(config: PkiConfig, token: str) -> Outcome:
    return enroll(
        config,
        Token.parse(token, config.name),
        LinuxCommandExecutor(),
        StderrLogger(),
    )


def _renew(config: PkiConfig, *, later: timedelta = timedelta()) -> Outcome:
    """Renouvelle comme si ``later`` s'était écoulé."""
    return renew(
        config,
        LinuxCommandExecutor(),
        StderrLogger(),
        now=datetime.now(UTC) + later,
    )


def _split(content: bytes) -> tuple[bytes, bytes]:
    """Clé et chaîne d'un fichier déposé."""
    key, marker, chain = content.partition(_CERTIFICATE)
    return key, marker + chain


def _key_lines(content: bytes) -> list[bytes]:
    """Lignes base64 de la clé privée d'un fichier déposé."""
    lines = _split(content)[0].splitlines()
    found = [line for line in lines if line and not line.startswith(b"-----")]
    assert found, "aucune ligne de clé : le contrôle serait vide"
    return found


def test_enroll_donne_un_certificat_client_accepte(
    ca: StepServer, site: PkiConfig
) -> None:
    # Act
    outcome = _enroll(site, ca.token())

    # Assert
    assert outcome.status is Status.DEPOSITED, outcome.message
    content = site.pem.read_bytes()
    expected = Expected("npm", Usage.CLIENT, Authority.private(ca.root))
    assert check(content, expected).accepted
    assert "path=/sign" in ca.requests()
    # Limite : chercher la clé chez la CA prouve l'absence de trace dans ses
    # fichiers et son journal, pas l'absence d'envoi.
    stored = [path.read_bytes() for path in ca.home.rglob("*") if path.is_file()]
    lines = _key_lines(content)
    # En base64, ligne par ligne, puis décodée (DER).
    for form in (*lines, base64.b64decode(b"".join(lines))):
        assert not any(form in data for data in stored)


def test_renew_ne_change_la_paire_que_dans_la_marge(
    ca: StepServer, site: PkiConfig
) -> None:
    # Arrange
    assert _enroll(site, ca.token()).status is Status.DEPOSITED
    before = site.pem.read_bytes()

    # Act : hors marge
    early = _renew(site)

    # Assert
    assert early.status is Status.UP_TO_DATE, early.message
    assert site.pem.read_bytes() == before
    assert "path=/rekey" not in ca.requests()

    # Act : dans la marge (plus de la moitié des 168 h)
    due = _renew(site, later=timedelta(hours=100))

    # Assert
    assert due.status is Status.DEPOSITED, due.message
    assert "path=/rekey" in ca.requests()
    (old_key, old_chain) = _split(before)
    (new_key, new_chain) = _split(site.pem.read_bytes())
    assert new_key != old_key
    assert new_chain != old_chain


@pytest.fixture
def fake_ca(tmp_path: Path) -> Iterator[StepServer]:
    """Seconde CA, étrangère au poste."""
    with _running_ca(tmp_path / "fausse") as server:
        yield server


# La cause se lit au journal de la CA : ``step`` rend le même message à tout refus.
@pytest.mark.parametrize(
    ("options", "used", "cause"),
    [
        # Expiré depuis 5 minutes : même refus qu'après attente.
        pytest.param(
            ("--not-before=-10m", "--not-after=-5m"),
            False,
            "token is expired",
            id="expire",
        ),
        pytest.param((), True, "token already used", id="rejoue"),
    ],
)
def test_enroll_refuse_un_jeton_inutilisable(
    tmp_path: Path,
    ca: StepServer,
    site: PkiConfig,
    options: tuple[str, ...],
    used: bool,
    cause: str,
) -> None:
    # Arrange
    token = ca.token("npm", *options)
    if used:
        first = _config(tmp_path / "premier", ca)
        assert _enroll(first, token).status is Status.DEPOSITED
    assert cause not in ca.requests()

    # Act
    outcome = _enroll(site, token)

    # Assert
    assert outcome.status is Status.FAILED, outcome.message
    assert not site.pem.exists()
    assert cause in ca.requests()


def _cli_files(config: PkiConfig, token: str) -> tuple[str, str]:
    """TOML du composant et fichier du jeton, pour la commande."""
    folder = config.pem.parent
    toml, secret = folder / "npm.toml", folder / "jeton"
    values = {
        "name": config.name,
        "pem": str(config.pem),
        "owner": config.owner,
        "ca_url": config.ca_url,
        "root": str(config.root),
        "step": str(config.step),
    }
    toml.write_text(
        "".join(f"{key} = {json.dumps(value)}\n" for key, value in values.items()),
        encoding="utf-8",
    )
    toml.chmod(0o600)
    secret.write_text(token, encoding="utf-8")
    secret.chmod(0o600)
    return str(toml), str(secret)


def test_enroll_refuse_un_jeton_pour_un_autre_nom(
    ca: StepServer, site: PkiConfig, capfd: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    toml, secret = _cli_files(site, ca.token("autre"))

    # Act
    code = main(["enroll", toml, "--token-file", secret])

    # Assert
    assert code == 1
    assert "jeton prévu pour un autre usage" in capfd.readouterr().err
    assert not site.pem.exists()
    assert "path=/sign" not in ca.requests()


@pytest.mark.parametrize(
    "foreign_token",
    [
        pytest.param(False, id="adresse-d-une-fausse-ca"),
        pytest.param(True, id="jeton-d-une-autre-ca"),
    ],
)
def test_enroll_n_envoie_pas_le_jeton_a_une_fausse_ca(
    tmp_path: Path, ca: StepServer, fake_ca: StepServer, foreign_token: bool
) -> None:
    # Arrange : la racine du poste reste celle de la vraie CA, l'adresse est celle
    # de la seconde. Avec son propre jeton, seul ``check_token`` empêche l'envoi.
    config = _config(tmp_path / "site", ca, url=fake_ca.url)
    token = (fake_ca if foreign_token else ca).token()

    # Act
    outcome = _enroll(config, token)

    # Assert
    for server in (ca, fake_ca):
        journal = server.requests()
        assert "path=/health" in journal, "journal sans requête : contrôle vide"
        assert "path=/sign" not in journal
    # ``step`` a bien joint la fausse CA ; un jeton étranger l'arrête avant.
    assert ("path=/root/" in fake_ca.requests()) is not foreign_token
    for part in token.split("."):
        assert part not in fake_ca.requests()
    assert outcome.status is Status.FAILED, outcome.message
    assert not config.pem.exists()
    assert ("autre CA" in outcome.message) is foreign_token


def test_enroll_refuse_une_ca_sans_modele_client(
    ca: StepServer, site: PkiConfig
) -> None:
    # Arrange : le provisionneur perd son modèle
    ca.stop()
    ca.set_provisioner(options={})
    ca.start()

    # Act
    outcome = _enroll(site, ca.token())

    # Assert
    assert outcome.status is Status.FAILED, outcome.message
    assert "serveur, client" in outcome.message
    assert not site.pem.exists()
    assert "path=/sign" in ca.requests()


def _serial(content: bytes) -> str:
    """Série du certificat d'un fichier déposé, en hexadécimal."""
    certificate = x509.load_pem_x509_certificates(_split(content)[1])[0]
    return format(certificate.serial_number, "x")


@pytest.mark.parametrize("failure", ["eteinte", "muette", "provisionneur-retire"])
def test_renew_en_echec_garde_la_paire(
    ca: StepServer,
    site: PkiConfig,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    # Arrange
    assert _enroll(site, ca.token()).status is Status.DEPOSITED
    before = site.pem.read_bytes()
    ca.stop()
    # Écoute sur le port de la CA arrêtée, sans jamais répondre.
    silent = socket.socket()
    cause = "connection refused"
    if failure == "muette":
        silent.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        silent.bind(("127.0.0.1", ca.port))
        silent.listen()
        monkeypatch.setattr(step, "STEP_TIMEOUT_S", 3)
        cause = "aucune réponse"
    elif failure == "provisionneur-retire":
        # Réaction à une compromission : le certificat en cours n'est plus renouvelé.
        ca.set_provisioner(name="npm-retire")
        ca.start()
        # La cause n'est que dans le journal de la CA.
        cause = "step a échoué"

    # Act
    started = time.monotonic()
    with silent:
        outcome = _renew(site, later=timedelta(hours=100))

    # Assert
    assert time.monotonic() - started < 10
    assert outcome.status is Status.FAILED, outcome.message
    assert cause in outcome.message
    assert site.pem.read_bytes() == before
    assert outcome.serial == _serial(before)
    if failure == "provisionneur-retire":
        assert "provisioner not found" in ca.requests()


def test_renew_expire_demande_un_reenrolement(ca: StepServer, site: PkiConfig) -> None:
    # Arrange
    assert _enroll(site, ca.token()).status is Status.DEPOSITED
    before = site.pem.read_bytes()

    # Act : au-delà des 168 h
    outcome = _renew(site, later=timedelta(hours=200))

    # Assert
    assert outcome.status is Status.UNUSABLE, outcome.message
    assert site.pem.read_bytes() == before
    assert "path=/rekey" not in ca.requests()


def _paths(journal: str) -> set[str]:
    """Chemins des requêtes lues dans un extrait du journal de la CA."""
    return set(re.findall(r"path=(\S+)", journal))


def _files(folder: Path) -> dict[str, bytes]:
    """Contenu d'un dossier de poste ; un sous-dossier fait échouer la lecture."""
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_simulation_ne_demande_rien_a_la_ca(
    ca: StepServer, site: PkiConfig, capfd: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    token = ca.token()
    toml, secret = _cli_files(site, token)
    folder = site.pem.parent
    before, start = _files(folder), len(ca.requests())

    # Act : enrôlement simulé
    code = main(["enroll", toml, "--token-file", secret, "--dry-run"])

    # Assert
    assert code == 0, capfd.readouterr().err
    assert _paths(ca.requests()[start:]) == {"/health"}
    assert _files(folder) == before

    # Le jeton n'a pas servi : il enrôle ensuite pour de vrai.
    assert _enroll(site, token).status is Status.DEPOSITED

    # Act : renouvellement simulé, dans la marge
    before, start = _files(folder), len(ca.requests())
    outcome = renew(
        site,
        LinuxCommandExecutor(dry_run=True),
        StderrLogger(),
        dry_run=True,
        now=datetime.now(UTC) + timedelta(hours=100),
    )

    # Assert
    assert outcome.status is Status.SIMULATED, outcome.message
    assert _paths(ca.requests()[start:]) == {"/health"}
    assert _files(folder) == before

    # Act : la commande, hors marge
    start = len(ca.requests())
    code = main(["renew", toml, "--dry-run"])

    # Assert
    assert code == 0, capfd.readouterr().err
    assert _paths(ca.requests()[start:]) == set()
    assert _files(folder) == before

    # Ni jeton ni clé dans les sorties simulées.
    console = capfd.readouterr()
    output = f"{console.out}\n{console.err}\n{outcome.message}"
    # Les deux simulations ont bien écrit leur ligne : contrôle non vide.
    assert console.err.count("pki npm : simulation") == 2
    assert "CA joignable" in outcome.message
    secrets = token.split(".")
    secrets += [line.decode() for line in _key_lines(site.pem.read_bytes())]
    for value in secrets:
        assert value not in output


class _Recorder(Logger):
    """Garde toutes les lignes, quel que soit leur niveau."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def log_info(self, message: str) -> None:
        self.lines.append(message)

    def log_warning(self, message: str) -> None:
        self.lines.append(message)

    def log_error(self, message: str) -> None:
        self.lines.append(message)


# Le journal de la CA contient le jeton (``ott=``) : il est hors de ce contrôle,
# sa protection relève de l'hébergement de la CA.
def test_ni_jeton_ni_cle_ne_sortent(
    tmp_path: Path,
    ca: StepServer,
    site: PkiConfig,
    capfd: pytest.CaptureFixture[str],
) -> None:
    # Arrange
    token = ca.token()
    toml, secret = _cli_files(site, token)
    recorder = _Recorder()
    executor = LinuxCommandExecutor(logger=recorder)
    loaded = Token.parse(token, site.name)

    # Act : enrôlement, rejeu, renouvellement, puis la commande
    first = enroll(site, loaded, executor, recorder)
    old = site.pem.read_bytes()
    replay = enroll(_config(tmp_path / "second", ca), loaded, executor, recorder)
    later = datetime.now(UTC) + timedelta(hours=100)
    renewed = renew(site, executor, recorder, now=later)
    refused = main(
        ["enroll", toml, "--token-file", secret, "--replace"], executor=executor
    )
    idle = main(["renew", toml], executor=executor)

    # Assert
    assert [item.status for item in (first, replay, renewed)] == [
        Status.DEPOSITED,
        Status.FAILED,
        Status.DEPOSITED,
    ]
    assert (refused, idle) == (1, 0)
    console = capfd.readouterr()
    output = "\n".join(
        [
            *recorder.lines,
            *(item.message for item in (first, replay, renewed)),
            repr(loaded),
            console.out,
            console.err,
        ]
    )
    # Les lignes des commandes et de la console sont bien là : contrôle non vide.
    assert "certificate npm" in output
    assert "ca rekey" in output
    assert "pki npm" in console.err
    secrets = token.split(".")
    for content in (old, site.pem.read_bytes()):
        secrets += [line.decode() for line in _key_lines(content)]
    for value in secrets:
        assert value not in output
