"""Enrôlement et renouvellement de ``pki`` face à de vrais ``step`` et ``step-ca``.

Chaque test lance sa propre CA jetable sur ``127.0.0.1``, clés et journal dans
``tmp_path``, processus arrêté à la sortie de la fixture. Les outils viennent de
``LINUXTOOLS_STEP_DIR`` (``tests/integration/fetch_step.sh``).
"""

import json
import os
import pwd
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from linuxtools.commands.runner import LinuxCommandExecutor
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
)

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

    def _run(self, *arguments: str) -> "subprocess.CompletedProcess[str]":
        """Lance ``step`` avec pour seul environnement le dossier de la CA."""
        return subprocess.run(  # noqa: S603 - binaire vérifié, arguments du test
            [str(STEP), *arguments],
            env={"STEPPATH": str(self.home), "HOME": str(self.home)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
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
        while time.monotonic() < deadline and self.process.poll() is None:
            health = self._run(
                "ca", "health", "--ca-url", self.url, "--root", str(self.root)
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
    for line in _key_lines(content):
        assert not any(line in data for data in stored)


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
