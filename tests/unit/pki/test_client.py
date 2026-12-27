"""Configuration d'un composant, enrôlement et renouvellement."""

import base64
import json
import os
import pwd
import shutil
import stat
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from cryptography.hazmat.primitives import hashes

from linuxtools.commands.base import CommandExecutor, CommandResult
from linuxtools.logging.base import Logger
from linuxtools.pki.certificate import MAX_PEM_BYTES
from linuxtools.pki.client import (
    PkiConfig,
    Status,
    enroll,
    load_config,
    renew,
)
from linuxtools.pki.deposit import _MAX_NAME_BYTES, Slot
from linuxtools.pki.exceptions import ConfigError
from linuxtools.pki.step import Token
from tests.unit.pki.conftest import CLIENT, SERVER, Issued, make_ca, make_leaf

# Compte courant : le seul qu'un test sans root peut servir.
MOI = pwd.getpwuid(os.geteuid()).pw_name


def _folder(path: Path) -> Path:
    """Dossier protégé : droits posés à la main, l'umask du poste n'y joue pas."""
    path.mkdir()
    path.chmod(0o755)
    return path


def _write(path: Path, content: bytes, mode: int = 0o644) -> Path:
    path.write_bytes(content)
    path.chmod(mode)
    return path


@pytest.fixture
def site(tmp_path: Path) -> Path:
    """Dossiers séparés pour le TOML, la racine et la paire."""
    site = _folder(tmp_path / "site")
    for name in ("conf", "ca", "npm"):
        _folder(site / name)
    _write(site / "ca" / "root.pem", b"racine factice\n")
    return site


def _settings(site: Path, **changes: str | None) -> str:
    """TOML d'un composant ; valeurs écrites en TOML, ``None`` retire la clé."""
    values: dict[str, str | None] = {
        "name": '"npm"',
        "pem": f'"{site}/npm/npm.pem"',
        "owner": f'"{MOI}"',
        "ca_url": '"https://ca.lan:9000"',
        "root": f'"{site}/ca/root.pem"',
    }
    values.update(changes)
    return "".join(f"{k} = {v}\n" for k, v in values.items() if v is not None)


def _toml(site: Path, content: str | None = None) -> Path:
    text = _settings(site) if content is None else content
    return _write(site / "conf" / "npm.toml", text.encode())


def _mode(mode: int) -> Callable[[Path, pytest.MonkeyPatch], None]:
    return lambda path, _monkeypatch: path.chmod(mode)


def _open_folder(path: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    path.parent.chmod(0o777)


def _link(path: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    real = path.rename(path.with_name("ailleurs"))
    path.symlink_to(real)


def _pipe(path: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    path.unlink()
    os.mkfifo(path, 0o600)


def _missing(path: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    path.unlink()


def _too_big(path: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    path.write_bytes(path.read_bytes() + b"#" * 64 * 1024)


def _foreign(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fichier rapporté à un compte ni root ni courant."""
    real = os.fstat
    target = path.stat()

    def fstat(fd: int) -> os.stat_result:
        info = real(fd)
        if (info.st_dev, info.st_ino) != (target.st_dev, target.st_ino):
            return info
        fields = list(info)
        fields[stat.ST_UID] = os.geteuid() + 1
        return os.stat_result(fields)

    monkeypatch.setattr(os, "fstat", fstat)


@pytest.mark.parametrize("target", ["conf/npm.toml", "ca/root.pem"])
@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(_mode(0o620), id="0620"),
        pytest.param(_mode(0o602), id="0602"),
        pytest.param(_open_folder, id="dossier-ouvert"),
        pytest.param(_link, id="lien"),
        pytest.param(_pipe, id="tube"),
        pytest.param(_missing, id="absent"),
        pytest.param(_too_big, id="trop-gros"),
        pytest.param(_foreign, id="autre-compte"),
    ],
)
def test_load_config_refuse_un_fichier_modifiable_par_un_autre(
    site: Path,
    monkeypatch: pytest.MonkeyPatch,
    damage: Callable[[Path, pytest.MonkeyPatch], None],
    target: str,
) -> None:
    """Le TOML et la racine sont fermés à tout autre compte que root."""
    # Arrange
    path = _toml(site)
    damage(site / target, monkeypatch)

    # Act / Assert : le message nomme le fichier ou le dossier en cause
    with pytest.raises(ConfigError, match=Path(target).parts[0]):
        load_config(path)


def test_load_config_lit_un_fichier_minimal(site: Path) -> None:
    """Sans clé facultative : durée, marge, rechargement et ``step`` par défaut."""
    config = load_config(_toml(site, _settings(site, name='"NPM"')))

    assert config == PkiConfig(
        name="npm",
        pem=site / "npm" / "npm.pem",
        owner=MOI,
        ca_url="https://ca.lan:9000",
        root=site / "ca" / "root.pem",
        duration=timedelta(hours=168),
        renew_after=0.5,
        reload=(),
        step=Path("/usr/bin/step"),
    )


def test_load_config_lit_toutes_les_cles(
    site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chaque clé facultative est reprise ; le TOML peut être désigné en relatif."""
    # Arrange
    _toml(
        site,
        _settings(
            site,
            duration='"24h"',
            renew_after="0.25",
            reload='["/usr/bin/systemctl", "reload", "nginx"]',
            step='"/opt/step"',
        ),
    )
    monkeypatch.chdir(site / "conf")

    # Act
    config = load_config(Path("npm.toml"))

    # Assert
    assert (config.duration, config.renew_after) == (timedelta(hours=24), 0.25)
    assert config.reload == ("/usr/bin/systemctl", "reload", "nginx")
    assert config.step == Path("/opt/step")


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        pytest.param({"autre": "1"}, "clé inconnue.*'autre'", id="cle-inconnue"),
        pytest.param({"name": None}, "clé absente.*'name'", id="name-absent"),
        pytest.param({"pem": None}, "clé absente.*'pem'", id="pem-absent"),
        pytest.param({"owner": None}, "clé absente.*'owner'", id="owner-absent"),
        pytest.param({"ca_url": None}, "clé absente.*'ca_url'", id="url-absente"),
        pytest.param({"root": None}, "clé absente.*'root'", id="racine-absente"),
        pytest.param({"name": "1"}, "« name »", id="type"),
        pytest.param({"name": '"*.lan"'}, "« name »", id="joker"),
        pytest.param({"name": '""'}, "« name »", id="vide"),
        pytest.param({"owner": '"a\\u0000b"'}, "« owner »", id="nul"),
        pytest.param({"root": '"a\\u0000b"'}, "« root »", id="nul-racine"),
        pytest.param({"step": '""'}, "« step »", id="step-vide"),
        pytest.param({"duration": '"0h"'}, "« duration »", id="0h"),
        pytest.param({"duration": '"7d"'}, "« duration »", id="7d"),
        pytest.param({"duration": '"-1h"'}, "« duration »", id="-1h"),
        pytest.param({"duration": '"10000h"'}, "« duration »", id="trop-longue"),
        pytest.param({"duration": "24"}, "« duration »", id="duree-nombre"),
        pytest.param({"renew_after": "0.0"}, "« renew_after »", id="marge-0"),
        pytest.param({"renew_after": "1.0"}, "« renew_after »", id="marge-1"),
        pytest.param({"renew_after": "nan"}, "« renew_after »", id="marge-nan"),
        pytest.param({"renew_after": "true"}, "« renew_after »", id="marge-booleen"),
        pytest.param({"renew_after": '"0.5"'}, "« renew_after »", id="marge-texte"),
        pytest.param({"reload": "[]"}, "« reload »", id="reload-vide"),
        pytest.param({"reload": '"/bin/true"'}, "« reload »", id="reload-texte"),
        pytest.param({"reload": '["true"]'}, "« reload »", id="reload-relatif"),
        pytest.param({"reload": '["/bin/true", 1]'}, "« reload »", id="non-chaine"),
        pytest.param({"reload": '["/bin/true", ""]'}, "« reload »", id="arg-vide"),
        pytest.param(
            {"reload": '["/bin/true", "a\\u0000"]'}, "« reload »", id="arg-nul"
        ),
        pytest.param(b"name = ", "TOML invalide", id="mal-forme"),
        pytest.param(b'name = "\xff"', "TOML invalide", id="non-utf8"),
        pytest.param(b"a = " + b"9" * 5000, "TOML invalide", id="entier-geant"),
        pytest.param(b"a = " + b"[" * 30000, "TOML invalide", id="trop-profond"),
    ],
)
def test_load_config_refuse_un_reglage_invalide(
    site: Path, content: dict[str, str | None] | bytes, reason: str
) -> None:
    """Schéma fermé : le message nomme la clé fautive."""
    path = _toml(site, "" if isinstance(content, bytes) else _settings(site, **content))
    if isinstance(content, bytes):
        path.write_bytes(content)

    with pytest.raises(ConfigError, match=reason):
        load_config(path)


WEEK = timedelta(hours=168)


class FakeStep(CommandExecutor):
    """Écrit la paire comme ``step`` et retient les commandes lancées."""

    def __init__(
        self,
        issued: Issued,
        *,
        key: bytes | None = None,
        chain: bytes | None = None,
        code: int = 0,
        stderr: str = "",
        reload_code: int = 0,
        reload_stderr: str = "",
    ) -> None:
        self.reload_code, self.reload_stderr = reload_code, reload_stderr
        self.reloads: list[tuple[list[str], str | None, int | None]] = []
        self.key = issued.key_pem if key is None else key
        self.chain = issued.pem if chain is None else chain
        self.code, self.stderr = code, stderr
        self.commands: list[list[str]] = []
        self.presented: tuple[bytes, bytes] | None = None

    @property
    def verbs(self) -> list[str]:
        """Sous-commandes ``step ca`` lancées."""
        return [c[6] for c in self.commands if c[0] == "/usr/bin/env"]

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
        self.commands.append(command)
        if command[0] != "/usr/bin/env":
            self.reloads.append((command, stdin, timeout))
            code = self.reload_code
            stderr = self.reload_stderr
            return CommandResult(tuple(command), code, "", stderr, code == 0, 0.0)
        outputs: list[str] = []
        if command[6] == "certificate":
            outputs = command[8:10]
        elif command[6] == "rekey":
            self.presented = (
                Path(command[7]).read_bytes(),
                Path(command[8]).read_bytes(),
            )
            outputs = [
                command[command.index(option) + 1]
                for option in ("--out-cert", "--out-key")
            ]
        if not self.code and outputs:
            Path(outputs[0]).write_bytes(self.chain)
            Path(outputs[1]).write_bytes(self.key)
        return CommandResult(
            tuple(command), self.code, "", self.stderr, self.code == 0, 0.0
        )

    def run_streaming(
        self,
        command: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout: int | None = None,
        *,
        merge_stderr: bool = False,
    ) -> CommandResult:
        raise NotImplementedError


def _leaf(
    root: Issued,
    cn: str = "npm",
    *,
    age: timedelta = timedelta(minutes=1),
    lifetime: timedelta = WEEK,
    usages: tuple[object, ...] = (CLIENT,),
) -> Issued:
    """Certificat de composant émis il y a ``age``, valide ``lifetime``."""
    start = datetime.now(UTC).replace(microsecond=0) - age
    return make_leaf(
        root,
        cn,
        usages=usages,  # type: ignore[arg-type]
        not_before=start,
        not_after=start + lifetime,
    )


def _token(root: Issued, name: str = "npm") -> Token:
    """Jeton factice désignant la racine donnée."""
    claims = {
        "sub": name,
        "sans": [name],
        "sha": root.cert.fingerprint(hashes.SHA256()).hex(),
    }
    # En-tête d'un vrai jeton de ``step``. Des parties longues : les tests cherchent
    # chacune dans les sorties, et une courte (« e30 » pour ``{}``) peut figurer par
    # hasard dans une série de certificat.
    header = b'{"alg":"ES256","typ":"JWT"}'
    parts = (header, json.dumps(claims).encode(), b"signature-factice")
    text = ".".join(base64.urlsafe_b64encode(p).rstrip(b"=").decode() for p in parts)
    return Token.parse(text, name)


@pytest.fixture
def config(site: Path, root: Issued) -> PkiConfig:
    """Composant ``npm`` avec une vraie racine sur disque."""
    _write(site / "ca" / "root.pem", root.pem)
    return PkiConfig(
        name="npm",
        pem=site / "npm" / "npm.pem",
        owner=MOI,
        ca_url="https://ca.lan:9000",
        root=site / "ca" / "root.pem",
    )


def _tree(site: Path) -> dict[str, tuple[bytes, int]]:
    """Contenu et date de chaque entrée, dossiers compris."""
    return {
        str(path.relative_to(site)): (
            path.read_bytes() if path.is_file() else b"",
            path.stat().st_mtime_ns,
        )
        for path in site.rglob("*")
    }


def _logged(logger: MagicMock) -> str:
    """Tout ce qui a été journalisé."""
    return " ".join(str(call) for call in logger.mock_calls)


Forge = Callable[[Issued], FakeStep]


@pytest.mark.parametrize(
    ("forge", "cause"),
    [
        pytest.param(
            lambda root: FakeStep(_leaf(root), key=_leaf(root).key_pem),
            "ne correspond pas au certificat",
            id="autre-cle",
        ),
        pytest.param(
            lambda root: FakeStep(_leaf(root), key=b"pas une cle\n"),
            "clé illisible",
            id="cle-illisible",
        ),
        pytest.param(
            lambda root: FakeStep(_leaf(root, "autre")), "mauvais nom", id="autre-nom"
        ),
        pytest.param(
            lambda _root: FakeStep(_leaf(make_ca("Intruse"))),
            "autre autorité",
            id="autre-ca",
        ),
        pytest.param(
            lambda root: FakeStep(_leaf(root, usages=(CLIENT, SERVER))),
            "mauvais usage",
            id="usage-serveur-en-plus",
        ),
        pytest.param(
            lambda root: FakeStep(
                _leaf(root, lifetime=WEEK + timedelta(minutes=5, seconds=1))
            ),
            "durée trop longue",
            id="duree",
        ),
        pytest.param(
            lambda root: FakeStep(
                (leaf := _leaf(root)),
                chain=leaf.pem + b"#" * (MAX_PEM_BYTES - len(leaf.pem)),
            ),
            "certificat illisible",
            id="trop-gros",
        ),
    ],
)
def test_enroll_ne_depose_pas_un_certificat_refuse(
    config: PkiConfig, root: Issued, forge: Forge, cause: str
) -> None:
    """La réponse de la CA est jugée avant tout dépôt ; le jeton est perdu."""
    # Act
    outcome = enroll(config, _token(root), forge(root), MagicMock(spec=Logger))

    # Assert
    assert outcome.status is Status.FAILED
    assert not outcome
    assert cause in outcome.message
    assert "le jeton est consommé" in outcome.message
    assert outcome.serial is None
    assert list(config.pem.parent.iterdir()) == []


def test_enroll_depose_la_paire_acceptee(config: PkiConfig, root: Issued) -> None:
    """Clé puis chaîne en 0600 ; la durée égale à la limite est acceptée."""
    # Arrange
    leaf = _leaf(root, lifetime=WEEK + timedelta(minutes=5))
    executor = FakeStep(leaf)

    # Act
    outcome = enroll(config, _token(root), executor, MagicMock(spec=Logger))

    # Assert
    assert outcome.status is Status.DEPOSITED
    assert outcome
    assert outcome.serial == format(leaf.cert.serial_number, "x")
    assert outcome.expires == leaf.cert.not_valid_after_utc
    assert config.pem.read_bytes() == leaf.key_pem + leaf.pem
    assert config.pem.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in config.pem.parent.iterdir()] == ["npm.pem"]
    assert executor.verbs == ["certificate"]
    assert executor.commands[0][-6:-4] == ["--not-after", "604800s"]


def test_enroll_garde_la_paire_en_place(config: PkiConfig, root: Issued) -> None:
    """Sans demande, rien n'est écrasé et le jeton n'est pas envoyé."""
    # Arrange
    _write(config.pem, b"ancienne paire\n", 0o600)
    leaf = _leaf(root)
    executor = FakeStep(leaf)
    logger = MagicMock(spec=Logger)

    # Act
    kept = enroll(config, _token(root), executor, logger)

    # Assert
    assert kept.status is Status.FAILED
    assert "--replace" in kept.message
    assert executor.commands == []
    assert config.pem.read_bytes() == b"ancienne paire\n"

    # Act : remplacement demandé
    replaced = enroll(config, _token(root), executor, logger, replace=True)

    # Assert
    assert replaced.status is Status.DEPOSITED
    assert config.pem.read_bytes() == leaf.key_pem + leaf.pem


@pytest.mark.parametrize(
    ("name", "signer", "changes", "reason"),
    [
        pytest.param("autre", None, {}, "jeton prévu pour « autre »", id="nom"),
        pytest.param("npm", "intruse", {}, "autre CA", id="racine"),
        pytest.param(
            "npm", None, {"ca_url": "http://ca.lan"}, "adresse de CA", id="http"
        ),
        pytest.param("npm", None, {}, "ouvert en écriture", id="emplacement"),
    ],
)
def test_enroll_refuse_avant_de_lancer_step(
    config: PkiConfig,
    root: Issued,
    name: str,
    signer: str | None,
    changes: dict[str, str],
    reason: str,
) -> None:
    """Jeton, CA et emplacement sont jugés avant tout envoi."""
    # Arrange
    token = _token(make_ca("Intruse") if signer else root, name)
    if name == "autre":
        token = replace(token, name="autre")
    if reason == "ouvert en écriture":
        config.pem.parent.chmod(0o777)
    executor = FakeStep(_leaf(root))

    # Act
    outcome = enroll(
        replace(config, **changes),  # type: ignore[arg-type]
        token,
        executor,
        MagicMock(spec=Logger),
    )

    # Assert
    assert outcome.status is Status.FAILED
    assert reason in outcome.message
    assert executor.commands == []
    assert not config.pem.exists()


@pytest.mark.parametrize("present", [False, True], ids=["libre", "remplacement"])
def test_enroll_en_simulation_n_ecrit_rien(
    config: PkiConfig, site: Path, root: Issued, present: bool
) -> None:
    """La CA est interrogée, rien n'est écrit ni demandé."""
    # Arrange
    if present:
        _write(config.pem, b"ancienne paire\n", 0o600)
    before = _tree(site)
    executor = FakeStep(_leaf(root))

    # Act
    outcome = enroll(
        config,
        _token(root),
        executor,
        MagicMock(spec=Logger),
        replace=present,
        dry_run=True,
    )

    # Assert
    assert outcome.status is Status.SIMULATED
    assert outcome
    assert executor.verbs == ["health"]
    assert len(executor.commands) == 1
    assert _tree(site) == before


def test_enroll_montre_les_notes_de_l_erreur(
    config: PkiConfig, root: Issued, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le dossier de travail resté en place est dit, après la cause première."""
    # Arrange
    _keep_work_dir(config, monkeypatch)
    executor = FakeStep(_leaf(root), code=1, stderr="refus de la CA\n")

    # Act
    outcome = enroll(config, _token(root), executor, MagicMock(spec=Logger))

    # Assert
    assert outcome.status is Status.FAILED
    assert outcome.message.index("refus de la CA") < outcome.message.index(
        "dossier de travail non supprimé"
    )


def _keep_work_dir(config: PkiConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Le dossier de travail de ``Slot`` ne se laisse pas supprimer."""
    real = shutil.rmtree
    work = config.pem.parent / f".{config.pem.name}.work"

    # ``Any`` : arguments transmis tels quels à ``rmtree``.
    def rmtree(path: Path, *args: Any, **kwargs: Any) -> None:
        if Path(path) == work and work.exists():
            raise PermissionError(13, "refusé")
        real(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", rmtree)


def _directory_sync_fails(config: PkiConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Le dossier de la paire ne se synchronise pas, après le remplacement."""
    real = os.fsync
    folder = config.pem.parent.stat()

    def fsync(fd: int) -> None:
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) == (folder.st_dev, folder.st_ino):
            raise OSError(5, "erreur d'entrée-sortie")
        real(fd)

    monkeypatch.setattr(os, "fsync", fsync)


@pytest.mark.parametrize(
    "breakage",
    [
        pytest.param(_keep_work_dir, id="dossier-de-travail"),
        pytest.param(_directory_sync_fails, id="synchronisation"),
    ],
)
def test_enroll_en_echec_apres_depot_donne_la_serie_en_place(
    config: PkiConfig,
    root: Issued,
    monkeypatch: pytest.MonkeyPatch,
    breakage: Callable[[PkiConfig, pytest.MonkeyPatch], None],
) -> None:
    """La nouvelle paire est en place : sa série et son expiration sont rendues."""
    # Arrange
    breakage(config, monkeypatch)
    leaf = _leaf(root)

    # Act
    outcome = enroll(config, _token(root), FakeStep(leaf), MagicMock(spec=Logger))

    # Assert
    assert outcome.status is Status.FAILED
    assert "la nouvelle paire est en place" in outcome.message
    assert "le jeton est consommé" not in outcome.message
    assert outcome.serial == format(leaf.cert.serial_number, "x")
    assert outcome.expires == leaf.cert.not_valid_after_utc


def test_enroll_en_echec_avant_depot_ne_donne_aucune_serie(
    config: PkiConfig, root: Issued, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rien n'est en place : ni série ni expiration annoncées."""

    def fchown(*_args: int) -> None:
        raise PermissionError(1, "refusé")

    monkeypatch.setattr(os, "fchown", fchown)

    outcome = enroll(config, _token(root), FakeStep(_leaf(root)), MagicMock())

    assert outcome.status is Status.FAILED
    assert "l'emplacement est inchangé" in outcome.message
    assert "le jeton est consommé" in outcome.message
    assert (outcome.serial, outcome.expires) == (None, None)


def test_ni_jeton_ni_cle_dans_les_sorties(config: PkiConfig, root: Issued) -> None:
    """Succès, refus et échec de ``step`` : aucun secret en journal ni en résultat."""
    # Arrange
    leaf = _leaf(root)
    token = _token(root)
    logger = MagicMock(spec=Logger)
    secrets = [*token.value.split("."), *leaf.key_pem.decode().splitlines()[1:-1]]

    # Act : ``step`` en échec répète le jeton, puis clé refusée, puis succès
    outcomes = [
        enroll(config, token, FakeStep(leaf, code=1, stderr=token.value), logger),
        enroll(config, token, FakeStep(_leaf(root), key=leaf.key_pem), logger),
        enroll(config, token, FakeStep(leaf), logger),
    ]

    # Assert
    assert [o.status for o in outcomes] == [
        Status.FAILED,
        Status.FAILED,
        Status.DEPOSITED,
    ]
    shown = _logged(logger) + repr(outcomes)
    assert [secret for secret in secrets if secret in shown] == []


def test_resultat_journalise_nom_serie_expiration(
    config: PkiConfig, root: Issued
) -> None:
    """Une ligne par opération : information au succès, erreur sinon."""
    # Arrange
    leaf = _leaf(root)
    logger = MagicMock(spec=Logger)

    # Act
    enroll(config, _token(root), FakeStep(leaf), logger)

    # Assert
    (call,) = logger.mock_calls
    assert call[0] == "log_info"
    line = call[1][0]
    assert f"npm : {Status.DEPOSITED}" in line
    assert f"série {leaf.cert.serial_number:x}" in line
    assert f"expire le {leaf.cert.not_valid_after_utc:%Y-%m-%d %H:%M} UTC" in line

    # Act : seconde demande, refusée
    logger.reset_mock()
    enroll(config, _token(root), FakeStep(leaf), logger)

    # Assert
    (call,) = logger.mock_calls
    assert call[0] == "log_error"
    assert f"npm : {Status.FAILED}" in call[1][0]


RELOAD = ("/usr/bin/systemctl", "reload", "nginx")


def _witness(config: PkiConfig) -> Path:
    return config.pem.parent / ".npm.pem.reloaded"


def _noted(leaf: Issued) -> str:
    """Empreinte attendue dans le témoin."""
    return f"{leaf.cert.fingerprint(hashes.SHA256()).hex()}\n"


class UnreadableReload(FakeStep):
    """La commande de rechargement écrit une sortie qui n'est pas du texte."""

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
        if command[0] != "/usr/bin/env":
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "octet refusé")
        return super().run(command, env, cwd, timeout, probe=probe, stdin=stdin)


@pytest.mark.parametrize(
    ("forge", "cause"),
    [
        pytest.param(
            lambda leaf: FakeStep(
                leaf, reload_code=1, reload_stderr="unité\n\x1binconnue\n"
            ),
            "code 1) : unité ?inconnue",
            id="code-1",
        ),
        pytest.param(
            lambda leaf: FakeStep(leaf, reload_code=-1),
            "rechargement en échec : aucune réponse en 30 s, ou lancement impossible",
            id="delai",
        ),
        pytest.param(
            lambda leaf: FakeStep(
                leaf, reload_code=-1, reload_stderr="[Errno 2] introuvable\n"
            ),
            "ou lancement impossible ([Errno 2] introuvable)",
            id="lancement",
        ),
        pytest.param(UnreadableReload, "sortie illisible", id="sortie"),
    ],
)
def test_rechargement_en_echec_est_signale(
    config: PkiConfig, root: Issued, forge: Forge, cause: str
) -> None:
    """La paire est déposée, l'échec est dit et le témoin reste absent."""
    # Arrange
    leaf = _leaf(root)
    logger = MagicMock(spec=Logger)

    # Act
    outcome = enroll(replace(config, reload=RELOAD), _token(root), forge(leaf), logger)

    # Assert
    assert outcome.status is Status.RELOAD_FAILED
    assert not outcome
    assert cause in outcome.message
    assert outcome.serial == format(leaf.cert.serial_number, "x")
    assert config.pem.read_bytes() == leaf.key_pem + leaf.pem
    assert not _witness(config).exists()
    assert logger.mock_calls[0][0] == "log_error"


@pytest.mark.parametrize("before", [None, "ancienne empreinte\n"])
def test_rechargement_reussi_est_note(
    config: PkiConfig, root: Issued, before: str | None
) -> None:
    """Commande lancée sans shell, avec un délai ; l'empreinte est notée."""
    # Arrange : sans témoin, puis avec celui d'un certificat précédent
    if before:
        _witness(config).write_text(before, encoding="ascii")
    leaf = _leaf(root)
    executor = FakeStep(leaf)

    # Act
    outcome = enroll(
        replace(config, reload=RELOAD), _token(root), executor, MagicMock()
    )

    # Assert
    assert outcome.status is Status.DEPOSITED
    assert executor.reloads == [(list(RELOAD), "", 30)]
    assert _witness(config).read_text(encoding="ascii") == _noted(leaf)


def test_sans_commande_rien_n_est_lance(config: PkiConfig, root: Issued) -> None:
    """Aucun rechargement déclaré : ni commande ni témoin."""
    executor = FakeStep(_leaf(root))

    outcome = enroll(config, _token(root), executor, MagicMock())

    assert outcome.status is Status.DEPOSITED
    assert executor.reloads == []
    assert not _witness(config).exists()


def test_rechargement_non_note_est_signale(config: PkiConfig, root: Issued) -> None:
    """Service rechargé mais témoin impossible à écrire : la commande repassera."""
    # Arrange : un dossier occupe la place du témoin
    _witness(config).mkdir()
    executor = FakeStep(_leaf(root))

    # Act
    outcome = enroll(
        replace(config, reload=RELOAD), _token(root), executor, MagicMock()
    )

    # Assert
    assert outcome.status is Status.RELOAD_FAILED
    assert "rechargé, mais non noté" in outcome.message
    assert len(executor.reloads) == 1


# Entré dans sa marge : 4 jours écoulés sur 7.
OLD = timedelta(days=4)


def _in_place(config: PkiConfig, leaf: Issued) -> bytes:
    """Dépose la paire comme ``Slot`` : la clé, puis la chaîne."""
    return _write(config.pem, leaf.key_pem + leaf.pem, 0o600).read_bytes()


def test_renew_dans_la_marge_change_cle_et_certificat(
    config: PkiConfig, root: Issued
) -> None:
    """La paire en place est présentée à ``step`` en deux fichiers, puis remplacée."""
    # Arrange
    old, new = _leaf(root, age=OLD), _leaf(root)
    _in_place(config, old)
    executor = FakeStep(new)

    # Act
    outcome = renew(replace(config, reload=RELOAD), executor, MagicMock())

    # Assert
    assert outcome.status is Status.DEPOSITED
    assert executor.verbs == ["rekey"]
    assert executor.presented == (old.pem, old.key_pem)
    assert config.pem.read_bytes() == new.key_pem + new.pem
    assert outcome.serial == format(new.cert.serial_number, "x")
    assert len(executor.reloads) == 1
    assert _witness(config).read_text(encoding="ascii") == _noted(new)
    assert sorted(p.name for p in config.pem.parent.iterdir()) == [
        ".npm.pem.reloaded",
        "npm.pem",
    ]


def test_renew_hors_marge_ne_touche_a_rien(
    config: PkiConfig, site: Path, root: Issued
) -> None:
    """Une seconde avant la marge, rien n'est écrit ; à la borne, on renouvelle."""
    # Arrange : la moitié des 168 h tombe à peu près maintenant
    old = _leaf(root, age=WEEK / 2)
    _in_place(config, old)
    due = old.cert.not_valid_before_utc + WEEK / 2
    before = _tree(site)
    executor = FakeStep(_leaf(root))

    # Act
    early = renew(config, executor, MagicMock(), now=due - timedelta(seconds=1))

    # Assert
    assert early.status is Status.UP_TO_DATE
    assert early
    assert f"{due:%Y-%m-%d %H:%M} UTC" in early.message
    assert early.serial == format(old.cert.serial_number, "x")
    assert executor.commands == []
    assert _tree(site) == before

    # Act : à la borne exacte
    on_time = renew(config, executor, MagicMock(), now=due)

    # Assert
    assert on_time.status is Status.DEPOSITED


@pytest.mark.parametrize(
    ("content", "cause"),
    [
        pytest.param(lambda _root: None, "aucune paire", id="absente"),
        pytest.param(
            lambda root: _pair(_leaf(root, age=WEEK + timedelta(days=1))),
            "expiré",
            id="expiree",
        ),
        pytest.param(
            lambda root: _pair(_leaf(root, "autre")), "mauvais nom", id="autre-nom"
        ),
        pytest.param(
            lambda _root: _pair(_leaf(make_ca("Intruse"))),
            "autre autorité",
            id="autre-ca",
        ),
        pytest.param(
            lambda root: _leaf(root).key_pem + _leaf(root).pem,
            "ne correspond pas",
            id="autre-cle",
        ),
        pytest.param(
            lambda root: _leaf(root).key_pem,
            "certificat illisible",
            id="sans-certificat",
        ),
    ],
)
def test_renew_paire_inutilisable_n_appelle_pas_step(
    config: PkiConfig,
    root: Issued,
    content: Callable[[Issued], bytes | None],
    cause: str,
) -> None:
    """Un humain doit réenrôler : la CA n'est pas contactée."""
    # Arrange
    pem = content(root)
    if pem is not None:
        _write(config.pem, pem, 0o600)
    executor = FakeStep(_leaf(root))
    logger = MagicMock(spec=Logger)

    # Act
    outcome = renew(config, executor, logger)

    # Assert
    assert outcome.status is Status.UNUSABLE
    assert not outcome
    assert cause in outcome.message
    assert "enroll" in outcome.message
    assert ("--replace" in outcome.message) is (pem is not None)
    assert outcome.serial is None
    assert executor.commands == []
    assert logger.mock_calls[0][0] == "log_error"


def _pair(leaf: Issued) -> bytes:
    return leaf.key_pem + leaf.pem


@pytest.mark.parametrize("code", [1, -1], ids=["refus", "ca-muette"])
def test_renew_en_echec_garde_la_paire(
    config: PkiConfig, root: Issued, code: int
) -> None:
    """Rien n'est touché ; le résultat dit combien de temps il reste."""
    # Arrange
    old = _leaf(root, age=OLD)
    before = _in_place(config, old)
    logger = MagicMock(spec=Logger)

    # Act
    outcome = renew(config, FakeStep(_leaf(root), code=code), logger)

    # Assert
    assert outcome.status is Status.FAILED
    assert config.pem.read_bytes() == before
    assert outcome.serial == format(old.cert.serial_number, "x")
    assert outcome.expires == old.cert.not_valid_after_utc
    assert [p.name for p in config.pem.parent.iterdir()] == ["npm.pem"]
    (call,) = logger.mock_calls
    assert call[0] == "log_error"
    assert f"série {old.cert.serial_number:x}" in call[1][0]
    secrets = old.key_pem.decode().splitlines()[1:-1]
    assert [secret for secret in secrets if secret in _logged(logger)] == []


@pytest.mark.parametrize(
    ("forge", "cause"),
    [
        pytest.param(
            lambda root: FakeStep(_leaf(root), key=_leaf(root).key_pem),
            "ne correspond pas",
            id="autre-cle",
        ),
        pytest.param(
            lambda root: FakeStep(_leaf(root, "autre")), "mauvais nom", id="autre-nom"
        ),
        pytest.param(
            lambda root: FakeStep(
                _leaf(root, lifetime=WEEK + timedelta(minutes=5, seconds=1))
            ),
            "durée trop longue",
            id="duree",
        ),
    ],
)
def test_renew_ne_depose_pas_un_certificat_refuse(
    config: PkiConfig, root: Issued, forge: Forge, cause: str
) -> None:
    """La réponse de la CA est jugée ; la durée est celle du certificat en place."""
    # Arrange : la durée demandée par le TOML, plus longue, ne compte pas
    before = _in_place(config, _leaf(root, age=OLD))

    # Act
    outcome = renew(
        replace(config, duration=timedelta(hours=9999)), forge(root), MagicMock()
    )

    # Assert
    assert outcome.status is Status.FAILED
    assert cause in outcome.message
    assert config.pem.read_bytes() == before


def test_renew_ignore_une_duree_baissee_dans_le_toml(
    config: PkiConfig, root: Issued
) -> None:
    """``rekey`` garde l'ancienne durée : la baisser ne bloque pas."""
    _in_place(config, _leaf(root, age=OLD))

    outcome = renew(
        replace(config, duration=timedelta(hours=1)),
        FakeStep(_leaf(root)),
        MagicMock(),
    )

    assert outcome.status is Status.DEPOSITED


def test_renew_retente_le_rechargement_manque(config: PkiConfig, root: Issued) -> None:
    """Dû tant qu'il n'a pas réussi, même hors marge ; plus ensuite."""
    # Arrange
    leaf = _leaf(root)
    _in_place(config, leaf)
    config = replace(config, reload=RELOAD)
    failing, working = FakeStep(leaf, reload_code=1), FakeStep(leaf)

    # Act
    failed = renew(config, failing, MagicMock())
    retried = renew(config, working, MagicMock())
    quiet = renew(config, working, MagicMock())

    # Assert
    assert failed.status is Status.RELOAD_FAILED
    assert (retried.status, quiet.status) == (Status.UP_TO_DATE, Status.UP_TO_DATE)
    assert "rechargé" in retried.message
    assert (len(failing.reloads), len(working.reloads)) == (1, 1)
    assert failing.verbs == working.verbs == []
    assert _witness(config).read_text(encoding="ascii") == _noted(leaf)


def test_renew_occupe_echoue_sans_rien_toucher(config: PkiConfig, root: Issued) -> None:
    """Une autre opération tient l'emplacement : la paire n'est pas examinée."""
    # Arrange
    before = _in_place(config, _leaf(root, age=OLD))
    executor = FakeStep(_leaf(root))

    # Act
    with Slot.open(config.pem, MOI):
        outcome = renew(config, executor, MagicMock())

    # Assert
    assert outcome.status is Status.FAILED
    assert "une autre opération" in outcome.message
    assert outcome.serial is None
    assert executor.commands == []
    assert config.pem.read_bytes() == before


@pytest.mark.parametrize(
    ("age", "verbs"),
    [(OLD, ["health"]), (timedelta(minutes=1), [])],
    ids=["dans-la-marge", "rechargement-du"],
)
def test_renew_en_simulation_n_ecrit_rien(
    config: PkiConfig, site: Path, root: Issued, age: timedelta, verbs: list[str]
) -> None:
    """Mêmes jugements ; ni dossier de travail, ni demande, ni rechargement."""
    # Arrange
    _in_place(config, _leaf(root, age=age))
    before = _tree(site)
    executor = FakeStep(_leaf(root))

    # Act
    outcome = renew(replace(config, reload=RELOAD), executor, MagicMock(), dry_run=True)

    # Assert
    assert outcome.status is Status.SIMULATED
    assert outcome
    assert executor.verbs == verbs
    assert executor.reloads == []
    assert _tree(site) == before


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        pytest.param({"name": "*.lan"}, "« name »", id="joker"),
        pytest.param({"duration": timedelta()}, "« duration »", id="duree-nulle"),
        pytest.param({"duration": timedelta(minutes=59)}, "« duration »", id="sous-1h"),
        pytest.param(
            {"duration": timedelta(hours=10000)}, "« duration »", id="trop-longue"
        ),
        pytest.param({"renew_after": 0.0}, "« renew_after »", id="marge-0"),
        pytest.param({"renew_after": 1.0}, "« renew_after »", id="marge-1"),
        pytest.param({"renew_after": 1.5}, "« renew_after »", id="marge-1.5"),
        pytest.param({"renew_after": float("nan")}, "« renew_after »", id="nan"),
        pytest.param({"renew_after": float("inf")}, "« renew_after »", id="inf"),
        pytest.param({"reload": ("true",)}, "« reload »", id="reload-relatif"),
        pytest.param({"reload": ("/bin/true", "")}, "« reload »", id="arg-vide"),
        pytest.param({"reload": ("/bin/true", "a\0")}, "« reload »", id="arg-nul"),
        pytest.param({"reload": "/bin/true"}, "« reload »", id="reload-texte"),
    ],
)
def test_pki_config_refuse_une_valeur_invalide(
    config: PkiConfig, changes: dict[str, Any], reason: str
) -> None:
    """Construite en Python, la configuration est jugée comme celle du TOML."""
    with pytest.raises(ConfigError, match=reason):
        replace(config, **changes)


def test_pki_config_met_le_nom_en_minuscules(config: PkiConfig) -> None:
    """Comme ``Expected`` : le jeton est comparé au nom en minuscules."""
    assert replace(config, name="NPM").name == "npm"


@pytest.mark.parametrize("hours", [1, 9999])
def test_pki_config_accepte_les_durees_bornes(config: PkiConfig, hours: int) -> None:
    """De 1 h à 9999 h, bornes comprises."""
    duration = timedelta(hours=hours)

    assert replace(config, duration=duration).duration == duration


def _identity(leaf: Issued) -> str:
    """Série et expiration telles qu'un refus les écrit."""
    return (
        f"série {leaf.cert.serial_number:x}, "
        f"expire le {leaf.cert.not_valid_after_utc:%Y-%m-%d %H:%M} UTC"
    )


def test_enroll_refuse_dit_la_serie_du_certificat_recu(
    config: PkiConfig, root: Issued
) -> None:
    """Le certificat refusé après émission est identifiable dans le journal."""
    # Arrange
    leaf = _leaf(root, "autre")
    logger = MagicMock(spec=Logger)

    # Act
    outcome = enroll(config, _token(root), FakeStep(leaf), logger)

    # Assert
    assert f"certificat refusé ({_identity(leaf)}) : mauvais nom" in outcome.message
    assert outcome.serial is None
    (call,) = logger.mock_calls
    assert call[0] == "log_error"
    assert _identity(leaf) in call[1][0]
    secrets = leaf.key_pem.decode().splitlines()[1:-1]
    assert [secret for secret in secrets if secret in _logged(logger)] == []


def test_renew_paire_refusee_dit_sa_serie(config: PkiConfig, root: Issued) -> None:
    """``UNUSABLE`` : le certificat en place mais refusé est identifié."""
    # Arrange
    leaf = _leaf(root, age=WEEK + timedelta(days=1))
    _in_place(config, leaf)
    logger = MagicMock(spec=Logger)

    # Act
    outcome = renew(config, FakeStep(_leaf(root)), logger)

    # Assert
    assert outcome.status is Status.UNUSABLE
    assert f"certificat refusé ({_identity(leaf)}) : expiré" in outcome.message
    assert _identity(leaf) in logger.mock_calls[0][1][0]


def test_renew_refuse_distingue_le_certificat_en_place(
    config: PkiConfig, root: Issued
) -> None:
    """La ligne nomme le certificat refusé, puis celui qui reste en place."""
    # Arrange
    old, new = _leaf(root, age=OLD), _leaf(root, "autre")
    _in_place(config, old)
    logger = MagicMock(spec=Logger)

    # Act
    renew(config, FakeStep(new), logger)

    # Assert
    (call,) = logger.mock_calls
    line = call[1][0]
    assert f"certificat refusé ({_identity(new)})" in line
    assert line.endswith(f" ; en place : {_identity(old)}")


def test_rechargement_est_note_au_plus_long_nom_admis(
    config: PkiConfig, root: Issued
) -> None:
    """Tout nom admis par ``Slot`` laisse la place du témoin et de son temporaire."""
    # Arrange
    name = "a" * (_MAX_NAME_BYTES - len(".pem")) + ".pem"
    config = replace(config, pem=config.pem.with_name(name), reload=RELOAD)

    # Act
    outcome = enroll(config, _token(root), FakeStep(_leaf(root)), MagicMock())

    # Assert
    assert outcome.status is Status.DEPOSITED, outcome.message


@pytest.mark.parametrize("operation", ["enroll", "renew"])
def test_rechargement_en_echec_reste_dit_si_le_dossier_de_travail_reste(
    config: PkiConfig,
    root: Issued,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    """L'échec de sortie de ``Slot`` ne remplace pas la cause du rechargement."""
    # Arrange
    config = replace(config, reload=RELOAD)
    leaf = _leaf(root)
    executor = FakeStep(leaf, reload_code=1, reload_stderr="unité inconnue\n")
    if operation == "renew":
        _in_place(config, _leaf(root, age=OLD))
    _keep_work_dir(config, monkeypatch)
    logger = MagicMock(spec=Logger)

    # Act
    if operation == "enroll":
        outcome = enroll(config, _token(root), executor, logger)
    else:
        outcome = renew(config, executor, logger)

    # Assert
    cause = "rechargement en échec (code 1) : unité inconnue"
    assert outcome.status is Status.FAILED
    assert "dossier de travail non supprimé" in outcome.message
    assert cause in outcome.message
    assert outcome.serial == format(leaf.cert.serial_number, "x")
    assert cause in logger.mock_calls[0][1][0]


@pytest.mark.parametrize("path", ["conf/npm\0.toml", "co\0nf/npm.toml"])
def test_load_config_refuse_un_octet_nul_dans_le_chemin(site: Path, path: str) -> None:
    """Un chemin impossible est refusé comme les autres, en ``ConfigError``."""
    with pytest.raises(ConfigError, match="octet NUL interdit"):
        load_config(site / path)
