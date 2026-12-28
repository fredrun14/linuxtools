"""Extras constatés dans un vrai venv, par le pip qu'il contient (F26)."""

from __future__ import annotations

from pathlib import Path

import pytest

from linuxtools.commands.runner import LinuxCommandExecutor
from linuxtools.devtools.pve.node import Installed, NodeError, PveNode

pytestmark = pytest.mark.integration


def _pose(venv: Path, name: str, *lines: str) -> None:
    """Pose une distribution factice : ses métadonnées suffisent."""
    (site,) = venv.glob("lib/python*/site-packages")
    info = site / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        "\n".join(["Metadata-Version: 2.1", f"Name: {name}", "Version: 1.0", *lines])
        + "\n",
        encoding="utf-8",
    )


@pytest.fixture(scope="module")
def venv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Venv réel : un outil, ses extras et une partie de leurs dépendances."""
    path = tmp_path_factory.mktemp("extras") / "venv"
    LinuxCommandExecutor().run(["python3", "-m", "venv", str(path)], timeout=120)
    _pose(
        path,
        "outil",
        "Provides-Extra: complet",
        "Provides-Extra: absent",
        "Provides-Extra: ailleurs",
        "Provides-Extra: vide",
        "Provides-Extra: imbrique",
        "Provides-Extra: imbrique-absent",
        "Provides-Extra: tout",
        "Requires-Dist: jamais-installe; python_version < '3'",
        "Requires-Dist: Dep.Presente>=1; extra == 'complet'",
        "Requires-Dist: dep-manquante; extra == 'absent'",
        "Requires-Dist: dep-manquante; python_version < '3' and extra == 'ailleurs'",
        "Requires-Dist: socle[bon]; extra == 'imbrique'",
        "Requires-Dist: socle[mauvais]; extra == 'imbrique-absent'",
        "Requires-Dist: outil[absent,complet]; extra == 'tout'",
    )
    _pose(path, "dep_presente")
    _pose(
        path,
        "socle",
        "Provides-Extra: bon",
        "Provides-Extra: mauvais",
        "Requires-Dist: dep-presente; extra == 'bon'",
        "Requires-Dist: dep-manquante; extra == 'mauvais'",
    )
    _pose(path, "linuxtools")
    return path


def _lu(venv: Path, *extras: str) -> Installed:
    return PveNode(LinuxCommandExecutor()).installed(venv, "outil", extras)


@pytest.mark.parametrize(
    ("extra", "absent"),
    [
        ("complet", False),
        ("Complet", False),
        ("absent", True),
        ("ailleurs", False),
        ("vide", False),
        ("imbrique", False),
        ("imbrique_absent", True),
        ("tout", True),
    ],
)
def test_installed_constate_un_extra(venv: Path, extra: str, absent: bool) -> None:
    lu = _lu(venv, extra)

    assert lu.missing_extras == ((extra,) if absent else ())
    assert lu.unknown_extras == ()


def test_installed_signale_un_extra_inconnu_sans_le_dire_absent(venv: Path) -> None:
    lu = _lu(venv, "complet", "inconnu")

    assert lu.missing_extras == ()
    assert lu.unknown_extras == ("inconnu",)


def test_installed_exigence_illisible_est_une_lecture_impossible(
    tmp_path: Path,
) -> None:
    path = tmp_path / "venv"
    LinuxCommandExecutor().run(["python3", "-m", "venv", str(path)], timeout=120)
    _pose(path, "outil", "Provides-Extra: x", "Requires-Dist: ???")

    with pytest.raises(NodeError, match="extras"):
        _lu(path, "x")
