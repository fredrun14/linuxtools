"""Configuration d'un composant, enrôlement et renouvellement."""

import os
import pwd
import stat
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest

from linuxtools.pki.client import PkiConfig, load_config
from linuxtools.pki.exceptions import ConfigError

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
