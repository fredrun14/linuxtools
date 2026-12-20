"""Interopérabilité de `linuxtools.keepassxc` avec `keepassxc-cli` (A-09, A-15, A-30).

Bases jetables créées par `KeePassXC.create` dans `tmp_path` (aucune base réelle), ou
copie de la fixture écrite par KeePassXC (`mkdir`, A-30) ;
le mot de passe factice passe par un fichier `0600` et par le stdin de
`keepassxc-cli`, jamais par argv ni par le journal.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from linuxtools.keepass import Database
from linuxtools.keepassxc.cli import main
from linuxtools.keepassxc.client import SCRIPTS_DB_MARKER, KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.models import EntryQuery, NewEntry
from linuxtools.logging import StderrLogger

_CLI = shutil.which("keepassxc-cli")
# Mot de passe et secret factices, propres à ces tests.
_MASTER = "mdp-maitre-jetable"
_SECRET = "secret-jetable-interop"

pytestmark = [
    pytest.mark.integration,
    # Hors CI l'outil peut manquer (saut) ; en CI son absence doit échouer.
    pytest.mark.skipif(
        _CLI is None and not os.environ.get("CI"),
        reason="keepassxc-cli absent",
    ),
]


def _cli(*args: str | Path, stdin: str = _MASTER) -> str:
    """Lance `keepassxc-cli` (mot de passe sur stdin) et retourne sa sortie."""
    assert _CLI is not None  # garanti : échec franc en CI sans l'outil
    completed = subprocess.run(  # noqa: S603 - argv fixe, fichiers dans tmp_path
        [_CLI, *map(str, args)],
        input=f"{stdin}\n",
        env={**os.environ, "LC_ALL": "C.UTF-8"},  # sortie anglaise, stable
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=True,
    )
    return completed.stdout


@pytest.fixture(params=["cle", "mot-de-passe", "les-deux"])
def base(
    request: pytest.FixtureRequest, tmp_path: Path
) -> Iterator[tuple[KeePassXC, list[str]]]:
    """Base dédiée jetable, une entrée inscrite ; supprimée avec ses identifiants."""
    key_file = password_file = None
    options: list[str] = []
    if request.param != "mot-de-passe":
        # Fichier-clé XML v2 généré par KeePassXC (0400) ; la base KDBX 3 est jetée
        key_file = tmp_path / "scripts.keyx"
        _cli("db-create", "-k", key_file, tmp_path / "jetable.kdbx", stdin="")
        options += ["-k", str(key_file)]
    if request.param == "cle":
        options.append("--no-password")
    else:
        password_file = tmp_path / "scripts.pass"
        password_file.touch(mode=0o600)
        password_file.write_text(_MASTER, encoding="utf-8")
    config = KeePassXCConfig(
        tmp_path / "scripts.kdbx", key_file=key_file, password_file=password_file
    )
    KeePassXC.create(config, StderrLogger())
    # KeePassXC réécrit la base avant linuxtools (A-09)
    _cli("mkdir", "-q", *options, config.database, "Infra")
    client = KeePassXC(config, StderrLogger())
    client.add(
        NewEntry(
            ("Infra",), "Serveur", "alice", {"tag": "infra", "service": "ssh"}, _SECRET
        )
    )
    yield client, [*options, str(config.database)]
    shutil.rmtree(tmp_path)


def test_interop_keepassxc_cli_relit_entrees_attributs_tags(
    base: tuple[KeePassXC, list[str]],
) -> None:
    """KeePassXC relit la base créée puis écrite : format, marqueur, entrée (A-09)."""
    _, options = base

    info = _cli("db-info", "-q", *options)
    assert SCRIPTS_DB_MARKER in info
    assert "Cipher: AES 256-bit\n" in info
    assert "KDF: Argon2id " in info
    assert _cli("ls", "-q", "-R", *options) == "Infra/\n  Serveur\n"
    attributes = ("tag", "service", "UserName", "Password")
    flags = [arg for name in attributes for arg in ("-a", name)]
    shown = _cli("show", "-q", "-s", *flags, *options, "Infra/Serveur")
    assert shown == f"infra\nssh\nalice\n{_SECRET}\n"


def test_interop_inscription_puis_lecture_par_tag(
    base: tuple[KeePassXC, list[str]],
) -> None:
    """Le secret inscrit est relu par son tag (A-01)."""
    client, _ = base

    assert client.get_secret(EntryQuery(attributes={"tag": "infra"})) == _SECRET


def test_interop_pipe_secret_vers_cat(
    base: tuple[KeePassXC, list[str]], capfd: pytest.CaptureFixture[str]
) -> None:
    """`cat` reçoit exactement le secret sur son stdin (A-15)."""
    client, _ = base
    capfd.readouterr()

    assert client.pipe_secret(EntryQuery(word="Serveur"), ["cat"]) == 0
    captured = capfd.readouterr()
    assert captured.out == _SECRET
    assert _SECRET not in captured.err


def test_mkdir_relu_par_ls_recursif(base: tuple[KeePassXC, list[str]]) -> None:
    """`mkdir A/B/C` : KeePassXC liste les trois niveaux (A-30)."""
    client, options = base

    assert client.mkdir(("A", "B", "C")) is True

    assert _cli("ls", "-q", "-R", *options) == (
        "Infra/\n  Serveur\nA/\n  B/\n    C/\n      [empty]\n"
    )


def test_add_dans_dossier_cree_puis_show(base: tuple[KeePassXC, list[str]]) -> None:
    """Une entrée inscrite dans un dossier créé est relue par `show` (A-30)."""
    client, options = base
    client.mkdir(("A", "B", "C"))

    client.add(NewEntry(("A", "B", "C"), "jeton", "alice", secret=_SECRET))

    shown = _cli("show", "-q", "-s", "-a", "Password", *options, "A/B/C/jeton")
    assert shown == f"{_SECRET}\n"


def test_mkdir_base_ecrite_par_keepassxc_preservee(tmp_path: Path) -> None:
    """Une base écrite par KeePassXC garde entrées et pièce jointe après `mkdir`."""
    fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "keepass"
    key_file = tmp_path / "cle.key"
    key_file.write_bytes((fixtures / "fichier_cle_binaire.key").read_bytes())
    key_file.chmod(0o600)
    database = tmp_path / "riche.kdbx"
    shutil.copy(fixtures / "kdbx4_riche_chacha20_argon2d_cle.kdbx", database)
    options = ["-q", "--no-password", "-k", str(key_file)]
    # « Avant » relevé sur la copie d'origine écrite par KeePassXC, marqueur non posé
    avant = _cli("ls", "-R", *options, database).splitlines()
    exporte_avant = tmp_path / "pj-avant.txt"
    _cli("attachment-export", *options, database, "Web/site", "pj.txt", exporte_avant)
    entrees = ("Web/site", "Web/autre")
    avant_entrees = [_cli("show", *options, "-s", database, e) for e in entrees]
    # Marqueur posé par `keepass`, comme pour une base dédiée
    posee = Database.open(database, keyfile=key_file.read_bytes())
    posee.description = f"{posee.description} {SCRIPTS_DB_MARKER}"
    posee.save()

    KeePassXC(KeePassXCConfig(database, key_file=key_file)).mkdir(("Neuf", "Sous"))

    apres = _cli("ls", "-R", *options, database).splitlines()
    assert apres == [*avant, "Neuf/", "  Sous/", "    [empty]"]
    apres_entrees = [_cli("show", *options, "-s", database, e) for e in entrees]
    assert apres_entrees == avant_entrees
    exporte_apres = tmp_path / "pj-apres.txt"
    _cli("attachment-export", *options, database, "Web/site", "pj.txt", exporte_apres)
    assert exporte_apres.read_bytes() == exporte_avant.read_bytes()


def test_init_cle_generee_relue_par_keepassxc_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La clé générée par `init` ouvre la base pour `keepassxc-cli` (A-37)."""
    cle = tmp_path / "scripts.key"
    database = tmp_path / "scripts.kdbx"
    config = tmp_path / "cfg" / "keepassxc-tools" / "keepassxc.toml"
    config.parent.mkdir(parents=True)
    config.write_text(
        f'database = "{database}"\nkey_file = "{cle}"\n', encoding="utf-8"
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))

    assert main(["init", "--generate-key-file"]) == 0

    assert _cli("ls", "-q", "--no-password", "-k", cle, database, stdin="") == (
        "[empty]\n"
    )
