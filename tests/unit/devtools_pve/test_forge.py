"""Tests de ``linuxtools.devtools.pve.forge``."""

from __future__ import annotations

from pathlib import Path

import pytest

from linuxtools.devtools.pve.forge import ForgeError, Release, published
from tests.unit.scripted_executor import ScriptedExecutor

_COMMIT = "0123456789abcdef0123456789abcdef01234567"
_PIN = "linuxtools @ git+https://git.ricfasohel.fr/fred/linuxtools.git@"


def _pyproject(version: str = "1.4.0", *deps: str) -> str:
    liste = ", ".join(f'"{d}"' for d in deps)
    return f'[project]\nname = "x"\nversion = "{version}"\ndependencies = [{liste}]\n'


def _forge(pyproject: str, commit: str = _COMMIT) -> ScriptedExecutor:
    executor = ScriptedExecutor()
    executor.on("git", "init")
    executor.on("git", "fetch")
    executor.on("git", "rev-parse", stdout=f"{commit}\n")
    executor.on("git", "show", stdout=pyproject)
    return executor


def test_published_lit_la_branche_par_defaut() -> None:
    executor = _forge(_pyproject("1.4.0", f"{_PIN}v6.6.0"))

    release = published("nas-diy-update", "nas-diy-update", executor)

    assert release == Release(
        commit=_COMMIT, version="1.4.0", linuxtools_version="6.6.0"
    )
    assert executor.argvs() == [
        ("git", "init", "-q"),
        (
            "git",
            "fetch",
            "-q",
            "--depth",
            "1",
            "https://git.ricfasohel.fr/fred/nas-diy-update.git",
            "HEAD",
        ),
        ("git", "rev-parse", "FETCH_HEAD"),
        ("git", "show", "FETCH_HEAD:pyproject.toml"),
    ]


def test_published_travaille_dans_un_dossier_temporaire_sans_invite() -> None:
    executor = _forge(_pyproject("1.4.0", f"{_PIN}v6.6.0"))

    published("x", "x", executor)

    dossiers = {appel.cwd for appel in executor.calls}
    assert len(dossiers) == 1
    dossier = dossiers.pop()
    assert dossier is not None
    assert not Path(dossier).exists()
    assert executor.calls[1].env == {"GIT_TERMINAL_PROMPT": "0"}
    # lectures seules : elles s'exécutent aussi avec un exécuteur en dry-run
    assert all(appel.probe for appel in executor.calls)
    assert executor.calls[1].timeout == 120


# Formes normales de la PEP 440 : ce que rendent les métadonnées installées.
@pytest.mark.parametrize(
    ("ecrite", "installee"),
    [
        ("1.0.0-rc1", "1.0.0rc1"),
        ("1.0.0.RC.1", "1.0.0rc1"),
        ("1.0.0-alpha", "1.0.0a0"),
        ("1.0.0beta2", "1.0.0b2"),
        ("1.0.0-preview-3", "1.0.0rc3"),
        ("1.0.0-1", "1.0.0.post1"),
        ("1.0.0rev2", "1.0.0.post2"),
        ("1.0.0-dev", "1.0.0.dev0"),
        ("v1.02.0", "1.2.0"),
        ("0!1.0", "1.0"),
        ("2!1.0", "2!1.0"),
        ("1.0+Ubuntu-01_a", "1.0+ubuntu.1.a"),
        ("1.0.0rc1.post2.dev3", "1.0.0rc1.post2.dev3"),
    ],
)
def test_published_normalise_la_version(ecrite: str, installee: str) -> None:
    executor = _forge(_pyproject(ecrite, f"{_PIN}v6.6.0"))

    release = published("x", "x", executor)

    assert release.version == installee


def test_published_normalise_les_versions_de_linuxtools() -> None:
    propre = published("linuxtools", "linuxtools", _forge(_pyproject("7.0.0-rc1")))
    epinglee = published("x", "x", _forge(_pyproject("1.0", f"{_PIN}v06.06.0")))

    assert (propre.version, propre.linuxtools_version) == ("7.0.0rc1", "7.0.0rc1")
    assert epinglee.linuxtools_version == "6.6.0"


def test_published_linuxtools_attend_sa_propre_version() -> None:
    release = published("linuxtools", "linuxtools", _forge(_pyproject("6.6.0")))

    assert release.linuxtools_version == "6.6.0"


def test_published_admet_un_pin_repete() -> None:
    texte = _pyproject("1.4.0", f"{_PIN}v6.6.0", f"{_PIN}v6.6.0")

    assert published("x", "x", _forge(texte)).linuxtools_version == "6.6.0"


@pytest.mark.parametrize(
    "pins",
    [(), (f"{_PIN}v6.6.0", f"{_PIN}v6.5.0")],
    ids=["aucun_pin", "deux_pins_differents"],
)
def test_published_refuse_un_pin_linuxtools_ambigu(pins: tuple[str, ...]) -> None:
    with pytest.raises(ForgeError, match="nas-diy-update : un seul pin"):
        published("nas-diy-update", "x", _forge(_pyproject("1.4.0", *pins)))


@pytest.mark.parametrize("etape", ["init", "fetch", "rev-parse", "show"])
def test_published_signale_une_commande_en_echec(etape: str) -> None:
    executor = _forge(_pyproject("1.4.0", f"{_PIN}v6.6.0"))
    executor.on("git", etape, rc=128, stderr="fatal: refus\x1b[31m\n")

    with pytest.raises(ForgeError, match=f"x : git {etape} en échec .128.") as capture:
        published("x", "x", executor)

    assert "\x1b" not in str(capture.value)
    assert executor.argvs()[-1][1] == etape


@pytest.mark.parametrize(
    "commit",
    [
        "",
        "0123456",
        _COMMIT + "0",
        _COMMIT.upper(),
        "g" * 40,
        f"{_COMMIT}\n{_COMMIT}",
        "--upload-pack=x",
    ],
)
def test_published_refuse_un_commit_malforme(commit: str) -> None:
    executor = _forge(_pyproject("1.4.0", f"{_PIN}v6.6.0"), commit=commit)

    with pytest.raises(ForgeError, match="x : commit refusé"):
        published("x", "x", executor)


@pytest.mark.parametrize(
    "texte",
    [
        "[project\n",
        "",
        "project = 1\n",
        '[project]\nname = "x"\n',
        "[project]\nversion = 1\n",
        _pyproject("", f"{_PIN}v6.6.0"),
        _pyproject("1.0 rm", f"{_PIN}v6.6.0"),
        _pyproject("-1.0", f"{_PIN}v6.6.0"),
        '[project]\nversion = "1.0"\ndependencies = 1\n',
        '[project]\nversion = "1.0"\noptional-dependencies = []\n',
    ],
    ids=[
        "toml_invalide",
        "vide",
        "project_pas_une_table",
        "sans_version",
        "version_entiere",
        "version_vide",
        "version_avec_espace",
        "version_option",
        "dependances_entieres",
        "extras_en_liste",
    ],
)
def test_published_refuse_un_pyproject_inexploitable(texte: str) -> None:
    with pytest.raises(ForgeError, match=r"x : pyproject\.toml inexploitable"):
        published("x", "x", _forge(texte))
