"""Jeton d'enrôlement et échanges avec ``step`` (jetons factices, ni CA ni réseau)."""

import base64
import errno
import json
import os
import stat
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from cryptography.hazmat.primitives import hashes

from linuxtools.commands.base import CommandExecutor, CommandResult
from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.logging.base import Logger
from linuxtools.pki.exceptions import AuthorityError, StepError, TokenError
from linuxtools.pki.step import Pair, StepCa, Token
from tests.unit.pki.conftest import Issued

URL = "https://ca.lan:9000"
STEP = Path("/usr/bin/step")
CHAIN = b"-----BEGIN CERTIFICATE-----\nfactice\n-----END CERTIFICATE-----\n"
# Marqueur factice : la paire n'est pas jugée par StepCa.
KEY = b"cle-factice\n"

SHA = "ab" * 32


def _b64(data: bytes) -> str:
    """Base64url sans remplissage, comme dans un JWT."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _jwt(payload: bytes) -> str:
    """Jeton factice : en-tête, charge et signature."""
    return f"{_b64(b'{}')}.{_b64(payload)}.{_b64(b'signature-factice')}"


def _claims(**changes: object) -> dict[str, object]:
    """Charge relevée sur ``step`` 0.31.1 ; une valeur ``None`` retire la clé."""
    claims: dict[str, object] = {
        "aud": "https://ca.lan:9000/1.0/sign",
        "exp": 1_800_000_300,
        "iat": 1_800_000_000,
        "iss": "admin",
        "jti": "0f" * 32,
        "nbf": 1_800_000_000,
        "sans": ["npm"],
        "sha": SHA,
        "sub": "npm",
        "user": {},
    }
    claims.update(changes)
    return {key: value for key, value in claims.items() if value is not None}


def _token(**changes: object) -> str:
    return _jwt(json.dumps(_claims(**changes)).encode())


def test_token_accepte_un_jeton_de_step() -> None:
    """La charge d'un jeton de ``step`` donne le nom et l'empreinte de la racine."""
    # Arrange : saut de ligne final, comme dans un fichier
    text = _token()

    # Act
    token = Token.parse(f"{text}\n", "NPM")

    # Assert
    assert token.name == "npm"
    assert token.root_sha256 == SHA
    assert token.value == text


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="vide"),
        pytest.param("abc.def", id="deux-parties"),
        pytest.param("abc.d+f.ghi", id="non-base64url"),
        pytest.param("abc.a.ghi", id="base64-tronque"),
        pytest.param(_jwt(b"pas du json"), id="non-json"),
        pytest.param(_jwt(b"\xff\xfe\xfd"), id="non-utf8"),
        pytest.param(_jwt(b"[" * 5000), id="json-trop-profond"),
        pytest.param(_jwt(b'["npm"]'), id="pas-un-objet"),
        pytest.param(_token(sub="autre"), id="sub-autre"),
        pytest.param(_token(sub=None), id="sub-absent"),
        pytest.param(_token(sans=["npm", "autre"]), id="sans-deux-noms"),
        pytest.param(_token(sans=["autre"]), id="sans-autre"),
        pytest.param(_token(sans=None), id="sans-absent"),
        pytest.param(_token(sha=None), id="sha-absent"),
        pytest.param(_token(sha="ab" * 31), id="sha-court"),
        pytest.param(_token(sha="zz" * 32), id="sha-non-hexadecimal"),
        pytest.param(_token(sha=12), id="sha-non-texte"),
        pytest.param(_token(jti="0" * 9000), id="trop-gros"),
    ],
)
def test_token_refuse_un_nom_ou_un_contenu_invalide(text: str) -> None:
    """Forme, taille, nom autorisé et empreinte sont exigés."""
    with pytest.raises(TokenError):
        Token.parse(text, "npm")


@pytest.mark.parametrize("name", ["", "*.lan", "-option"])
def test_token_refuse_un_nom_demande_invalide(name: str) -> None:
    """Un nom vide, joker ou pris pour une option est refusé avant tout usage."""
    with pytest.raises(ValueError, match="nom DNS invalide"):
        Token.parse(_token(), name)


def _token_file(directory: Path, content: str, mode: int = 0o600) -> Path:
    path = directory / "npm.token"
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)
    return path


def test_load_lit_un_fichier_0600(tmp_path: Path) -> None:
    """Un fichier privé du compte courant est lu ; il reste en place."""
    # Arrange
    text = _token()
    path = _token_file(tmp_path, f"{text}\n")

    # Act
    token = Token.load(path, "npm")

    # Assert
    assert (token.name, token.value) == ("npm", text)
    assert path.exists()


def _owned_by_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fichier rapporté à root, lu par un compte ordinaire."""
    real = os.fstat

    def fstat(fd: int) -> os.stat_result:
        fields = list(real(fd))
        fields[stat.ST_UID] = 0
        return os.stat_result(fields)

    monkeypatch.setattr(os, "fstat", fstat)
    monkeypatch.setattr(os, "geteuid", lambda: 1000)


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("0640", "ouvert au groupe ou aux autres"),
        ("0604", "ouvert au groupe ou aux autres"),
        ("lien", "lecture impossible"),
        ("tube", "pas un fichier ordinaire"),
        ("dossier", "pas un fichier ordinaire"),
        ("absent", "lecture impossible"),
        ("autre-proprietaire", "appartient à un autre compte"),
        ("proprietaire-root", "appartient à un autre compte"),
        ("trop-gros", "trop gros"),
    ],
)
def test_load_refuse_un_fichier_mal_protege(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, reason: str
) -> None:
    """Seul un fichier ordinaire, privé et à soi est lu."""
    # Arrange
    path = tmp_path / "npm.token"
    if kind in ("0640", "0604"):
        _token_file(tmp_path, _token(), int(kind, 8))
    elif kind == "lien":
        _token_file(tmp_path, _token()).rename(tmp_path / "cible")
        path.symlink_to(tmp_path / "cible")
    elif kind == "tube":
        os.mkfifo(path, 0o600)
    elif kind == "dossier":
        path.mkdir(mode=0o700)
    elif kind == "autre-proprietaire":
        _token_file(tmp_path, _token())
        # Autre que le compte courant : le fichier paraît à un tiers.
        other = path.stat().st_uid + 1
        monkeypatch.setattr(os, "geteuid", lambda: other)
    elif kind == "proprietaire-root":
        _token_file(tmp_path, _token())
        _owned_by_root(monkeypatch)
    elif kind == "trop-gros":
        _token_file(tmp_path, _token() + " " * 9000)

    # Act / Assert
    with pytest.raises(TokenError, match=reason) as info:
        Token.load(path, "npm")
    assert str(path) in str(info.value)


def test_load_refuse_un_contenu_non_ascii_sans_le_garder(tmp_path: Path) -> None:
    """Un fichier binaire est illisible ; son contenu ne suit pas l'exception."""
    # Arrange
    path = tmp_path / "npm.token"
    path.write_bytes(b"secret-factice\xff")
    path.chmod(0o600)

    # Act
    with pytest.raises(TokenError, match="illisible") as info:
        Token.load(path, "npm")

    # Assert
    assert info.value.__cause__ is None
    assert info.value.__context__ is None


def _assert_absent(secret: str, *texts: str) -> None:
    """Aucune des parties d'un jeton ne figure dans les textes."""
    for part in secret.split("."):
        assert all(part not in text for text in texts)


def _chain_of(error: BaseException) -> str:
    """Tout ce que porte une exception : message, attributs, causes et contextes."""
    seen = [str(error), repr(error), repr(vars(error))]
    linked = (error.__cause__, error.__context__)
    seen.extend(_chain_of(item) for item in linked if item is not None)
    return " ".join(seen)


def test_jeton_et_cle_n_apparaissent_nulle_part(tmp_path: Path) -> None:
    """Ni ``repr``, ni message, ni chaîne d'exceptions ne montrent le jeton."""
    # Arrange : charge illisible dont l'erreur de décodage garderait le contenu
    valid = _token()
    broken = _jwt(b'{"secret-factice": ')
    binary = tmp_path / "binaire.token"
    binary.write_bytes(f"{valid}\xff".encode("latin-1"))
    binary.chmod(0o600)

    # Act
    token = Token.parse(valid, "npm")
    with pytest.raises(TokenError) as unreadable:
        Token.parse(broken, "npm")
    with pytest.raises(TokenError) as undecodable:
        Token.load(binary, "npm")
    with pytest.raises(TokenError) as other_name:
        Token.parse(valid, "autre")

    # Assert
    _assert_absent(valid, repr(token), str(token))
    for error in (unreadable.value, undecodable.value, other_name.value):
        _assert_absent(valid, _chain_of(error))
        _assert_absent(broken, _chain_of(error))
        assert "secret-factice" not in _chain_of(error)


class FakeExecutor(CommandExecutor):
    """Écrit les fichiers comme ``step`` et retient ce qu'il a vu au lancement."""

    def __init__(
        self,
        *,
        code: int = 0,
        stderr: str = "",
        chain: bytes | None = CHAIN,
        key: bytes | None = KEY,
        during: Callable[[], None] | None = None,
    ) -> None:
        self.code, self.stderr, self.chain, self.key = code, stderr, chain, key
        self.during = during
        self.calls: list[dict[str, object]] = []
        self.files: dict[str, tuple[bytes, int]] = {}
        self.steppath_mode = 0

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
        self.calls.append(
            {"command": command, "timeout": timeout, "probe": probe, "stdin": stdin}
        )
        steppath = Path(command[2].removeprefix("STEPPATH="))
        if steppath.is_dir():
            self.steppath_mode = steppath.stat().st_mode & 0o777
            self.files = {
                str(path.relative_to(steppath)): (
                    path.read_bytes(),
                    path.stat().st_mode & 0o777,
                )
                for path in steppath.rglob("*")
                if path.is_file()
            }
        if self.during:
            self.during()
        self._write(command)
        return CommandResult(
            tuple(command), self.code, "", self.stderr, self.code == 0, 0.0
        )

    def _write(self, command: list[str]) -> None:
        if command[6] == "certificate":
            outputs = command[8], command[9]
        elif command[6] == "rekey":
            outputs = (
                command[command.index("--out-cert") + 1],
                command[command.index("--out-key") + 1],
            )
        else:
            return
        for path, content in zip(outputs, (self.chain, self.key), strict=True):
            if content is not None:
                Path(path).write_bytes(content)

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


@pytest.fixture
def root_file(tmp_path: Path, root: Issued) -> Path:
    """Racine privée écrite sur disque."""
    path = tmp_path / "root.pem"
    path.write_bytes(root.pem)
    return path


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """Dossier de travail privé, comme ``Slot.work_dir``."""
    path = tmp_path / "work"
    path.mkdir(mode=0o700)
    return path


@pytest.fixture
def token(root: Issued) -> Token:
    """Jeton factice désignant la racine de test."""
    return Token.parse(_token(sha=root.cert.fingerprint(hashes.SHA256()).hex()), "npm")


def _ca(root_file: Path, executor: CommandExecutor, step: Path = STEP) -> StepCa:
    return StepCa(URL, root_file, executor, step=step)


def test_enroll_autre_racine_ne_lance_pas_step(root_file: Path, work: Path) -> None:
    """Un jeton d'une autre CA n'est envoyé nulle part."""
    # Arrange : l'empreinte du jeton n'est pas celle de la racine configurée
    executor = FakeExecutor()
    foreign = Token.parse(_token(), "npm")

    # Act
    with pytest.raises(TokenError, match="autre CA"):
        _ca(root_file, executor).enroll(foreign, timedelta(hours=168), work)

    # Assert
    assert executor.calls == []
    assert list(work.iterdir()) == []


def test_enroll_rend_la_paire_creee_par_step(
    root_file: Path, work: Path, token: Token
) -> None:
    """Commande exacte, environnement vidé, ``stdin`` vide et délai borné."""
    # Arrange
    executor = FakeExecutor()

    # Act
    pair = _ca(root_file, executor).enroll(token, timedelta(hours=168), work)

    # Assert
    assert (pair.chain, pair.key) == (CHAIN, KEY)
    (call,) = executor.calls
    command = call["command"]
    assert isinstance(command, list)
    steppath = Path(command[2].removeprefix("STEPPATH="))
    assert steppath.parent == work
    assert command == [
        "/usr/bin/env",
        "-i",
        f"STEPPATH={steppath}",
        f"HOME={steppath}",
        "/usr/bin/step",
        "ca",
        "certificate",
        "npm",
        f"{steppath}/new.crt",
        f"{steppath}/new.key",
        "--not-after",
        "604800s",
        "--ca-url",
        URL,
        "--root",
        str(root_file),
    ]
    assert (call["stdin"], call["timeout"], call["probe"]) == ("", 30, False)


def test_enroll_passe_le_jeton_par_un_fichier_prive(
    root_file: Path, work: Path, token: Token
) -> None:
    """Jeton dans ``defaults.json`` en 0600, dossier en 0700, même sous umask 0."""
    # Arrange
    executor = FakeExecutor()
    previous = os.umask(0)

    # Act
    try:
        _ca(root_file, executor).enroll(token, timedelta(hours=1), work)
    finally:
        os.umask(previous)

    # Assert : relevé au moment du lancement
    assert executor.steppath_mode == 0o700
    content, mode = executor.files["config/defaults.json"]
    assert json.loads(content) == {"token": token.value}
    assert mode == 0o600


def test_enroll_efface_la_copie_du_jeton(
    root_file: Path, work: Path, token: Token
) -> None:
    """Rien ne reste après un succès, un échec ou une interruption."""

    def interrupt() -> None:
        raise KeyboardInterrupt

    # Succès
    _ca(root_file, FakeExecutor()).enroll(token, timedelta(hours=1), work)
    assert list(work.iterdir()) == []
    # Échec
    failing = _ca(root_file, FakeExecutor(code=1))
    with pytest.raises(StepError):
        failing.enroll(token, timedelta(hours=1), work)
    assert list(work.iterdir()) == []
    # Interruption
    interrupted = _ca(root_file, FakeExecutor(during=interrupt))
    with pytest.raises(KeyboardInterrupt):
        interrupted.enroll(token, timedelta(hours=1), work)
    assert list(work.iterdir()) == []


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        pytest.param({"code": 1}, "code 1", id="code-1"),
        pytest.param({"chain": None}, "new.crt", id="certificat-absent"),
        pytest.param({"key": None}, "new.key", id="cle-absente"),
        pytest.param({"chain": b""}, "new.crt", id="certificat-vide"),
        pytest.param({"key": b""}, "new.key", id="cle-vide"),
        pytest.param({"chain": b"x" * (256 * 1024 + 1)}, "new.crt", id="trop-gros"),
    ],
)
def test_enroll_en_echec_ne_rend_rien(
    root_file: Path,
    work: Path,
    token: Token,
    changes: dict[str, object],
    reason: str,
) -> None:
    """Refus ou réponse incomplète : ``StepError``, jeton dit peut-être consommé."""
    # Arrange
    ca = _ca(root_file, FakeExecutor(**changes))  # type: ignore[arg-type]

    # Act
    with pytest.raises(StepError, match=reason) as info:
        ca.enroll(token, timedelta(hours=1), work)

    # Assert
    assert "peut-être consommé : en créer un autre" in str(info.value)
    assert list(work.iterdir()) == []


def test_step_muet_est_signale(root_file: Path, work: Path, token: Token) -> None:
    """Le code -1 de l'exécuteur (délai dépassé) devient « aucune réponse »."""
    ca = _ca(root_file, FakeExecutor(code=-1))

    with pytest.raises(StepError, match="aucune réponse en 30 s"):
        ca.enroll(token, timedelta(hours=1), work)


def test_step_sortie_illisible_est_signalee(
    root_file: Path, work: Path, token: Token
) -> None:
    """Une sortie non UTF-8 donne un texte fixe ; son contenu ne suit pas."""

    def undecodable() -> None:
        raise UnicodeDecodeError("utf-8", token.value.encode() + b"\xff", 0, 1, "x")

    ca = _ca(root_file, FakeExecutor(during=undecodable))

    with pytest.raises(StepError, match="réponse illisible de step") as info:
        ca.enroll(token, timedelta(hours=1), work)

    _assert_absent(token.value, _chain_of(info.value))


def test_enroll_en_simulation_ne_rend_pas_de_paire(
    root_file: Path, work: Path, token: Token
) -> None:
    """Un exécuteur réel qui simule n'écrit rien : aucune paire n'est inventée."""
    ca = _ca(root_file, LinuxCommandExecutor(dry_run=True))

    with pytest.raises(StepError, match=r"new\.crt"):
        ca.enroll(token, timedelta(hours=1), work)


def test_enroll_sans_dossier_de_travail_est_signale(
    root_file: Path, tmp_path: Path, token: Token
) -> None:
    """Un dossier de travail inutilisable donne ``StepError``, sans lancer ``step``."""
    executor = FakeExecutor()

    with pytest.raises(StepError, match="dossier de travail inutilisable"):
        _ca(root_file, executor).enroll(token, timedelta(hours=1), tmp_path / "nul")

    assert executor.calls == []


@pytest.mark.parametrize(
    ("url", "root_path", "step", "reason"),
    [
        pytest.param("http://ca.lan:9000", None, STEP, "adresse", id="http"),
        pytest.param("https://moi:x@ca.lan", None, STEP, "adresse", id="compte"),
        pytest.param("https://ca.lan/1.0", None, STEP, "adresse", id="chemin"),
        pytest.param("https://ca.lan/", None, STEP, "adresse", id="barre-finale"),
        pytest.param("https://ca.lan?a=1", None, STEP, "adresse", id="requete"),
        pytest.param("https://ca.lan#a", None, STEP, "adresse", id="fragment"),
        pytest.param("https://:9000", None, STEP, "adresse", id="sans-hote"),
        pytest.param("https://ca.lan:x", None, STEP, "[Pp]ort", id="port"),
        pytest.param(URL, Path("root.pem"), STEP, "chemin absolu", id="racine"),
        pytest.param(URL, None, Path("step"), "chemin absolu", id="step"),
        pytest.param(URL, None, Path("/opt/a=b/step"), "« = »", id="step-egal"),
    ],
)
def test_stepca_refuse_un_reglage_invalide(
    root_file: Path, url: str, root_path: Path | None, step: Path, reason: str
) -> None:
    """``https`` seul, sans rien d'autre qu'un hôte et un port ; chemins absolus."""
    with pytest.raises(ValueError, match=reason):
        StepCa(url, root_path or root_file, FakeExecutor(), step=step)


def test_stepca_refuse_une_racine_illisible(tmp_path: Path) -> None:
    """Sans racine lisible, aucun échange n'est possible."""
    with pytest.raises(AuthorityError, match="racine illisible"):
        StepCa(URL, tmp_path / "absente.pem", FakeExecutor(), step=STEP)


def _script(path: Path, body: str) -> Path:
    """Faux ``step`` : un script shell lancé par l'exécuteur réel."""
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o700)
    return path


def test_jeton_et_cle_n_apparaissent_nulle_part_a_l_enrolement(
    tmp_path: Path, root_file: Path, work: Path, token: Token
) -> None:
    """Ni les arguments, ni le journal, ni une erreur ne montrent jeton ou clé."""
    # Arrange : ``step`` répète le jeton, en couleur, entier puis par parties
    signature = token.value.split(".")[2]
    echo = _script(
        tmp_path / "step",
        f"printf '\\033[31mrefus\\033[0m {token.value}\\n{signature}\\n' >&2\nexit 1",
    )
    logger = MagicMock(spec=Logger)
    recorder = FakeExecutor()

    # Act
    with pytest.raises(StepError) as info:
        _ca(root_file, LinuxCommandExecutor(logger=logger), echo).enroll(
            token, timedelta(hours=1), work
        )
    pair = _ca(root_file, recorder).enroll(token, timedelta(hours=1), work)

    # Assert
    assert "refus ***.***.*** ***" in str(info.value)
    assert "[31m" not in str(info.value)
    journal = str(logger.method_calls)
    assert "certificate" in journal
    arguments = str(recorder.calls)
    _assert_absent(token.value, _chain_of(info.value), journal, arguments)
    assert "cle-factice" not in repr(pair) + journal + arguments


CURRENT = Pair(chain=b"chaine-en-cours\n", key=b"cle-en-cours-factice\n")


def test_rekey_rend_la_nouvelle_paire(root_file: Path, work: Path) -> None:
    """Commande exacte ; la paire rendue est celle que ``step`` vient d'écrire."""
    # Arrange
    executor = FakeExecutor()

    # Act
    pair = _ca(root_file, executor).rekey(CURRENT, work)

    # Assert
    assert (pair.chain, pair.key) == (CHAIN, KEY)
    (call,) = executor.calls
    command = call["command"]
    assert isinstance(command, list)
    steppath = Path(command[2].removeprefix("STEPPATH="))
    assert steppath.parent == work
    assert command == [
        "/usr/bin/env",
        "-i",
        f"STEPPATH={steppath}",
        f"HOME={steppath}",
        "/usr/bin/step",
        "ca",
        "rekey",
        f"{steppath}/current.crt",
        f"{steppath}/current.key",
        "--out-cert",
        f"{steppath}/new.crt",
        "--out-key",
        f"{steppath}/new.key",
        "--ca-url",
        URL,
        "--root",
        str(root_file),
    ]
    assert (call["stdin"], call["timeout"], call["probe"]) == ("", 30, False)


def test_rekey_presente_la_paire_en_cours(root_file: Path, work: Path) -> None:
    """Clé et chaîne en cours, dans deux fichiers en 0600, même sous umask 0."""
    # Arrange
    executor = FakeExecutor()
    previous = os.umask(0)

    # Act
    try:
        _ca(root_file, executor).rekey(CURRENT, work)
    finally:
        os.umask(previous)

    # Assert : relevé au moment du lancement
    assert executor.steppath_mode == 0o700
    assert executor.files == {
        "current.crt": (CURRENT.chain, 0o600),
        "current.key": (CURRENT.key, 0o600),
    }


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"code": 1}, id="refus"),
        pytest.param({"code": -1}, id="muet"),
        pytest.param({"key": None}, id="cle-absente"),
    ],
)
def test_rekey_en_echec_ne_laisse_rien(
    root_file: Path, work: Path, changes: dict[str, object]
) -> None:
    """Dossier de travail vidé ; le message ne parle pas de jeton."""
    # Arrange
    ca = _ca(root_file, FakeExecutor(**changes))  # type: ignore[arg-type]

    # Act
    with pytest.raises(StepError) as info:
        ca.rekey(CURRENT, work)

    # Assert
    assert "jeton" not in str(info.value)
    assert "cle-en-cours" not in _chain_of(info.value)
    assert list(work.iterdir()) == []


def test_health_interroge_aussi_en_simulation(
    tmp_path: Path, root_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La lecture a lieu même en simulation, sans aucune variable ``STEP_*`` héritée."""
    # Arrange : le faux ``step`` note ce qu'il reçoit et son environnement
    seen = tmp_path / "vu"
    step = _script(
        tmp_path / "step",
        f'echo "$STEPPATH $HOME ${{STEP_TOKEN-absent}} $*" > {seen}',
    )
    monkeypatch.setenv("STEP_TOKEN", "herite")

    # Act
    _ca(root_file, LinuxCommandExecutor(dry_run=True), step).health()

    # Assert
    assert seen.read_text(encoding="utf-8") == (
        "/nonexistent /nonexistent absent "
        f"ca health --ca-url {URL} --root {root_file}\n"
    )


@pytest.mark.parametrize(
    ("code", "reason"),
    [(1, "step a échoué .* certificat refusé"), (-1, "aucune réponse en 30 s")],
)
def test_health_en_echec_leve_step_error(
    root_file: Path, code: int, reason: str
) -> None:
    """Refus ou silence de la CA ; le message ne parle pas de jeton."""
    ca = _ca(root_file, FakeExecutor(code=code, stderr="certificat refusé\n"))

    with pytest.raises(StepError, match=reason) as info:
        ca.health()

    assert "jeton" not in str(info.value)


@pytest.mark.parametrize(
    "duration",
    [timedelta(0), timedelta(seconds=0.5), timedelta(hours=-1)],
    ids=["nulle", "sous-la-seconde", "negative"],
)
def test_enroll_refuse_une_duree_inferieure_a_une_seconde(
    root_file: Path,
    work: Path,
    token: Token,
    monkeypatch: pytest.MonkeyPatch,
    duration: timedelta,
) -> None:
    """Refus avant tout : rien n'est écrit, ``step`` n'est pas lancé."""
    # Arrange : toute écriture, même effacée ensuite, serait vue
    executor = FakeExecutor()
    written: list[Path] = []
    monkeypatch.setattr(
        "linuxtools.pki.step.write_bytes_atomic",
        lambda path, _data: written.append(path),
    )

    # Act
    with pytest.raises(ValueError, match="au moins 1 s"):
        _ca(root_file, executor).enroll(token, duration, work)

    # Assert
    assert executor.calls == []
    assert written == []
    assert list(work.iterdir()) == []


def test_repr_de_pair_ne_montre_ni_cle_ni_chaine() -> None:
    """La chaîne n'est pas jugée : elle pourrait contenir la clé."""
    pair = Pair(chain=b"chaine-factice", key=b"cle-factice")

    assert repr(pair) == "Pair()"


@pytest.mark.parametrize(
    "url",
    [
        "https://moi:secret-factice@ca.lan",
        "https://moi:secret-factice/x@ca.lan",
        # « ℀ » : ``urlsplit`` refuse lui-même, avec l'adresse dans son message.
        "https://moi:secret-factice@ca\u2100.lan",
    ],
    ids=["compte", "barre", "refus-d-urlsplit"],
)
def test_stepca_ne_recopie_pas_une_adresse_avec_mot_de_passe(
    root_file: Path, url: str
) -> None:
    """Une adresse qui contient « @ » n'est reprise ni dans l'erreur ni sa chaîne."""
    with pytest.raises(ValueError, match="adresse de CA invalide") as info:
        StepCa(url, root_file, FakeExecutor(), step=STEP)

    assert "secret-factice" not in _chain_of(info.value)


# Sorties d'erreur relevées avec ``step`` 0.31.1.
_CA_LINE = "✔ CA: https://localhost:19443\n"
_HINT = "Re-run with STEPDEBUG=1 for more info.\n"
_TOO_LONG = (
    "The request was forbidden by the certificate authority: requested duration of "
    "720h1m0s is more than the authorized maximum certificate duration of 168h1m0s."
)
_UNAUTHORIZED = (
    "The request lacked necessary authorization to be completed. Please see the "
    "certificate authority logs for more info."
)
_BAD_ROOT = (
    "client GET https://localhost:19443/health failed: tls: failed to verify "
    "certificate: x509: certificate signed by unknown authority"
)


@pytest.mark.parametrize(
    ("stderr", "shown"),
    [
        pytest.param(f"{_CA_LINE}{_TOO_LONG}\n{_HINT}", _TOO_LONG, id="duree"),
        pytest.param(
            f"{_CA_LINE}{_UNAUTHORIZED}\n{_HINT}", _UNAUTHORIZED, id="non-autorise"
        ),
        pytest.param(f"{_BAD_ROOT}\n", _BAD_ROOT, id="racine"),
        pytest.param("première\n\nseconde\n", "première seconde", id="jointes"),
        pytest.param(f"{_CA_LINE}{_HINT}", "aucun détail", id="rien-d-utile"),
        pytest.param("", "aucun détail", id="vide"),
        pytest.param("refus\x1b]0;titre\x07\n", "refus?]0;titre?", id="terminal"),
        pytest.param("x" * 1000, "x" * 200, id="bornee"),
    ],
)
def test_message_de_step_garde_la_cause(
    root_file: Path, stderr: str, shown: str
) -> None:
    """Sans les lignes d'habillage, la cause tient dans le message."""
    ca = _ca(root_file, FakeExecutor(code=1, stderr=stderr))

    with pytest.raises(StepError) as info:
        ca.health()

    assert str(info.value) == f"{URL} : step a échoué (code 1) : {shown}"


@pytest.mark.parametrize(
    ("stderr", "suffix"),
    [
        pytest.param(
            "[Errno 2] No such file or directory: '/usr/bin/env'",
            ", ou lancement impossible "
            "([Errno 2] No such file or directory: '/usr/bin/env')",
            id="lancement-impossible",
        ),
        pytest.param("", "", id="muet"),
        pytest.param(_CA_LINE, "", id="habillage-seul"),
    ],
)
def test_message_du_code_moins_un_joint_la_cause(
    root_file: Path, stderr: str, suffix: str
) -> None:
    """Le code -1 couvre aussi un lancement impossible : sa cause est jointe."""
    ca = _ca(root_file, FakeExecutor(code=-1, stderr=stderr))

    with pytest.raises(StepError) as info:
        ca.health()

    assert str(info.value) == f"{URL} : aucune réponse en 30 s{suffix}"


def test_enroll_rend_la_paire_si_le_nettoyage_echoue(
    root_file: Path, work: Path, token: Token, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Jeton consommé : la paire obtenue n'est pas perdue pour un fichier resté."""
    # Arrange : la clé écrite par ``step`` ne se laisse pas supprimer
    real = os.unlink

    def refuse(path: str, *, dir_fd: int | None = None) -> None:
        if Path(path).name == "new.key":
            raise OSError(errno.EBUSY, "occupé")
        real(path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", refuse)

    # Act
    pair = _ca(root_file, FakeExecutor()).enroll(token, timedelta(hours=1), work)

    # Assert : le reste est laissé à ``Slot``, qui le signale
    assert (pair.chain, pair.key) == (CHAIN, KEY)
    assert [path.name for path in work.rglob("new.key")] == ["new.key"]


def test_token_borne_le_nom_trouve() -> None:
    """Un nom démesuré dans le jeton ne gonfle pas le message."""
    with pytest.raises(TokenError, match="trouvé sub 'x") as info:
        Token.parse(_token(sub="x" * 1000), "npm")

    assert "x" * 200 not in str(info.value)


def test_token_accepte_une_empreinte_en_majuscules(
    root_file: Path, root: Issued
) -> None:
    """L'empreinte d'un jeton se compare sans tenir compte de la casse."""
    # Arrange
    fingerprint = root.cert.fingerprint(hashes.SHA256()).hex()

    # Act
    token = Token.parse(_token(sha=fingerprint.upper()), "npm")

    # Assert : aucun refus
    _ca(root_file, FakeExecutor()).check_token(token)
    assert token.root_sha256 == fingerprint


def test_token_refuse_une_charge_trop_imbriquee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``RecursionError`` du décodeur JSON : jeton illisible, pas une trace brute."""

    def too_deep(_data: bytes) -> object:
        raise RecursionError

    text = _token()
    monkeypatch.setattr(json, "loads", too_deep)

    with pytest.raises(TokenError, match="illisible"):
        Token.parse(text, "npm")


def test_enroll_accepte_une_duree_d_une_seconde(
    root_file: Path, work: Path, token: Token
) -> None:
    """Borne exacte : 1 s est demandée telle quelle."""
    executor = FakeExecutor()

    _ca(root_file, executor).enroll(token, timedelta(seconds=1), work)

    (call,) = executor.calls
    command = call["command"]
    assert isinstance(command, list)
    assert command[command.index("--not-after") + 1] == "1s"
